# Domik (Домик) 2.11 – deine Musik für zu Hause

Domik läuft auf dem Mac mini, liest deine Musik aus iCloud Drive und streamt sie an iPhone, MacBook und Windows-PC (Safari oder Firefox).

## 1. Installieren (einmalig)

1. Den Ordner `Domik` irgendwo ablegen (z. B. Downloads).
2. **Rechtsklick auf „Domik installieren.command“ → Öffnen** (beim ersten Mal nötig, weil die Datei aus dem Internet kommt).
3. Falls gefragt: Entwicklerwerkzeuge installieren → danach den Installer nochmal öffnen.
4. Optional ein Passwort für den Zugriff von unterwegs eingeben.

Der Installer
- startet Domik ab jetzt **automatisch beim Anmelden** (kein Terminal-Fenster mehr nötig),
- legt **Domik.app** in deinen Ordner „Programme“ (im Benutzerordner),
- baut ein **Symbol ♫ in der Menüleiste** (Domik öffnen, Adresse fürs iPhone kopieren, Musik am Mac anhalten, neu starten),
- prüft, ob Domik deinen Musik-Ordner lesen darf. Falls nicht, öffnet er die passende Einstellung: *Datenschutz & Sicherheit → Festplattenvollzugriff → „+“* und die im Finder markierte Datei `python3` hinzufügen, dann im Menüleisten-Symbol „Domik neu starten“.

Tipp: Systemeinstellungen → Energie → „Automatischen Ruhezustand verhindern, wenn der Bildschirm aus ist“ einschalten.

Entfernen: „Domik deinstallieren.command“ (Playlists und Einstellungen bleiben erhalten).
Ohne Installation geht weiterhin: Doppelklick auf „Domik starten.command“.

## 2. Musik in iCloud Drive

```
iCloud Drive/Musik/Interpret/Album/01 Titel.mp3   (MP3, M4A, FLAC, WAV, AIFF)
                                  /cover.jpg       (optional)
```
Weitere Ordner (z. B. Hörspiele) fügst du in der App hinzu: Zahnrad → Musik-Ordner.
Damit nichts erst aus der Cloud geladen werden muss: Ordner im Finder per Rechtsklick dauerhaft herunterladen lassen.

## 3. Aufs iPhone

In Safari `http://Mac-mini.local:8642` öffnen (die genaue Adresse kopiert das Menüleisten-Symbol) → Teilen → **Zum Home-Bildschirm**.
Unterwegs: siehe **Zahnrad → Zugang von unterwegs**. Dort zeigt Domik Schritt für Schritt, was fehlt (Tailscale am Mac, aufs iPhone, https, Passwort), schaltet https mit einem Tipp ein und bietet alle Adressen zum Kopieren und Teilen an. Tailscale ist für private Nutzung kostenlos (bis 6 Personen).

## 4. Was Domik kann

