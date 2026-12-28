"""One library on every computer. The X4 carries it: a list next to the books, which every sync reads, joins with
this computer's own and writes back. See docs/shared-library.md.

python shared.py <folder>: takes in the library in that folder. The installer uses it."""
import json, re, shutil, sys, tempfile, threading, time, uuid
from pathlib import Path

import library
import sleep
import x4
from library import HERE

READ_FILE = HERE / "read.json"
READING_FILE = HERE / "reading.json"
SYNCED_FILE = HERE / "synced_read.json"  # books that were in /Read on the X4 after the last sync
ON_X4_FILE = HERE / "on_x4.json"         # books whose latest version is on the X4
NOTES = "shared.json"                    # synced: time of the last sync. skip: files on the X4 that are not for the app
LIST_NAME = re.compile(r"send-to-x4-\w+\.json")
MARKS = ("", "reading", "read")
PART = r'(?!\.)[^\\/:*?"<>|\x00-\x1f]+'
BOOK, PICTURE = re.compile(rf"{PART}/{PART}\.epub", re.I), re.compile(rf"{PART}\.bmp", re.I)
lock = threading.RLock()


def load_ids(file):
    return set(library.load(file, []))


def save_ids(file, ids):
    library.store(file, sorted(ids & {b["id"] for b in library.books}))


def set_mark(ids, file, on):
    """A book is read, being read, or neither: setting one mark clears the other."""
    other = READING_FILE if file == READ_FILE else READ_FILE
    with lock, library.lock:
        save_ids(file, load_ids(file) | set(ids) if on else load_ids(file) - set(ids))
        if on:
            save_ids(other, load_ids(other) - set(ids))
        for b in library.books:
            if b["id"] in ids:
                b["marked"] = time.time()
        library.save()


def note(**new):
    library.store(HERE / NOTES, {**library.load(HERE / NOTES, {}), **new})


def state(home=HERE):
    """Everything computers share, from the files in home."""
    with lock, library.lock, sleep.lock:
        read, reading = load_ids(home / "read.json"), load_ids(home / "reading.json")
        pics, notes = library.load(home / "sleep.json", sleep.EMPTY), library.load(home / NOTES, {})
        return dict(
            books=[{**{k: v for k, v in b.items() if k != "size"}, "mark": MARKS[2 if b["id"] in read else b["id"] in reading]}
                   for b in library.load(home / "books.json", [])],
            screens=pics["screens"], mode=pics["mode"], mode_at=pics.get("mode_at", 0), mode_on_x4=pics["mode_on_x4"],
            gone=library.load(home / "gone.json", {}), in_read=sorted(load_ids(home / "synced_read.json")),
            skip=notes.get("skip", []), synced=notes.get("synced", 0))


NOTHING = dict(books=[], screens=[], mode="", mode_at=0, mode_on_x4="", gone={}, in_read=[], skip=[], synced=-1)


def changed(x):
    return x.get("changed", 0)


def removed(x, gone):
    return str(x["id"]) in gone and gone[str(x["id"])]["at"] > changed(x)


def join(a, b):
    """The newest of everything in two states."""
    late = a if a["synced"] > b["synced"] else b  # knows best how the X4 was left
    out = dict(in_read=late["in_read"], mode_on_x4=late["mode_on_x4"], synced=late["synced"], skip=sorted({*a["skip"], *b["skip"]}))
    out["mode_at"], out["mode"] = max((s["mode_at"], s["mode"]) for s in (a, b))
    out["gone"] = dict(a["gone"])
    for i, g in b["gone"].items():
        if i not in out["gone"] or g["at"] > out["gone"][i]["at"]:
            out["gone"][i] = g
    for kind in ("books", "screens"):
        all_ = {x["id"]: x for x in a[kind]}
        for x in b[kind]:
            y = all_.get(x["id"], x)
            new = dict(max(y, x, key=lambda r: (changed(r), "old" not in r)))
            if kind == "books":
                marked, mark = max((r.get("marked", 0), MARKS.index(r["mark"])) for r in (x, y))
                new.update(marked=marked, mark=MARKS[mark])
            all_[x["id"]] = new
        out[kind] = sorted((x for x in all_.values() if not removed(x, out["gone"])), key=lambda x: x["id"])
    return out


