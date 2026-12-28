"""Tests adding and editing books with the real Calibre tools, in a temp folder."""
import shutil, sys, tempfile, unittest, zipfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
shutil.copy(Path(__file__).with_name("library.py"), TMP)
sys.path.insert(0, str(TMP))
import library


def epub(name, title, author, series="", n=1):
    f = TMP / name
    extra = f'<meta name="calibre:series" content="{series}"/><meta name="calibre:series_index" content="{n}"/>' if series else ""
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("c.opf", f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="i">{name}</dc:identifier><dc:title>{title}</dc:title><dc:creator>{author}</dc:creator><dc:language>en</dc:language>{extra}</metadata><manifest><item id="a" href="a.html" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>')
        z.writestr("a.html", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body><p>Text</p></body></html>')
    return f


class LibraryTest(unittest.TestCase):
    def setUp(self):
        library.books.clear()
        shutil.rmtree(library.BOOKS_DIR, ignore_errors=True)

    def add(self, *args, **more):
        f = epub("in.epub", *args)
        return library.add(f, f.name, **more)

    def files(self):
        return sorted(p.relative_to(library.BOOKS_DIR).as_posix() for p in library.BOOKS_DIR.rglob("*.epub"))

    def test_messy_series(self):
        for n in (2, 1):
            self.add(f"Dark Tower 0{n} - Part {n} of it", "authors_sort", "Dark Tower", n)
        self.assertEqual(library.books[0]["author"], "Unknown author")
        changed = library.edit(library.books[0]["id"], "Part 2 of it", "Stephen King", "Dark Tower", 2)
        self.assertEqual(len(changed), 2)
        self.assertEqual(self.files(), ["Dark Tower (King)/1 - Part 1 of it.epub", "Dark Tower (King)/2 - Part 2 of it.epub"])
        self.assertEqual({b["author"] for b in library.books}, {"Stephen King"})
        b = self.add("Dark Tower 03 - More", "authors_sort", "Dark Tower", 3)
        self.assertEqual((b["author"], b["file"]), ("Stephen King", "Dark Tower (King)/3 - More.epub"))

    def test_duplicates(self):
        self.add("The Philosopher's Stone", "J. K. Rowling", "Harry Potter", 1)
        self.add("Piranesi", "Clarke, Susanna")
        for again in (("The Sorcerer's Stone", "J.K. Rowling", "Harry Potter", 1), ("Piranesi: A Novel", "Susanna Clarke"), ("PIRANESI", "Unknown")):
            with self.assertRaises(library.Duplicate):
                self.add(*again)
        self.add("Emma", "Jane Austen"); self.add("Emma", "Alexander McCall Smith")
        self.assertEqual(len(self.files()), 4)
        self.add("Piranesi", "Susanna Clarke", anyway=True)
        self.assertEqual((len(library.books), len(self.files())), (5, 5))

    def test_same_book_in_calibre(self):
        book = lambda title, series="", n=0: dict(title=title, author="B. S.", series=series, n=n)
        ours = [book("The Final Empire", "Mistborn", 1), book("The Well of Ascension", "Mistborn", 2), book("The Hero of Ages", "Mistborn", 3)]
        for title, n in (("Mistborn: The Final Empire", 0), ("Mistborn 2 - Well of Ascension", 1), ("3-The Hero of Ages", 2)):
            self.assertEqual([library.same_book(x, book(title)) for x in ours], [i == n for i in range(3)])
        dune = book("Dune", "Dune", 1)
        self.assertEqual([library.same_book(dune, book(t)) for t in ("Dune", "Dune Messiah", "Children of Dune", "Heretics of Dune")], [True, False, False, False])

    def test_text_file_and_accents(self):
        f = TMP / "Caf\u00e9 notes.txt"  # the app saves an upload under its cleaned name
        f.write_text("Hello there.\n\nSecond paragraph.", encoding="utf-8")
        b = library.add(f, "Cafe\u0301 notes.txt")  # a Mac sends accents this way
        self.assertIn("Caf\u00e9 notes", b["file"])
        self.assertTrue((library.BOOKS_DIR / b["file"]).exists())
        library.remove(b["id"])
        self.assertEqual(self.files(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
