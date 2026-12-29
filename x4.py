"""Talks to an Xteink X4 running CrossInk or CrossPoint over Wi-Fi. One request at a time. Never overwrites.

Deletes only a book's own old copies (its "old" paths in books.json) after the new copy has arrived complete,
book folders that became empty, sleep pictures it sent earlier that are now turned off, and its own old list.
"""
import http.client, json, socket, time, unicodedata, uuid
from urllib.parse import quote, urlencode

NOT_FOUND = "Can't find your X4. On the X4, open File Transfer > Join a Network, keep that screen open, and try again."
STOPPED = "The X4 stopped answering. Wake it, open File Transfer again, and click Sync to continue."
OFFLINE = (OSError, http.client.HTTPException)


class Refused(Exception):
    """The X4 answered, but said no."""


def find():
    """Ask the network for the reader. Returns its address."""
    try:
        mine = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        mine = []  # common on a Mac
    socks = []
    for ip in {"", *mine}:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((ip, 0))
            s.setblocking(False)
            s.sendto(b"hello", ("255.255.255.255", 8134))
            socks.append(s)
        except OSError:
            s.close()
    try:
        end = time.time() + 3
        while time.time() < end:
            for s in socks:
                try:
                    data, addr = s.recvfrom(256)
                    if data.startswith(b"crosspoint"):
                        return addr[0]
                except OSError:
                    pass
            time.sleep(0.05)
    finally:
        for s in socks:
            s.close()
    return "crosspoint.local"


