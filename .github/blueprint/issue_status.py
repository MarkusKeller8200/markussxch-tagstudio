#!/usr/bin/env python3
"""Status-Labels nachführen (GitHub-Blueprint, #113, #187).

Ein geschlossenes Issue hat kein Status-Label mehr: «geschlossen» ist der Status «erledigt».

- Geschlossen als erledigt, Testliste vollständig abgehakt → `triage`, `_1 bereit`, `_2 in Arbeit`, `_3 Beta-Test`
  entfernen.
- Geschlossen als erledigt, aber noch ein offenes Kästchen `- [ ]` → Issue wieder öffnen, kurzer Kommentar,
  Labels bleiben.
- Geschlossen als erledigt, aber ohne Versions-Meilenstein («X.Y.Z …» oder «Modul X.Y.Z …», #211, #244, Regel I3) → Issue wieder öffnen, kurzer
  Kommentar, Labels bleiben. Sammlungen (Fehler, Verbesserungen, Funktionen) bleiben Vorrat; als erledigt geschlossen
  wird nur in einer Version. Aus mit [versionierung] meilenstein_pflicht = false; Issues, die ein Workflow führt
  (Markierung «<!-- blueprint:…» bzw. «<!-- codeql:…»), sind ausgenommen.
- Geschlossen als «Nicht geplant» oder «Duplikat» → Status-Labels entfernen, sonst nichts.

Bereinigen (#211, A5, einmalig von Hand): `issue_status.py --bereinigen [--ausfuehren]` sucht geschlossene Issues, die
noch ein Status-Label tragen, und entfernt es. Ohne `--ausfuehren` nur ein Probelauf (Liste, nichts geändert).
Repository aus GH_REPO bzw. GITHUB_REPOSITORY.

Pull Requests (#187), nur aus demselben Repository; verknüpft sind Issues mit `Refs #n` (auch `Refs #1, #2`):

- Pull Request geöffnet, wieder geöffnet oder bearbeitet → verknüpfte offene Issues mit `_1 bereit` wechseln auf
  `_2 in Arbeit`. Issues mit `triage` bleiben unverändert (nicht freigegeben).
- Pull Request in den Standard-Branch gemergt → verknüpfte offene Issues mit `_2 in Arbeit` wechseln auf
  `_3 Beta-Test`. Steht ein Issue als `Teil von #n` im Text (Vorhaben mit mehreren Pull Requests), bleibt es auf
  `_2 in Arbeit`. Geschlossen ohne Merge → nichts.

Aus dem Issue- bzw. PR-Text werden nur offene Kästchen gezählt bzw. Issue-Nummern gelesen, ob offene Kästchen vorkommen; nichts daraus wird ausgeführt oder übernommen.
Nur Standardbibliothek und gh.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import quote

STATUS_LABELS = ["triage", "_1 bereit", "_2 in Arbeit", "_3 Beta-Test"]   # alle Status-Labels (apply.py STATUS_LABELS)
OFFENES_KAESTCHEN = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[ \]", re.MULTILINE)
KOMMENTAR = (
    "Wieder geöffnet: Die Testliste ist noch nicht vollständig abgehakt ({n} offen). "
    "Bitte die Punkte abhaken oder als erledigt kennzeichnen und das Issue dann erneut schliessen. "
    "Soll es nicht umgesetzt werden, als «Nicht geplant» schliessen."
)
KOMMENTAR_MEILENSTEIN = (
    "Wieder geöffnet: Als erledigt geschlossen wird ein Issue nur mit einem Versions-Meilenstein (z. B. «1.2.0 – Thema» "
    "oder je Modul «Modulname 1.2.0»), "
    "nicht in einer Sammlung oder ohne Meilenstein (docs/GITHUB-ABLAUF.md §7, I3). Bitte den Meilenstein der Version "
    "setzen und das Issue dann erneut schliessen. Soll es nicht umgesetzt werden, als «Nicht geplant» schliessen."
)
# «1.2.0 – Thema» oder je Modul «Escola-API 1.20.0» (#244); das Modul ist ein Wort, «Version 1.2.0» zählt nicht
VERSIONS_MEILENSTEIN = re.compile(r"^(?:(?!(?:Version|Release)\s)[^\W\d_][\w.-]*\s+)?\d+\.\d+\.\d+(?:\s|$)", re.IGNORECASE)
WORKFLOW_MARKE = re.compile(r"<!-- (?:blueprint|codeql):")


def config() -> dict:
    """.github/blueprint.toml (im Blueprint selbst blueprint-repo.toml); fehlt sie oder ist sie fehlerhaft: {}."""
    base = Path(__file__).resolve().parents[1]
    for name in ("blueprint-repo.toml", "blueprint.toml"):
        try:
            return tomllib.loads((base / name).read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
    return {}


def versions_meilenstein(issue: dict) -> bool:
    """Trägt das Issue einen Versions-Meilenstein «X.Y.Z», auch mit Modul davor oder Thema danach (keine Sammlung)?"""
    return bool(VERSIONS_MEILENSTEIN.match(str((issue.get("milestone") or {}).get("title") or "")))


def offene_kaestchen(body: str | None) -> int:
    """Anzahl offener Aufgaben-Kästchen; Codeblöcke zählen nicht."""
    text = re.sub(r"^\s*(```|~~~).*?^\s*\1", "", body or "", flags=re.MULTILINE | re.DOTALL)
    return len(OFFENES_KAESTCHEN.findall(text))


def entscheiden(issue: dict, meilenstein_pflicht: bool = False) -> tuple[str, list[str], int]:
    """(aktion, zu entfernende Labels, offene Kästchen); aktion ist «abraeumen», «oeffnen», «meilenstein» (wieder
    öffnen: kein Versions-Meilenstein, #211) oder «nichts». Offene Kästchen gehen vor."""
    labels = [l.get("name") for l in issue.get("labels") or []]
    weg = [l for l in STATUS_LABELS if l in labels]
    if (issue.get("state_reason") or "completed") == "completed":
        offen = offene_kaestchen(issue.get("body"))
        if offen:
            return "oeffnen", [], offen
        if (meilenstein_pflicht and not versions_meilenstein(issue)
                and not WORKFLOW_MARKE.search(issue.get("body") or "")):
            return "meilenstein", [], 0
    return ("abraeumen" if weg else "nichts"), weg, 0


def bereinigen(repo: str, ausfuehren: bool) -> int:
    """Geschlossene Issues mit Status-Label finden (#211, A5); mit ausfuehren die Labels entfernen."""
    funde: list[tuple[int, str]] = []
    for label in STATUS_LABELS:
        seite = 1
        while True:
            daten = gh_json(f"repos/{repo}/issues?state=closed&labels={quote(label, safe='')}&per_page=100&page={seite}")
            funde += [(i["number"], label) for i in daten if "pull_request" not in i]
            if len(daten) < 100:
                break
            seite += 1
    if not funde:
        print(f"{repo}: keine geschlossenen Issues mit Status-Label")
        return 0
    for nr, label in sorted(funde):
        if ausfuehren:
            label_entfernen(repo, nr, label)
        print(f"{repo}#{nr}: «{label}» {'entfernt' if ausfuehren else 'würde entfernt (Probelauf)'}")
    print(f"{len(funde)} Label(s) {'entfernt' if ausfuehren else 'gefunden – mit --ausfuehren entfernen'}")
    return 0


CODEBLOCK = re.compile(r"^\s*(```|~~~).*?^\s*\1", re.MULTILINE | re.DOTALL)
HTML_KOMMENTAR = re.compile(r"<!--.*?-->", re.DOTALL)
VERWEIS = re.compile(r"(?i)(?<![\w-])(refs?|teil\s+von)\b[ \t:]*((?:#\d+(?:[ \t]*(?:,|;|&|und|and)?[ \t]*))+)")


def verweise(body: str | None) -> tuple[list[int], list[int]]:
    """(Refs-Nummern, Teil-von-Nummern) aus einem PR-Text; Codeblöcke und HTML-Kommentare zählen nicht. Nur «#n» im
    selben Repository (kein «owner/repo#n»). Steht eine Nummer auch unter «Teil von», gilt sie nur dort."""
    text = HTML_KOMMENTAR.sub("", CODEBLOCK.sub("", body or ""))
    refs: list[int] = []
    teil: list[int] = []
    for m in VERWEIS.finditer(text):
        ziel = teil if m.group(1).lower().startswith("teil") else refs
        for n in re.findall(r"#(\d+)", m.group(2)):
            if int(n) not in ziel:
                ziel.append(int(n))
    return [n for n in refs if n not in teil], teil


def pr_wechsel(aktion: str, pr: dict, standard_branch: str, issue: dict) -> tuple[str, str] | None:
    """(entfernen, setzen) für ein verknüpftes Issue nach einem PR-Ereignis, None = nichts tun. Rein, ohne API."""
    if issue.get("state") != "open" or "pull_request" in issue:
        return None
    labels = {l.get("name") for l in issue.get("labels") or []}
    if "triage" in labels:
        return None                                       # nicht freigegeben: bleibt bei der verantwortlichen Person
    if aktion in ("opened", "reopened", "edited", "ready_for_review") and pr.get("state") == "open":
        return ("_1 bereit", "_2 in Arbeit") if "_1 bereit" in labels else None
    if aktion == "closed" and pr.get("merged") and (pr.get("base") or {}).get("ref") == standard_branch:
        return ("_2 in Arbeit", "_3 Beta-Test") if "_2 in Arbeit" in labels else None
    return None


def gh(*args: str) -> None:
    subprocess.run(["gh", "api", *args, "--silent"], check=True)


def label_entfernen(repo: str, nr: int, label: str) -> bool:
    """Label entfernen; fehlt es schon (HTTP 404, z. B. von Hand entfernt), ist das kein Fehler (#207).
    → True, wenn es entfernt wurde."""
    r = subprocess.run(["gh", "api", "-X", "DELETE", f"repos/{repo}/issues/{nr}/labels/{quote(label, safe='')}", "--silent"],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode == 0:
        return True
    if "404" in (r.stderr or "") or "does not exist" in (r.stderr or ""):
        print(f"Issue #{nr}: «{label}» war schon entfernt")
        return False
    raise subprocess.CalledProcessError(r.returncode, r.args, r.stdout, r.stderr)


def gh_json(*args: str) -> dict:
    r = subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True, encoding="utf-8")
    return json.loads(r.stdout)


def pull_request(ereignis: dict, repo: str) -> int:
    pr = ereignis.get("pull_request") or {}
    if ((pr.get("head") or {}).get("repo") or {}).get("full_name") != repo:
        print("Pull Request aus einem Fork: Status-Labels bleiben")
        return 0
    aktion = ereignis.get("action") or ""
    standard = (ereignis.get("repository") or {}).get("default_branch") or "main"
    refs, teil = verweise(pr.get("body"))
    if aktion == "closed":
        nummern = refs                                    # «Teil von» bleibt beim Merge auf _2 in Arbeit
        for n in teil:
            print(f"Issue #{n}: «Teil von» – bleibt auf «_2 in Arbeit»")
    else:
        nummern = refs + teil
    for nr in nummern[:20]:                               # Obergrenze gegen ausufernde Texte
        try:
            issue = gh_json(f"repos/{repo}/issues/{nr}")
        except subprocess.CalledProcessError:
            print(f"Issue #{nr}: nicht gefunden")
            continue
        wechsel = pr_wechsel(aktion, pr, standard, issue)
        if not wechsel:
            print(f"Issue #{nr}: unverändert")
            continue
        weg, neu = wechsel
        gh("-X", "POST", f"repos/{repo}/issues/{nr}/labels", "-f", f"labels[]={neu}")
        label_entfernen(repo, nr, weg)
        print(f"Issue #{nr}: «{weg}» → «{neu}»")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--bereinigen" in argv:
        repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "")
        if not repo:
            print("GH_REPO bzw. GITHUB_REPOSITORY fehlt (owner/name)", file=sys.stderr)
            return 1
        return bereinigen(repo, "--ausfuehren" in argv)
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as fh:
        ereignis = json.load(fh)
    repo = os.environ["GITHUB_REPOSITORY"]
    if ereignis.get("pull_request"):
        return pull_request(ereignis, repo)
    issue = ereignis.get("issue") or {}
    nr = issue["number"]
    pflicht = config().get("versionierung", {}).get("meilenstein_pflicht", True) is not False
    aktion, weg, offen = entscheiden(issue, pflicht)
    if aktion == "meilenstein":
        gh("-X", "PATCH", f"repos/{repo}/issues/{nr}", "-f", "state=open")
        gh("-X", "POST", f"repos/{repo}/issues/{nr}/comments", "-f", f"body={KOMMENTAR_MEILENSTEIN}")
        print(f"Issue #{nr}: ohne Versions-Meilenstein als erledigt geschlossen, wieder geöffnet")
    elif aktion == "oeffnen":
        gh("-X", "PATCH", f"repos/{repo}/issues/{nr}", "-f", "state=open")
        gh("-X", "POST", f"repos/{repo}/issues/{nr}/comments", "-f", f"body={KOMMENTAR.format(n=offen)}")
        print(f"Issue #{nr}: {offen} offene Kästchen, wieder geöffnet")
    elif aktion == "abraeumen":
        for label in weg:
            label_entfernen(repo, nr, label)
        print(f"Issue #{nr}: entfernt {', '.join(weg)}")
    else:
        print(f"Issue #{nr}: kein Status-Label")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
