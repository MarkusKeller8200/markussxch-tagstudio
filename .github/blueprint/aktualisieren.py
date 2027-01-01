#!/usr/bin/env python3
"""Neuen Blueprint-Stand als Pull Request vorschlagen (GitHub-Blueprint, Workflow blueprint-aktualisieren.yml, #54).

Vergleicht .github/blueprint/VERSION mit dem neuesten veröffentlichten Release des Blueprints (nicht nur einem Tag,
#143). Ist es neuer, holt es den Blueprint in diesem Stand, führt dessen «apply.py --ziel . --aktualisieren --nur-dateien» aus und öffnet einen Pull Request mit den
Änderungen, den Release-Notes seit dem eigenen Stand und den Konflikten (im Projekt angepasste Dateien werden nicht
überschrieben, sondern gemeldet). Repository-Einstellungen bleiben bei «Einstellungen anwenden» bzw. apply.py.
Token in GH_TOKEN: BLUEPRINT_ADMIN_TOKEN mit «Contents», «Pull requests» und «Workflows» (Read and write) – dann
kommen auch Workflow-Dateien mit und die Prüfungen laufen im PR. Ohne dieses Secret entsteht kein PR: Der Lauf nennt
den neuen Stand nur als Hinweis und bleibt grün, denn mit dem GITHUB_TOKEN bräuchte es «Allow GitHub Actions to create
and approve pull requests», und das schaltet der Blueprint bewusst aus (advanced.py). PROBELAUF=1 zeigt nur an. Nur Python-Standardbibliothek.

Kanal (#120): Standard sind nur finale Versionen vX.Y.Z. Mit [aktualisieren] kanal = "beta" bekommt ein Testprojekt
auch Vorabversionen vX.Y.Z-beta.N des Blueprints (Beta nur auf TEST, nie in alle Projekte).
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
BETA = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)-beta\.(\d+)$")
KOPF = re.compile(r"^## \[(\d+\.\d+\.\d+)\][^\n]*\n", re.M)


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def key(v: str) -> tuple[int, int, int, int, int]:
    """Sortierschlüssel; eine Vorabversion -beta.N liegt vor der finalen Version."""
    m = SEMVER.match(v or "")
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 1, 0)
    b = BETA.match(v or "")
    return (int(b.group(1)), int(b.group(2)), int(b.group(3)), 0, int(b.group(4))) if b else (-1, -1, -1, -1, -1)


def neueste_version(tags: list[str], beta: bool = False) -> str:
    """Höchste freigegebene Version (vX.Y.Z ohne Vorabversion) aus Tag-Namen; mit beta auch vX.Y.Z-beta.N; leer,
    wenn keine."""
    versionen = [t[1:] for t in tags if t.startswith("v") and (SEMVER.match(t) or (beta and BETA.match(t)))]
    return max(versionen, key=key) if versionen else ""


def release_tags(source: str) -> list[str] | None:
    """Tags der veröffentlichten Releases des Blueprints (ohne Entwürfe; Vorabversionen filtert neueste_version
    nach Kanal). Ein Tag ohne Release wird so nie angeboten (#143, Review REV-007). None, wenn die API scheitert."""
    tags: list[str] = []
    for seite in range(1, 6):
        r = gh(f"repos/{source}/releases?per_page=100&page={seite}")
        if r.returncode != 0:
            return None
        try:
            liste = json.loads(r.stdout or "[]")
        except json.JSONDecodeError:
            return None
        tags += [x.get("tag_name", "") for x in liste if not x.get("draft")]
        if len(liste) < 100:
            break
    return tags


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
    if BETA.match(neu):                       # Vorabversion: ihre Einträge stehen noch unter «Unveröffentlicht»
        m = re.search(r"^## \[Unveröffentlicht\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.M | re.S)
        if m and m.group(1).strip():
            text = re.sub(r"\n[ \t]+(?=\S)", " ", m.group(1).strip())
            teile.insert(0, f"### {neu} (Vorabversion)\n\n" + re.sub(r"^### ", "#### ", text, flags=re.M))
    return "\n\n".join(teile)


def pr_text(alt: str, neu: str, source: str, notes: str, ausgabe: str, workflows: bool, auto_merge: bool = False) -> str:
    zeilen = ausgabe.splitlines()
    konflikte = [z[2:] for z in zeilen if z.startswith(("⚠ Konflikt:", "⚠ Offen:"))]
    hinweise = [z[2:] for z in zeilen if z.startswith("⚠ ") and not z.startswith(("⚠ Konflikt:", "⚠ Offen:"))]
    schritte = [z for z in zeilen if z and not z.startswith(("⚠", "✗", "Zusammenfassung", "Danach", "Dann", "Probelauf"))
                and not z.startswith(" ")]
    teile = [f"Neuer Stand des [GitHub-Blueprints](https://github.com/{source}): **{alt or '–'} → {neu}** "
             f"([Release-Notes](https://github.com/{source}/releases/tag/v{neu})).", ""]
    if konflikte:
        teile += ["## ⚠ Konflikte und offene Dateien (nicht übernommen)", "",
                  *[f"- [ ] {k}" for k in konflikte], "",
                  "Von Hand mit dem neuen Stand zusammenführen (im Blueprint: `apply.py --ziel . --aktualisieren "
                  "--unterschiede`) und in `[aktualisieren] eigene_dateien` eintragen, oder bewusst ersetzen "
                  "(`--ueberschreiben`). Bis dahin stehen sie in `.github/blueprint/DATEIEN` als «offen», und die "
                  "Konformität meldet das Projekt als teilweise aktualisiert.", ""]
    teile += ["## Änderungen", "", *([f"- {s}" for s in schritte] or ["- (keine Dateien)"]), ""]
    if hinweise:
        teile += ["<details><summary>Hinweise von apply.py</summary>", "", *[f"- {h}" for h in hinweise], "", "</details>", ""]
    if auto_merge and workflows and not konflikte and SEMVER.match(neu):
        teile += ["Dieser PR wird von selbst gemergt, sobald alle Prüfungen grün sind und das Projekt eigene Prüfungen hat. "
                  "Abschalten: `[aktualisieren] auto_merge = false`.", ""]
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
    if str(cfg.get("agenten", {}).get("skills_quelle", "") or "").strip() and token:
        env["BLUEPRINT_SKILLS_TOKEN"] = token     # nur für gemeinsame Skills aus einer Quelle (#167), evtl. privat
    tags = release_tags(source)
    if tags is None:                    # API nicht erreichbar: Tags als Rückfall (#143)
        print("::warning title=Blueprint aktualisieren::Releases des Blueprints nicht lesbar – Auswahl über die Tags.")
        tags = [l.split("refs/tags/")[-1] for l in git("ls-remote", "--tags", "--refs",
                                                        f"https://github.com/{source}.git", env=env).stdout.splitlines()]
    kanal = str(cfg.get("aktualisieren", {}).get("kanal", "stabil") or "stabil").lower()
    neu = neueste_version(tags, beta=kanal == "beta")
    if not neu or key(neu) <= key(alt):
        print(f"Blueprint-Stand {alt or '–'} ist aktuell (neuestes Release {neu or '–'}).")
        ueberholte_schliessen(repo, alt, bis_gleich=True, dry=dry)
        summary(f"### Blueprint aktualisieren\n\n✓ Stand {alt or '–'} ist aktuell.")
        return 0
    branch = f"blueprint/{neu}"
    nachholen = False
    if git("ls-remote", "--heads", "origin", branch, check=False).stdout.strip():
        prs = vorhandene_prs(repo, branch)
        if prs is None or prs:
            if prs:
                ueberholte_schliessen(repo, neu, dry=dry)
            print(f"::notice title=Blueprint aktualisieren::Branch {branch} gibt es schon"
                  + (f" mit Pull Request {prs[0]}" if prs else "") + " – Pull Request dazu prüfen (geschlossen: Branch "
                  "löschen, damit der nächste Lauf neu vorschlägt).")
            return 0
        nachholen = True        # Push gelang, der PR nicht (#138): PR zum vorhandenen Branch nachholen
    with tempfile.TemporaryDirectory() as tmp:
        bp = Path(tmp) / "blueprint"
        git("clone", "--quiet", "--filter=blob:none", "--no-checkout", f"https://github.com/{source}.git", str(bp),
            cwd=Path(tmp), env=env)
        git("checkout", "--quiet", f"v{neu}", cwd=bp, env=env)
        cmd = [sys.executable, str(bp / ".github" / "blueprint" / "apply.py"), "--ziel", str(ROOT), "--aktualisieren",
               "--nur-dateien"] + (["--repo", repo] if repo else []) + (["--probelauf"] if dry or nachholen else [])
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
        ausgabe = (r.stdout + r.stderr).strip()
        notes = release_notes((bp / "CHANGELOG.md").read_text(encoding="utf-8"), alt, neu)
    print(ausgabe)
    if r.returncode != 0:
        print(f"::error title=Blueprint aktualisieren::apply.py ist abgebrochen – Ausgabe oben, lokal beheben.")
        summary(f"### Blueprint aktualisieren {alt} → {neu}\n\n✗ apply.py abgebrochen\n\n```\n{ausgabe}\n```")
        return 1
    if nachholen:               # Probelauf gegen den Standard-Branch zeigt, was der vorhandene Branch enthält
        ausgabe = re.sub(r"(?m)^\(Probelauf\) ", "", ausgabe)
    text = pr_text(alt, neu, source, notes, ausgabe, workflows,
                   cfg.get("aktualisieren", {}).get("auto_merge", True) is True)
    if dry:
        summary(f"### Blueprint aktualisieren {alt} → {neu} (Probelauf)\n\n{text}")
        return 0
    if not workflows:
        print(f"::notice title=Blueprint aktualisieren::Blueprint {neu} ist verfügbar – kein Pull Request ohne Secret "
              "BLUEPRINT_ADMIN_TOKEN (siehe ANLEITUNG-EINSTELLUNGEN.md im Blueprint).")
        summary(f"### Blueprint aktualisieren {alt} → {neu}\n\nℹ Ohne Secret `BLUEPRINT_ADMIN_TOKEN` kein Pull "
                f"Request.\n\n{text}")
        return 0
    if nachholen:
        print(f"Branch {branch} gibt es schon, aber keinen Pull Request – wird nachgeholt.")
        return pr_anlegen(repo, branch, neu, alt, text)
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
    return pr_anlegen(repo, branch, neu, alt, text)


def vorhandene_prs(repo: str, branch: str) -> list[str] | None:
    """URLs der Pull Requests (offen oder geschlossen) zum Branch; None, wenn die Abfrage scheitert."""
    owner = repo.split("/", 1)[0]
    r = gh(f"repos/{repo}/pulls?state=all&head={owner}:{branch}")
    if r.returncode != 0:
        return None
    try:
        return [p.get("html_url", "") for p in json.loads(r.stdout or "[]")]
    except json.JSONDecodeError:
        return None


def ueberholte(prs: list[dict], repo: str, version: str, bis_gleich: bool = False) -> list[dict]:
    """Offene Update-PRs dieses Workflows («Blueprint X.Y.Z übernehmen» aus dem Branch blueprint/X.Y.Z), deren Stand älter
    ist als version; mit bis_gleich auch derselbe Stand, weil das Projekt ihn schon hat (#260)."""
    out = []
    for p in prs:
        kopf = p.get("head") or {}
        m = re.fullmatch(r"blueprint/(\d+\.\d+\.\d+(?:-beta\.\d+)?)", kopf.get("ref") or "")
        if not m or ((kopf.get("repo") or {}).get("full_name") or "").lower() != repo.lower() \
                or p.get("title") != f"Blueprint {m.group(1)} übernehmen":
            continue
        if key(m.group(1)) < key(version) or (bis_gleich and key(m.group(1)) == key(version)):
            out.append(p)
    return out


def ueberholte_schliessen(repo: str, version: str, bis_gleich: bool = False, dry: bool = False) -> None:
    """Überholte Update-PRs mit Kommentar schliessen (#260). Den Branch räumt branch-aufraeumen.yml später auf (#259).
    Fehler nur als Hinweis: Der neue Vorschlag ist wichtiger."""
    if not repo or not version:
        return
    r = gh(f"repos/{repo}/pulls?state=open&per_page=100", "--paginate", "--slurp")
    try:
        prs = [p for seite in json.loads(r.stdout or "[]") for p in seite] if r.returncode == 0 else None
    except json.JSONDecodeError:
        prs = None
    if prs is None:
        print("::notice title=Blueprint aktualisieren::Offene Pull Requests nicht lesbar – überholte nicht geschlossen.")
        return
    for p in ueberholte(prs, repo, version, bis_gleich):
        nr = p["number"]
        if dry:
            print(f"○ #{nr} «{p['title']}»: überholt, würde geschlossen")
            continue
        grund = (f"Das Projekt hat bereits den Blueprint-Stand {version}." if bis_gleich
                 else f"Überholt: Der neuere Stand {version} ist als eigener Pull Request vorgeschlagen.")
        if gh(f"repos/{repo}/pulls/{nr}", "-X", "PATCH", "-f", "state=closed").returncode != 0:
            print(f"::notice title=Blueprint aktualisieren::#{nr} ist überholt, liess sich aber nicht schliessen.")
            continue
        gh(f"repos/{repo}/issues/{nr}/comments", "-X", "POST", "-f",
           f"body={grund}\n\n_Geschlossen vom Workflow «Blueprint aktualisieren»._")
        print(f"✓ #{nr} «{p['title']}» geschlossen (überholt)")


def pr_anlegen(repo: str, branch: str, neu: str, alt: str, text: str) -> int:
    basis = json.loads(gh(f"repos/{repo}").stdout or "{}").get("default_branch", "main")
    p = gh(f"repos/{repo}/pulls", "-X", "POST", "-f", f"title=Blueprint {neu} übernehmen", "-f", f"head={branch}",
           "-f", f"base={basis}", "-f", f"body={text}")
    if p.returncode != 0:
        print(f"::error title=Blueprint aktualisieren::Pull Request nicht angelegt ({p.stderr.strip()[:300]}). "
              "Braucht BLUEPRINT_ADMIN_TOKEN «Pull requests: Read and write».")
        return 1
    url = json.loads(p.stdout).get("html_url", "")
    print(f"✓ Pull Request {url}")
    ueberholte_schliessen(repo, neu)
    summary(f"### Blueprint aktualisieren {alt} → {neu}\n\n✓ {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
