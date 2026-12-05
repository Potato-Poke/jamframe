#!/bin/sh
# Make JamFrame permanent on this Mac:
#   - a login service that keeps the watcher running (starts at login, restarts if it stops)
#   - the same for go2rtc (the doorbell camera's relay), if $GO2RTC_DIR holds bin/go2rtc and go2rtc.yaml
#   - ~/Applications/JamFrame.app, which starts both if they are not running and opens the settings page
# Usage: scripts/install-mac.sh            install and start
#        scripts/install-mac.sh remove     stop and uninstall
# Log: ~/Library/Logs/jamframe.log
set -e
here=$(cd "$(dirname "$0")/.." && pwd)
label=com.jamframe.watch
plist="$HOME/Library/LaunchAgents/$label.plist"
door=com.jamframe.go2rtc
doorplist="$HOME/Library/LaunchAgents/$door.plist"
doordir=${GO2RTC_DIR:-$HOME/jamframe-tools/go2rtc}
app="$HOME/Applications/JamFrame.app"
launchctl bootout "gui/$(id -u)" "$plist" 2>/dev/null || true
launchctl bootout "gui/$(id -u)" "$doorplist" 2>/dev/null || true
if [ "$1" = "remove" ]; then rm -rf "$plist" "$doorplist" "$app"; echo "removed"; exit 0; fi
[ -x "$here/.venv/bin/python" ] || { echo "no $here/.venv: create it and pip install -r requirements.txt first"; exit 1; }
if [ ! -x "$here/.venv-records/bin/python" ]; then      # Shazam, for naming records: kept apart (see recognise.py)
  "$here/.venv/bin/python" -c "import sys; print(sys.base_prefix)" | xargs -I{} "{}/bin/python3" -m venv "$here/.venv-records"
  "$here/.venv-records/bin/pip" install -q -r "$here/requirements-records.txt"
fi

mkdir -p "$HOME/Library/LaunchAgents"
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>
    <string>$here/.venv/bin/python</string><string>-u</string><string>$here/watch.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/jamframe.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/jamframe.log</string>
</dict></plist>
PLIST

services=$label
if [ -x "$doordir/bin/go2rtc" ] && [ -f "$doordir/go2rtc.yaml" ]; then
  services="$label $door"
  cat > "$doorplist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$door</string>
  <key>ProgramArguments</key><array>
    <string>$doordir/bin/go2rtc</string><string>-config</string><string>$doordir/go2rtc.yaml</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$doordir/go2rtc.log</string>
  <key>StandardErrorPath</key><string>$doordir/go2rtc.log</string>
</dict></plist>
PLIST
else
  rm -f "$doorplist"
fi

rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$here/mac/JamFrame.icns" "$app/Contents/Resources/"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>JamFrame</string>
  <key>CFBundleIdentifier</key><string>com.jamframe.app</string>
  <key>CFBundleExecutable</key><string>JamFrame</string>
  <key>CFBundleIconFile</key><string>JamFrame</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
cat > "$app/Contents/MacOS/JamFrame" <<APP
#!/bin/sh
# Start the watcher (and go2rtc, if installed) if not running, then open the settings page.
service="gui/\$(id -u)"
for name in $services; do
  launchctl print "\$service/\$name" >/dev/null 2>&1 || launchctl bootstrap "\$service" "$HOME/Library/LaunchAgents/\$name.plist"
  launchctl kickstart "\$service/\$name"
done
for try in 1 2 3 4 5 6 7 8 9 10; do
  curl -s -o /dev/null -m 1 http://localhost:8765/settings && break
  sleep 1
done
open http://localhost:8765/settings
APP
chmod +x "$app/Contents/MacOS/JamFrame"

for name in $services; do launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$name.plist"; done
echo "running $services; open JamFrame from ~/Applications, or http://localhost:8765/settings"
