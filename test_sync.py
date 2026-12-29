"""Tests sync against a fake X4 that follows the CrossInk 2.1.0 source. Touches only temp folders."""
import json, shutil, tempfile, threading, time, unittest
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import x4

x4.time = type("T", (), {"time": time.time, "sleep": staticmethod(lambda s: None)})
NAMES = ["Pierce Brown/Red Rising.epub", "Pierce Brown/Golden Son.epub", "Martin, George R. R_/A Feast, of Crows (4).epub",
         "Rile[_]y[_]/The Hou\u00adse [x].epub", "Mitch/Morrie life\u2019s, caf\u00e9 & 100% + #1.epub"]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def answer(self, code, body=b"ok"):
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def handle_one(self, method):
        s = self.server
        # The app can see an answer a moment before the thread that gave it is done.
        if s.busy.acquire(timeout=0.3): s.busy.release()
        else: s.problems.append("two requests at once")
        with s.busy:
            u = urlsplit(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            s.log.append(u.path)
            if s.die_after is not None:
                if s.die_after <= 0: self.close_connection = True; self.connection.close(); return
                s.die_after -= 1
            at = lambda p: s.root / p.strip("/")
            if u.path == "/api/status": return self.answer(200, b'{"version":"2.1.0","device":"X4"}')
            if u.path == "/api/files":
                if not at(q["path"]).is_dir(): return self.answer(500)
                return self.answer(200, json.dumps([{"name": f.name, "size": 0 if f.is_dir() else f.stat().st_size, "isDirectory": f.is_dir()} for f in at(q["path"]).iterdir()]).encode())
            if u.path == "/download":
                f = at(q["path"]); return self.answer(200, f.read_bytes()) if f.is_file() else self.answer(404)
            if u.path == "/api/settings":
                if method == "GET": return self.answer(200, json.dumps([{"key": "sleepScreen", "options": ["None", "Dark", "Light", "Custom", "Cover"], "value": s.mode}]).encode())
                s.mode = json.loads(data)["sleepScreen"]; return self.answer(200)
            if u.path == "/upload":
                m = BytesParser().parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + data).get_payload()[0]
                raw = data.split(b'filename="')[1].split(b'"')[0].decode(); body = data.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
                f = at(q["path"]) / raw
                if raw in s.refuse: return self.answer(400, b"Failed to write to SD card - disk may be full")
                if f.exists(): return self.answer(400, b"File already exists")
                if not f.parent.is_dir(): return self.answer(400, b"no folder")
                f.write_bytes(body[:-1] if raw in s.cut else body); return self.answer(200)
            form = {k: v[0] for k, v in parse_qs(data.decode()).items()}
            if u.path == "/mkdir":
                d = at(form["path"]) / form["name"]
                if d.exists(): return self.answer(400, b"Folder already exists")
                d.mkdir(); return self.answer(200)
            if u.path == "/move":
                a, d = at(form["path"]), at(form["dest"])
                if not a.exists() or not d.is_dir(): return self.answer(404)
                if (d / a.name).exists(): return self.answer(409)
                a.rename(d / a.name); return self.answer(200)
            if u.path == "/delete":
                f = at(form["path"])
                if f.is_dir() and not list(f.iterdir()): f.rmdir(); return self.answer(200)
                if f.is_file() and f.name in s.may_delete: f.unlink(); return self.answer(200)
            s.problems.append("forbidden call " + u.path); self.answer(500)

    def do_GET(self): self.handle_one("GET")
    def do_POST(self): self.handle_one("POST")


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.lib = self.tmp / "lib"; self.root = self.tmp / "card"; self.root.mkdir()
        self.books = []
        for i, n in enumerate(NAMES, 1):
            f = self.lib / n; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(bytes([i, 13, 10, 45, 45]) * 9000 * i)
            self.books.append({"id": i, "title": f.stem, "file": n})
        (self.root / "Mine").mkdir(); (self.root / "Mine/own.epub").write_text("keep"); (self.root / "top.txt").write_text("keep")
        s = self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        s.may_delete = set(); s.root, s.busy, s.log, s.problems, s.refuse, s.cut, s.die_after = self.root, threading.Lock(), [], [], set(), set(), None
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.read, self.known = set(), set()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        self.assertEqual(self.srv.problems, [])
        self.assertEqual(((self.root / "Mine/own.epub").read_text(), (self.root / "top.txt").read_text()), ("keep", "keep"))
        shutil.rmtree(self.tmp)

    def sync(self):
        st = self.st = dict(done=0, sent=0, moved=0, skipped=0, finished=0, removed=0, failed=[])
        x4.sync(x4.X4("127.0.0.1:%d" % self.srv.server_port), self.books, self.lib, set(self.read), self.known, set(), st, self.read.add)
        return st["sent"], st["moved"], st["skipped"], st["finished"], len(st["failed"])

    def assertPlaced(self):
        for b in self.books:
            a, n = b["file"].split("/"); want = self.root / ("Read/" + a if b["id"] in self.read else a) / n
            self.assertEqual(want.read_bytes(), (self.lib / b["file"]).read_bytes())
        self.assertEqual(len(list(self.root.rglob("*.epub"))), len(self.books) + 1)

    def test_send_repeat_mark_unmark(self):
        self.assertEqual(self.sync(), (5, 0, 0, 0, 0)); self.assertPlaced()
        self.srv.log.clear(); self.assertEqual(self.sync(), (0, 0, 5, 0, 0)); self.assertNotIn("/upload", self.srv.log)
        self.read |= {1, 4, 5}; self.assertEqual(self.sync(), (0, 3, 2, 0, 0)); self.assertPlaced()
        self.read -= {4}; self.assertEqual(self.sync(), (0, 1, 4, 0, 0)); self.assertPlaced()

    def test_new_read_book_goes_to_read(self):
        self.read = {2}; self.assertEqual(self.sync(), (5, 0, 0, 0, 0)); self.assertPlaced()

    def test_finished_on_device_is_ticked_not_moved_back(self):
        self.sync(); (self.root / "Read").mkdir(); (self.root / NAMES[0]).rename(self.root / "Read/Red Rising.epub")
        self.assertEqual(self.sync(), (0, 1, 4, 1, 0)); self.assertEqual(self.read, {1}); self.assertPlaced()
        self.assertEqual(self.sync(), (0, 0, 5, 0, 0))
        self.read.clear(); self.assertEqual(self.sync(), (0, 1, 4, 0, 0)); self.assertPlaced()

    def test_changed_copy_and_double_copy_are_left_alone(self):
        self.sync(); (self.root / NAMES[0]).write_text("optimized"); (self.root / "Read").mkdir(); shutil.copy(self.root / NAMES[1], self.root / "Read")
        self.assertEqual(self.sync(), (0, 0, 5, 0, 0)); self.assertEqual((self.root / NAMES[0]).read_text(), "optimized")

    def test_one_failure_does_not_stop_the_rest(self):
        self.srv.refuse = {"Golden Son.epub"}; self.srv.cut = {"Red Rising.epub"}
        self.assertEqual(self.sync(), (3, 0, 0, 0, 2)); self.assertIn("disk may be full", self.st["failed"][1]["reason"])

    def old_card(self):
        """The first export: other folders, other names, two read books in a flat /Read."""
        for d in list(self.root.iterdir()):
            if d.is_dir() and d.name != "Mine": shutil.rmtree(d)
        (self.root / "Read").mkdir()
        for b in self.books:
            b["old"] = [["Tolkien, J. R_/a.epub", "J.R.R. Tolkien/b.epub", "Tolkien, J. R_/c.epub", "Mine/d.epub", "Andy;/e.epub"][b["id"] - 1]]
            f = self.root / ("Read/" + b["old"][0].split("/")[1] if b["id"] in (1, 2) else b["old"][0]); (self.root / b["old"][0]).parent.mkdir(exist_ok=True); f.write_text("old")
        self.srv.may_delete = set("abcde"[i] + ".epub" for i in range(5)); self.read, self.known = {1, 2}, {1, 2}

    def test_switch_from_old_layout(self):
        self.old_card(); self.assertEqual(self.sync(), (5, 0, 0, 0, 0)); self.assertEqual(self.st["removed"], 5); self.assertPlaced()
        self.assertEqual({d.name for d in self.root.iterdir()}, {b["file"].split("/")[0] for b in self.books if b["id"] > 2} | {"Read", "Mine", "top.txt"})
        self.assertEqual(self.sync(), (0, 0, 5, 0, 0)); self.assertEqual(self.st["removed"], 0)

    def test_renamed_read_book_and_empty_folders(self):
        self.read = {1, 2}; self.sync(); b = self.books[0]; b["old"] = [b["file"]]; b["file"] = "New (X)/1 - Red.epub"; (self.lib / "New (X)").mkdir()
        (self.lib / b["old"][0]).rename(self.lib / b["file"]); self.srv.may_delete = {"Red Rising.epub"}
        self.assertEqual(self.sync(), (1, 0, 4, 0, 0)); self.assertEqual(self.st["removed"], 1); self.assertPlaced()
        self.read = {1}; self.sync(); self.assertPlaced(); self.assertFalse((self.root / "Read/Pierce Brown").exists())

    def test_switch_keeps_old_copy_if_new_one_failed(self):
        self.old_card(); self.srv.refuse = {"Golden Son.epub"}; self.srv.cut = {NAMES[2].split("/")[1]}; self.sync()
        self.assertEqual(len(self.st["failed"]), 2); self.assertTrue((self.root / "Read/b.epub").exists()); self.assertTrue((self.root / "Tolkien, J. R_/c.epub").exists())

    def test_switch_survives_cutoffs(self):
        for n in range(1, 45, 2):
            self.old_card(); self.srv.die_after = n
            try: self.sync()
            except (ConnectionError, *x4.OFFLINE): pass
            self.srv.die_after = None; self.assertEqual(self.sync()[4], 0); self.assertPlaced()

    def test_sleep_screens(self):
        pics = self.tmp / "pics"; pics.mkdir(); s = self.srv; s.mode = 1; had = set()
        for n in ("Moon 1.bmp", "Caf\u00e9 & fog 2.bmp", "Owl 3.bmp"): (pics / n).write_bytes(b"BM" + n.encode() * 999)
        def go(want, mode=None):
            st = dict(done=0, screens=0, failed=[]); r = x4.sync_sleep(x4.X4("127.0.0.1:%d" % s.server_port), pics, want, had, mode, st); return r, st["screens"], st["done"], st["failed"]
        self.assertEqual(go([]), (False, 0, 0, [])); self.assertFalse((self.root / "sleep").exists())
        self.assertEqual(go(["Moon 1.bmp", "Caf\u00e9 & fog 2.bmp"], "Custom"), (True, 2, 2, [])); self.assertEqual(s.mode, 3)
        (self.root / "sleep/mine.bmp").write_text("keep"); s.may_delete = {"Moon 1.bmp"}
        self.assertEqual(go(["Caf\u00e9 & fog 2.bmp", "Owl 3.bmp"]), (False, 1, 3, []))
        self.assertEqual({f.name for f in (self.root / "sleep").iterdir()}, {"Caf\u00e9 & fog 2.bmp", "Owl 3.bmp", "mine.bmp"}); self.assertEqual(had, {"Caf\u00e9 & fog 2.bmp", "Owl 3.bmp"})
        self.assertEqual((self.root / "sleep/Owl 3.bmp").read_bytes(), (pics / "Owl 3.bmp").read_bytes())
        r = go(["Owl 3.bmp", "Caf\u00e9 & fog 2.bmp"], "Nope"); self.assertEqual((r[0], len(r[3]), s.mode), (False, 1, 3))

    def test_device_dies_then_continues(self):
        for n in range(1, 24):
            shutil.rmtree(self.root); self.root.mkdir(); (self.root / "Mine").mkdir(); (self.root / "Mine/own.epub").write_text("keep"); (self.root / "top.txt").write_text("keep")
            self.known.clear(); self.srv.die_after = n; self.read = {1}
            try: self.sync()
            except (ConnectionError, *x4.OFFLINE): pass
            self.srv.die_after = None; self.assertEqual(self.sync()[4], 0); self.assertPlaced()


if __name__ == "__main__":
    unittest.main(verbosity=2)
