"""Two computers that share one simulated X4. Runs the real app twice, in temp folders. Needs Calibre."""
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from test_library import epub
from test_sync import Fake

HERE = Path(__file__).parent


class Any:
    def __contains__(self, x):
        return True


class Computer:
    def __init__(self, home, x4):
        self.home, self.x4 = home, x4
        home.mkdir()
        for f in ("app", "library", "shared", "sleep", "x4"):
            shutil.copy(HERE / f"{f}.py", home)
        shutil.copy(HERE / "page.html", home)

    def start(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.app = subprocess.Popen([sys.executable, str(self.home / "app.py")], env={**os.environ, "X4_PORT": str(self.port), "X4_NO_WINDOW": "1", "X4_HOST": self.x4})
        for _ in range(100):
            try:
                return self.get("books")
            except OSError:
                time.sleep(0.1)
        raise AssertionError("the app did not start")

    def stop(self):
        self.app.kill()
        self.app.wait()

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/{path}") as r:
            return json.loads(r.read())

    def post(self, path, data, kind="application/json"):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/{path}", data if isinstance(data, bytes) else json.dumps(data).encode(), {"Content-Type": kind})
        with urllib.request.urlopen(r) as reply:
            return json.loads(reply.read())

    def add(self, *args, more=""):
        return self.post("add?name=in.epub" + more, epub("in.epub", *args).read_bytes(), "application/octet-stream")["id"]

    def picture(self, title, shade):
        head = b"BM" + bytes(16) + (480).to_bytes(4, "little") + (800).to_bytes(4, "little") + b"\1\0\4\0" + bytes(4) + bytes(36)
        return self.post("sleep/add?title=" + quote(title), head + bytes([shade]) * 192000, "application/octet-stream")["id"]

    def sync(self, state="done"):
        self.post("sync", {})
        while (s := self.get("sync"))["state"] in ("finding", "running"):
            time.sleep(0.05)
        assert s["state"] == state and (state == "error" or not s["failed"]), s
        return s

    def titles(self):
        for b in library(self):
            assert (self.home / "Books" / b["file"]).exists(), b
        return sorted(b["title"] for b in self.get("books"))

    def marks(self):
        return {b["title"]: "read" if b["read"] else "reading" if b["reading"] else "" for b in self.get("books")}

    def id(self, title):
        return next(b["id"] for b in self.get("books") if b["title"] == title)


def library(c):
    f = c.home / "books.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


class SharedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.card = self.tmp / "card"
        self.card.mkdir()
        s = self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        s.root, s.busy, s.log, s.problems, s.refuse, s.cut, s.die_after, s.may_delete, s.mode = self.card, threading.Lock(), [], [], set(), set(), None, Any(), 1
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.pc, self.mac = (Computer(self.tmp / n, f"127.0.0.1:{s.server_port}") for n in ("pc", "mac"))
        self.pc.start(), self.mac.start()

    def tearDown(self):
        self.pc.stop(), self.mac.stop()
        self.srv.shutdown(), self.srv.server_close()
        self.assertEqual(self.srv.problems, [])
        shutil.rmtree(self.tmp)

    def on_card(self):
        return sorted(p.relative_to(self.card).as_posix() for p in self.card.rglob("*.epub"))

    def rounds(self, n=2):
        for _ in range(n):
            self.pc.sync(), self.mac.sync()
        self.assertEqual(self.pc.titles(), self.mac.titles())
        self.assertEqual(self.pc.marks(), self.mac.marks())
        self.assertEqual({b["id"] for b in self.pc.get("books")}, {b["id"] for b in self.mac.get("books")})
        self.assertEqual(len(list(self.card.glob("send-to-x4-*.json"))), 1)
        self.assertFalse(any(b["pending"] for c in (self.pc, self.mac) for b in c.get("books")))
        self.assertEqual([c.get("sleep")["pending"] for c in (self.pc, self.mac)], [0, 0])

    def test_extra_books_on_both_and_marks(self):
        self.pc.add("Dune", "Frank Herbert", "Dune", 1), self.pc.add("Emma", "Jane Austen")
        self.mac.add("Holes", "Louis Sachar"), self.mac.add("Emma", "Jane Austen")
        self.pc.post("read", {"ids": [self.pc.id("Emma")], "read": True})
        self.rounds()
        self.assertEqual(self.pc.titles(), ["Dune", "Emma", "Holes"])
        on_card = sum(p.stat().st_size for p in self.card.rglob("*") if p.is_file())
        self.assertEqual([c.get("space")["used"] for c in (self.pc, self.mac)], [on_card, on_card])
        self.assertEqual(len(self.on_card()), 3)
        self.assertEqual(self.mac.marks(), {"Dune": "", "Emma": "read", "Holes": ""})
        self.mac.post("read", {"ids": [self.mac.id("Emma")], "read": False})
        self.mac.post("reading", {"ids": [self.mac.id("Dune")], "reading": True})
        self.mac.sync(), self.rounds()
        self.assertEqual(self.pc.marks(), {"Dune": "reading", "Emma": "", "Holes": ""})
        self.assertIn("Single Books/Emma - Jane Austen.epub", self.on_card())
        self.srv.log.clear(), self.rounds()
        self.assertFalse({"/upload", "/download"} & set(self.srv.log) - {"/download"})

    def test_same_book_with_other_names(self):
        self.pc.add("Piranesi", "Susanna Clarke"), self.mac.add("Piranesi: A Novel", "Susanna Clarke")
        self.mac.post("read", {"ids": [self.mac.id("Piranesi: A Novel")], "read": True})
        self.rounds()
        self.assertEqual((self.mac.marks(), len(self.on_card())), ({"Piranesi": "read"}, 1))
        self.mac.add("Piranesi", "Susanna Clarke", more="&anyway=1")
        self.rounds()
        self.assertEqual((len(self.pc.titles()), len(self.on_card())), (2, 2))

    def test_edit_and_remove(self):
        self.pc.add("Dune", "Frank Herbert", "Dune", 1), self.pc.add("Emma", "Jane Austen")
        self.rounds()
        self.mac.post("edit", {"id": self.mac.id("Dune"), "title": "Dune Messiah", "author": "Frank Herbert", "series": "Dune", "n": 2})
        self.pc.post("remove", {"id": self.pc.id("Emma")})
        self.mac.sync(), self.rounds()
        self.assertEqual(self.pc.titles(), ["Dune Messiah"])
        self.assertEqual(self.on_card(), ["Dune (Herbert)/2 - Dune Messiah.epub", "Single Books/Emma - Jane Austen.epub"])
        self.mac.add("Emma", "Jane Austen")
        self.rounds()
        self.assertEqual(self.pc.titles(), ["Dune Messiah", "Emma"])

    def test_books_that_came_another_way(self):
        self.pc.add("Emma", "Jane Austen")
        for path, args in {"My Stuff/xyz.epub": ("Holes", "Louis Sachar"), "loose.epub": ("Dune", "Frank Herbert", "Dune", 1),
                           "Read/done.epub": ("Ubik", "Philip K. Dick"), "Old/twin.epub": ("Emma", "Jane Austen"), "a/b/deep.epub": ("Kim", "Rudyard Kipling")}.items():
            f = self.card / path
            f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(epub("in.epub", *args), f)
        (self.card / "bad.epub").write_text("no book")
        self.rounds()
        self.assertEqual(self.mac.marks(), {"Dune": "", "Emma": "", "Holes": "", "Kim": "", "Ubik": "read"})
        self.assertEqual(self.on_card(), ["Dune (Herbert)/loose.epub", "My Stuff/xyz.epub", "Old/twin.epub", "Read/Single Books/done.epub", "Single Books/Emma - Jane Austen.epub",
                                          "Single Books/deep.epub", "bad.epub"])

    def test_sleep_screens(self):
        moon, owl = self.pc.picture("Moon", 0x11), self.pc.picture("Owl", 0x22)
        self.mac.picture("Fox", 0x33), self.mac.picture("The moon", 0x11)
        self.rounds()
        self.assertEqual(len(list((self.card / "sleep").iterdir())), 3)
        self.assertEqual([len(c.get("sleep")["screens"]) for c in (self.pc, self.mac)], [3, 3])
        self.mac.post("sleep/turn", {"ids": [moon], "on": False}), self.mac.post("sleep/mode", {"mode": "cover"})
        self.pc.post("sleep/remove", {"id": owl})
        self.mac.sync(), self.rounds()
        self.assertEqual([p.name[:3] for p in (self.card / "sleep").iterdir()], ["Fox"])
        self.assertEqual((self.srv.mode, self.pc.get("sleep")["mode"]), (4, "cover"))
        self.assertEqual({s["title"][-4:].lower(): s["on"] for s in self.pc.get("sleep")["screens"]}, {"moon": False, "fox": True})

    def test_cut_off_anywhere(self):
        self.pc.add("Dune", "Frank Herbert", "Dune", 1), self.pc.picture("Moon", 0x11)
        self.mac.add("Holes", "Louis Sachar")
        for n in range(1, 40, 3):
            for c in (self.pc, self.mac):
                self.srv.die_after = n
                c.post("sync", {})
                while c.get("sync")["state"] in ("finding", "running"):
                    time.sleep(0.05)
        self.srv.die_after = None
        self.rounds()
        self.assertEqual((self.pc.titles(), len(self.on_card())), (["Dune", "Holes"], 2))

    def test_unsafe_names_are_left_out(self):
        bad = [{"id": 2 ** 48 + i, "title": "x", "author": "x", "series": "", "n": 0, "mark": "", "file": f} for i, f in enumerate(["../evil.epub", "a/../../evil.epub", "C:/evil.epub", "a\\b/evil.epub"])]
        (self.card / "send-to-x4-1.json").write_text(json.dumps({"books": bad}))
        (self.card / "send-to-x4-2.json").write_text('{"books": [{"id"')
        (self.card / "evil.epub").write_text("evil")
        self.pc.add("Emma", "Jane Austen")
        self.rounds()
        self.assertEqual((self.mac.titles(), list(self.tmp.rglob("evil.epub"))), (["Emma"], [self.card / "evil.epub"]))

    def test_old_library_joins_from_a_folder(self):
        old = self.tmp / "old"
        for d in ("Books/Single Books", "covers", "Sleep screens"):
            (old / d).mkdir(parents=True)
        for i, t in ((7, "Emma"), (1000001, "Holes")):
            shutil.copy(epub("in.epub", t, "Some One"), old / f"Books/Single Books/{t} - Some One.epub")
            (old / f"covers/{i}.jpg").write_text(t)
        rec = lambda i, t: {"id": i, "title": t, "author": "Some One", "series": "", "n": 0, "size": 1, "file": f"Single Books/{t} - Some One.epub"}
        for name, data in {"books": [rec(7, "Emma"), rec(1000001, "Holes")], "read": [7], "synced_read": [7], "on_x4": [7], "reading": [1000001],
                           "sleep": {"next": 2, "mode": "pictures", "mode_on_x4": "", "on_x4": [], "screens": [{"id": 1, "title": "Moon", "file": "Moon 1.bmp", "on": True}]}}.items():
            (old / f"{name}.json").write_text(json.dumps(data))
        (old / "Sleep screens/Moon 1.bmp").write_bytes(b"BM moon")
        self.mac.add("Dune", "Frank Herbert"), self.mac.add("Holes", "Some One"), self.mac.picture("Fox", 0x33)
        self.mac.stop()
        for _ in range(2):
            out = subprocess.run([sys.executable, str(self.mac.home / "shared.py"), str(old)], capture_output=True, text=True)
            self.assertIn("now has 3 books and 2 sleep screens", out.stdout, out.stderr)
        self.mac.start()
        self.assertEqual(self.mac.marks(), {"Dune": "", "Emma": "read", "Holes": "reading"})
        self.assertEqual((self.mac.home / f"covers/{self.mac.id('Emma')}.jpg").read_text(), "Emma")
        self.mac.sync(), self.rounds()
        self.assertEqual(len(self.on_card()), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
