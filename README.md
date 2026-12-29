# Send to X4

Sends books and sleep screens to an Xteink X4 (CrossInk firmware) over Wi-Fi. Runs on Windows and Mac. No cable, no account, no SD card to take out.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/library-dark.jpg">
  <img alt="The library: books in series with their covers, what you are reading now, and the space left on the X4" src="docs/screenshots/library-light.jpg">
</picture>

## What it does

- Adds EPUB, AZW3, MOBI, PDF and other books, sorts them into series folders, and spots duplicates.
- Marks books or whole series as read. Sync moves them to the X4's Read folder, and picks up what you finished there.
- Makes sleep screens from your own pictures or from free museum art.
- Keeps one library on all your computers. The X4 carries it.
- Shows about how much space is left on the X4. The X4 does not report this, so the app counts the files and assumes a 32 GB card (`CARD_SIZE` in `app.py`).

| Sleep screens | Free art from the Art Institute of Chicago |
| --- | --- |
| ![Sleep screens, drawn in the four greys of the X4](docs/screenshots/sleep-screens.jpg) | ![Search results for storm](docs/screenshots/museum-art.jpg) |
| **Add books** | **Fix a title, author or series** |
| ![The Add books window](docs/screenshots/add.jpg) | ![The Edit book window](docs/screenshots/edit.jpg) |

The books in the pictures are in the public domain, with covers from [Standard Ebooks](https://standardebooks.org). Your own books, covers and marks stay on your computers and your X4.

## Mac

1. Install [Calibre](https://calibre-ebook.com/download_osx). Chrome, Edge or Brave gives the app its own window. Without them it opens in your normal browser.
2. On this page: **Code > Download ZIP**. Open the ZIP.
3. In Terminal, type `bash ` (with a space), drag `install-mac.sh` from the unzipped folder into the window, and press Enter.
4. Open **Send to X4** with Spotlight. When the Mac asks about devices on your local network, click **Allow**.

The first Sync gets your library from the X4. Faster for a big library: copy the whole `Send to X4` folder from the other computer to the Mac and run the `install-mac.sh` in it. It adds to what the Mac has.

## Windows

Install [Python](https://www.python.org/downloads/) and [Calibre](https://calibre-ebook.com/download_windows), then run `pythonw app.py`.

## Sync

On the X4 open **File Transfer > Join a Network** and keep that screen open. Click **Sync** in the app.

Sync works both ways. What you added, edited, marked or removed on one computer arrives on the other when you sync there too. The newest change wins. [How it works](docs/shared-library.md)

## Tests

`python test_sync.py` uses a simulated X4. `python test_library.py` and `python test_shared.py` (two computers and one X4) need Calibre. GitHub runs both on Windows and Mac, and also installs and opens the Mac app.
