# Projektstart – TagStudioSX

Stand: 2026-12-06 · Status: **OFFEN** – Grundgerüst erst nach Bestätigung durch Projektverantwortliche:r

Steckbrief aus der Start-Checkliste (`start.py --ziel …` im GitHub-Blueprint). Er ist die Grundlage für das Grundgerüst
und für die Konfiguration in `.github/blueprint.toml`. Änderungen hier festhalten und `start.py` erneut ausführen.

## Ziel

Werkzeugkasten für die Musikbibliothek von DJs: entdecken, einkaufen, taggen, vergleichen und Sets planen – als Desktop-App für Windows und macOS.

**Nichtziele:**

- keine Live-DJ-Mixing-Software
- keine vollwertige DAW
- kein automatischer Kauf
- keine Datenmigration ohne Rückfall

## Datenschutz

- Zielgruppe: Privatpersonen
- Anwendbares Recht: DSG
- Daten: Personendaten · Schutzbedarf: **intern**

Die Zuordnung ist eine Arbeitshilfe, keine Rechtsberatung; bei öffentlichen Organen die zuständige
Datenschutzstelle einbeziehen (z. B. Vorabkontrolle bzw. Datenschutz-Folgenabschätzung).

## Antworten

| Frage | Antwort |
|---|---|
| Wie heisst das Projekt (voller Name)? | TagStudioSX |
| Was soll das Projekt leisten, und für wen? (ein bis zwei Sätze) | Werkzeugkasten für die Musikbibliothek von DJs: entdecken, einkaufen, taggen, vergleichen und Sets planen – als Desktop-App für Windows und macOS. |
| Was gehört ausdrücklich nicht dazu (Nichtziele)? | keine Live-DJ-Mixing-Software, keine vollwertige DAW, kein automatischer Kauf, keine Datenmigration ohne Rückfall |
| Welcher Kurzname soll in den Release-Titeln stehen? | TagStudioSX |
| Ist es eine Web-Anwendung, eine Desktop-Anwendung oder beides? | desktop |
| Wer nutzt die Anwendung? | Privatpersonen |
| Ist das Repository neu oder gibt es es schon? | bestehend |
| Wer gibt Issues und Releases frei (Rolle genügt)? | Projektverantwortliche:r |
| Arbeitest du allein oder im Team? | allein |
| Ist das Repository öffentlich oder privat? | öffentlich |
| Unter welcher Lizenz steht der Code? | GPL-3.0-or-later |
| Auf wen lautet die Lizenz? | Markus Keller |
| Über welches Konto kann man das Projekt mit GitHub Sponsors unterstützen? | MarkusKeller8200 |
| Und über welchen Namen bei Ko-fi? | markussxch |
| In welchen Programmiersprachen wird entwickelt? | Python, JavaScript / TypeScript |
| Welcher Grundsatz gilt für Abhängigkeiten? | nur Standardbibliothek |
| Für welche Betriebssysteme? | Windows, macOS |
| Wie kommt die Anwendung zu den Nutzer:innen? | Installer (GitHub-Releases) |
| Welches Framework bzw. welche Grundlage? | Python-Standardbibliothek mit lokaler Web-Oberfläche (HTML/CSS/JS, optional pywebview); Tk-Oberfläche als Rückfall |
| Welche Daten verarbeitet die Anwendung? | Personendaten |
| Welcher Schutzbedarf gilt für die Daten (Klassifizierung)? | intern |
| Welche Anmeldungen und Zugänge braucht es? | externe Dienste (API) |
| Welche Topics (Schlagwörter) kommen zu «About»? Mindestens drei. | beatport, camelot, dj, dj-tools, id3, id3-tags, macos, mp3, music-library, python, tagger, windows |
| Welche Website steht bei «About»? | https://markuskeller8200.github.io/markussxch-tagstudio/ |
| In welchen Sprachen wird die Oberfläche ausgeliefert? | de-CH, en, gsw |
| Gibt es Plugins oder Module mit eigener Version? | ja |
| Mit welchem Befehl laufen alle Prüfungen? | python -m unittest discover -s tests -v |
| In welcher Datei steht die Versionsnummer? | version.py |
| Mit welcher Version startet das Projekt? | 5.0.0 |
| Mit welchen KI-Agenten wird gearbeitet? | Claude |
| Wie heisst der erste Meilenstein? | 5.1.0 |
| Übergabe und Projektstand auch als Kopie im Claude-Projekt führen? | nein |
| Welche ersten Funktionen gehören in diesen Meilenstein? | – |

## Grundgerüst

Vorschlag für Aufbau, Ordner und erste Dateien – wird vor dem Anlegen mit Projektverantwortliche:r
abgestimmt (Status je Punkt: BESCHLOSSEN, EMPFOHLEN, OFFEN, ZU PRÜFEN):

| Punkt | Vorschlag | Status |
|---|---|---|
| Technik | Python, JavaScript / TypeScript · Python-Standardbibliothek mit lokaler Web-Oberfläche (HTML/CSS/JS, optional pywebview); Tk-Oberfläche als Rückfall | OFFEN |
| Ordner | Quellcode, `tests/`, `docs/` | OFFEN |
| Prüfungen | `python -m unittest discover -s tests -v` (Workflow «pruefungen») | OFFEN |
| Version | `version.py` mit 5.0.0 | OFFEN |
| Auslieferung | Installer (GitHub-Releases) – Workflow «installer» lädt Artefakte «installer-*» hoch | OFFEN |

## Erster Meilenstein: 5.1.0

- (noch keine)

Diese Punkte werden nach Bestätigung als Issues mit Testliste angelegt (vom Blueprint aus:
`python3 .github/blueprint/apply.py --ziel ../projekt --funktionen-anlegen`; bereits vorhandene Titel werden übersprungen).
