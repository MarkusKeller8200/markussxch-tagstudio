#!/usr/bin/env python3
"""Status-Labels beim Schliessen eines Issues abräumen (GitHub-Blueprint, #113).

Ein geschlossenes Issue hat kein Status-Label mehr: «geschlossen» ist der Status «erledigt».

- Geschlossen als erledigt, Testliste vollständig abgehakt → `triage`, `_1 bereit`, `_2 in Arbeit`, `_3 Beta-Test`
  entfernen.
- Geschlossen als erledigt, aber noch ein offenes Kästchen `- [ ]` → Issue wieder öffnen, kurzer Kommentar,
  Labels bleiben.
- Geschlossen als «Nicht geplant» oder «Duplikat» → Status-Labels entfernen, sonst nichts.

Aus dem Issue-Text wird nur gezählt, ob offene Kästchen vorkommen; nichts daraus wird ausgeführt oder übernommen.
Nur Standardbibliothek und gh.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from urllib.parse import quote

STATUS_LABELS = ["triage", "_1 bereit", "_2 in Arbeit", "_3 Beta-Test"]   # alle Status-Labels (apply.py STATUS_LABELS)
OFFENES_KAESTCHEN = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[ \]", re.MULTILINE)
KOMMENTAR = (
    "Wieder geöffnet: Die Testliste ist noch nicht vollständig abgehakt ({n} offen). "
    "Bitte die Punkte abhaken oder als erledigt kennzeichnen und das Issue dann erneut schliessen. "
    "Soll es nicht umgesetzt werden, als «Nicht geplant» schliessen."
)


def offene_kaestchen(body: str | None) -> int:
    """Anzahl offener Aufgaben-Kästchen; Codeblöcke zählen nicht."""
    text = re.sub(r"^\s*(```|~~~).*?^\s*\1", "", body or "", flags=re.MULTILINE | re.DOTALL)
    return len(OFFENES_KAESTCHEN.findall(text))


def entscheiden(issue: dict) -> tuple[str, list[str], int]:
    """(aktion, zu entfernende Labels, offene Kästchen); aktion ist «abraeumen», «oeffnen» oder «nichts»."""
    labels = [l.get("name") for l in issue.get("labels") or []]
    weg = [l for l in STATUS_LABELS if l in labels]
    if (issue.get("state_reason") or "completed") == "completed":
        offen = offene_kaestchen(issue.get("body"))
        if offen:
            return "oeffnen", [], offen
    return ("abraeumen" if weg else "nichts"), weg, 0


def gh(*args: str) -> None:
    subprocess.run(["gh", "api", *args, "--silent"], check=True)


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as fh:
        issue = json.load(fh).get("issue") or {}
    repo = os.environ["GITHUB_REPOSITORY"]
    nr = issue["number"]
    aktion, weg, offen = entscheiden(issue)
    if aktion == "oeffnen":
        gh("-X", "PATCH", f"repos/{repo}/issues/{nr}", "-f", "state=open")
        gh("-X", "POST", f"repos/{repo}/issues/{nr}/comments", "-f", f"body={KOMMENTAR.format(n=offen)}")
        print(f"Issue #{nr}: {offen} offene Kästchen, wieder geöffnet")
    elif aktion == "abraeumen":
        for label in weg:
            gh("-X", "DELETE", f"repos/{repo}/issues/{nr}/labels/{quote(label, safe='')}")
        print(f"Issue #{nr}: entfernt {', '.join(weg)}")
    else:
        print(f"Issue #{nr}: kein Status-Label")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
