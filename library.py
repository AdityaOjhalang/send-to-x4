"""The books in the app: add, edit, remove. Files live in Books/, covers in covers/, details in books.json."""
import hashlib, json, os, re, shutil, sqlite3, subprocess, sys, threading, time, unicodedata, uuid, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
BOOKS_DIR, COVERS, LIST = HERE / "Books", HERE / "covers", HERE / "books.json"
GONE = HERE / "gone.json"             # what was removed: {id: {at, files}}
FROM_CALIBRE = HERE / "calibre.json"  # {id in this computer's Calibre: id here}
CALIBRE = Path("/Applications/calibre.app/Contents/MacOS" if sys.platform == "darwin" else r"C:\Program Files\Calibre2")
CALIBRE_LIBRARY = Path.home() / "Calibre Library"
FORMATS = (".epub", ".azw3", ".mobi", ".azw", ".fb2", ".docx", ".txt", ".html", ".rtf", ".odt", ".pdf")
FIRST_ID = 2 ** 48  # ids from before computers shared a library are smaller
lock = threading.RLock()


def load(file, empty):
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else empty


def store(file, data):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, file)


def new_id(seed):
    """The same on every computer for the same seed."""
    return FIRST_ID + int(hashlib.sha256(seed).hexdigest()[:12], 16)


def migrate(home):
    """Gives the books of an older version their new ids. The list is saved last, so it can start over."""
    old = load(home / "books.json", [])
    ids = {b["id"]: new_id(b["file"].encode()) for b in old if b["id"] < FIRST_ID}
    if not ids:
        return
    store(home / "calibre.json", {str(i): n for i, n in ids.items() if i < 1_000_000})
    for name in ("read", "reading", "synced_read", "on_x4"):
        file = home / f"{name}.json"
        store(file, sorted(ids.get(i, i) for i in load(file, [])))
    for i, n in ids.items():
        if (home / "covers" / f"{i}.jpg").exists():
            os.replace(home / "covers" / f"{i}.jpg", home / "covers" / f"{n}.jpg")
    store(home / "books.json", [{**b, "id": ids.get(b["id"], b["id"])} for b in old])


migrate(HERE)
books, gone = load(LIST, []), load(GONE, {})


class Problem(Exception):
    """A message for the user."""


class Duplicate(Problem):
    """The user may still want this one."""


def save():
    store(LIST, books)


def bury(item_id, files):
    """Remembers a removal, so that the other computers follow it."""
    gone[str(item_id)] = {"at": time.time(), "files": files}
    store(GONE, gone)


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


def without_series(title, series):
    """"Mistborn 2 - Well of Ascension" and "2-Well of Ascension" become "wellofascension"."""
    return plain(re.sub(rf"^(?:{re.escape(series)}\b)?\W*(?:book\s*)?\d*\W*", "", title, flags=re.I)) or plain(title)


def same_book(a, b):
    """Same author, and the same place in a series or the same title. One of the titles may lack a subtitle or name the series."""
    who = [{plain(name.split()[-1]) for name in x["author"].split(" & ")} for x in (a, b)]
    if not who[0] & who[1] and "Unknown author" not in (a["author"], b["author"]):
        return False
    full = [plain(x["title"]) for x in (a, b)]
    if full[0] == full[1]:
        return True
    if a["series"] and b["series"]:
        return plain(a["series"]) == plain(b["series"]) and a["n"] == b["n"]
    if len({without_series(x["title"], a["series"] or b["series"]) for x in (a, b)}) == 1:
        return True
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
    free, n = name, 2
    while f"{free}.epub".casefold() in taken:
        free, n = f"{name} ({n})", n + 1
    return f"{folder}/{free}.epub"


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


def add(src, name, calibre_id=None, anyway=False, place=None):
    """place: where the book already is on the X4 ("folder/name.epub", or "/name.epub" if it needs a folder)."""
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
            b["id"] = None
            b["file"] = path_for(b)
            if place:
                folder, name = place.split("/")
                b["file"] = f"{folder or b['file'].split('/')[0]}/{name}"
            b["id"] = new_id(b["file"].encode())
            if any(x["id"] == b["id"] for x in books):
                b["id"] = new_id(uuid.uuid4().bytes)
            b["changed"] = -1 if place else time.time()  # details that someone looked at win from those of a found book
            if twin:
                b["anyway"] = True
            write(b, src)
            if (work / "cover.jpg").exists():
                COVERS.mkdir(exist_ok=True)
                shutil.copyfile(work / "cover.jpg", COVERS / f"{b['id']}.jpg")
            books.append(b)
            save()
            if calibre_id:
                store(FROM_CALIBRE, {**load(FROM_CALIBRE, {}), str(calibre_id): b["id"]})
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
            new["changed"] = time.time()
            write(new, BOOKS_DIR / b["file"])
            if new["file"] != b["file"]:
                drop_file(b["file"])
                new["old"] = [*b.get("old", []), b["file"]]  # sync removes that copy from the X4
            b.update(new)
            save()
        return {c["id"] for c, _ in changes}


def remove(book_id, everywhere=True):
    with lock:
        b = get(book_id)
        books.remove(b)
        if everywhere:
            bury(book_id, [b["file"], *b.get("old", [])])
        save()
        drop_file(b["file"])
        (COVERS / f"{book_id}.jpg").unlink(missing_ok=True)


def insert(b, src, cover=None):
    """Takes in a book from another computer. src is moved."""
    with lock:
        dst = BOOKS_DIR / b["file"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        COVERS.mkdir(exist_ok=True)
        try:
            if cover and cover.exists():
                shutil.copyfile(cover, COVERS / f"{b['id']}.jpg")
            else:
                tool("ebook-meta", dst, "--get-cover", COVERS / f"{b['id']}.jpg")
        except Problem:
            pass  # it only misses its cover
        books.append({**b, "size": dst.stat().st_size})
        save()


def update(new):
    """Takes over details that were edited on another computer."""
    with lock:
        b = get(new["id"])
        src, dst = BOOKS_DIR / b["file"], BOOKS_DIR / new["file"]
        new = {**new, "size": b["size"]}
        try:
            write(new, src)
        except Problem:  # no Calibre here: the list is right, the file keeps its old details inside
            dst.parent.mkdir(exist_ok=True)
            if src != dst:
                shutil.copyfile(src, dst)
        if new["file"] != b["file"]:
            drop_file(b["file"])
        b.clear()
        b.update(new)
        save()


def calibre_new():
    """[(id, title, path)] of books in Calibre that the app does not have. Opens Calibre's list read-only."""
    db_file = CALIBRE_LIBRARY / "metadata.db"
    if not db_file.exists():
        return []
    db = sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("select b.id, b.title, b.path, d.name, lower(d.format), (select group_concat(replace(a.name, '|', ','), ' & ') from "
                          "books_authors_link l join authors a on a.id = l.author where l.book = b.id) from books b join data d on d.book = b.id "
                          "order by b.title").fetchall()
    finally:
        db.close()
    ids, best = {b["id"] for b in books}, {}
    have = {int(c) for c, i in load(FROM_CALIBRE, {}).items() if i in ids}
    have |= {r[0] for r in rows for b in books if same_book(b, {"title": r[1], "author": r[5] or "Unknown author", "series": ""})}
    for i, title, folder, name, kind, _ in rows:
        rank = FORMATS.index("." + kind) if "." + kind in FORMATS else None
        if i not in have and rank is not None and (i not in best or rank < best[i][0]):
            best[i] = (rank, title, CALIBRE_LIBRARY / folder / f"{name}.{kind}")
    return [(i, t, p) for i, (_, t, p) in best.items()]
