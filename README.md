# Domik (Домик) 🏠🎵

Dein eigener Musik-Streamingdienst für zu Hause. Domik läuft auf dem Mac, liest deine Musik aus iCloud Drive und streamt sie als schöne Web-App an iPhone, Mac und PC.

- **Hören:** Startseite „Jetzt hören“, Stimmungen nach Laune, Mixe, Song-Radio, Suche in Alltagssprache, Liedtexte, Equalizer, Schlaf-Timer, AirPlay
- **Familie:** Profile, Familien-Playlists, Großschrift, Sparmodus für ältere iPhones
- **Mac:** Autostart, Menüleisten-Symbol, Wiedergabe am Mac per Fernbedienung, Wecker
- **Pflege:** Klanganalyse (lokal, ohne Internet), Cover aus dem Internet, Infos bearbeiten, doppelte Titel finden, Offline-Download aufs iPhone, Jahresrückblick

Nur Python-Standardbibliothek und eine einzige HTML-Datei – keine Abhängigkeiten.

## Schnellstart

1. Ordner herunterladen.
2. Rechtsklick auf **„Domik installieren.command“ → Öffnen**.
3. Auf dem iPhone in Safari `http://<Mac-Name>.local:8642` öffnen → Teilen → Zum Home-Bildschirm.

Alle Details stehen in der [ANLEITUNG.md](ANLEITUNG.md).

## Aufbau

| Datei | Inhalt |
|---|---|
| `domik.py` | Server: Bibliothek, Streaming, Cover, Klanganalyse, Profile, Liedtexte, Mac-Wiedergabe, Wecker |
| `web/index.html` | Die komplette App (HTML, CSS, JavaScript) |
| `web/sw.js` | Service Worker für den Offline-Start (nur über https) |
| `mac/DomikMenue.swift` | Menüleisten-Symbol, wird vom Installer gebaut |
| `Domik installieren.command` | Autostart, Domik.app, Menüleiste |

Ein Projekt von Dennis Hermann · [☕ Einen Kaffee spendieren](https://www.paypal.biz/DennisHermann)

## Rechte

© 2026 Dennis Hermann. Alle Rechte vorbehalten. Kein Open Source – siehe [LICENSE](LICENSE).
