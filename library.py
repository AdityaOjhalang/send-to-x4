"""The books in the app: add, edit, remove. Files live in Books/, covers in covers/, details in books.json."""
import json, os, re, shutil, sqlite3, subprocess, sys, threading, unicodedata, uuid, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
BOOKS_DIR, COVERS, LIST = HERE / "Books", HERE / "covers", HERE / "books.json"
CALIBRE = Path("/Applications/calibre.app/Contents/MacOS" if sys.platform == "darwin" else r"C:\Program Files\Calibre2")
CALIBRE_LIBRARY = Path.home() / "Calibre Library"
FORMATS = (".epub", ".azw3", ".mobi", ".azw", ".fb2", ".docx", ".txt", ".html", ".rtf", ".odt", ".pdf")
FIRST_LOCAL_ID = 1_000_000  # below this, an id is the book's id in Calibre
lock = threading.RLock()
books = json.loads(LIST.read_text(encoding="utf-8")) if LIST.exists() else []


class Problem(Exception):
    """A message for the user."""


class Duplicate(Problem):
    """The user may still want this one."""


def save():
    tmp = LIST.with_suffix(".tmp")
    tmp.write_text(json.dumps(books, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, LIST)


def get(book_id):
    for b in books:
        if b["id"] == book_id:
            return b
    raise Problem("That book is no longer in the app.")


def tool(name, *args):
    try:
        r = subprocess.run([str(CALIBRE / name), *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise Problem("Adding books needs Calibre. Install it from calibre-ebook.com, then try again.")
    if r.returncode:
        raise Problem("This book is copy-protected (DRM), so it can't be added." if "DRM" in r.stdout + r.stderr
                      else "This file could not be read as a book.")


def plain(text):
    return re.sub(r"^the |[^\w]", "", text.casefold())


def clean(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", unicodedata.normalize("NFC", name)).strip(" .")[:70].strip(" .") or "Book"


def same_book(a, b):
    """Same author, and the same place in a series or the same title. One of the titles may lack a subtitle."""
    who = [{plain(name.split()[-1]) for name in x["author"].split(" & ")} for x in (a, b)]
    if not who[0] & who[1] and "Unknown author" not in (a["author"], b["author"]):
        return False
    full = [plain(x["title"]) for x in (a, b)]
    if full[0] == full[1]:
        return True
    if a["series"] and b["series"]:
        return plain(a["series"]) == plain(b["series"]) and a["n"] == b["n"]
    short = [plain(re.split(r"[:(\[]| - ", x["title"])[0]) for x in (a, b)]
    return short[0] == full[1] or full[0] == short[1]


def series_folder(series, author):
    return f"{clean(series.removeprefix('The '))} ({clean(author.split(' & ')[0].split()[-1])})"


def path_for(b, folder=None):
    n = f"{b['n']:g}"
    if b["series"]:
        same = next((x for x in books if x["series"] == b["series"] and x["id"] != b["id"]), None)
        folder = folder or (same["file"].split("/")[0] if same else series_folder(b["series"], b["author"]))
        name = f"{n} - {clean(b['title'])}"
    else:
        folder, name = "Single Books", f"{clean(b['title'])} - {clean(b['author'])}"
    taken = {x["file"].split("/")[1].casefold() for x in books if x["id"] != b["id"]}
    return f"{folder}/{name}.epub" if f"{name}.epub".casefold() not in taken else f"{folder}/{name} ({b['id']}).epub"


def details(title, author, series, n):
    title, author, series = (" ".join(str(x).split()) for x in (title, author, series))
    if not title or not author:
        raise Problem("A book needs a title and an author.")
    known = next((b["series"] for b in books if series and plain(b["series"]) == plain(series)), series)
    try:
        n = float(n or 1)
    except ValueError:
        raise Problem("The number in the series must be a number.")
    if not 0 <= n < 1000:
        raise Problem("The number in the series must be between 0 and 999.")
    return dict(title=title, author=author, series=known, n=(int(n) if n == int(n) else n) if known else 0)


def write(b, src):
    """Puts a copy of src with b's details inside into Books/."""
    BOOKS_DIR.mkdir(exist_ok=True)
    tmp = BOOKS_DIR / f"tmp-{uuid.uuid4().hex}.epub"
    shutil.copyfile(src, tmp)
    try:
        first = b["author"].split(" & ")[0].split()
        tool("ebook-meta", tmp, "--title", b["title"], "--title-sort", b["title"].removeprefix("The "), "--authors", b["author"],
             "--author-sort", ", ".join(filter(None, [first[-1], " ".join(first[:-1])])), "--series", b["series"], "--index", b["n"] or 1)
        dst = BOOKS_DIR / b["file"]
        dst.parent.mkdir(exist_ok=True)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    b["size"] = dst.stat().st_size


def drop_file(file):
    p = BOOKS_DIR / file
    p.unlink(missing_ok=True)
    if p.parent.exists() and not any(p.parent.iterdir()):
        p.parent.rmdir()


def guess(src, work, fallback):
    """Reads title, author and series from the file."""
    tool("ebook-meta", src, "--to-opf", work / "m.opf", "--get-cover", work / "cover.jpg")
    root = ET.parse(work / "m.opf").getroot()
    dc = "{http://purl.org/dc/elements/1.1/}"
    title = next((e.text for e in root.iter(dc + "title") if e.text), "") or fallback
    names = [e.text for e in root.iter(dc + "creator") if e.text and not re.fullmatch(r"unknown( author)?|authors?([_ ]sort)?", e.text.strip(), re.I)]
    names = [" ".join(reversed(x.split(", "))) if x.count(", ") == 1 else x for x in names]
    meta = {e.get("name"): e.get("content") for e in root.iter() if e.tag.endswith("}meta")}
    series, n = meta.get("calibre:series", ""), meta.get("calibre:series_index", 1)
    m = re.match(r"(.+?)\s*[(\[](.+?),?\s+(?:#|book\s+)(\d+)[)\]]$", title, re.I)
    if m:
        title = m[1]
        if not series:
            series, n = m[2], m[3]
    m = re.match(r"(.+?)\s+#?(\d+(?:\.\d+)?)\s*[-:]\s+(.+)", title)  # "Harry Potter 02 - The Chamber of Secrets"
    if m and plain(m[1]) in ([plain(series)] if series else [plain(b["series"]) for b in books if b["series"]]):
        title = m[3]
        if not series:
            series, n = m[1], m[2]
    author = " & ".join(names) or next((b["author"] for b in books if series and plain(b["series"]) == plain(series)), "Unknown author")
    return title, author, series, n


def add(src, name, calibre_id=None, anyway=False):
    src, kind = Path(src), Path(name).suffix.lower()
    if kind not in FORMATS:
        raise Problem(f"{kind or 'This'} files are not supported. Use EPUB, AZW3, MOBI, FB2, DOCX, TXT or PDF.")
    work = HERE / f"work-{uuid.uuid4().hex}"
    work.mkdir()
    try:
        if kind == ".epub":
            try:
                with zipfile.ZipFile(src) as z:
                    inside = z.namelist()
                    locks = z.read("META-INF/encryption.xml").decode("utf-8", "replace") if "META-INF/encryption.xml" in inside else ""
            except zipfile.BadZipFile:
                raise Problem("This file is damaged or is not a real EPUB.")
            if "META-INF/container.xml" not in inside:
                raise Problem("This file is damaged or is not a real EPUB.")
            if re.search(r'URI="[^"]+\.x?html?"', locks):
                raise Problem("This book is copy-protected (DRM), so it can't be added.")
            title, author, series, n = guess(src, work, Path(name).stem)
        else:
            title, author, series, n = guess(src, work, Path(name).stem)
            tool("ebook-convert", src, work / "book.epub", "--output-profile", "generic_eink")
            src = work / "book.epub"
        with lock:
            b = details(title, author, series, n)
            twin = next((x for x in books if same_book(x, b)), None)
            if twin and not anyway:
                raise Duplicate(f"You already have this: {twin['title']} by {twin['author']}.")
            b["id"] = calibre_id or max([FIRST_LOCAL_ID, *(x["id"] for x in books)]) + 1
            b["file"] = path_for(b)
            write(b, src)
            if (work / "cover.jpg").exists():
                COVERS.mkdir(exist_ok=True)
                shutil.copyfile(work / "cover.jpg", COVERS / f"{b['id']}.jpg")
            books.append(b)
            save()
        return b
    finally:
        shutil.rmtree(work, ignore_errors=True)


def edit(book_id, title, author, series, n):
    with lock:
        b = get(book_id)
        new = {**b, **details(title, author, series, n)}
        changes, folder = [(b, new)], None
        if new["series"] and new["series"] == b["series"] and new["author"] != b["author"]:
            # A corrected author goes for the whole series, and so does the folder named after it.
            changes += [(x, {**x, "author": new["author"] if x["author"] == b["author"] else x["author"]})
                        for x in books if x is not b and x["series"] == b["series"]]
            folder = series_folder(new["series"], min((c for _, c in changes), key=lambda c: c["n"])["author"])
        for b, new in changes:
            new["file"] = path_for(new, folder)
            if new == b:
                continue
            write(new, BOOKS_DIR / b["file"])
            if new["file"] != b["file"]:
                drop_file(b["file"])
                new["old"] = [*b.get("old", []), b["file"]]  # sync removes that copy from the X4
            b.update(new)
            save()
        return {c["id"] for c, _ in changes}


def remove(book_id):
    with lock:
        b = get(book_id)
        books.remove(b)
        save()
        drop_file(b["file"])
        (COVERS / f"{book_id}.jpg").unlink(missing_ok=True)


def calibre_new():
    """[(id, title, path)] of books in Calibre that the app does not have. Opens Calibre's list read-only."""
    db_file = CALIBRE_LIBRARY / "metadata.db"
    if not db_file.exists():
        return []
    db = sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("select b.id, b.title, b.path, d.name, lower(d.format) from books b join data d on d.book = b.id order by b.title").fetchall()
    finally:
        db.close()
    have, best = {b["id"] for b in books}, {}
    for i, title, folder, name, kind in rows:
        rank = FORMATS.index("." + kind) if "." + kind in FORMATS else None
        if i not in have and rank is not None and (i not in best or rank < best[i][0]):
            best[i] = (rank, title, CALIBRE_LIBRARY / folder / f"{name}.{kind}")
    return [(i, t, p) for i, (_, t, p) in best.items()]
