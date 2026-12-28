# Send to X4

Sends books and sleep screens to an Xteink X4 (CrossInk firmware) over Wi-Fi. Runs on Windows and Mac.

- Adds EPUB, AZW3, MOBI, PDF and other books, sorts them into series folders, and spots duplicates.
- Marks books or whole series as read. Sync moves them to the X4's Read folder, and picks up what you finished there.
- Makes sleep screens from your own pictures or from free museum art.

Your books, covers and marks are never part of this repository.

## Mac

1. Install [Calibre](https://calibre-ebook.com/download_osx). Chrome, Edge or Brave gives the app its own window. Without them it opens in your normal browser.
2. On this page: **Code > Download ZIP**. Open the ZIP.
3. In Terminal, type `bash ` (with a space), drag `install-mac.sh` from the unzipped folder into the window, and press Enter.
4. Open **Send to X4** with Spotlight. When the Mac asks about devices on your local network, click **Allow**.

To take your library from another computer along, copy its whole `Send to X4` folder to the Mac and run the `install-mac.sh` in it instead. After that, each computer keeps its own library.

## Windows

Install [Python](https://www.python.org/downloads/) and [Calibre](https://calibre-ebook.com/download_windows), then run `pythonw app.py`.

## Sync

On the X4 open **File Transfer > Join a Network** and keep that screen open. Click **Sync** in the app.

## Tests

`python test_sync.py` uses a simulated X4. `python test_library.py` needs Calibre. GitHub runs both on Windows and Mac, and also installs and opens the Mac app.
