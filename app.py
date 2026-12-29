"""Send to X4: your library, what you have read, and Wi-Fi sync to the reader. Standard library only."""
import json, os, socketserver, subprocess, sys, tempfile, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import library
import shared
import sleep
import x4
from library import HERE
from shared import ON_X4_FILE, READ_FILE, READING_FILE, SYNCED_FILE, load_ids, save_ids, set_mark

CARD_SIZE = 31_250_000_000  # what a 32 GB card really holds. The X4 does not tell its size or free space.
PORT = int(os.environ.get("X4_PORT", 8765))
PROFILE = Path(tempfile.gettempdir()) / "send-to-x4-window"
FILES = {"/": ("page.html", "text/html; charset=utf-8"), "/icon.png": ("icon.png", "image/png")}


def listing():
    read, now, known, there = map(load_ids, (READ_FILE, READING_FILE, SYNCED_FILE, ON_X4_FILE))
    return [dict(id=i, title=b["title"], author=b["author"], series=b["series"], n=b["n"], read=i in read, reading=i in now,
                 onX4=i in there, pending=i not in there or (i in read) != (i in known))
            for b in library.books for i in [b["id"]]]


pages = []  # one entry for each open page
sync_lock = threading.Lock()
status = {"state": "idle"}


def sync_sleep(reader, screens, had):
    mode = sleep.data["mode"]
    try:
        if x4.sync_sleep(reader, sleep.FOLDER, screens, had, sleep.MODES[mode] if sleep.mode_changed() else None, status):
            sleep.data["mode_on_x4"] = mode
    finally:
        with sleep.lock:
            sleep.data["on_x4"] = sorted(had)
            sleep.save()


def space():
    """What the last sync saw on the card, or nothing before the first one."""
    used = library.load(HERE / shared.NOTES, {}).get("used")
    if used is None:
        return {}
    sizes = [b["size"] for b in library.books]
    free = max(CARD_SIZE - used, 0)
    return {"used": used, "size": CARD_SIZE, "free": free, "more": int(free / (sum(sizes) / len(sizes))) if sizes else 0}


def run_sync():
    """Runs in its own thread and holds sync_lock until it ends."""
    try:
        reader = x4.X4(os.environ.get("X4_HOST") or x4.find())
        try:
            reader.check()
        except (*x4.OFFLINE, x4.Refused, ValueError, KeyError):
            raise ConnectionError(x4.NOT_FOUND)
        status["state"] = "running"
        try:
            card = shared.take_from_x4(reader, status)
        except x4.OFFLINE as e:
            raise ConnectionError(x4.STOPPED) from e
        known, arrived = load_ids(SYNCED_FILE), set()
        try:
            read, now = load_ids(READ_FILE), load_ids(READING_FILE)
            order = sorted(library.books, key=lambda b: (b["id"] not in now, b["id"] in read))  # current book first, read ones last
            screens = sleep.wanted()
            had = set(sleep.data["on_x4"]) | card.off
            status.update(done=0, total=len(order) + len(set(screens) | had))
            sync_sleep(reader, screens, had)
            x4.sync(reader, order, library.BOOKS_DIR, read, known, arrived, status, lambda i: set_mark([i], READ_FILE, True))
        finally:
            save_ids(SYNCED_FILE, known)
            shared.note(synced=time.time())
            save_ids(ON_X4_FILE, load_ids(ON_X4_FILE) | arrived)
            with library.lock:
                for b in library.books:
                    if b["id"] in arrived:
                        b.pop("old", None)
                library.save()
        try:
            shared.give_to_x4(reader, card)
            shared.note(used=sum(size for _, size in reader.everything()))
        except x4.OFFLINE as e:
            raise ConnectionError(x4.STOPPED) from e
        except x4.Refused as e:
            status["failed"].append({"title": "The list for your other computers", "reason": str(e)})
        status["state"] = "done"
    except Exception as e:
        status.update(state="error", message=str(e))
    finally:
        sync_lock.release()