def take_in(theirs, get_book, get_picture, status):
    """Makes this computer match its own state joined with theirs. Returns that.

    get_book(book, dst) and get_picture(screen, dst) put the file at dst and return True, or False if they can't.
    Things that can't be had stay in the list for the computers that have them.
    """
    ours = state()
    all_ = join(ours, theirs)
    their_ids = {b["id"] for b in theirs["books"]}
    with library.lock:
        library.gone.update(all_["gone"])
        library.store(library.GONE, library.gone)
    have = {b["id"]: b for b in library.books}
    for b in list(library.books):
        if removed(b, all_["gone"]):
            library.remove(b["id"], everywhere=False)
            status["dropped"] += 1
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp) / "file.epub"
        for new in all_["books"]:
            b = {k: v for k, v in new.items() if k != "mark"}
            mine = have.get(b["id"])
            taken = next((x for x in library.books if x["file"].casefold() == b["file"].casefold() and x["id"] != b["id"]), None)
            if mine:
                if changed(b) > changed(mine) and not taken:
                    library.update(b)
                continue
            # The same book, added on both computers before they knew of each other: one stays.
            there = load_ids(ON_X4_FILE)
            twin = next((x for x in library.books if x["id"] not in their_ids | there and not x.get("anyway") and not b.get("anyway")
                         and (x is taken or library.same_book(x, b))), None)
            if taken and taken is not twin or not get_book(new, tmp):
                continue
            if twin:
                old_mark = next((x["mark"] for x in ours["books"] if x["id"] == twin["id"]), "")
                new["mark"] = new["mark"] or old_mark
                library.remove(twin["id"], everywhere=False)
                all_["books"] = [x for x in all_["books"] if x["id"] != twin["id"]]
            library.insert(b, tmp, getattr(get_book, "cover", lambda b: None)(b))
            status["got"] += 1
        with lock, library.lock:
            read, reading = load_ids(READ_FILE), load_ids(READING_FILE)
            want = {b["id"]: b for b in all_["books"]}
            for b in library.books:
                new = want.get(b["id"])
                if new and new.get("marked", 0) >= b.get("marked", 0):
                    (read.add if new["mark"] == "read" else read.discard)(b["id"])
                    (reading.add if new["mark"] == "reading" else reading.discard)(b["id"])
                    b["marked"] = new.get("marked", 0)
            library.save()
            save_ids(READ_FILE, read)
            save_ids(READING_FILE, reading)
            save_ids(SYNCED_FILE, set(all_["in_read"]))
        note(skip=all_["skip"], synced=all_["synced"])

        have = {s["id"]: s for s in sleep.data["screens"]}
        for new in all_["screens"]:
            mine = have.get(new["id"])
            if not mine and get_picture(new, tmp):
                sleep.FOLDER.mkdir(exist_ok=True)
                shutil.move(str(tmp), str(sleep.FOLDER / new["file"]))
                with sleep.lock:
                    sleep.data["screens"].append(new)
                    sleep.save()
            elif mine and changed(new) > changed(mine):
                with sleep.lock:
                    if new["file"] != mine["file"]:  # the same picture, added on both under different titles
                        (sleep.FOLDER / mine["file"]).replace(sleep.FOLDER / new["file"])
                    mine.update(new)
        with sleep.lock:
            for s in [s for s in sleep.data["screens"] if removed(s, all_["gone"])]:
                sleep.data["screens"].remove(s)
                (sleep.FOLDER / s["file"]).unlink(missing_ok=True)
            if all_["mode_at"] >= sleep.data.get("mode_at", 0):
                sleep.data.update(mode=all_["mode"], mode_at=all_["mode_at"])
            sleep.data["mode_on_x4"] = all_["mode_on_x4"]
            sleep.save()
    return all_


def checked(text):
    """A state from the X4. Names in it become file names here, so odd ones are left out."""
    s = {**NOTHING, **json.loads(text)}
    s["books"] = [b for b in s["books"] if BOOK.fullmatch(b["file"]) and all(map(BOOK.fullmatch, b.get("old", [])))]
    s["screens"] = [p for p in s["screens"] if PICTURE.fullmatch(p["file"])]
    for x in s["books"] + s["screens"]:
        x["id"] = int(x["id"])
    return s


class Card:
    """What a sync has to remember about the X4: its lists (file names), what they said, and the pictures to take off."""


