# Konzept: Weitere Dateiformate (WAV, AIFF, FLAC, M4A, OGG)

> Stand 24.10.2026 – Auftrag des Users: Konzept für die bei DJs gängigen Formate. **Nur Konzept**, Umsetzung nach Freigabe.
> Issues: #262 (Grundlage) · #156 (WAV, Detailkonzept [KONZEPT-WAV.md](KONZEPT-WAV.md)) · #263 (AIFF) · #264 (FLAC) ·
> #265 (M4A) · #266 (OGG/Opus)

> **4.16.0 „Audioformate“ (Meilenstein #34, ab 04.11.2026):** WAV (#156) und AIFF (#263) lesen/schreiben umgesetzt
> (`chunktags.py`, Details in KONZEPT-WAV „Umsetzung“), Messreihe #446, Player #448, Konverter MP3 ↔ WAV/AIFF #451
> (neu, Wunsch User – Formatwandlung damit doch Teil der Planung). Die volle Zwischenschicht #262 ist für WAV/AIFF
> nicht nötig (gleiche ID3-Felder); sie bleibt Grundlage für FLAC/M4A/OGG.

## 1. Ausgangslage

TagStudioSX ist um **ID3 in MP3** gebaut: `id3tags.MP3File`, Feldschlüssel wie `TXXX:ENERGY`, `GEOB:Serato Markers2`,
`APIC`, `POPM`. Tagger, Vergleich, Snapshots, Sicherungen, Listen-Cache, Herkunft (`origins.py`) und alle Plugins
nutzen diese Schlüssel. WAV-Dateien erscheinen heute nur als Stem-Spuren zum Anhören.

**Vorgabe des Users (für WAV, gilt sinngemäss für alle):** Die Tags müssen in **Engine DJ, Serato, Rekordbox und
VirtualDJ** lesbar sein.

## 2. Formate im Überblick

| Format | Tag-System | Verbreitung bei DJs | Aufwand | Stufe | Issue |
|---|---|---|---|---|---|
| WAV | `id3 `-Chunk (ID3v2) + RIFF `LIST/INFO` | hoch (Beatport-WAV, Promos) | mittel | 1 | #156 |
| AIFF/AIFC | `ID3 `-Chunk (ID3v2), Big-Endian-Container | hoch (Rekordbox-/Mac-Nutzer) | klein, sobald WAV steht | 1 | #263 |
| FLAC | Vorbis-Kommentare + `PICTURE`-Block | mittel | mittel | 2 | #264 |
| M4A (AAC/ALAC) | MP4-Atome `ilst`, freie Felder `----:com.apple.iTunes:…` | mittel (Apple Music, ältere Käufe) | gross | 3 | #265 |
| OGG Vorbis/Opus | Vorbis-Kommentare, Cover Base64 | gering | klein–mittel | 4 (evtl. nur Lesen) | #266 |

Was die DJ-Programme je Format tatsächlich lesen/schreiben, wird wie bei WAV **gemessen statt angenommen**: je Format
Testdateien aus Rekordbox, Serato, Engine DJ, VirtualDJ, Lexicon und Mp3tag mit einem Prüfwerkzeug (Vorbild
`tools/wavcheck.py`) auswerten und die Tabelle hier nachtragen.

### 2.1 Messreihe WAV/AIFF (#446, 5.1.0)

**Ziel:** festlegen, wie TagStudioSX WAV/AIFF schreibt – ID3-Version im Chunk, Chunk-Name (`id3 ` / `ID3 `), ob
RIFF-INFO bzw. AIFF `NAME`/`AUTH`/`ANNO` mitgepflegt werden – und wo Bewertung (POPM) und Serato-Daten stehen.

**Ablauf beim User** (je Programm eine WAV- und eine AIFF-Datei, möglichst derselbe Titel):
1. Kopie einer ungetaggten WAV/AIFF in **Engine DJ, Serato, Rekordbox, VirtualDJ** (dazu Lexicon, Mp3tag) laden,
   Titel/Künstler/Genre ändern, Bewertung setzen, analysieren (BPM, Tonart, Beatgrid, Cues), Tags schreiben lassen.
2. Bericht erzeugen: `python tools/formatcheck.py DATEI --program "Serato" --roundtrip --json serato-wav.json`
   (Roundtrip nur an einer Kopie; das Original bleibt unverändert).
3. Nach dem Schreibtest die Kopie aus dem Roundtrip in den anderen Programmen öffnen (liest jedes Programm die von
   TagStudioSX geschriebenen Felder?) – Ergebnis im Issue abhaken.
4. Nur die **JSON-Berichte** kommen ins Repo (`docs/messreihe/`), **keine Audiodateien**.
5. Tabelle: `python tools/formatcheck.py --table docs/messreihe/*.json` → hier einfügen.

Der Bericht enthält je WAV/AIFF zusätzlich den Abschnitt `chunk`: Container (RIFF/RF64/AIFF/AIFC), Tag-Chunk und
ID3-Version, **alle** INFO-Einträge bzw. AIFF-Textchunks (auch neben einem ID3-Chunk), weitere Chunks (z. B. `bext`,
`cue `, `iXML`, `LIST/adtl`) und den SHA-256 der Audiodaten.

**Ergebnis:** _(wird nach den Testdateien des Users nachgetragen)_

| Programm | Datei | Format | Tag-Chunk | ID3 | INFO / Text | Serato-Felder | weitere Chunks | Schreibtest |
|---|---|---|---|---|---|---|---|---|
| – | – | – | – | – | – | – | – | – |

**Folgerungen** (offen bis zum Ergebnis): ID3-Version beim Schreiben, Chunk-Name, INFO mitpflegen ja/nein,
Bewertung (POPM) und Serato-Anzeige in FLAC/M4A (eigenes Issue in 5.1.0).

## 3. Grundlage: Zwischenschicht (#262)

1. **Eine Schnittstelle für alle Dateien:** lesen, Felder (`items`), Text lesen/setzen, Cover, Bewertung, Audio-Länge,
   speichern, Prüfsumme der Audiodaten. `MP3File` wird eine Umsetzung davon; je Format eine weitere Klasse.
2. **TagStudioSX-Feldschlüssel bleiben die gemeinsame Sprache** (ID3-Namen). Je Format eine Übersetzungstabelle:

   | TagStudioSX | FLAC/OGG (Vorbis) | M4A (MP4) |
   |---|---|---|
   | `TIT2` Titel | `TITLE` | `©nam` |
   | `TPE1` Künstler | `ARTIST` | `©ART` |
   | `TALB` Album | `ALBUM` | `©alb` |
   | `TBPM` BPM | `BPM` | `tmpo` (ganzzahlig) bzw. `----:…:BPM` |
   | `TKEY` Tonart | `INITIALKEY` | `----:com.apple.iTunes:initialkey` |
   | `TSRC` ISRC | `ISRC` | `----:com.apple.iTunes:ISRC` |
   | `TPUB` Label | `LABEL` bzw. `ORGANIZATION` | `----:com.apple.iTunes:LABEL` |
   | `TXXX:<NAME>` | `<NAME>` | `----:com.apple.iTunes:<NAME>` |
   | `APIC` Cover | `PICTURE`-Block | `covr` |
   | `POPM` Bewertung | `RATING` (Konvention je Programm) | `----:…:RATING` |
   | `GEOB:Serato …` | `SERATO_…` (Base64) | `----:com.serato.dj:…` |

   Die genauen Namen je Programm (z. B. `INITIALKEY` vs. `KEY`) werden mit den Testdateien festgelegt. Felder ohne
   Entsprechung werden angezeigt, aber nicht geschrieben (Hinweis in der Vorschau).
3. **Überall umstellen:** Einlesen (Dateiendungen), Listen-Cache, Snapshots/Sicherungen (Format im Journal), Vergleich
   (nur gleiche Felder vergleichbar), Herkunft (Muster auch für Vorbis/MP4-Namen), Player/Wellenform (FFmpeg/Browser
   können alle Formate abspielen – AIFF/ALAC im Browser prüfen), Plugins (jedes Plugin nennt, welche Formate es kann).
4. **Einstellung:** welche Formate in Tagger und Bibliothek aufgenommen werden (Standard: alle lesbaren).

## 4. Grundsätze

- **Audiodaten nie verändern:** jedes Schreiben atomar über eine temporäre Datei, danach Prüfsumme der Audiodaten
  vergleichen; Sicherung wie bei MP3.
- **Erst lesen, dann schreiben:** je Format zuerst nur Lesen freigeben, Schreiben erst nach dem Test mit den
  DJ-Programmen.
- **Serato-Daten** (Cues, Beatgrid, Wellenform) je Format in deren Ablage (`serato.py` erweitern) – nie verlieren.
- **Keine neuen Pflicht-Abhängigkeiten:** wie heute möglichst nur Standardbibliothek; falls nötig (M4A), eine
  Bibliothek mit verträglicher Lizenz (z. B. mutagen, GPL-2.0 → Lizenzfrage vorher klären) – Entscheid offen.

## 5. Reihenfolge (Vorschlag)

> **Umgesetzt 05.11.2026 (Auftrag User 00:54):** #262 Grundlage (`mapfile.MappedFile`, `audioformats`, Einstellung
> `tag_formats`, Spalte „Format“), #264 FLAC, #265 M4A, #266 OGG/Opus (nur lesen), #453 `tools/formatcheck.py`.
> Offen: Bewertung (POPM ↔ `RATING`/`FMPS_RATING`/MP4) und Serato-Auswertung in FLAC/M4A – nach der Messreihe.

