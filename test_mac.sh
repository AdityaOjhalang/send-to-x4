#!/bin/bash
# Installs the Mac app next to a small library, opens it like a user, uses it, closes its page, and opens it again.
set -e
export PATH="/usr/bin:$PATH"
from=$(mktemp -d)
cp ./*.py page.html icon.png install-mac.sh "$from/"
echo '[{"id": 1, "title": "A Test", "author": "Some One", "series": "", "n": 0, "size": 4, "file": "Single Books/A Test - Some One.epub"}]' > "$from/books.json"
mkdir -p "$from/Books/Single Books" && echo test > "$from/Books/Single Books/A Test - Some One.epub"
bash "$from/install-mac.sh"
bash "$from/install-mac.sh" | grep "Kept the library"
app="$HOME/Applications/Send to X4.app"
codesign --verify "$app"
test -s "$app/Contents/Resources/icon.icns"

up() { curl -sf http://127.0.0.1:8765/api/books; }
page_open() { lsof -nP -iTCP:8765 -sTCP:ESTABLISHED | grep -q Google; }
wait_for() { for _ in $(seq 60); do if "$@"; then return 0; fi; sleep 1; done; return 1; }
gone() { ! pgrep -f "Send to X4/app.py" && ! pgrep -f "user-data-dir=.*send-to-x4-window"; }

for round in 1 2; do
  open "$app"
  wait_for up | grep "A Test"
  wait_for page_open || { lsof -nP -iTCP:8765; pgrep -fl "send-to-x4|Send to X4" | cut -c1-300; screencapture -x "screen-fail.png"; exit 1; }
  sleep 4
  screencapture -x "screen$round.png" || true
  pkill -f "send-to-x4-window.*type=renderer" || pkill -f "type=renderer.*send-to-x4-window" || pkill -f "type=renderer"
  wait_for gone
done

# A picture of the page as a Mac browser draws it, and the sync answer when there is no X4
X4_NO_WINDOW=1 /usr/bin/python3 "$HOME/Library/Application Support/Send to X4/app.py" & 
wait_for up
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --window-size=1320,900 --timeout=5000 --screenshot=screen-page.png http://127.0.0.1:8765/ || true
curl -sf -X POST -H "Content-Type: application/json" -d '{}' http://127.0.0.1:8765/api/sync
no_x4() { curl -s http://127.0.0.1:8765/api/sync | grep "find your X4"; }
wait_for no_x4
kill %1
