---
name: github-ablauf
description: Abläufe auf GitHub für TagStudioSX – Issue anlegen, Meilensteine, Release vorbereiten, Repository-Einstellungen, Blueprint-Update und Abschluss eines Chats. Verwenden, bevor ein Issue, ein PR, eine Version oder eine Einstellung angefasst wird.
---

# GitHub-Ablauf

Die Leitplanken stehen in `AGENTS.md` und gelten immer. Hier stehen die Abläufe dazu; ausführlich in
`docs/GITHUB-ABLAUF.md`.

## Issue anlegen

- Eine Sache je Issue, auch Teilpunkte. Art per Label `fehler`, `verbesserung` oder `funktion`; dazu `triage`, bis
  Projektverantwortliche:r freigibt.
- Am Ende die Testliste «Zum Testen abhaken:» mit Kästchen `- [ ]`. Ein Issue mit offenen Kästchen öffnet der
  Workflow beim Schliessen wieder.
- Meilenstein: der laufende Release-Meilenstein, sonst ordnet der Workflow die Sammlung (Fehler, Verbesserungen,
  Funktionen) über das Label zu. Meilensteine per REST-API oder Kommentar `/milestone …` auf dem Admin-Issue
  (`.github/blueprint/MILESTONE-ADMIN.md`); kein eigenes Planungs-Issue je Meilenstein.
- Beim Start `_2 in Arbeit`, nach Push bzw. Deployment `_3 Beta-Test`. Commits und PRs mit `Refs #n`: Der Workflow
  `issue-status.yml` setzt beim Öffnen des PR `_1 bereit` → `_2 in Arbeit` und beim Merge `_2 in Arbeit` →
  `_3 Beta-Test`. Teil-PRs eines Vorhabens mit `Teil von #n` statt `Refs #n` (Label bleibt auf `_2 in Arbeit`).

## Release

1. Vorabversion zum Testen: `X.Y.Z-beta.N` (nur TEST). DEV-Versionen (`release.py dev-version`) nur auf DEV, nie in
   `version.py`.
2. Finale Version erst, wenn alle Issues im Release-Meilenstein geschlossen sind und keines mehr auf `_3 Beta-Test`
   steht; sonst legt `release.yml` kein Release an. Ein eigener Release-Workflow ruft dafür
   `release.py regel-pruefen` und `meilenstein-abschliessen` auf.
3. Im Chat ankündigen, was hineinkommt, und auf die Bestätigung von Projektverantwortliche:r warten.
4. `python3 .github/blueprint/release.py set X.Y.Z --commit` auf einem Branch, PR «Version X.Y.Z». Nach dem Merge legt `release.yml` Tag und
   Release an, schliesst den Meilenstein und legt den nächsten an – auch beim ersten Release.
5. Vor dem Release muss die CI auf `main` grün sein. Nach einzelnen Pushes nicht warten, sondern den letzten Lauf zu
   Beginn der nächsten Arbeit prüfen.

Die Anwendung zeigt die Stufe als Stempel hinter der Version (`release.py build-info --stufe …`); nur «stabil» ohne
Stempel.

## Repository-Einstellungen

- Merge-Optionen, Topics, Rulesets, Actions, Dependabot … nur in `.github/blueprint.toml` ändern, per PR. Nach dem
  Merge setzt sie der Workflow «Einstellungen anwenden» (Secret `BLUEPRINT_ADMIN_TOKEN` trägt Projektverantwortliche:r ein).
- Einstellungen ohne API: `python3 .github/blueprint/von_hand.py` listet sie mit Seite, Schalter und Sollwert. Ein
  Agent darf sie im eingebauten Browser setzen, **nur nach ausdrücklicher Zustimmung** von Projektverantwortliche:r im Chat;
  Bestätigungen (Passkey, Passwort) macht Projektverantwortliche:r selbst. Danach die Kennung in
  `[konformitaet] von_hand_erledigt` eintragen (per PR).