> **Plan 04.11.2026 (nach 4.16.0 WAV/AIFF):** Zuordnung `formatmap.py` (Hilfe › ID3-Felder, #452) → #453 Messreihe
> FLAC/M4A/OGG → #262 gemeinsame Basis + Einstellung „Formate in Tagger und Vergleich“ → #264 FLAC → #266 OGG (zuerst
> nur lesen) → #265 M4A (AAC/ALAC) → #454 Player (ALAC über FFmpeg) → #456 Konverter erweitern. Entscheid #455 rohes AAC
> (Vorschlag: nur lesen, Konverter → M4A ohne Neukodierung). #449 Plugins-Formatangabe parallel.

1. **Stufe 1:** #262 Zwischenschicht + #156 WAV + #263 AIFF (beide ID3 → wenig Neues).
2. **Stufe 2:** #264 FLAC.
3. **Stufe 3:** #265 M4A.
4. **Stufe 4:** #266 OGG/Opus, eventuell nur Lesen.

## 5b. Serato-Daten in FLAC/OGG/M4A lesen (#473 Teil 1, 5.1.0)

- FLAC/OGG: Vorbis-Kommentare `SERATO_MARKERS_V2`, `SERATO_BEATGRID`, `SERATO_OVERVIEW`, `SERATO_AUTOGAIN`,
  `SERATO_ANALYSIS` …; M4A: freie Atome `----:com.serato.dj:markersv2`, `beatgrid`, `overview`, `autgain`,
  `analysisVersion`. Wert = Base64 (mit Zeilenumbrüchen) einer Hülle wie beim GEOB-Feld: `application/octet-stream`
  \0 Dateiname \0 Name „Serato …“ \0 Daten (Quelle: Projekte serato-tags/triseratops von Jan Holthuis). Fehlt die
  Hülle, gilt der Name aus der Tabelle.