def not_syncing():
    if sync_lock.locked():
        raise library.Problem("Wait until the sync is done, then try again.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", code=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600" if kind.startswith("image/") else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in FILES:
            name, kind = FILES[self.path]
            self.reply((HERE / name).read_bytes(), kind)
        elif self.path == "/api/books":
            self.reply(listing())
        elif self.path == "/api/sync":
            self.reply(status)
        elif self.path == "/api/space":
            self.reply(space())
        elif self.path == "/api/alive":
            self.stay()
        elif self.path == "/api/calibre":
            self.reply([{"id": i, "title": t} for i, t, _ in library.calibre_new()])
        elif self.path == "/api/sleep":
            self.reply(sleep.view())
        elif self.path.startswith(("/sleep/", "/art/", "/api/art?")):
            try:
                self.pictures(urlsplit(self.path))
            except library.Problem as e:
                self.reply({"error": str(e)}, code=400)
        elif self.path.startswith("/cover/") and self.path[7:].isdigit() and (library.COVERS / (self.path[7:] + ".jpg")).exists():
            self.reply((library.COVERS / (self.path[7:] + ".jpg")).read_bytes(), "image/jpeg")
        else:
            self.reply({"error": "not found"}, code=404)

    def stay(self):
        """Stays connected for as long as the page is open."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        pages.append(self)
        try:
            while True:
                self.wfile.write(b":\n\n")
                time.sleep(1)
        except OSError:
            pass
        finally:
            pages.remove(self)

    def pictures(self, url):
        parts = unquote(url.path).split("/")
        if parts[1] == "sleep":
            self.reply((sleep.FOLDER / sleep.get(int(parts[2]) if parts[2].isdigit() else 0)["file"]).read_bytes(), "image/bmp")
        elif parts[1] == "art" and len(parts) == 4:
            self.reply(sleep.art_image(parts[2], parts[3]), "image/jpeg")
        else:
            q = parse_qs(url.query)
            self.reply(sleep.find_art(q["q"][0], int(q["page"][0])))

    def do_POST(self):
        url = urlsplit(self.path)
        # Other websites cannot send these content types to this local server without permission, which it never gives.
        wanted = "application/octet-stream" if url.path in ("/api/add", "/api/sleep/add") else "application/json"
        if self.headers.get("Content-Type") != wanted:
            return self.reply({"error": wanted + " only"}, code=415)
        size = int(self.headers["Content-Length"])
        try:
            if url.path == "/api/add":
                q = parse_qs(url.query)
                return self.reply({"id": self.add_file(q["name"][0], size, "anyway" in q)})
            if url.path == "/api/sleep/add":
                return self.reply({"id": sleep.add(self.rfile.read(min(size, 1 << 20)), parse_qs(url.query).get("title", [""])[0])})
            data = json.loads(self.rfile.read(size))
            if url.path == "/api/read":
                set_mark(data["ids"], READ_FILE, data["read"])
            elif url.path == "/api/reading":
                set_mark(data["ids"], READING_FILE, data["reading"])
            elif url.path == "/api/calibre":
                book_id, _, path = next(x for x in library.calibre_new() if x[0] == data["id"])
                library.add(path, path.name, book_id, data.get("anyway", False))
            elif url.path == "/api/edit":
                not_syncing()
                changed = library.edit(data["id"], data["title"], data["author"], data["series"], data["n"])
                save_ids(ON_X4_FILE, load_ids(ON_X4_FILE) - changed)
            elif url.path == "/api/remove":
                not_syncing()
                library.remove(data["id"])
                for f in (READ_FILE, READING_FILE, SYNCED_FILE, ON_X4_FILE):
                    save_ids(f, load_ids(f))
            elif url.path == "/api/sleep/turn":
                sleep.turn(data["ids"], data["on"])
            elif url.path == "/api/sleep/mode":
                sleep.set_mode(data["mode"])
            elif url.path == "/api/sleep/remove":
                not_syncing()
                sleep.remove(data["id"])
            elif url.path == "/api/sync":
                if not sync_lock.acquire(blocking=False):
                    return self.reply({"error": "already syncing"}, code=409)
                status.clear()
                status.update(state="finding", message="", current="", percent=0, done=0, total=0,
                              got=0, dropped=0, sent=0, moved=0, skipped=0, finished=0, removed=0, screens=0, failed=[])
                threading.Thread(target=run_sync, daemon=True).start()
            else:
                return self.reply({"error": "not found"}, code=404)
            self.reply({"ok": True})
        except library.Problem as e:
            self.reply({"error": str(e), "duplicate": isinstance(e, library.Duplicate)}, code=400)

    def add_file(self, name, size, anyway):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / (library.clean(Path(name).stem) + Path(name).suffix.lower())
            with open(path, "wb") as f:
                while size and (chunk := self.rfile.read(min(size, 1 << 20))):
                    f.write(chunk)
                    size -= len(chunk)
            return library.add(path, name, anyway=anyway)["id"]


class Server(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"  # on Windows it would let a second copy share the port
    daemon_threads = True
    server_bind = socketserver.TCPServer.server_bind  # the usual one looks up a name, which can take long on a Mac


def mac_window(first):
    """On a Mac a browser keeps running after its window closes, so this ends the app once no page is open."""
    url, names = f"http://127.0.0.1:{PORT}/", ("Google Chrome", "Microsoft Edge", "Brave Browser")
    browser = next((p for p in (f"/Applications/{n}.app/Contents/MacOS/{n}" for n in names) if os.path.exists(p)), None)
    if browser:
        window = subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={PROFILE}", "--no-first-run",
                                   "--no-default-browser-check", "--window-size=1320,900"])
    else:
        webbrowser.open(url)
    seen, quiet = False, 0
    while first and quiet < 5:
        time.sleep(1)
        seen = seen or bool(pages)
        quiet = 0 if pages or not seen or sync_lock.locked() else quiet + 1
    if first and browser:
        window.terminate()


def main():
    first = True
    try:
        server = Server(("127.0.0.1", PORT), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except OSError:
        first = False  # already running: just open another window
    if os.environ.get("X4_NO_WINDOW"):
        threading.Event().wait()
    if sys.platform == "darwin":
        return mac_window(first)
    import window_icon
    threading.Thread(target=window_icon.keep_sharp, args=(HERE / "icon.ico", "Send to X4"), daemon=True).start()
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    # Its own profile keeps this process alive until the window closes, then the app exits.
    subprocess.run([edge, f"--app=http://127.0.0.1:{PORT}/", f"--user-data-dir={PROFILE}",
                    "--no-first-run", "--window-size=1320,900"])


if __name__ == "__main__":
    main()
