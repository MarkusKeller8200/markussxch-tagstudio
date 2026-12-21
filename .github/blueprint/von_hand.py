#!/usr/bin/env python3
"""Einstellungen «von Hand» (GitHub-Blueprint): Schalter, für die GitHub keine API anbietet.

Jeder Punkt hat eine feste Kennung, die Seite (Adresse), den genauen Schalter-Text auf GitHub und den Sollwert. So
lässt sich die Liste von Menschen **und** von einem KI-Agenten im eingebauten Browser abarbeiten – der Agent setzt
einen Punkt erst nach ausdrücklicher Zustimmung der verantwortlichen Person (Entwickler:in) im Chat, prüft das
Ergebnis und trägt die Kennung in `.github/blueprint.toml` unter `[konformitaet] von_hand_erledigt` ein (per PR).

Aufruf im Projekt:  python3 .github/blueprint/von_hand.py            offene Punkte als Liste
                    python3 .github/blueprint/von_hand.py --json     maschinenlesbar (für Agenten)
                    python3 .github/blueprint/von_hand.py --alle     auch erledigte und «nach Bedarf»
Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ANLEITUNG = "https://github.com/MarkusKeller8200/my-github-blueprint/blob/main/ANLEITUNG-EINSTELLUNGEN.md"

# art: «erledigen» (Empfehlung des Blueprints), «nach Bedarf», «nichts tun»
# browser: True = im eingebauten Browser umsetzbar (Schalter/Feld auf einer Seite); False = braucht Entscheid oder Datei
# nur: «oeffentlich» = nur in öffentlichen Repositorys; «copilot» = nur mit [copilot] aktiv; «renovate» = nur mit
#      [renovate] pakete
PUNKTE: list[dict] = [
    {"id": "startseite", "art": "erledigen", "bereich": "About", "browser": True,
     "seite": "https://github.com/{repo}", "ort": "Zahnrad bei «About» → «Include in the home page»",
     "schalter": ["Releases", "Deployments", "Packages"],
     "wert": "Releases an; Deployments an bei Umgebungen oder GitHub Pages; Packages nur bei veröffentlichten Paketen",
     "titel": "About → «Include in the home page»"},
    {"id": "release_immutability", "art": "erledigen", "bereich": "Releases", "browser": True,
     "seite": "https://github.com/{repo}/settings", "ort": "General → Releases",
     "schalter": ["Enable release immutability"], "wert": "an",
     "titel": "Releases: «Enable release immutability» (Tags und Dateien veröffentlichter Releases unveränderlich)"},
    {"id": "push_limit", "art": "erledigen", "bereich": "Pushes", "browser": True,
     "seite": "https://github.com/{repo}/settings", "ort": "General → Pushes",
     "schalter": ["Limit how many branches and tags can be updated in a single push"],
     "wert": {"oeffentlich": "an, 5", "privat": "aus"},
     "titel": "Pushes: «Limit how many branches and tags can be updated in a single push»"},
    {"id": "auto_close_issues", "art": "erledigen", "bereich": "Issues", "browser": True,
     "seite": "https://github.com/{repo}/settings", "ort": "General → Issues",
     "schalter": ["Auto-close issues with merged linked pull requests"], "wert": "an",
     "titel": "Issues: «Auto-close issues with merged linked pull requests» (Agenten schreiben darum nur «Refs #n»)"},
    {"id": "code_review_limits", "art": "erledigen", "bereich": "Code review", "browser": True, "nur": "oeffentlich",
     "seite": "https://github.com/{repo}/settings/code_review_limits", "ort": "Code review limits",
     "schalter": ["Limit to users explicitly granted read or higher access"], "wert": "an",
     "titel": "Code review limits: nur Mitwirkende können freigeben bzw. Änderungen verlangen"},
    {"id": "copilot", "art": "erledigen", "bereich": "Copilot", "browser": True, "nur": "copilot",
     "seite": "https://github.com/{repo}/settings/copilot", "ort": "Copilot",
     "schalter": ["Coding agent", "Recommended allowlist"], "wert": "an",
     "titel": "Copilot: Coding Agent an, Firewall «Recommended allowlist», Umgebung «copilot» für Agent-Secrets"},
    {"id": "renovate_app", "art": "erledigen", "bereich": "Apps", "browser": True, "nur": "renovate",
     "seite": "https://github.com/apps/renovate", "ort": "Configure → Repository auswählen",
     "schalter": ["Only select repositories"], "wert": "Renovate für dieses Repository installiert",
     "titel": "Renovate-App für dieses Repository installieren ([renovate] pakete, #129)"},
    {"id": "klassischer_branch_schutz", "art": "nichts tun", "bereich": "Branches", "browser": False,
     "seite": "https://github.com/{repo}/settings/rules", "ort": "Branches", "schalter": [], "wert": "keine Regeln",
     "titel": "Branches: keine klassischen Schutzregeln – der Schutz kommt aus den Rulesets"},
    {"id": "social_preview", "art": "nach Bedarf", "bereich": "Social preview", "browser": False,
     "seite": "https://github.com/{repo}/settings", "ort": "General → Social preview", "schalter": [], "wert": "Bild 1280×640",
     "titel": "Social Preview: Bild hochladen (erzeugen mit social_preview.py im Blueprint)"},
    {"id": "projekt_board", "art": "nach Bedarf", "bereich": "Planung", "browser": False,
     "seite": "docs/GITHUB-ABLAUF.md", "ort": "gh project create …", "schalter": [], "wert": "Board mit Feld «Status»",
     "titel": "Planung: GitHub-Projekt (Board) mit Status Triage, Bereit, In Arbeit, Beta-Test, Erledigt"},
    {"id": "codespaces", "art": "nach Bedarf", "bereich": "Codespaces", "browser": False,
     "seite": "https://github.com/{repo}/settings/codespaces", "ort": "Codespaces", "schalter": [], "wert": "Prebuilds nur bei Bedarf",
     "titel": "Codespaces: Prebuilds nur bei Bedarf"},
    {"id": "sponsorships", "art": "erledigen", "bereich": "Features", "browser": True, "nur": "oeffentlich",
     "seite": "https://github.com/{repo}/settings", "ort": "General → Features", "schalter": ["Sponsorships"], "wert": "an",
     "titel": "Sponsorships: Sponsor-Knopf aus .github/FUNDING.yml zeigen"},
    {"id": "archive_program", "art": "nach Bedarf", "bereich": "Archives", "browser": True, "nur": "oeffentlich",
     "seite": "https://github.com/{repo}/settings", "ort": "General → Archives",
     "schalter": ["Preserve this repository"], "wert": "an",
     "titel": "Preserve this repository (GitHub Archive Program)"},
    {"id": "interaction_limits", "art": "nach Bedarf", "bereich": "Moderation", "browser": False, "nur": "oeffentlich",
     "seite": "https://github.com/{repo}/settings/interaction_limits", "ort": "Interaction limits", "schalter": [],
     "wert": "nur vorübergehend bei Spam", "titel": "Interaction limits: nur vorübergehend bei Spam"},
]


def erledigt(cfg: dict) -> set[str]:
    k = cfg.get("konformitaet", {})
    done = set(k.get("von_hand_erledigt", []))
    if k.get("startseite_geprueft", False):
        done.add("startseite")
    return done


def liste(cfg: dict, repo: str, public: bool, alle: bool = False) -> list[dict]:
    """Punkte für dieses Repository (Sollwert aufgelöst, Adresse eingesetzt), ohne erledigte."""
    done = erledigt(cfg)
    copilot = bool(cfg.get("copilot", {}).get("aktiv", False))
    out = []
    for p in PUNKTE:
        if p.get("nur") == "oeffentlich" and not public:
            continue
        if p.get("nur") == "copilot" and not copilot:
            continue
        if p.get("nur") == "renovate" and not [x for x in cfg.get("renovate", {}).get("pakete", []) if str(x).strip()]:
            continue
        q = dict(p, seite=p["seite"].replace("{repo}", repo or "OWNER/REPO"),
                 wert=p["wert"][("oeffentlich" if public else "privat")] if isinstance(p["wert"], dict) else p["wert"],
                 erledigt=p["id"] in done)
        if q["erledigt"] and not alle:
            continue
        out.append(q)
    return out


def zeile(p: dict) -> str:
    """Eine Zeile wie bisher in der Liste «Offen bzw. von Hand» (settings.manual_steps)."""
    return f"[{p['art']}] {p['titel']} – Sollwert: {p['wert']} – {p['seite']} → {p['ort']} (Kennung {p['id']})"


def _repo_aus_git(root: Path) -> str:
    try:
        url = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
    except FileNotFoundError:
        return ""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return m.group(1) if m else ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Einstellungen von Hand (GitHub-Blueprint)")
    ap.add_argument("--ziel", default=str(Path(__file__).resolve().parents[2]), help="Projektordner")
    ap.add_argument("--repo", default="", help="owner/name (Standard: aus git remote)")
    ap.add_argument("--json", action="store_true", help="maschinenlesbar, für Agenten")
    ap.add_argument("--alle", action="store_true", help="auch erledigte Punkte")
    a = ap.parse_args(argv)
    root = Path(a.ziel)
    with open(root / ".github" / "blueprint.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    repo = a.repo or _repo_aus_git(root)
    public = cfg.get("repository", {}).get("sichtbarkeit", "privat") == "oeffentlich"
    punkte = liste(cfg, repo, public, alle=a.alle)
    if a.json:
        print(json.dumps({"repo": repo, "anleitung": ANLEITUNG, "punkte": punkte}, ensure_ascii=False, indent=2))
        return 0
    if not punkte:
        print("Keine offenen Einstellungen von Hand.")
    for p in punkte:
        print(("✓ " if p["erledigt"] else "☐ ") + zeile(p) + ("" if p["browser"] else " – nicht im Browser"))
    print(f"Anleitung: {ANLEITUNG} (Teil D, auch mit Claude im eingebauten Browser)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
