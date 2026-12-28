#!/bin/bash
# Installs Send to X4 on a Mac, or updates it: bash install-mac.sh
# If a library (books.json, Books, ...) lies next to this file, its books, marks and sleep screens join the ones on this Mac.
set -e
here=$(cd "$(dirname "$0")" && pwd)
home="$HOME/Library/Application Support/Send to X4"
app="$HOME/Applications/Send to X4.app"

if ! python=$(python3 -c 'import sys; assert sys.version_info >= (3, 9); print(sys.executable)' 2>/dev/null); then
  echo "This needs Python. Run this first, then try again:  xcode-select --install"
  exit 1
fi
if pgrep -f "$home/app.py" >/dev/null; then
  echo "Send to X4 is open. Close it, then try again."
  exit 1
fi
mkdir -p "$home" "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$here"/{app,library,shared,sleep,x4}.py "$here"/{page.html,icon.png} "$home/"
if [ -e "$here/books.json" ]; then "$python" "$home/shared.py" "$here"; fi

cat > "$app/Contents/MacOS/start" <<END
#!/bin/bash
exec "$python" "$home/app.py"
END
chmod +x "$app/Contents/MacOS/start"
sips -s format icns "$here/icon.png" --out "$app/Contents/Resources/icon.icns" >/dev/null
cat > "$app/Contents/Info.plist" <<'END'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Send to X4</string>
  <key>CFBundleIdentifier</key><string>local.send-to-x4</string>
  <key>CFBundleExecutable</key><string>start</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
  <!-- Without this, a Mac starts a script, and the browser it opens, in slow Intel mode. -->
  <key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
  <key>NSLocalNetworkUsageDescription</key><string>To find your X4 and send books to it.</string>
</dict></plist>
END
codesign --force --sign - "$app"
[ -d /Applications/calibre.app ] || echo "To add books, also install Calibre from calibre-ebook.com."
echo "Done. Open \"Send to X4\" from the Applications folder in your home folder, or with Spotlight."