## Blueprint-Werkzeuge

Einrichten und Aktualisieren laufen vom Blueprint aus, nicht aus diesem Repository:

```sh
git clone https://github.com/MarkusKeller8200/my-github-blueprint ../my-github-blueprint
python3 ../my-github-blueprint/.github/blueprint/apply.py --ziel . --probelauf
```

`apply.py --ziel . --aktualisieren` übernimmt nur, was das Projekt braucht. Montags schlägt der Workflow «Blueprint
aktualisieren» neue Stände als PR vor.

## Branches

Branches werden nach dem Merge gelöscht (Einstellung «Automatically delete head branches» und Workflow
`branch-aufraeumen.yml`). Ohne Merge geschlossene PRs: Der Branch verschwindet nach 7 Tagen, sofern er keinen neuen Commit
hat; «Restore branch» im PR holt ihn zurück. Für einen Folge-PR einen neuen Branch anlegen.

## Abschluss eines Chats oder Threads

Ist alles erledigt, was im Chat bzw. Thread besprochen wurde: `docs/UEBERGABE.md` nachführen (Stand, offene Punkte
mit Issue und Status, Entscheide mit Datum; dazu `docs/PROJEKTSTAND.md`), per Commit bzw. PR mit `Refs #n`, danach
schliessen, sobald die Regeln T1–T5 erfüllt sind (unten).

### Abhakliste: Version abschliessen (Release-PR)

- [ ] M1 Alle Issues im Meilenstein geschlossen
- [ ] M2 Meilenstein heisst «Version – Kurztext zum Hauptfokus»
- [ ] M3 `docs/UEBERGABE.md` und `docs/PROJEKTSTAND.md` nachgeführt
- [ ] M4 CHANGELOG nachgeführt
- [ ] M5 Versionshinweise in Einfacher Sprache nachgeführt (in der Anwendung aufrufbar; ohne Anwendung: «In Kürze»)
- [ ] M6 MD-Dateien aus Chats unter `docs/plan/`, `docs/berichte/`, `docs/entscheide/`, `docs/pruefung/` abgelegt
- [ ] M7 Nachfolge-Meilenstein mit Kurztext angelegt
- [ ] M8 Offene Pull Requests gemergt, geschlossen oder auf den Nachfolge-Meilenstein gesetzt
- [ ] M9 Branches aufgeräumt (ohne PR nur nach Rückfrage löschen)
- [ ] M10 GitHub Pages aktualisiert

M1, M2, M7–M10 prüft der Release-Workflow bzw. «Konformität prüfen» mit; Hinweise vorab: `release.py
aufraeumen-pruefen`.

### Abhakliste: Issue schliessen

- [ ] I1 Testliste vollständig abgehakt
- [ ] I2 Kein Status-Label mehr (`_3 Beta-Test` entfernt)
- [ ] I3 Versions-Meilenstein gesetzt (Sammlungen bleiben Vorrat; «Nicht geplant» und «Duplikat» ausgenommen)
- [ ] I4 Referenzierte MD-Dateien (Konzept, Plan, Übergabe) aktualisiert

I1–I3 prüft `issue-status.yml` beim Schliessen und öffnet das Issue sonst wieder.

### Abhakliste: Chat oder Thread abschliessen

- [ ] T1 Übergabe erstellt oder nachgeführt (nur der eigene Sitzungsabschnitt)
- [ ] T2 Erkenntnisse, Entscheide und Pläne aktualisiert und unter `docs/` abgelegt (keine Sicherheits- und Datenschutz-Einzelheiten in öffentlichen Repositorys)
- [ ] T3 Jeder offene Punkt ist ein Issue (`triage`, Meilenstein nächste Version) und steht in der Übergabe; keine offene Rückfrage, kein eigener ungemergter PR
- [ ] T4 Keine Issues oder PRs in anderen Repositorys; Arbeit dafür dort als Issue anlegen oder den Koordinator informieren
- [ ] T5 Ein Repository je Thread