class X4:
    def __init__(self, host):
        self.host = host

    def call(self, method, path, body=None, headers={}, timeout=60):
        con = http.client.HTTPConnection(self.host, timeout=timeout)
        try:
            con.request(method, path, body, headers)
            reply = con.getresponse()
            data = reply.read()
        finally:
            con.close()
        if reply.status != 200:
            raise Refused(data.decode("utf-8", "replace")[:200] or f"error {reply.status}")
        return data

    def check(self):
        return json.loads(self.call("GET", "/api/status", timeout=8))["version"]

    def files(self, folder):
        """{name: entry} for one folder."""
        return {key(e["name"]): e for e in json.loads(self.call("GET", "/api/files?path=" + quote(folder)))}

    def post(self, endpoint, **form):
        self.call("POST", endpoint, urlencode(form), {"Content-Type": "application/x-www-form-urlencoded"})

    def upload(self, src, folder, name, progress, kind="application/epub+zip"):
        mark = uuid.uuid4().hex
        head = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                f"Content-Type: {kind}\r\n\r\n").encode()
        tail = f"\r\n--{mark}--\r\n".encode()
        size = src.stat().st_size

        def body():
            yield head
            sent = 0
            with open(src, "rb") as f:
                while chunk := f.read(16384):
                    yield chunk
                    sent += len(chunk)
                    progress(sent * 100 // size)
            yield tail

        self.call("POST", "/upload?path=" + quote(folder), body(),
                  {"Content-Type": "multipart/form-data; boundary=" + mark,
                   "Content-Length": str(len(head) + size + len(tail))}, timeout=120)


    def download(self, path, dst, progress):
        con = http.client.HTTPConnection(self.host, timeout=60)
        try:
            con.request("GET", "/download?path=" + quote(path))
            reply = con.getresponse()
            if reply.status != 200:
                raise Refused(reply.read().decode("utf-8", "replace")[:200] or f"error {reply.status}")
            size, got = int(reply.getheader("Content-Length")), 0
            with open(dst, "wb") as f:
                while chunk := reply.read(16384):
                    f.write(chunk)
                    got += len(chunk)
                    progress(got * 100 // size)
        finally:
            con.close()
        if got != size:
            raise ConnectionError("the X4 stopped halfway")

    def everything(self):
        """[(path, size)] of all files on the card, except the reader's own hidden ones."""
        found, todo = [], ["/"]
        while todo:
            folder = todo.pop()
            try:
                inside = self.files(folder)
            except Refused:
                continue
            for e in inside.values():
                path = f"{folder.rstrip('/')}/{e['name']}"
                if e["isDirectory"]:
                    todo.append(path)
                else:
                    found.append((path, e["size"]))
        return found

    def epubs(self):
        return [p for p, _ in self.everything()
                if key(p).endswith(".epub") and not any(part.startswith(".") or key(part) in NOT_BOOKS for part in p.split("/"))]


NOT_BOOKS = {"sleep", "fonts", "system volume information", "xtcache", "found.000"}


def key(name):
    return unicodedata.normalize("NFC", name).casefold()


def sync_sleep(x4, folder, want, had, mode, status):
    """Makes /sleep hold the wanted pictures. had: names this app sent before (updated here); others are left alone.

    mode: name of the sleep screen option to switch to, or None. Returns True if it was set.
    """
    there = x4.files("/sleep") if "sleep" in x4.files("/") else None
    if want and there is None:
        x4.post("/mkdir", name="sleep", path="/")
    there = there or {}
    for name in [*want, *sorted(had - set(want))]:
        status.update(current="Sleep screen: " + name.rsplit(" ", 1)[0], percent=0)
        try:
            if name not in want:
                if key(name) in there:
                    x4.post("/delete", path="/sleep/" + name)
                had.discard(name)
            else:
                if key(name) not in there:
                    x4.upload(folder / name, "/sleep", name, lambda p: status.update(percent=p), "image/bmp")
                    status["screens"] += 1
                had.add(name)
        except Refused as e:
            status["failed"].append({"title": name, "reason": str(e)})
        status["done"] += 1
    if mode:
        options = next((s["options"] for s in json.loads(x4.call("GET", "/api/settings")) if s.get("key") == "sleepScreen"), [])
        if mode not in options:
            status["failed"].append({"title": "Sleep screen setting", "reason": f"choose {mode} on the X4 in Settings > Display > Sleep Screen"})
            return False
        x4.call("POST", "/api/settings", json.dumps({"sleepScreen": options.index(mode)}), {"Content-Type": "application/json"})
        return True
    return False


def sync(x4, books, library, read, known, arrived, status, finished_on_x4):
    """Read books belong in /Read/<folder>/, the others in /<folder>/.

    arrived: gets the ids that are in place. CrossInk itself moves finished books to /Read, without a folder, so that place counts as read too.
    known: ids that were in /Read after the last sync (updated here). An unread book that is in /Read but not in
    known was finished on the X4 itself, so finished_on_x4(id) is called instead of moving it back.
    """
    seen = {"/": x4.files("/")}  # folder path -> its entries

    def files(path):
        if path not in seen:
            parent, _, name = path.rpartition("/")
            seen[path] = x4.files(path) if key(name) in files(parent or "/") else {}
        return seen[path]

    def ensure(path):
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        if parent != "/":
            ensure(parent)
        if key(name) not in files(parent):
            x4.post("/mkdir", name=name, path=parent)
            files(parent)[key(name)] = {}
            seen[path] = {}

    def remove_old(b, want, name):
        """Drops the copies from before the book was renamed."""
        if files(want)[key(name)]["size"] != (library / b["file"]).stat().st_size:
            return
        for p, old in old_places(b):
            if key(old) in files(p):
                x4.post("/delete", path=f"{p}/{old}")
                del files(p)[key(old)]
                status["removed"] += 1
            tidy(p)

    def old_places(b):
        for path in b.get("old", []):
            folder, old = path.split("/")
            for p in ("/" + folder, "/Read/" + folder, "/Read"):
                if path != b["file"] and not (p == "/Read" and old == b["file"].split("/")[1]):
                    yield p, old

    def tidy(path):
        """Removes a book folder that is now empty."""
        parent, _, name = path.rpartition("/")
        if path != "/Read" and key(name) in files(parent or "/") and not files(path) and not x4.files(path):
            x4.post("/delete", path=path)
            del files(parent or "/")[key(name)], seen[path]

    lost = 0
    for b in books:
        status.update(current=b["title"], percent=0)
        folder, name = b["file"].split("/")
        k = key(name)
        unread_at, read_at = "/" + folder, ["/Read/" + folder, "/Read"]
        try:
            found = [p for p in (unread_at, *read_at) if k in files(p)]
            want_read = b["id"] in read
            old_in_read = any(p.startswith("/Read") and key(old) in files(p) for p, old in old_places(b))
            if (found and unread_at not in found or old_in_read) and not want_read and b["id"] not in known:
                finished_on_x4(b["id"])
                status["finished"] += 1
                want_read = True
            want = read_at[0] if want_read else unread_at
            if want in found or len(found) > 1:
                status["skipped"] += 1
            elif found:
                ensure(want)
                x4.post("/move", path=f"{found[0]}/{name}", dest=want)
                files(want)[k] = files(found[0]).pop(k)
                status["moved"] += 1
                tidy(found[0])
            else:
                ensure(want)
                src = library / b["file"]
                x4.upload(src, want, name, lambda p: status.update(percent=p))
                seen[want] = x4.files(want)
                if files(want).get(k, {}).get("size") != src.stat().st_size:
                    raise Refused("the copy on the X4 is not complete")
                status["sent"] += 1
            if "old" in b and want in seen and k in files(want):
                remove_old(b, want, name)
            (known.add if want_read else known.discard)(b["id"])
            arrived.add(b["id"])
            lost = 0
        except Refused as e:
            status["failed"].append({"title": b["title"], "reason": str(e)})
            lost = 0
        except OFFLINE as e:
            lost += 1
            status["failed"].append({"title": b["title"], "reason": "lost the connection"})
            if lost == 2:
                raise ConnectionError(STOPPED) from e
            time.sleep(2)
            for p in [p for p in seen if p != "/"]:
                del seen[p]  # not sure what arrived: look again
        status["done"] += 1
