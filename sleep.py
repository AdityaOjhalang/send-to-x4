"""Sleep screens: 480x800 pictures in Sleep screens/, listed in sleep.json. Free art comes from the Art Institute of Chicago."""
import json, os, re, struct, threading, urllib.error, urllib.parse, urllib.request
from pathlib import Path

from library import HERE, Problem, clean

FOLDER, LIST = HERE / "Sleep screens", HERE / "sleep.json"
WIDTH, HEIGHT = 480, 800
MODES = {"pictures": "Custom", "cover": "Cover", "both": "Cover + Custom", "stats": "Reading Stats"}  # ours: name on the X4
lock = threading.RLock()
# on_x4: files this app put there. mode_on_x4: the mode it last set.
data = json.loads(LIST.read_text(encoding="utf-8")) if LIST.exists() else {"next": 1, "mode": "", "mode_on_x4": "", "on_x4": [], "screens": []}


def save():
    tmp = LIST.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, LIST)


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
        n = data["next"]
        file = f"{clean(title)[:40].strip()} {n}.bmp"  # the number keeps names unique for good: the X4 caches by name
        FOLDER.mkdir(exist_ok=True)
        (FOLDER / file).write_bytes(bmp)
        data["next"] = n + 1
        data["screens"].append({"id": n, "title": title, "file": file, "on": True})
        data["mode"] = data["mode"] or "pictures"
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
            get(i)["on"] = bool(on)
        if on:
            data["mode"] = data["mode"] or "pictures"
        save()


def set_mode(mode):
    if mode not in MODES:
        raise Problem("Unknown choice.")
    with lock:
        data["mode"] = mode
        save()


def remove(screen_id):
    with lock:
        s = get(screen_id)
        data["screens"].remove(s)
        save()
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