**Hören**
- **Meine Welle:** Der große Farbball auf der Startseite. Tippen startet endlos Musik nach deinem Geschmack – Lieblinge, Ähnliches und Neues gemischt, passend zur Tageszeit. Der Ball pulsiert im Takt des Liedes (Tempo aus der Klanganalyse), seine Farben zeigen die Stimmung, beim Herz gibt es einen Impuls. „Einstellen“: Beschäftigung (Aufwachen, Sport, Arbeit, Unterwegs, Party, Einschlafen), Charakter (Gemischt, Lieblinge, Unbekanntes, Beliebt) und Stimmung. Im Player: 👎 überspringt und nimmt den Titel aus deiner Welle.
- **Für dich:** Jeden Tag neu zusammengestellt – Playlist des Tages, Déjà-vu (lange nicht gehört), Neu bei dir, Versteck (ungehörte Titel deiner Lieblingskünstler).
- **Jetzt hören:** Vorschlag passend zur Tageszeit, Stimmungen, Mixe, Weiterhören (Hörspiele), zuletzt gespielt/hinzugefügt, meistgespielt, Jahresrückblick.
- **Nach Laune:** Gute Laune, Entspannt, Energie, Konzentration, Party, Romantisch, Nachdenklich, Einschlafen – aus Genre und Klanganalyse; anpassbar über ⋯ → „Stimmung zuordnen“.
- **Mediathek:** Playlists, Lieblingssongs, Nach Laune, Interpreten, Alben, Titel, Genres, Heruntergeladen, Jahresrückblick, Aufräumen, Wecker.
- **Suche in Alltagssprache:** „ruhige Musik zum Einschlafen“, „schnell zum Sport“, „tanzbar 120 bpm“, „so wie Кино“.
- **Song-Radio:** ⋯ → „Song-Radio starten“ spielt ähnlich klingende Titel.
- **Liedtexte:** Sprechblase im Player. Texte laufen mit (von lrclib.net, kostenlos); auf eine Zeile tippen springt dorthin.
- **Hörspiel-Modus:** Automatisch bei Genre Hörspiel/Hörbuch oder per Album-⋯ → „Als Hörspiel behandeln“. Domik merkt sich die Stelle (geräteübergreifend), hat 15 s zurück / 30 s vor und Tempo 0,75–2×.
- **Übergänge:** Zahnrad → „Übergang zwischen Titeln“. Der nächste Titel wird immer vorgeladen (kaum Pause). Ein-/Ausblenden funktioniert am Mac/PC – Safari auf dem iPhone erlaubt Web-Apps keine Lautstärkeänderung.
- **Equalizer, Schlaf-Timer, AirPlay, Warteschlange** im Player.

**Familie**
- **Profile:** Tipp auf das runde Profilbild oben links. Jedes Profil hat eigene Lieblingssongs, Playlists, Verlauf und Jahresrückblick. Bei mehreren Profilen fragt Domik auf jedem Gerät einmal „Wer hört?“.
- **Familien-Playlists:** „Für die Familie“ bei Playlists oder ⋯ → „Für die Familie freigeben“ – alle Profile sehen und füllen sie.
- **Design:** Zahnrad → Design. **Welle** (Standard auf neueren Geräten): schwarz und klar, Akzentfarbe aus dem Cover. **Aurora** (neu, Liquid Glass): bewegter Hintergrund und Akzentfarbe passend zum laufenden Cover, gleitende Glas-Pille in der Tab-Leiste, Player mit drehendem Farbhintergrund. Schaltet sich auf neueren Geräten automatisch ein. **Klassisch**: schlicht und sparsam – automatisch auf iOS 16 und älter.
- **Großschrift:** Zahnrad → Großschrift (gilt nur auf diesem Gerät – ideal fürs iPhone X).
- **Sparmodus:** automatisch auf iOS 16 und älter.

**Mac**
- **Wiedergabe auf dem Mac (Fernbedienung):** Im Player auf das Lautsprecher-Symbol → „Mac mini“. Das iPhone steuert dann, was am Mac (oder dessen AirPlay-Ausgabe) spielt, inkl. Lautstärke.
- **Wecker:** Mediathek → Wecker. Uhrzeit, Tage, Musik (Stimmung, Playlist, Lieblingssongs), wird langsam lauter. Er klingelt über den Mac – ein iPhone kann eine Web-App im Ruhezustand nicht aufwecken.