def take_from_x4(reader, status):
    card, root = Card(), reader.files("/")
    card.lists, card.said = [e["name"] for e in root.values() if LIST_NAME.fullmatch(e["name"])], NOTHING
    pictures = reader.files("/sleep") if "sleep" in root else {}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp) / "file.epub"
        for name in card.lists:
            try:
                reader.download("/" + name, tmp, lambda p: None)
                card.said = join(card.said, checked(tmp.read_text(encoding="utf-8")))
            except (ValueError, KeyError, TypeError, AttributeError):
                pass  # cut off while it was written: the other one is still there
        paths = {x4.key(p.rsplit("/", 1)[1]): p for p in reader.epubs()}

        def get(path, title, dst):
            status.update(current="Getting " + title, percent=0)
            try:
                reader.download(path, dst, lambda p: status.update(percent=p))
                return True
            except x4.Refused as e:
                status["failed"].append({"title": title, "reason": str(e)})
                return False
            finally:
                status["done"] += 1

        def get_book(b, dst):
            path = next((paths[k] for f in (b["file"], *b.get("old", [])) for k in [x4.key(f.split("/")[1])] if k in paths), None)
            return bool(path) and get(path, b["title"], dst)

        def get_picture(s, dst):
            return x4.key(s["file"]) in pictures and get("/sleep/" + s["file"], s["title"], dst)

        both = join(state(), card.said)
        known = {x4.key(f.split("/")[-1]) for b in both["books"] for f in (b["file"], *b.get("old", []))}
        known |= {x4.key(f.split("/")[-1]) for g in both["gone"].values() for f in g["files"]}
        new = [p for k, p in sorted(paths.items()) if k not in known and p not in both["skip"]] if library.CALIBRE.exists() else []
        here = {b["id"] for b in library.books} | {s["id"] for s in sleep.data["screens"]}
        status["total"] = len(new) + sum(b["id"] not in here and x4.key(b["file"].split("/")[1]) in paths for b in both["books"]) \
            + sum(s["id"] not in here and x4.key(s["file"]) in pictures for s in both["screens"])
        all_ = take_in(card.said, get_book, get_picture, status)

        for path in new:
            name = path.rsplit("/", 1)[1]
            if get(path, name[:-5], tmp):
                adopt(reader, path, tmp, status)
        off = [s["file"] for s in all_["screens"] if not s["on"]] + [f for g in all_["gone"].values() for f in g["files"]]
        card.off = {f for f in off if x4.key(f) in pictures} - {s["file"] for s in all_["screens"] if s["on"]}
    return card


def adopt(reader, path, src, status):
    """A book that came onto the X4 in another way. It stays where it is, unless it is not in a book folder."""
    in_read = path.startswith("/Read/")
    *folders, name = path.removeprefix("/Read" if in_read else "").strip("/").split("/")
    fine = len(folders) == 1
    try:
        b = library.add(src, name, place=f"{folders[0] if fine else ''}/{name}")
    except library.Problem:  # the app has it already, or it can't be opened
        return note(skip=[*library.load(HERE / NOTES, {}).get("skip", []), path])
    status["got"] += 1
    if not fine and not (in_read and not folders):
        place = ("/Read/" if in_read else "/") + b["file"].split("/")[0]
        parent, _, folder = place.rpartition("/")
        if x4.key(folder) not in reader.files(parent or "/"):
            reader.post("/mkdir", name=folder, path=parent or "/")
        reader.post("/move", path=path, dest=place)


def give_to_x4(reader, card):
    """Writes the joined list. The old one goes only after the new one has arrived complete."""
    new = join(state(), card.said)
    if len(card.lists) == 1 and {**new, "synced": 0} == {**join(card.said, NOTHING), "synced": 0}:
        return
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / f"send-to-x4-{uuid.uuid4().hex[:12]}.json"
        file.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
        reader.upload(file, "/", file.name, lambda p: None, "application/json")
        if reader.files("/").get(file.name, {}).get("size") != file.stat().st_size:
            raise x4.Refused("it did not arrive complete")
    for name in card.lists:
        reader.post("/delete", path="/" + name)


def take_from_folder(home):
    library.migrate(home)
    sleep.migrate(home)

    def copy(src, dst):
        if src.exists():
            shutil.copyfile(src, dst)
        return src.exists()

    def get_book(b, dst):
        return copy(home / "Books" / b["file"], dst)

    get_book.cover = lambda b: home / "covers" / f"{b['id']}.jpg"
    take_in(state(home), get_book, lambda s, dst: copy(home / "Sleep screens" / s["file"], dst), {"got": 0, "dropped": 0})
    save_ids(ON_X4_FILE, load_ids(ON_X4_FILE) | load_ids(home / "on_x4.json"))
    sleep.data["on_x4"] = sorted({*sleep.data["on_x4"], *library.load(home / "sleep.json", sleep.EMPTY)["on_x4"]})
    sleep.save()


if __name__ == "__main__":
    take_from_folder(Path(sys.argv[1]))
    print(f"This computer now has {len(library.books)} books and {len(sleep.data['screens'])} sleep screens.")
