#!/bin/bash
# Entfernt den Autostart, Domik.app und das Menüleisten-Symbol.
# Deine Musik, Playlists und Einstellungen bleiben erhalten (in ~/Library/Application Support/Domik).
UIDN=$(id -u)
for L in de.hermann.domik de.hermann.domik.menue; do
  launchctl bootout "gui/$UIDN/$L" >/dev/null 2>&1
  rm -f "$HOME/Library/LaunchAgents/$L.plist"
done
rm -rf "$HOME/Applications/Domik.app" "$HOME/Library/Application Support/Domik/Programm"
echo ""
echo "  Domik wurde entfernt. Deine Playlists und Einstellungen sind noch da"
echo "  (~/Library/Application Support/Domik) – bei einer Neuinstallation ist alles wieder da."
echo ""
read -n 1 -s -r -p "  Taste drücken zum Schließen …"
