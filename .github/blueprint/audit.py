#!/usr/bin/env python3
"""Bekannte Lücken in Abhängigkeiten melden (GitHub-Blueprint, #208, Eilweg für Sicherheitsupdates).

    python3 .github/blueprint/audit.py               prüfen, nur Zählung je Schweregrad (Exit 1 ab Schwelle)
    python3 .github/blueprint/audit.py --details     zusätzlich Pakete und Kennungen (nur lokal verwenden)

Geprüft wird, was im Projekt liegt (Wurzel und Unterordner bis Tiefe 2, ohne vendor/ und node_modules/):
- composer.lock   → `composer audit --locked --format=json`
- package-lock.json → `npm audit --package-lock-only --json`
- requirements*.txt → `pip-audit` (Version fest: PIP_AUDIT) über `pipx run`, wenn vorhanden

Schwelle aus [sicherheit] audit_schwelle (low, moderate, high, critical; Standard high). Funde ohne Schweregrad
(pip-audit, manche Composer-Meldungen) zählen als «high». Die Ausgabe nennt in GitHub Actions nur Zahlen, keine
Pakete: Workflow-Protokolle öffentlicher Repositorys sind öffentlich. Einzelheiten zeigen die Dependabot-Warnungen
(Security → Dependabot) oder ein lokaler Lauf mit --details. Regel: kritisch und erreichbar → innert 24 Stunden
ausgerollt oder vom Netz (docs/GITHUB-ABLAUF.md, «Sicherheitsupdates»). Nur Standardbibliothek.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUFEN = ["low", "moderate", "high", "critical"]
PIP_AUDIT = "pip-audit==2.10.1"
AUSGESCHLOSSEN = {"vendor", "node_modules", ".git"}


def config(root: Path = ROOT) -> dict:
    for name in ("blueprint-repo.toml", "blueprint.toml"):
        try:
            return tomllib.loads((root / ".github" / name).read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
    return {}


def stufe(wert: str | None) -> str:
    """Schweregrad vereinheitlichen; unbekannt bzw. leer → high (lieber melden als übersehen)."""
    w = str(wert or "").strip().lower()
    w = {"medium": "moderate", "moderat": "moderate", "info": "low", "niedrig": "low", "hoch": "high",
         "kritisch": "critical"}.get(w, w)
    return w if w in STUFEN else "high"


def dateien(root: Path, muster: str) -> list[Path]:
    """Treffer in der Wurzel und bis zwei Ebenen tiefer, ohne vendor/, node_modules/."""
    out = []
    for tiefe in ("", "*/", "*/*/"):
        for p in sorted(root.glob(tiefe + muster)):
            if p.is_file() and not AUSGESCHLOSSEN.intersection(p.relative_to(root).parts):
                out.append(p)
    return out


def composer_funde(daten: dict) -> list[tuple[str, str, str]]:
    """(Paket, Kennung, Schweregrad) aus «composer audit --format=json»."""
    adv = daten.get("advisories") or {}
    if isinstance(adv, list):                     # ohne Funde liefert Composer eine leere Liste
        return []
    return [(paket, str(a.get("cve") or a.get("advisoryId") or "?"), stufe(a.get("severity")))
            for paket, liste in adv.items() for a in (liste.values() if isinstance(liste, dict) else liste)]


def npm_funde(daten: dict) -> list[tuple[str, str, str]]:
    """(Paket, Kennung, Schweregrad) aus «npm audit --json» (npm 7 und neuer)."""
    out = []
    for name, v in (daten.get("vulnerabilities") or {}).items():
        quellen = [q for q in v.get("via") or [] if isinstance(q, dict)]
        kennung = ", ".join(sorted({str(q.get("url") or q.get("source") or "?") for q in quellen})) or "über Abhängigkeit"
        out.append((name, kennung, stufe(v.get("severity"))))
    return out


def pip_funde(daten: dict | list) -> list[tuple[str, str, str]]:
    """(Paket, Kennung, Schweregrad) aus «pip-audit -f json»; pip-audit kennt keinen Schweregrad (→ high)."""
    deps = daten.get("dependencies", []) if isinstance(daten, dict) else daten
    return [(d.get("name", "?"), v.get("id", "?"), stufe(None)) for d in deps for v in d.get("vulns") or []]


def ausfuehren(befehl: list[str], ordner: Path) -> dict | list | None:
    try:
        r = subprocess.run(befehl, cwd=ordner, capture_output=True, text=True, encoding="utf-8", timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    try:
        return json.loads(r.stdout or "null")       # Exit-Code ≠ 0 heisst bei allen drei Werkzeugen «Funde»
    except ValueError:
        return None


def pruefen(root: Path = ROOT) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """→ (Funde als (Ort, Paket, Kennung, Schweregrad), Hinweise zu nicht geprüften Dateien)."""
    funde, hinweise = [], []
    plan = [("composer.lock", ["composer", "audit", "--locked", "--no-interaction", "--format=json"], composer_funde),
            ("package-lock.json", ["npm", "audit", "--package-lock-only", "--json"], npm_funde)]
    for muster, befehl, lesen in plan:
        for datei in dateien(root, muster):
            ort = datei.relative_to(root).as_posix()
            if not shutil.which(befehl[0]):
                hinweise.append(f"{ort}: {befehl[0]} fehlt – nicht geprüft")
                continue
            daten = ausfuehren(befehl, datei.parent)
            if not isinstance(daten, dict):
                hinweise.append(f"{ort}: Ergebnis nicht lesbar – nicht geprüft")
                continue
            funde += [(ort, *f) for f in lesen(daten)]
    for datei in dateien(root, "requirements*.txt"):
        ort = datei.relative_to(root).as_posix()
        if not shutil.which("pipx"):
            hinweise.append(f"{ort}: pipx fehlt – nicht geprüft")
            continue
        daten = ausfuehren(["pipx", "run", PIP_AUDIT, "-r", datei.name, "-f", "json", "--progress-spinner", "off"],
                           datei.parent)
        if daten is None:
            hinweise.append(f"{ort}: Ergebnis nicht lesbar – nicht geprüft")
            continue
        funde += [(ort, *f) for f in pip_funde(daten)]
    return funde, hinweise


def zaehlen(funde: list[tuple[str, str, str, str]]) -> dict[str, int]:
    z = {s: 0 for s in STUFEN}
    for f in funde:
        z[f[3]] += 1
    return z


def main(argv: list[str]) -> int:
    cfg = config().get("sicherheit", {})
    schwelle = stufe(cfg.get("audit_schwelle", "high"))
    details = "--details" in argv and not os.environ.get("GITHUB_ACTIONS")
    funde, hinweise = pruefen()
    for h in hinweise:
        print(f"::warning title=Abhängigkeiten prüfen::{h}")
    z = zaehlen(funde)
    zeile = ", ".join(f"{s} {z[s]}" for s in reversed(STUFEN))
    ab = [f for f in funde if STUFEN.index(f[3]) >= STUFEN.index(schwelle)]
    if details:
        for ort, paket, kennung, s in sorted(funde, key=lambda f: -STUFEN.index(f[3])):
            print(f"{s:9} {paket} ({kennung}) – {ort}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Abhängigkeiten: bekannte Lücken\n\n{zeile} (Schwelle {schwelle})\n\n"
                     "Einzelheiten: Security → Dependabot oder lokal `python3 .github/blueprint/audit.py --details`.\n")
    if ab:
        print(f"::error title=Bekannte Lücken::{len(ab)} Fund(e) ab «{schwelle}» ({zeile}) – Sicherheitsupdate "
              "einspielen; kritisch und erreichbar: innert 24 Stunden ausrollen oder vom Netz (docs/GITHUB-ABLAUF.md)")
        return 1
    print(f"✓ Keine bekannten Lücken ab «{schwelle}» ({zeile})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
