"""Sleep screens: 480x800 pictures in Sleep screens/, listed in sleep.json. Free art comes from the Art Institute of Chicago."""
import copy, json, re, struct, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

import library
from library import FIRST_ID, HERE, Problem, clean, load, new_id, store

FOLDER, LIST = HERE / "Sleep screens", HERE / "sleep.json"
WIDTH, HEIGHT = 480, 800
MODES = {"pictures": "Custom", "cover": "Cover", "both": "Cover + Custom", "stats": "Reading Stats"}  # ours: name on the X4
lock = threading.RLock()
EMPTY = {"mode": "", "mode_on_x4": "", "on_x4": [], "screens": []}


def file_name(title, screen_id):
    return f"{clean(title)[:40].strip()} {screen_id}.bmp"  # the id keeps names unique for good: the X4 caches by name


def migrate(home):
    """Gives the pictures of an older version ids that are the same on every computer."""
    old, folder = load(home / "sleep.json", EMPTY), home / "Sleep screens"
    if all(s["id"] >= FIRST_ID for s in old["screens"]):
        return
    new = {}
    for s in old["screens"]:
        if (folder / s["file"]).exists():
            bmp = (folder / s["file"]).read_bytes()
            i = new_id(bmp)
            new[i] = {**s, "id": i, "file": file_name(s["title"], i)}
            (folder / new[i]["file"]).write_bytes(bmp)
    store(home / "sleep.json", {**old, "screens": list(new.values())})
    for s in old["screens"]:
        if s["file"] not in {n["file"] for n in new.values()}:
            (folder / s["file"]).unlink(missing_ok=True)


migrate(HERE)
# on_x4: files this app put there. mode_on_x4: the mode it last set.
data = copy.deepcopy(load(LIST, EMPTY))


def save():
    store(LIST, data)


def view():
    there = set(data["on_x4"])
    return dict(mode=data["mode"], screens=[dict(id=s["id"], title=s["title"], on=s["on"], pending=s["on"] != (s["file"] in there)) for s in data["screens"]],
                pending=len(there ^ set(wanted())) + mode_changed())


def wanted():
    return [s["file"] for s in data["screens"] if s["on"]]


def mode_changed():
    """True if the X4 needs another setting. Without pictures there is nothing to switch to."""
    return data["mode"] != data["mode_on_x4"] and (bool(wanted()) or data["mode"] not in ("pictures", "both"))


def add(bmp, title):
    """bmp: 4-bit, 480x800, using only the four greys of the X4's display. The page makes it."""
    if len(bmp) != 70 + WIDTH * HEIGHT // 2 or bmp[:2] != b"BM" or struct.unpack("<iiHHI", bmp[18:34]) != (WIDTH, HEIGHT, 1, 4, 0):
        raise Problem("That picture could not be converted.")
    title = " ".join(title.split())[:120] or "Picture"
    with lock:
        n = new_id(bmp)
        if any(s["id"] == n for s in data["screens"]):
            turn([n], True)
            return n
        file = file_name(title, n)
        FOLDER.mkdir(exist_ok=True)
        (FOLDER / file).write_bytes(bmp)
        data["screens"].append({"id": n, "title": title, "file": file, "on": True, "changed": time.time()})
        first_mode()
        save()
    return n


def get(screen_id):
    for s in data["screens"]:
        if s["id"] == screen_id:
            return s
    raise Problem("That picture is no longer in the app.")


def turn(ids, on):
    with lock:
        for i in ids:
            get(i).update(on=bool(on), changed=time.time())
        if on:
            first_mode()
        save()


def first_mode():
    if not data["mode"]:
        data.update(mode="pictures", mode_at=time.time())


def set_mode(mode):
    if mode not in MODES:
        raise Problem("Unknown choice.")
    with lock:
        data.update(mode=mode, mode_at=time.time())
        save()


def remove(screen_id):
    with lock:
        s = get(screen_id)
        data["screens"].remove(s)
        save()
        library.bury(screen_id, [s["file"]])
        (FOLDER / s["file"]).unlink(missing_ok=True)


def fetch(url, timeout=30):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "SendToX4/1.0"}), timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, OSError):
        raise Problem("The art collection did not answer. Check your internet and try again.")


def find_art(words, page):
    """Upright public-domain pictures: [{image, title, artist}]"""
    url = "https://api.artic.edu/api/v1/artworks/search?" + urllib.parse.urlencode({
        "q": words, "query[term][is_public_domain]": "true", "fields": "title,artist_title,image_id,thumbnail", "limit": 60, "page": page})
    found = []
    for a in json.loads(fetch(url))["data"]:
        size = a.get("thumbnail") or {}
        if a.get("image_id") and size.get("width") and 1.2 < size["height"] / size["width"] < 2.4:
            found.append({"image": a["image_id"], "title": a["title"] or "Untitled", "artist": a["artist_title"] or ""})
    return found


def art_image(image, width):
    if not re.fullmatch(r"[0-9a-f-]{36}", image) or width not in ("200", "843"):
        raise Problem("Unknown picture.")
    return fetch(f"https://www.artic.edu/iiif/2/{image}/full/{width},/0/default.jpg")
