#!/usr/bin/env python3
"""Neuen Blueprint-Stand als Pull Request vorschlagen (GitHub-Blueprint, Workflow blueprint-aktualisieren.yml, #54).

Vergleicht .github/blueprint/VERSION mit dem neuesten Release des Blueprints. Ist es neuer, holt es den Blueprint in
diesem Stand, führt dessen «apply.py --ziel . --aktualisieren --nur-dateien» aus und öffnet einen Pull Request mit den
Änderungen, den Release-Notes seit dem eigenen Stand und den Konflikten (im Projekt angepasste Dateien werden nicht
überschrieben, sondern gemeldet). Repository-Einstellungen bleiben bei «Einstellungen anwenden» bzw. apply.py.
Token in GH_TOKEN: BLUEPRINT_ADMIN_TOKEN mit «Contents», «Pull requests» und «Workflows» (Read and write) – dann
kommen auch Workflow-Dateien mit und die Prüfungen laufen im PR. Mit dem GITHUB_TOKEN allein bleiben Workflow-Dateien
aussen vor (im PR aufgeführt). PROBELAUF=1 zeigt nur an. Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BLUEPRINT = "MarkusKeller8200/my-github-blueprint"
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
KOPF = re.compile(r"^## \[(\d+\.\d+\.\d+)\][^\n]*\n", re.M)


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def key(v: str) -> tuple[int, int, int]:
    m = SEMVER.match(v or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (-1, -1, -1)


def neueste_version(tags: list[str]) -> str:
    """Höchste freigegebene Version (vX.Y.Z ohne Vorabversion) aus Tag-Namen; leer, wenn keine."""
    versionen = [t[1:] for t in tags if SEMVER.match(t) and t.startswith("v")]
    return max(versionen, key=key) if versionen else ""


def release_notes(changelog: str, alt: str, neu: str) -> str:
    """CHANGELOG-Abschnitte der Versionen nach «alt» bis und mit «neu», neueste zuerst."""
    treffer = list(KOPF.finditer(changelog))
    teile = []
    for i, m in enumerate(treffer):
        v = m.group(1)
        if key(alt) < key(v) <= key(neu):
            ende = treffer[i + 1].start() if i + 1 < len(treffer) else len(changelog)
            text = re.sub(r"\n[ \t]+(?=\S)", " ", changelog[m.end():ende].strip())
            teile.append(f"### {v}\n\n" + re.sub(r"^### ", "#### ", text, flags=re.M))
    return "\n\n".join(teile)


def pr_text(alt: str, neu: str, source: str, notes: str, ausgabe: str, workflows: bool) -> str:
    zeilen = ausgabe.splitlines()
    konflikte = [z[2:] for z in zeilen if z.startswith("⚠ Konflikt:")]
    hinweise = [z[2:] for z in zeilen if z.startswith("⚠ ") and not z.startswith("⚠ Konflikt:")]
    schritte = [z for z in zeilen if z and not z.startswith(("⚠", "✗", "Zusammenfassung", "Danach", "Dann", "Probelauf"))
                and not z.startswith(" ")]
    teile = [f"Neuer Stand des [GitHub-Blueprints](https://github.com/{source}): **{alt or '–'} → {neu}** "
             f"([Release-Notes](https://github.com/{source}/releases/tag/v{neu})).", ""]
    if konflikte:
        teile += ["## ⚠ Konflikte (im Projekt angepasst, nicht ersetzt)", "",
                  *[f"- [ ] {k}" for k in konflikte], "",
                  "Von Hand mit dem neuen Stand zusammenführen (im Blueprint: `apply.py --ziel . --aktualisieren "
                  "--unterschiede`) oder bewusst ersetzen (`--ueberschreiben`).", ""]
    teile += ["## Änderungen", "", *([f"- {s}" for s in schritte] or ["- (keine Dateien)"]), ""]
    if hinweise:
        teile += ["<details><summary>Hinweise von apply.py</summary>", "", *[f"- {h}" for h in hinweise], "", "</details>", ""]
    if not workflows:
        teile += ["> Workflow-Dateien sind nicht dabei: der Lauf hatte nur den `GITHUB_TOKEN`. Mit dem Secret "
                  "`BLUEPRINT_ADMIN_TOKEN` (zusätzlich «Contents», «Pull requests», «Workflows»: Read and write) kommen "
                  "sie mit, und die Prüfungen laufen in diesem PR.", ""]
    if notes:
        teile += ["## Was ist neu", "", notes, ""]
    teile += ["Repository-Einstellungen ändert dieser PR nicht – danach «Einstellungen anwenden» starten bzw. die "
              "Liste «Von Hand» prüfen.", "", "_Erstellt vom Workflow «Blueprint aktualisieren»._"]
    return "\n".join(teile) + "\n"


def git(*args: str, cwd: Path = ROOT, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env, check=check)


def gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8")


def main() -> int:
    dry = bool(os.environ.get("PROBELAUF"))
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN", "")
    workflows = os.environ.get("BLUEPRINT_WORKFLOWS_SCHREIBEN") == "1"
    if (ROOT / ".github" / "blueprint-repo.toml").exists():
        print("Blueprint selbst – nichts zu tun.")
        return 0
    with open(ROOT / ".github" / "blueprint.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    source = cfg.get("einstellungen", {}).get("blueprint", "") or DEFAULT_BLUEPRINT
    vfile = ROOT / ".github" / "blueprint" / "VERSION"
    alt = (vfile.read_text(encoding="utf-8").split() or [""])[0] if vfile.exists() else ""
    env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}       # Blueprint ist öffentlich: ohne Token
    tags = [l.split("refs/tags/")[-1] for l in git("ls-remote", "--tags", "--refs", f"https://github.com/{source}.git",
                                                    env=env).stdout.splitlines()]
    neu = neueste_version(tags)
    if not neu or key(neu) <= key(alt):
        print(f"Blueprint-Stand {alt or '–'} ist aktuell (neuestes Release {neu or '–'}).")
        summary(f"### Blueprint aktualisieren\n\n✓ Stand {alt or '–'} ist aktuell.")
        return 0
    branch = f"blueprint/{neu}"
    if git("ls-remote", "--heads", "origin", branch, check=False).stdout.strip():
        print(f"::notice title=Blueprint aktualisieren::Branch {branch} gibt es schon – Pull Request dazu prüfen.")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        bp = Path(tmp) / "blueprint"
        git("clone", "--quiet", "--filter=blob:none", "--no-checkout", f"https://github.com/{source}.git", str(bp),
            cwd=Path(tmp), env=env)
        git("checkout", "--quiet", f"v{neu}", cwd=bp, env=env)
        cmd = [sys.executable, str(bp / ".github" / "blueprint" / "apply.py"), "--ziel", str(ROOT), "--aktualisieren",
               "--nur-dateien"] + (["--repo", repo] if repo else []) + (["--probelauf"] if dry else [])
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
        ausgabe = (r.stdout + r.stderr).strip()
        notes = release_notes((bp / "CHANGELOG.md").read_text(encoding="utf-8"), alt, neu)
    print(ausgabe)
    if r.returncode != 0:
        print(f"::error title=Blueprint aktualisieren::apply.py ist abgebrochen – Ausgabe oben, lokal beheben.")
        summary(f"### Blueprint aktualisieren {alt} → {neu}\n\n✗ apply.py abgebrochen\n\n```\n{ausgabe}\n```")
        return 1
    text = pr_text(alt, neu, source, notes, ausgabe, workflows)
    if dry:
        summary(f"### Blueprint aktualisieren {alt} → {neu} (Probelauf)\n\n{text}")
        return 0
    if not git("status", "--porcelain").stdout.strip():
        print("Keine Änderungen.")
        return 0
    git("switch", "-c", branch)
    git("add", "-A")
    git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "--quiet", "-m", f"Blueprint {neu} übernehmen")
    push = git("push", "--quiet", f"https://x-access-token:{token}@github.com/{repo}.git", f"HEAD:refs/heads/{branch}",
               check=False)
    if push.returncode != 0:
        print("::error title=Blueprint aktualisieren::Push abgelehnt – braucht das Token «Contents: Read and write» "
              "(und «Workflows», falls Workflow-Dateien geändert sind)?")
        return 1
    basis = json.loads(gh(f"repos/{repo}").stdout or "{}").get("default_branch", "main")
    p = gh(f"repos/{repo}/pulls", "-X", "POST", "-f", f"title=Blueprint {neu} übernehmen", "-f", f"head={branch}",
           "-f", f"base={basis}", "-f", f"body={text}")
    if p.returncode != 0:
        print(f"::error title=Blueprint aktualisieren::Pull Request nicht angelegt ({p.stderr.strip()[:300]}). "
              "Mit dem GITHUB_TOKEN braucht es «Allow GitHub Actions to create and approve pull requests» "
              "(Settings → Actions → General); sonst Secret BLUEPRINT_ADMIN_TOKEN mit «Pull requests: Read and write».")
        return 1
    url = json.loads(p.stdout).get("html_url", "")
    print(f"✓ Pull Request {url}")
    summary(f"### Blueprint aktualisieren {alt} → {neu}\n\n✓ {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
