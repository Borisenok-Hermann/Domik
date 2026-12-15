#!/bin/bash
# Domik installieren: startet Domik automatisch beim Anmelden am Mac,
# legt Domik.app in „Programme“ an und (wenn möglich) ein Symbol in der Menüleiste.
cd "$(dirname "$0")"
SRC="$(pwd)"
DATA="$HOME/Library/Application Support/Domik"
APPDIR="$DATA/Programm"
AGENTS="$HOME/Library/LaunchAgents"
LABEL="de.hermann.domik"
MENU_LABEL="de.hermann.domik.menue"
APP="$HOME/Applications/Domik.app"
PORT=8642
UIDN=$(id -u)

echo ""
echo "  ♫  Domik wird installiert …"
echo ""

# 1) Python prüfen
if ! /usr/bin/python3 -c "import sys" >/dev/null 2>&1; then
  echo "  Python fehlt noch. macOS fragt gleich, ob die Entwicklerwerkzeuge installiert werden sollen → „Installieren“."
  echo "  Danach dieses Programm einfach nochmal öffnen."
  xcode-select --install >/dev/null 2>&1
  read -n 1 -s -r -p "  Taste drücken zum Schließen …"; exit 1
fi
PY=$(/usr/bin/python3 -c "import sys; print(sys.executable)")
echo "  ✓ Python gefunden"

# 2) Programmdateien kopieren
mkdir -p "$APPDIR" "$AGENTS" "$HOME/Applications"
rsync -a --delete --exclude ".DS_Store" "$SRC/" "$APPDIR/"
echo "  ✓ Dateien kopiert nach: $APPDIR"

# 3) Passwort (optional)
if [ ! -f "$DATA/passwort.txt" ]; then
  echo ""
  read -r -p "  Passwort für den Zugriff von unterwegs (leer lassen = kein Passwort): " PW
  if [ -n "$PW" ]; then printf "%s" "$PW" > "$DATA/passwort.txt"; chmod 600 "$DATA/passwort.txt"; echo "  ✓ Passwort gespeichert"; fi
fi

# 4) Autostart für den Server
launchctl bootout "gui/$UIDN/$LABEL" >/dev/null 2>&1
cat > "$AGENTS/$LABEL.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$APPDIR/domik.py</string><string>--port</string><string>$PORT</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
  <key>StandardOutPath</key><string>$DATA/domik.log</string>
  <key>StandardErrorPath</key><string>$DATA/domik.log</string>
</dict></plist>
PLIST
launchctl bootstrap "gui/$UIDN" "$AGENTS/$LABEL.plist" 2>/dev/null || launchctl load -w "$AGENTS/$LABEL.plist"
echo "  ✓ Domik startet ab jetzt automatisch beim Anmelden"

# Mac wach halten (Ruhezustand verhindern, Bildschirm darf aus)
echo "  ℹ︎ Tipp: Systemeinstellungen → Energie → „Automatischen Ruhezustand verhindern …“ einschalten."

# 5) Domik.app mit Icon bauen
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
ICONSET=$(mktemp -d)/Domik.iconset; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$APPDIR/web/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null 2>&1
  d=$((s*2)); sips -z $d $d "$APPDIR/web/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null 2>&1
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/Domik.icns" >/dev/null 2>&1

MENU_OK=0
if command -v swiftc >/dev/null 2>&1; then
  echo "  … baue Menüleisten-Symbol (dauert ca. 30 Sekunden)"
  if swiftc -O -o "$APP/Contents/MacOS/Domik" "$APPDIR/mac/DomikMenue.swift" -framework Cocoa >/dev/null 2>&1; then MENU_OK=1; fi
fi
if [ $MENU_OK = 1 ]; then
  UIELEM="<key>LSUIElement</key><true/>"
else
  UIELEM=""
  cat > "$APP/Contents/MacOS/Domik" <<SH
#!/bin/bash
launchctl kickstart "gui/\$(id -u)/$LABEL" >/dev/null 2>&1
sleep 1
open "http://localhost:$PORT"
SH
  chmod +x "$APP/Contents/MacOS/Domik"
fi
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Domik</string>
  <key>CFBundleDisplayName</key><string>Domik</string>
  <key>CFBundleIdentifier</key><string>de.hermann.domik.app</string>
  <key>CFBundleExecutable</key><string>Domik</string>
  <key>CFBundleIconFile</key><string>Domik</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>2.0</string>
  <key>LSMinimumSystemVersion</key><string>10.15</string>
  $UIELEM
</dict></plist>
PLIST
codesign --force --deep -s - "$APP" >/dev/null 2>&1
echo "  ✓ Domik.app liegt in deinem Ordner „Programme“ (im Benutzerordner)"

if [ $MENU_OK = 1 ]; then
  launchctl bootout "gui/$UIDN/$MENU_LABEL" >/dev/null 2>&1
  cat > "$AGENTS/$MENU_LABEL.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$MENU_LABEL</string>
  <key>ProgramArguments</key><array><string>$APP/Contents/MacOS/Domik</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PLIST
  launchctl bootstrap "gui/$UIDN" "$AGENTS/$MENU_LABEL.plist" 2>/dev/null || launchctl load -w "$AGENTS/$MENU_LABEL.plist"
  echo "  ✓ Symbol ♫ in der Menüleiste (startet auch automatisch)"
else
  echo "  ℹ︎ Menüleisten-Symbol übersprungen (Entwicklerwerkzeuge ohne Swift). Domik.app öffnet stattdessen die App im Browser."
fi

# 6) Prüfen, ob Domik läuft und die Musik lesen darf
echo ""
echo "  … warte auf Domik"
OK=0
for i in $(seq 1 25); do
  ST=$(curl -s "http://localhost:$PORT/api/status")
  if [ -n "$ST" ]; then OK=1; break; fi
  sleep 1
done
if [ $OK = 0 ]; then
  echo "  ✗ Domik startet nicht. Details: $DATA/domik.log"
elif echo "$ST" | grep -q '"musicOk": false'; then
  echo ""
  echo "  ⚠︎  Domik läuft, darf aber deinen Musik-Ordner in iCloud Drive noch nicht lesen."
  echo "     Bitte einmalig erlauben:"
  echo "     Systemeinstellungen → Datenschutz & Sicherheit → Festplattenvollzugriff → „+“"
  echo "     und die Datei hinzufügen, die gleich im Finder markiert wird (python3)."
  echo "     Danach im Menüleisten-Symbol „Domik neu starten“ wählen (oder dieses Programm nochmal öffnen)."
  open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles" >/dev/null 2>&1
  open -R "$PY" >/dev/null 2>&1
else
  echo "  ✓ Domik läuft!"
fi
NAME=$(scutil --get LocalHostName 2>/dev/null)
echo ""
echo "  Auf dem iPhone in Safari öffnen:  http://$NAME.local:$PORT"
echo "  Am Mac:                           http://localhost:$PORT"
echo ""
open "http://localhost:$PORT" >/dev/null 2>&1
read -n 1 -s -r -p "  Fertig! Taste drücken zum Schließen …"
echo ""
