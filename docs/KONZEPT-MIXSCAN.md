# Konzept: Mix analysieren – Titel in DJ-Mixes erkennen (#261) und MixID (#218)

Stand: 2026-10-27 (Meilenstein #30 „4.13.0“) · Status: **Phase 3 umgesetzt (#387, Plugin 1.0)** – Prototyp nach Messung 7 (11/13 = 85 % ≥ 80 %, M6) fertiggestellt und eingebaut (Abschnitt 11).

> Was es schon gibt und was geplant ist, ist je Abschnitt markiert. Umgesetzt wird erst nach Freigabe der Entscheide in
> Abschnitt 8. Grundsatz aus #260 (Entscheid User 24.10.2026): **nur lokale Ausführung**, kein eigener Server.

## 1. Ziel

Aus einer **eigenen Mix-Datei** (Aufnahme eines DJ-Sets, eigener Mix, Radiosendung) eine **Tracklist mit Startzeiten**
gewinnen: welche Titel der eigenen Bibliothek laufen wann, mit welcher Tempo-Abweichung und wie sicher. Ergebnis als
Playlist (verknüpfte Dateien), CUE-Datei, Text (Format wie 1001Tracklists) oder Wunschliste (#186) für Lücken.

**Nichtziele:** keine Erkennung fremder Titel über einen Online-Dienst ohne ausdrückliche Wahl (siehe M3), kein
Herunterladen von YouTube/SoundCloud/Mixcloud, kein Mixen, kein eigener Server.

## 2. Ausgangslage (umgesetzt)

- **AcoustID/Chromaprint** (Plugin `acoustid`) erkennt ganze Titel ohne Tempoänderung – für Mixe ungeeignet.
- **SonoVault Identify** (#257, Plugin `sonovault`) erkennt einen Ausschnitt online, kostenpflichtig, lädt Audio hoch.
- **Analyse-Plugins mit eigener Umgebung** (Stems, Tonart/OpenKeyScan): `plugin.json › env` + `worker.py`, Installation
  über die Plugin-Seite – das neue Plugin folgt diesem Muster; am Installer (`packaging/`) ändert sich nichts.
- **Playlists** kennen Einträge ohne Datei, Import aus Text (#279) und Einkaufsliste; **Ideen** (#186) Wunschlisten.
- **MixID** (#218): keine öffentliche API bekannt (geprüft 16.10. und 27.10.2026); Anfrage an Rekordcloud als Entwurf im
  Issue, **noch nicht gesendet**.

## 3. Verfahren (Audio-Fingerabdruck)

Shazam-artig: im Spektrogramm die markanten Spitzen (Frequenz, Zeit) finden, Paare/Gruppen davon zu Schlüsseln
(„Hashes“) verdichten und im Index ablegen; ein Ausschnitt des Mixes wird gleich zerlegt und gegen den Index gezählt.
Ein Treffer = viele Schlüssel desselben Titels mit gleichem zeitlichen Versatz.

**Problem im Mix:** DJs ändern das Tempo (typisch ±0–8 %), meist **mit Keylock** (Tonhöhe bleibt, nur die Zeit wird
gedehnt), seltener ohne (Tempo und Tonhöhe ändern sich gemeinsam, wie bei Vinyl). Dazu Übergänge (zwei Titel
gleichzeitig), EQ, Effekte. Klassische Landmark-Verfahren (audfprint, dejavu) verkraften nur ~±5 %.

| Kandidat | Robust gegen Tempo/Tonhöhe | Lizenz | Bewertung |
|---|---|---|---|
| **A – eigene Umsetzung, Index einfach, Abfrage gerastert** | ja, durch Abfrage in Stufen (z. B. −10 … +10 % in 1-%-Schritten; mit Keylock nur die Zeitachse, ohne zusätzlich die Frequenz skaliert) | eigener Code (GPL wie TagStudioSX) | **empfohlen**: kleiner Index, Python/NumPy, volle Kontrolle; Abfrage kostet je Stufe Zeit |
| B – eigene Umsetzung „Quad“ (Sonnleitner & Widmer 2016) | ja, Schlüssel sind von Haus aus skalierungsfest | eigener Code nach Veröffentlichung | Ausweichweg, falls A im Prototyp nicht reicht; aufwändiger |
| C – Panako (Joren Six) als getrenntes Werkzeug | ja, dafür gebaut | **AGPL-3.0**, Java 11 + LMDB | nur als vom Benutzer separat installiertes Programm; schwere Abhängigkeit |
| audfprint / dejavu | nein (≈±5 %) | MIT | zu wenig tempo-robust |
| qfp (Python, Quad) | ja | Lizenz unklar, seit 2022 unverändert, Python < 3.11 | nicht verwenden |

**Patente:** Das Shazam-Patent zur tempo-/tonhöhenfesten Zuordnung (US 7 627 477) ist laut Google Patents abgelaufen
(voraussichtlich 31.03.2025). Das ist keine Rechtsberatung; vor einer Veröffentlichung nochmals prüfen (ZU PRÜFEN).

## 4. Bausteine (geplant)

### 4.1 Plugin „Mix analysieren“ (`plugins/mixscan`, Kategorie Audio)

- Eigene Umgebung wie Tonart: `numpy`, `scipy`, `av` (Dekodieren aller FFmpeg-Formate). Kein PyTorch, klein (~100 MB).
- `worker.py` rechnet in der Umgebung (Index aufbauen, Mix abfragen); `plugin.py` stellt Aktionen und Fortschritt bereit.

### 4.2 Index der eigenen Bibliothek

- ~~SQLite~~ **umgesetzt:** `Plugin-Daten/mixscan/index` – `titel.json` (Pfad → Nr., Grösse, Änderungszeit, Dauer,
  Schlüsselzahl), je Titel `parts/<nr>.npz` und daraus zusammengesetzt `index.npz` (sortierte NumPy-Felder). Nur
  Verweise auf die Dateien, keine Audiokopien. Gemessen: ≈ 0,4 MB je Titel.
- Quelle: alle aktiven Bibliotheken (`folders.libraries()`); nur neue/geänderte Dateien werden nachgeführt,
  verschwundene entfernt.
- Aufbau im Hintergrund (abbrechbar, fortsetzbar). Grobe Erwartung je 10 000 Titel: einige hundert MB, einige Stunden
  beim ersten Mal (im Prototyp messen, M6).

### 4.3 Mix analysieren

- Eingabe: lokale Datei (MP3, WAV, FLAC, M4A/AAC, AIFF, OGG – alles, was FFmpeg liest). Kein Herunterladen aus dem Netz.
- Fenster von 10–15 s alle 5 s, je Fenster Abfrage in Tempo-Stufen; Treffer über die Zeit glätten → Abschnitte
  „Titel X von 12:30 bis 16:10, +3,2 %, Sicherheit 94 %“; zu kurze oder schwache Treffer → „unbekannt“.
- Übergänge: zwei Titel dürfen sich überlappen (Ein- und Ausblenden).

### 4.4 Ergebnis (Seite bzw. Dialog „Mix analysieren“)

- Liste mit Startzeit, Titel (verknüpft), Tempo-Abweichung, Sicherheit; Vorhören an der Stelle im Mix und im Titel;
  Treffer korrigieren (anderen Titel wählen) oder verwerfen; Lücken mit Notiz („ID – ID“).
- Speichern als **Playlist** (Ordner „Mixe“, Startzeit als Notiz je Eintrag), **CUE-Datei** neben dem Mix,
  **Text** (`[00:00] Künstler - Titel`), Lücken optional als Einträge einer **Wunschliste** (#186).
- Ergebnisse je Mix im Benutzerordner (umgesetzt: `~/TagStudio/Mixe/mx_<id>.json`, je Profil), erneut öffnen ohne
  neue Analyse.

### 4.5 Unbekannte Abschnitte (optional, siehe M3)

- Nur auf Klick je Abschnitt: kurzer Ausschnitt an **SonoVault Identify** (#257, kostenpflichtig, lädt Audio hoch, mit
  dem bestehenden Kosten- und Datenschutzhinweis). Standard: aus.

## 5. MixID (#218)

- Ohne offizielle API keine Integration (kein Scraping, keine undokumentierten Endpunkte).
- Nächster Schritt liegt beim User: Anfrage aus #218 an Rekordcloud senden (oder nicht). Bis zur Antwort bleibt #218
  vorgemerkt und gehört **nicht** in ein Release.
- Mit API wären möglich: Tracklist eines veröffentlichten Sets importieren (wie #180), „gespielt in N Sets“,
  Vorschläge aus Sets gefolgter DJs in „Entdecken“.

## 6. Rechte, Datenschutz, Nutzungsbedingungen

- Alles läuft lokal; Index und Ergebnisse bleiben im Benutzerordner; keine Daten an Dritte (ausser M3 auf Klick).
- Nur eigene Dateien bzw. Aufnahmen, die man verwenden darf; keine Download-Funktion für Streaming-Plattformen.
- Drittkomponenten (NumPy BSD, SciPy BSD, PyAV BSD/FFmpeg LGPL) in `docs/third-party.json`.

## 7. Tests (geplant)

Unit: Schlüssel bilden, Index nachführen (neu/geändert/gelöscht), Abfrage mit synthetisch gedehnten Ausschnitten
(±8 % mit und ohne Tonhöhe), Glättung zu Abschnitten, Export CUE/Text/Playlist. Oberfläche: Dialog/Seite, Index-Status,
Ergebnis speichern. Prototyp-Messung mit echter Musik beim User (M6).

## 8. Entscheide (User 27.10.2026, 03:45)

| Nr. | Frage | Entscheid |
|---|---|---|
| M1 | Verfahren | **A** – eigene Umsetzung, Abfrage in Tempo-Stufen; B (Quad) nur, falls der Prototyp nicht reicht |
| M2 | Welche Titel werden erkannt? | nur Titel der **eigenen Bibliothek** (alle aktiven Bibliotheken) |
| M3 | Unbekannte Abschnitte | vorerst „unbekannt“ lassen; SonoVault Identify je Abschnitt auf Klick als Option später |
| M4 | Eingabe | nur **lokale Dateien** – in der Rückfrage nicht angekreuzt; umgesetzt wie vorgeschlagen (Auftrag „fertigstellen“ 27.10.2026, 15:21), kein Herunterladen |
| M5 | Index aufbauen | von Hand starten, danach automatisch für neue Titel (nach „Vorbereiten“ und beim Start im Hintergrund) |
| M6 | Prototyp zuerst | ja: Messwerkzeug, das du mit ~200 Titeln und einem eigenen Mix mit bekannter Tracklist laufen lässt; weiter erst bei ≥ 80 % erkannten Titeln |
| M7 | Ergebnis und Ort | Plugin-Aktion „Mix analysieren …“ (Playlists und Plugin-Seite) mit Ergebnisfenster; speichern als Playlist (Ordner „Mixe“), CUE, Text |
| M8 | MixID (#218) | Anfrage an Rekordcloud senden (durch den User); #218 bis zur Antwort aus 4.13.0 genommen (Sammlung „Funktionen“) |

## 9. Phasen

1. **Konzept** (dieses Dokument) – M1–M8.
2. **Prototyp** (M6): Plugin mit Index + Analyse ohne Oberfläche, Messbericht (Trefferquote, Speicher, Zeit).
3. **Plugin** mit Ergebnisfenster, Export, automatischem Nachführen – **umgesetzt (#387, Abschnitt 11)**.
4. Optional: SonoVault für Lücken (M3), MixID (M8, nur mit API).

## 10. Prototyp (umgesetzt, 4.13.0)

- Plugin `plugins/mixscan` 0.1: `fp.py` (Verfahren A), `worker.py` (Umgebung), `plugin.py` (Aktionen
  „Bibliothek indexieren (Test) …“ und „Mix analysieren (Test) …“, Messbericht in `Plugin-Daten/mixscan/berichte`).
- Parameter: 11 025 Hz mono, FFT 1024 / Sprung 256 (23 ms), ≤ 18 Spitzen je Sekunde, 6 Partner je Anker, Schlüssel
  `f1 | f2−f1 | dt` (32 Bit). Abfrage in 21 Tempo-Stufen (0,90–1,10) mit Keylock und 20 ohne; Werte nahe an der
  Rundungsgrenze fragen beide Nachbarn ab. Auswertung je 5-s-Block; Glättung über 5 Blöcke nur bei passendem Versatz
  (je Block die 3 besten Versätze – Musik wiederholt sich); Schwelle 70 Treffer, Abstand 1,4 zum Zweiten;
  Abschnitte desselben Titels mit ≤ 20 s Unterbrechung zusammengefasst; Sicherheit < 60 % = „unsicher“.
- **Synthetische Messung** (40 erzeugte Titel, Mix 3:18 min, 6 Titel, Tempo −6 … +8 %, 2 ohne Keylock, Rauschen und EQ,
  MP3): 6/6 erkannt, Tempo auf ±1 % genau; Mix aus 4 unbekannten Titeln: nichts mit ≥ 60 % gemeldet. Abfrage ≈ 1 s je
  Minute Mix. Index ≈ 100 Schlüssel/s ≈ 1,2 MB je Minute Audio (≈ 440 MB je 1000 Titel à 6 min) – im echten Test messen;
  falls zu gross: Dichte senken oder Index stückweise (Speicherabbild) laden.
- Startzeiten auf 5 s genau (Blockraster); im Übergang zählt noch der alte Titel. Verfeinerung in Phase 3.
- Test: `tests/test_mixscan.py`, Workflow „Mix-Analyse-Test“ (Windows, macOS; synthetische Titel, keine echte Musik).

### 10.1 Messungen mit echter Musik (User, 27.10.2026)

| Nr. | Plugin | Mix / Index | Ergebnis | Folge |
|---|---|---|---|---|
| 1 | 0.1 | Purified 531, Mix im indexierten Ordner | Mix erkennt sich selbst | 0.2: Mix-Datei wird ausgeschlossen |
| 2–3 | 0.2 | 531 / 530 (YouTube), wenige Titel | Titel nicht im Index → nichts erkannt | 0.3: „knapp verpasst“-Liste, Selbsttest |
| 4 | 0.4 | 531, 1610 Titel (≈ 658 MB) | Titel zerstückelt, andere Fassung als Treffer, kurze Fehltreffer ohne Keylock | 0.5: Zusammenfassen, Fassungsvergleich, Abschlag |
| 5 | 0.5 | 520 | „NTO (FR)“, „Remix, Extended“ nicht zugeordnet | 0.6 Abgleich toleranter; 0.7 Version im Bericht |
| 6 | 0.8 | 520 | Titelanfang 23–64 s vor Tracklist-Zeit (Median 48 s, DJ-Intro 16/32 Takte); Evenfall (+2,5 %) fehlt | 0.9: Konsistenz über den Titelanfang; „feat.“-Fehler behoben |
| 7 | 0.9 | 520 | 10/13 sicher, Evenfall mit 58 % gefunden, aber als „nicht erkannt“ gezählt; Zeiten 10/10 im Übergang | 0.10: unsichere Abschnitte zählen, wenn sie zur Tracklist passen („erkannt (unsicher)“) – 11/13 |

Die zwei übrigen Titel („More Than I Should Know“, „DJ Paulus – Mirage“) liegen nach dem Bericht nicht im Index.

## 11. Fertigstellung (#387, Plugin 1.0, 27.10.2026)

Auftrag User 15:21: „finalisieren (entfernen von Prototyp) und einbauen an den entsprechenden Stellen“.

- **Plugin** `mixscan` 1.0 (`min_app` 4.13.0): Aktionen „Mix analysieren …“ (Dateiauswahl, Tempo ohne Keylock,
  optionale Tracklist), „Bibliothek indexieren …“ (Hintergrund), „Frühere Analysen …“, „Einstellungen …“,
  „Selbsttest …“; Prototyp-Aktionen „(Test)“ und Index-Grenze entfallen. Der Bericht bleibt als Datei („Bericht zeigen“).
- **Ergebnis** (`mixresult.py`, `session_mixes.py`, `web/mixes.js`): Das Plugin gibt `mix_result` zurück, TagStudioSX
  legt es in `~/TagStudio/Mixe` ab und öffnet das Ergebnisfenster. **Zeit je Titel = Mitte des Übergangs** zwischen
  berechnetem Titelanfang und „erkannt ab“ (Messung 7: Median 17 s neben der Tracklist statt 48 s beim Titelanfang),
  von Hand änderbar. Vorhören (Mix bzw. Titel an derselben Stelle, über den lokalen Medien-Server – nur Dateien des
  Ergebnisses), Treffer verwerfen/zurückholen, Lücken ≥ 60 s als „ID – ID“.
- **Ausgabe:** Playlist im Ordner „Mixe“ (Art `import`, Quelle `mixscan`, Notiz „12:30 · +2.0 % · 94 %“ je Eintrag –
  sprachneutral, in Playlists hinter dem Titel sichtbar); erneut speichern führt dieselbe Playlist nach. CUE-Datei
  (Vorschlag neben dem Mix; anderswo mit vollem Pfad unter FILE; nie ungefragt ersetzen). Text
  `[mm:ss] Künstler - Titel` (kopieren/speichern). Mit Tracklist: fehlende Titel als Ideen (#186).
- **Einbau:** Playlists › Importieren ▾ „Aus Mix erkennen (Mix analysieren) …“ (wenn das Plugin bereit ist) und
  „Frühere Mix-Analysen (n) …“; Plugin-Karte (Mehr …).
- **Index automatisch nachführen (M5):** Ereignisse an das Plugin – `files_added` (nach „Vorbereiten“) und
  `files_moved` landen in einer Warteliste (`index/warteliste.json`) und werden als versteckte Hintergrund-Aktion
  `index_add` abgearbeitet (nur hinzufügen bzw. umbenennen, nichts entfernen); neues Ereignis `app_started` (rund 20 s
  nach dem Start, einmal je Sitzung) reiht „Bibliothek indexieren“ mit den zuletzt gewählten Ordnern ein. Beides erst,
  wenn einmal von Hand indexiert wurde; abschaltbar unter „Einstellungen …“ (Standard ein). Verschieben gilt immer.
- **Plugin-Rahmen:** Optionstyp `file` (`kind: "audio"`), `"direct": true`, `"where": "hidden"`, `ctx.queue_job()`,
  Ereignis `app_started`, Ergebnis `mix_result` (PLUGINS.md).
- **Hintergrund (#389, Plugin 1.1, Wunsch User 22:39):** Häkchen „Im Hintergrund analysieren“ (`"background":
  "option"`); der Auftrag trägt den Namen der Mix-Datei (`job_name`), das Ergebnis hängt am Auftrag (`mix_open`) –
  Rückfrage „Ergebnis öffnen?“, sobald kein anderer Dialog offen ist, und Knopf in der Auftragsliste.
- **Seite „Mixe“ (#390, Auftrag User 28.10.2026 19:28 „weiteren Menüpunkt erstellen“):** Modul `mixes` in der
  Seitenleiste nach „Playlists“ (`session_setup.MODULES`, `#moduleMixes`), Liste der Analysen links, Ergebnis rechts
  statt Dialog; `mixOpen(id)` führt auf die Seite (Playlists › Importieren, Plugin „Frühere Analysen …“, Auftrag fertig);
  `mix_list` liefert den Stand des Plugins; Vorhören endet beim Seitenwechsel.
- **Offen / später:** Speicherbedarf des Index (≈ 0,4 MB je Titel; für sehr grosse Bibliotheken Index stückweise bzw.
  als Speicherabbild laden), Treffer durch anderen Titel ersetzen, Unbekanntes über SonoVault (M3, Phase 4).

## 12. „MixID light“ – Lücken online erkennen (#393, 28.10.2026)

Auftrag User 23:36 („MixID Light anlegen und gleich umsetzen in 4.13“). Eigene grosse Datenbank wie MixID ist nicht
sinnvoll (fremde Musik, Server, Rechte; mit SonoVault-Daten nach §4/§25 verboten) – stattdessen werden nur die Lücken
der lokalen Erkennung über einen Dienst gefüllt.

- **Entscheide (vom User bestätigt 28.10.2026, 23:52):** ML1 SonoVault-Audioerkennung, Rahmen offen für weitere
  Plugins; ML2 Ausschnitt 30 s (30/45/60), einer je angefangene 3 Minuten Lücke, mittig, 15 s Abstand zu den Rändern;
  ML3 höchstens 10 Ausschnitte je Lauf (5/10/20/50), reihum über die Lücken; ML4 Ideen nur auf Klick; ML5 Aufbewahrung
  nach den Bedingungen des Dienstes.
- **Rahmen:** Plugin-Funktionen `identify_clip(ctx, path, start, seconds)` und `identify_clip_info(ctx)`;
  `Manager.recognizers()` / `Manager.recognize()`.
- **Logik** (`mixresult.py`): `gaps`, `plan_clips` (lässt geprüfte Stellen `probed` aus), `add_online` (unter 30 %
  verworfen, unter 60 % „unsicher“, gleiche Treffer nebeneinander zusammengefasst), `purge_online` (Tage je Dienst),
  `online_text`. Zeilen mit `online: {pid, name, fetched}` haben keine Datei; Playlist-Eintrag mit Quelle des Dienstes.
- **Sitzung** (`session_mixes.py`): `mix_gaps_info`, `mix_gaps_plan` (Kostenvorschau), `start_mix_gaps` (Vorgang mit
  Abbrechen; Treffer werden am Ende in das frisch geladene Ergebnis übernommen), `mix_online_to_ideas`; `mix_get`
  entfernt abgelaufene Online-Treffer.
- **Oberfläche** (`web/mixes.js`): Knopf „Lücken online erkennen (n) …“, „Erkennen …“ je Lücke, Fenster mit Dienst,
  Länge, Höchstzahl, Kosten und Bestätigung; Kennzeichen „online · SonoVault“, Hinweis „nicht veröffentlichen“.

## 12a. Unsichere Online-Treffer nachprüfen (#397, 5.1.0)

- Zeilen „online“ mit `conf < SURE` (60 %) und ohne Entscheid (`needs_verify`) bekommen „Nachprüfen …“.
- Zweiter Ausschnitt (`plan_verify`): in derselben Lücke zwischen den Nachbarzeilen (± `CLIP_EDGE`), `VERIFY_GAP` = 10 s
  hinter dem ersten, sonst davor bzw. weiter weg; nie überlappend mit `res["probed"]`; kein Platz → Hinweis.
- Ergebnis (`apply_verify`): gleicher Titel (`_same`) → `verified: ok`, Sicherheit mindestens SURE, Bereich erweitert;
  anderer Titel → `verified: diff` + `alt` (beide sichtbar, Auswahl `pick_alt` → `picked`); kein Treffer → `none`.
- Session `mix_verify_plan` (Kostenvorschau, nichts hochgeladen), `start_mix_verify` (nur mit `confirm`),
  `mix_verify_pick`. Kosten wie #393 je Ausschnitt.

## 13. Erweiterungen #394–#396 (Plugin 1.3, 29.10.2026)

Vorschläge aus dem Chat 28.10. 23:54, Auftrag User 23:56 („60 Sekunden ist ein guter Wert, umsetzen“).

- **#394 Lücken aus der Tracklist:** Das Ergebnis speichert die Tracklist (`tracklist`, Text). `parse_tracklist`
  liest Zeitmarken (`[04:56]`, `1:02:10`, `106:00`, mit Nummer davor); `fill_from_tracklist` füllt Lücken mit
  Einträgen, deren Zeit in der Lücke oder höchstens **60 s** daneben liegt (`TL_TOL`, Entscheid User) und die noch nicht
  als Zeile vorkommen (auch nicht verworfen). Zeile `tl: True` ohne Datei, bis zum nächsten Eintrag bzw. Lückenende;
  Notiz „mm:ss · Tracklist“. Automatisch beim Speichern einer Analyse; nachträglich `mix_set_tracklist`.
- **#395 Verknüpfen:** `link_rows(res, LibIndex)` – sichere Treffer (`playlists.match_ref`) bekommen die Datei,
  `online`/`tl` entfallen, Herkunft in `linked`. Automatisch nach „Vorbereiten“ (`_mix_autolink`, nur die neuen
  Dateien), von Hand `start_mix_link` (ganze Bibliothek); gespeicherte Playlist wird nachgeführt.
- **#396 Ordner:** Aktion `analyse_folder` (Ordner, Unterordner, schon analysierte auslassen, Tempo ohne Keylock) stellt
  je Datei einen Auftrag `analyse` in die Warteschlange; `Context.queue_job(dedupe=False)`.