**Pflege**
- **Bibliothek verbessern:** Mediathek → „Bibliothek verbessern“ → „Abgleich starten“. Domik vergleicht jedes Album mit dem iTunes-Katalog von Apple und schlägt korrigierte Titel, Interpreten, Album, Jahr, Genre, Titelnummern und hochauflösende Cover (1400 × 1400) vor. Du siehst jede Änderung als „alt → neu“ und übernimmst einzeln, pro Album oder alle sicheren auf einmal. Unsichere Treffer sind markiert. Der Abgleich läuft im Hintergrund am Mac (ca. 10 Alben pro Minute – mehr erlaubt Apple nicht). Korrekturen speichert Domik auf dem Mac, deine Dateien bleiben unverändert; über ⋯ → „Infos bearbeiten“ → „Zurücksetzen“ machst du einzelne rückgängig.
- **Infos bearbeiten:** ⋯ → „Infos bearbeiten“ (Titel, Interpret, Album, Jahr, Genre, Nummer) bzw. beim Album „Album bearbeiten“ und „Cover ändern“. Domik speichert Korrekturen auf dem Mac – deine Originaldateien bleiben unverändert.
- **Aufräumen:** findet doppelte Titel; „Ausblenden“ versteckt sie nur in Domik (nichts wird gelöscht), jederzeit wieder einblendbar.
- **Offline:** ⋯ → „Aufs Gerät laden“ bei Titel, Album oder Playlist. Die Musik liegt dann im Speicher der App auf dem iPhone und spielt ohne Mac. Damit Domik auch **ohne Verbindung startet**, muss es über https geöffnet sein – z. B. mit `tailscale serve --bg 8642` am Mac und der angezeigten https-Adresse.
- **Klanganalyse (KI):** hört jeden Titel einmal an (Tempo, Energie, Klangfarbe, Rhythmus) – komplett auf dem Mac.
- **Cover aus dem Internet:** fehlende Album-Cover von Apple; eigene `cover.jpg` haben Vorrang.

## 5. Gut zu wissen

- Alles, was Domik speichert (Profile, Playlists, Verlauf, Korrekturen, Cover, Liedtexte, Analyse), liegt in `~/Library/Application Support/Domik`. Sichern = diesen Ordner kopieren.
- Protokoll bei Problemen: `~/Library/Application Support/Domik/domik.log`
- Andere Port-Nummer: `python3 domik.py --port 9000`


## Sprache
Domik ist zweisprachig: Русский und Deutsch. Umschalten unter Einstellungen → „Язык · Sprache“. Die Einstellung gilt nur für das jeweilige Gerät; Standard ist Russisch. Titel, Interpreten und Alben bleiben in ihrer Originalsprache.

## Cover aus dem Internet
Fehlt ein Cover, sucht Domik nacheinander bei Apple (iTunes), bei Deezer und zuletzt über MusicBrainz/Cover Art Archive. Es wird nur übernommen, wenn Album und Interpret gut zusammenpassen.

Beim Abgleich der Bibliothek nutzt Domik bei Alben, die Apple nicht findet, zusätzlich MusicBrainz für Album, Jahr, Interpret und Tracknummern.

## Design und Welle
Standard ist jetzt das helle Design „Hell“. Unter Einstellungen → Design kannst du weiter „Welle (dunkel)“, „Aurora“ oder „Klassisch“ wählen.
Die Welle richtet sich nach der gewählten Beschäftigung und Stimmung: Gewählte Stimmungen haben Vorrang vor dem Klang des gerade laufenden Titels.

## Equalizer und Sperre
Der Equalizer startet beim Öffnen immer aus. Mit eingeschaltetem Equalizer stoppt die Musik auf dem iPhone, sobald der Bildschirm gesperrt wird; das liegt an iOS.

## Player-Hintergrund
Der Player zeigt jetzt fließendes Licht in den Farben des Covers, mit leichten Lichtstrahlen. Auf älteren iPhones (Sparmodus) ist der Effekt aus.

Für bessere Cover: Unter Bibliothek verbessern einmal „Alles neu prüfen“ wählen. Dann werden auch Alben erneut geprüft, die schon einmal bearbeitet wurden, und kleine Cover bekommen einen Vorschlag mit größerem Bild (über Apple, Deezer oder MusicBrainz).

## Design „Glanz“
Schrift: die Systemschrift des Geräts (auf dem iPhone San Francisco). Bewegung: sanftes Einblenden beim Öffnen, weiche Druck-Effekte, ein langsam drehender Farbschein hinter „Meine Welle“. Im Sparmodus und bei „Bewegung reduzieren“ ist alles aus.

Im Dialog „Meine Welle einstellen“ steht unten, wie viele Titel zur Auswahl passen und wie weit die Klanganalyse ist. Wenn wenige Titel passen, hilft „Alles neu analysieren“ unter Einstellungen → Klanganalyse.
