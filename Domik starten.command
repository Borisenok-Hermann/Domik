#!/bin/bash
# Doppelklick startet Domik. Fenster offen lassen, solange gestreamt wird.
cd "$(dirname "$0")"
# Optional: Passwort für den Zugriff von unterwegs (Zeile unten aktivieren, # entfernen)
# export DOMIK_PASSWORT="dein-passwort"
caffeinate -i python3 domik.py "$@"