- `serato.blobs_of(f)` liefert für alle Formate (Name, Daten); `serato.of_file`, `cues.read`, Player-Wellenform und
  Beatgrid-Status nutzen es. Tagger › „Weitere Felder“ zeigt schreibgeschützte Zeilen `SERATO:<Name>`.
- **Nur lesen:** die Felder bleiben byte-genau in der Datei (Vorbis/MP4-Schicht übernimmt sie unverändert).
- **ZU PRÜFEN** mit echten Dateien aus Serato (Messreihe #446/#453): Hülle, Feldnamen, Base64-Eigenheiten (letztes
  Byte laut triseratops zufällig).
- Teil 2 (Bewertung POPM ↔ FLAC/M4A) erst nach der Messreihe.

## 5a. Gleicher Titel in mehreren Formaten (#450, 5.1.0)

- **Erkennen** (`formatpairs.py`): verschiedene Formate und gleiche ISRC – ohne ISRC gleiche Künstler + Titel
  (normalisiert) und Länge ± 3 s. Zwei Dateien im selben Format sind Doppel, keine Fassungen.
- **Tagger:** Hinweis „+WAV“ (bzw. „+MP3“ …) beim Dateinamen, Filter „In mehreren Formaten“ (`tag_field_filter("@versions")`,
  Chip „mehrfach / einfach“), Rechtsklick › „Tags auf andere Fassung übertragen → WAV: …“ mit Vorschau je Feld.
- **Übertragen:** nur im Speicher (Rückgängig, Speichern wie immer), nie Felder im Ziel löschen. Nie übertragen werden
  an Audio bzw. Datei gebundene Felder (`formatpairs.BOUND`: GEOB/Serato, PRIV, TLEN, Beatgrid, Lautheit/ReplayGain,
  Aufnahme-/Bearbeitungszeit, Encoder). Felder, die das Ziel-Format nicht speichern kann (z. B. POPM in FLAC/M4A bis #473),
  zeigt die Vorschau als „geht verloren“ (Probelauf der Format-Schicht ohne Schreiben). Nur-lesen-Formate (OGG, AAC)
  sind kein Ziel.
- **Vergleich:** Im Modus „Dateiname“ werden übrig gebliebene Titel mit gleichem Namen, aber anderer Endung gepaart
  (`a.mp3` ↔ `a.wav`, nur eindeutige Fälle).

## 6. Offen

- Sollen diese Formate in die Bibliothek (nicht nur Stems/Vorbereiten)? (Frage aus KONZEPT-WAV)
- Testdateien je Format aus den DJ-Programmen (vom User) → Tabelle in Abschnitt 2 nachtragen.
- Eigene Umsetzung je Format oder Bibliothek (Lizenz, z. B. mutagen GPL-2.0).
- Formatwandlung (z. B. WAV → AIFF/FLAC) ist **nicht** Teil dieses Konzepts.
