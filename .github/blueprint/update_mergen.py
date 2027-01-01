#!/usr/bin/env python3
"""Update-PR des Blueprints mergen (GitHub-Blueprint, Workflow blueprint-mergen.yml, #269).

Ab Werk ein, abschalten mit [aktualisieren] auto_merge = false. Gemergt wird «Blueprint X.Y.Z übernehmen» aus dem Branch
blueprint/X.Y.Z nur, wenn alles zutrifft:
- finale Version, kein Entwurf, aus diesem Repository, und nur der eine Commit des Workflows «Blueprint aktualisieren»
- nichts von Hand zu klären: keine Datei «offen» in .github/blueprint/DATEIEN, keine Konflikte im Text
- alle Prüfungen abgeschlossen und grün, dazu alle [repository] pflicht_pruefungen, und mindestens ein Workflow mit
  eigenen Prüfungen des Projekts lief grün (die Workflows des Blueprints allein sagen über das Projekt wenig aus)
- ohne Konflikt mergebar
Der Merge gilt genau für den geprüften Commit (sha). GH_TOKEN (GITHUB_TOKEN) liest, MERGE_TOKEN (BLUEPRINT_ADMIN_TOKEN)
mergt, damit danach die Workflows auf main laufen. PROBELAUF=1 zeigt nur an. Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import base64
import os
import re
import tomllib

from aktualisieren import SEMVER, key
from dependabot_mergen import ROOT, alle, gh, grund_mergebar, grund_pruefungen

AUTOR = "41898282+github-actions[bot]@users.noreply.github.com"
DATEIEN = ".github/blueprint/DATEIEN"
# Workflows neben DATEIEN, die der Blueprint anlegt oder die nichts über den Code des Projekts aussagen
OHNE_AUSSAGE = {"abhaengigkeiten-pruefen.yml", "pages.yml"}


def version(pr: dict) -> str:
    """X.Y.Z(-beta.N) eines Update-PRs, sonst leer."""
    m = re.fullmatch(r"blueprint/(\d+\.\d+\.\d+(?:-beta\.\d+)?)", (pr.get("head") or {}).get("ref") or "")
    return m.group(1) if m and pr.get("title") == f"Blueprint {m.group(1)} übernehmen" else ""


def eintraege(text: str) -> dict[str, str]:
    """DATEIEN → Pfad: Status (ok, offen, eigen)."""
    teile = (z.split(None, 2) for z in text.splitlines() if z.strip() and not z.startswith("#"))
    return {t[2].strip(): t[1] for t in teile if len(t) == 3}


def eigene_pruefung(laeufe: list[dict], dateien: dict[str, str], cfg: dict) -> bool:
    """Lief ein Workflow mit Prüfungen des Projekts grün? pruefungen.yml zählt mit [ci] aktiv = true."""
    for lauf in laeufe:
        pfad = (lauf.get("path") or "").split("@")[0]
        if lauf.get("conclusion") != "success" or not pfad.startswith(".github/workflows/"):
            continue                                     # «dynamic/…» ist z. B. CodeQL in der Standardeinrichtung
        if pfad == ".github/workflows/pruefungen.yml":
            if cfg.get("ci", {}).get("aktiv", False):
                return True
        elif dateien.get(pfad, "eigen") == "eigen" and pfad.rsplit("/", 1)[-1] not in OHNE_AUSSAGE:
            return True
    return False


def pruefen(repo: str, pr: dict, cfg: dict) -> str:
    """Grund, warum der Pull Request offen bleibt; leer = mergen."""
    if not SEMVER.match(version(pr)):
        return "Vorabversion"
    if pr.get("draft"):
        return "Entwurf"
    if ((pr["head"].get("repo") or {}).get("full_name") or "").lower() != repo.lower():
        return "nicht aus diesem Repository"
    commits = alle(f"repos/{repo}/pulls/{pr['number']}/commits")
    if len(commits) != 1 or ((commits[0].get("commit") or {}).get("author") or {}).get("email") != AUTOR:
        return "von Hand ergänzt"
    sha = pr["head"]["sha"]
    inhalt = gh(f"repos/{repo}/contents/{DATEIEN}?ref={sha}") or {}
    dateien = eintraege(base64.b64decode(inhalt.get("content") or "").decode("utf-8"))
    offen = sorted(p for p, status in dateien.items() if status == "offen")
    if not dateien or offen or "## ⚠ Konflikte" in (pr.get("body") or ""):
        return f"von Hand zu klären: {offen[0]}" if offen else "von Hand zu klären (siehe Pull Request)"
    laeufe = alle(f"repos/{repo}/actions/runs?head_sha={sha}", "workflow_runs")
    if any(lauf.get("status") != "completed" for lauf in laeufe):
        return "Prüfung läuft noch"
    if grund := grund_pruefungen(alle(f"repos/{repo}/commits/{sha}/check-runs", "check_runs"),
                                 gh(f"repos/{repo}/commits/{sha}/status") or {},
                                 list(cfg.get("repository", {}).get("pflicht_pruefungen", []) or [])):
        return grund
    if not eigene_pruefung(laeufe, dateien, cfg):
        return "keine eigenen Prüfungen des Projekts"
    return grund_mergebar(repo, pr["number"], sha)


def main() -> int:
    repo, dry = os.environ.get("GITHUB_REPOSITORY", ""), bool(os.environ.get("PROBELAUF"))
    token = os.environ.get("MERGE_TOKEN", "")
    with open(ROOT / ".github" / "blueprint.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    if cfg.get("aktualisieren", {}).get("auto_merge", True) is not True and not dry:
        print("::notice title=Blueprint mergen::[aktualisieren] auto_merge ist aus – nichts zu tun.")
        return 0
    if not token and not dry:
        print("::notice title=Blueprint mergen::Secret BLUEPRINT_ADMIN_TOKEN fehlt – nichts gemergt.")
        return 0
    prs = sorted((p for p in alle(f"repos/{repo}/pulls?state=open") if version(p)), key=lambda p: key(version(p)), reverse=True)
    zeilen = []
    for i, pr in enumerate(prs):
        try:
            grund = "überholt" if i else pruefen(repo, pr, cfg)
            if not grund and not dry:
                gh(f"repos/{repo}/pulls/{pr['number']}/merge", "-X", "PUT", "-f", "merge_method=squash",
                   "-f", f"commit_title={pr['title']} (#{pr['number']})", "-f", f"sha={pr['head']['sha']}", token=token)
        except RuntimeError as e:
            grund = f"Fehler: {e}"
            print(f"::warning title=Blueprint mergen::#{pr['number']} nicht geprüft oder nicht gemergt – siehe Protokoll.")
        zeichen = "·" if grund else ("○" if dry else "✓")
        zeilen.append(f"{zeichen} #{pr['number']} {pr['title']}: {grund or ('würde gemergt' if dry else 'gemergt')}")
    text = "\n".join(zeilen) or "Kein offener Update-PR."
    print(text)
    if ziel := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(ziel, "a", encoding="utf-8") as fh:
            fh.write(f"### Blueprint mergen{' (Probelauf)' if dry else ''}\n\n" + "\n".join(f"- {z}" for z in text.splitlines()) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
