#!/usr/bin/env python3
"""Kleine Dependabot-Updates mergen (GitHub-Blueprint, Workflow dependabot-mergen.yml, #263).

Nur mit [dependabot] auto_merge = true; ab Werk aus. Gemergt wird ein Pull Request nur, wenn alles zutrifft:
- von Dependabot, aus diesem Repository, kein Entwurf, und jeder Commit stammt signiert von Dependabot
- jedes Paket hebt nur «minor» oder «patch» an; 0.x nur «patch», weil dort auch «minor» Brüche bringen darf; bei Docker
  nur «patch» oder derselbe Tag mit neuem Digest. Fehlt die Angabe, bleibt der Pull Request
- kein Paket aus [dependabot] eigene_pakete (dort zuerst die Versionshinweise lesen)
- alle Prüfungen abgeschlossen und grün, mindestens eine bestanden, dazu alle [repository] pflicht_pruefungen
- ohne Konflikt mergebar
Je Ökosystem höchstens einer pro Lauf: Der nächste soll auf dem neuen Stand geprüft sein. Der Merge gilt genau für den
geprüften Commit (sha).

GH_TOKEN (GITHUB_TOKEN) liest, MERGE_TOKEN (BLUEPRINT_ADMIN_TOKEN: «Contents», «Pull requests», «Workflows» Read and write)
mergt; mit dem GITHUB_TOKEN liefen nach dem Merge keine Prüfungen auf main. PROBELAUF=1 zeigt nur an.
Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOT = "dependabot[bot]"
DIGEST = re.compile(r"from `[0-9a-f]{7,}` to `[0-9a-f]{7,}`")


def gh(path: str, *args: str, token: str = ""):
    env = {**os.environ, "GH_TOKEN": token} if token else None
    r = subprocess.run(["gh", "api", path, *args], capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300])
    return json.loads(r.stdout) if r.stdout.strip() else None


def alle(path: str, feld: str = "") -> list[dict]:
    out, seite = [], 1
    while True:
        d = gh(f"{path}{'&' if '?' in path else '?'}per_page=100&page={seite}") or []
        teil = d.get(feld, []) if feld else d
        out += teil
        if len(teil) < 100:
            return out
        seite += 1


def oekosystem(branch: str) -> str:
    """«dependabot/npm_and_yarn/…» → «npm_and_yarn»."""
    teile = branch.split("/")
    return teile[1] if len(teile) > 2 and teile[0] == "dependabot" else ""


def pakete(nachricht: str) -> list[dict[str, str]]:
    """Angaben aus dem Block «updated-dependencies» der Commit-Nachricht: name, version, update."""
    _, trenner, block = nachricht.partition("updated-dependencies:")
    out: list[dict[str, str]] = []
    for zeile in block.splitlines() if trenner else []:
        if zeile.strip() == "...":
            break
        if m := re.match(r"- dependency-name:\s*(.+)$", zeile.strip()):
            out.append({"name": m.group(1).strip("\"' "), "version": "", "update": ""})
        elif out and (m := re.match(r"dependency-version:\s*(.+)$", zeile.strip())):
            out[-1]["version"] = m.group(1).strip("\"' ")
        elif out and (m := re.match(r"update-type:\s*version-update:semver-(\w+)", zeile.strip())):
            out[-1]["update"] = m.group(1)
    return out


def grund_pakete(eco: str, titel: str, liste: list[dict[str, str]], eigene: set[str]) -> str:
    """Warum die Pakete nicht von selbst gemergt werden; leer = kleine Updates."""
    if not liste:
        return "keine Angaben zu den Paketen"
    for p in liste:
        if p["name"].lower() in eigene:
            return f"eigenes Paket {p['name']}"
        if p["update"] == "patch":
            continue
        if p["update"] == "minor":
            if eco == "docker":
                return f"neue Docker-Version {p['name']} {p['version']}"
            if not p["version"] or re.match(r"v?0\.", p["version"]):
                return f"0.x-Sprung {p['name']} {p['version']}".rstrip()
            continue
        if not p["update"] and eco == "docker" and len(liste) == 1 and DIGEST.search(titel):
            continue
        return f"Hauptversion {p['name']} {p['version']}" if p["update"] == "major" else f"Art des Updates unklar: {p['name']}"
    return ""


def grund_commits(commits: list[dict]) -> str:
    for c in commits:
        if (c.get("author") or {}).get("login") != BOT or not ((c.get("commit") or {}).get("verification") or {}).get("verified"):
            return "enthält Commits, die nicht signiert von Dependabot stammen"
    return "" if commits else "keine Commits lesbar"


def grund_pruefungen(laeufe: list[dict], status: dict, pflicht: list[str]) -> str:
    """Warum die Prüfungen nicht reichen; leer = alles grün."""
    offen = [c["name"] for c in laeufe if c.get("status") != "completed"]
    if offen:
        return f"Prüfung läuft noch: {offen[0]}"
    rot = [c["name"] for c in laeufe if c.get("conclusion") not in ("success", "neutral", "skipped")]
    if rot:
        return f"Prüfung nicht grün: {rot[0]}"
    einzeln = status.get("statuses") or []
    if einzeln and status.get("state") != "success":
        return "Status nicht grün"
    gruen = {c["name"] for c in laeufe if c.get("conclusion") == "success"} | {s.get("context") for s in einzeln}
    if not gruen:
        return "keine bestandene Prüfung"
    fehlt = [p for p in pflicht if p not in gruen]
    return f"Pflicht-Prüfung fehlt: {fehlt[0]}" if fehlt else ""


def pruefen(repo: str, pr: dict, cfg: dict) -> str:
    """Grund, warum der Pull Request offen bleibt; leer = mergen."""
    if pr.get("draft"):
        return "Entwurf"
    if ((pr["head"].get("repo") or {}).get("full_name") or "").lower() != repo.lower():
        return "nicht aus diesem Repository"
    commits = alle(f"repos/{repo}/pulls/{pr['number']}/commits")
    if grund := grund_commits(commits):
        return grund
    eigene = {str(p).strip().lower() for p in cfg.get("dependabot", {}).get("eigene_pakete", []) or []}
    liste = [p for c in commits for p in pakete(c["commit"]["message"])]
    if grund := grund_pakete(oekosystem(pr["head"]["ref"]), pr["title"], liste, eigene):
        return grund
    sha = pr["head"]["sha"]
    if grund := grund_pruefungen(alle(f"repos/{repo}/commits/{sha}/check-runs", "check_runs"),
                                 gh(f"repos/{repo}/commits/{sha}/status") or {},
                                 list(cfg.get("repository", {}).get("pflicht_pruefungen", []) or [])):
        return grund
    return grund_mergebar(repo, pr["number"], sha)


def grund_mergebar(repo: str, nummer: int, sha: str) -> str:
    """Warum GitHub den Pull Request in diesem Stand nicht mergen lässt; leer = mergebar."""
    for _ in range(3):                                   # GitHub berechnet «mergeable» erst auf Anfrage
        stand = gh(f"repos/{repo}/pulls/{nummer}") or {}
        if stand.get("mergeable") is not None:
            break
        time.sleep(5)
    if stand.get("head", {}).get("sha") != sha:
        return "inzwischen geändert"
    if stand.get("mergeable") is not True or stand.get("mergeable_state") not in ("clean", "has_hooks"):
        return f"nicht mergebar ({stand.get('mergeable_state') or 'unbekannt'})"
    return ""


def main() -> int:
    repo, dry = os.environ.get("GITHUB_REPOSITORY", ""), bool(os.environ.get("PROBELAUF"))
    token = os.environ.get("MERGE_TOKEN", "")
    with open(ROOT / ".github" / "blueprint.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    if cfg.get("dependabot", {}).get("auto_merge", False) is not True and not dry:
        print("::notice title=Dependabot mergen::[dependabot] auto_merge ist aus – nichts zu tun.")
        return 0
    if not token and not dry:
        print("::notice title=Dependabot mergen::Secret BLUEPRINT_ADMIN_TOKEN fehlt – nichts gemergt (mit dem GITHUB_TOKEN "
              "liefen auf main keine Prüfungen).")
        return 0
    zeilen, fertig, fehler = [], set(), 0
    for pr in alle(f"repos/{repo}/pulls?state=open&sort=created&direction=asc"):
        if (pr.get("user") or {}).get("login") != BOT:
            continue
        eco = oekosystem(pr["head"]["ref"])
        try:
            grund = "anderes Update im selben Ökosystem zuerst" if eco in fertig else pruefen(repo, pr, cfg)
            if not grund:
                fertig.add(eco)
                if not dry:
                    gh(f"repos/{repo}/pulls/{pr['number']}/merge", "-X", "PUT", "-f", "merge_method=squash",
                       "-f", f"sha={pr['head']['sha']}", token=token)
        except RuntimeError as e:
            grund, fehler = f"Fehler: {e}", fehler + 1
        zeichen = "·" if grund else ("○" if dry else "✓")
        zeilen.append(f"{zeichen} #{pr['number']} {pr['title']}: {grund or ('würde gemergt' if dry else 'gemergt')}")
    text = "\n".join(zeilen) or "Keine offenen Pull Requests von Dependabot."
    print(text)
    if ziel := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(ziel, "a", encoding="utf-8") as fh:
            fh.write(f"### Dependabot mergen{' (Probelauf)' if dry else ''}\n\n" + "\n".join(f"- {z}" for z in text.splitlines()) + "\n")
    if fehler:
        print(f"::warning title=Dependabot mergen::{fehler} Pull Request(s) nicht geprüft oder nicht gemergt – siehe Protokoll.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
