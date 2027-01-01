#!/usr/bin/env python3
"""Versionen und Releases nach dem GitHub-Blueprint (nur Python-Standardbibliothek, Python 3.11+).

    python3 .github/blueprint/release.py version              aktuelle Version
    python3 .github/blueprint/release.py planned              geplante nächste Version (Patch oder Minor)
    python3 .github/blueprint/release.py dev-version [--docker] [--build N]
                                                              DEV-Version: künftige Version mit Build und Zeit,
                                                              z. B. 0.10.0-dev.42+20261210.1548 (nur für DEV)
    python3 .github/blueprint/release.py build-info --stufe dev|beta|rc|stabil
                                                              APP_VERSION, APP_STUFE, APP_COMMIT für den Build
                                                              (Zeilen für $GITHUB_ENV, Beta-Stempel #114)
    python3 .github/blueprint/release.py build-info --laufzeit
                                                              Stufe zur Laufzeit (#154): ein Image für DEV, TEST und
                                                              PROD; APP_VERSION (DEV), APP_VERSION_RELEASE, APP_COMMIT;
                                                              APP_STUFE setzt der Stack je Umgebung
    python3 .github/blueprint/release.py stufe-pruefen --stufe beta|rc|stabil [--version X.Y.Z]
                                                              vor dem Ausrollen: passt die Stufe zur Version? (Exit 1)
    python3 .github/blueprint/release.py check                Version, CHANGELOG, Plugin-Versionen prüfen
    python3 .github/blueprint/release.py regel-pruefen [X.Y.Z]
                                                              Release-Regel für einen eigenen Release-Workflow
                                                              (Exit 1 mit Gründen, wenn kein Release entstehen darf);
                                                              dazu Hinweise zu offenen PRs und Branches (#211)
    python3 .github/blueprint/release.py aufraeumen-pruefen [X.Y.Z]
                                                              nur die Hinweise: offene PRs ohne Nachfolge-Meilenstein,
                                                              nicht gemergte Branches ohne PR (M8, M9; nie Exit 1)
    python3 .github/blueprint/release.py meilenstein-abschliessen [X.Y.Z]
                                                              nach dem eigenen finalen Release: Meilenstein schliessen,
                                                              nächsten anlegen, GitHub Pages neu bauen (#211)
    python3 .github/blueprint/release.py notes [X.Y.Z]        Abschnitt aus dem CHANGELOG (Text für das Release)
    python3 .github/blueprint/release.py set X.Y.Z [--commit] Version setzen, «Unveröffentlicht» → [X.Y.Z] – Datum
                                                              (erstes Release: X.Y.Z = Startversion ohne Tag geht)
    python3 .github/blueprint/release.py github-release [--sha SHA] [--nachtragen]
                                                              (nur in GitHub Actions) Tag + Release anlegen

«set» nur nach ausdrücklicher Freigabe durch die/den Projektverantwortliche:n. Tag und Release legt danach der
Workflow release.yml an. Bei einer finalen Version führt «set» auch die Tabelle «Unterstützte Versionen» in
SECURITY.md nach (zwischen den Markierungen <!-- blueprint:versionen -->).

Release-Dateien ([release_dateien] artefakte, z. B. Installer einer Desktop-Anwendung): Die Workflows aus
release_nach laden sie mit actions/upload-artifact hoch; «github-release» holt die passenden Artefakte dieses Commits,
legt SHA256SUMS.txt dazu, prüft sie auf Wunsch bei VirusTotal (Fund → kein Release) und hängt alles ans Release.
Mit versionierung.vorabversionen_aufraeumen = true werden nach einer finalen Version die Release-Einträge ihrer
Vorabversionen entfernt (Tags bleiben).

Release-Regel (#120): Eine finale Version X.Y.Z entsteht nur, wenn der Release-Meilenstein «X.Y.Z – …» existiert,
keine offenen Issues mehr hat und keines mehr auf «_3 Beta-Test» steht. Danach schliesst «github-release» den
Meilenstein und legt den nächsten an. Vorabversionen X.Y.Z-beta.N (TEST bzw. Kanal Beta) brauchen nur den Meilenstein.
DEV-Versionen (X.Y.Z-dev.N) bekommen nie Tag oder Release. Ausschalten: versionierung.meilenstein_pflicht = false.

Abschlussregeln (#211, docs/GITHUB-ABLAUF.md §7): Vor einer finalen Version meldet «github-release» bzw.
«regel-pruefen» offene Pull Requests ohne Nachfolge-Meilenstein (M8) und nicht gemergte Branches ohne Pull Request
(M9) als Hinweis, ohne das Release aufzuhalten. Nach der finalen Version startet es «pages.yml» ([pages] aktiv, M10),
weil die Seite sonst erst beim nächsten Monatslauf nachzieht. Der Nachfolge-Meilenstein braucht einen Kurztext (M2,
M7); «Konformität prüfen» meldet ihn, bis er gesetzt ist.

Eigener Release-Workflow (#124): Mit versionierung.release_workflow = "installer.yml" (o. ä.) legt das Projekt Tag und
Release selbst an; «github-release» tut dann nichts. Der eigene Workflow ruft «regel-pruefen» vor und
«meilenstein-abschliessen» nach dem Release auf (GH_TOKEN mit issues: read bzw. write, GH_REPO).
"""
from __future__ import annotations

import datetime
import glob
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))   # release_checks, cleanup
# Im Blueprint selbst gilt dessen eigene Konfiguration (Version in .github/blueprint/VERSION), in Projekten blueprint.toml
CONFIG = ROOT / ".github" / ("blueprint-repo.toml" if (ROOT / ".github" / "blueprint-repo.toml").exists() else "blueprint.toml")
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?$")
UNRELEASED = "## [Unveröffentlicht]"
SEC_START, SEC_END = "<!-- blueprint:versionen -->", "<!-- /blueprint:versionen -->"


PROPRIETAER = {"proprietär", "proprietaer", "proprietary", "alle rechte vorbehalten"}


def proprietaer(cfg: dict) -> bool:
    """Proprietäre Lizenz (projekt.lizenz «proprietär» bzw. «LicenseRef-…»): keine Sponsor-Seite nötig."""
    lic = str(cfg.get("projekt", {}).get("lizenz", "")).strip()
    return lic.lower() in PROPRIETAER or lic.startswith("LicenseRef-")


def vertraulich(cfg: dict) -> bool:
    """Schutzbedarf «vertraulich» oder «geheim»: GitHub Pages ist freiwillig, weil die Seite öffentlich ist."""
    return str(cfg.get("datenschutz", {}).get("schutzbedarf", "")).strip().lower() in ("vertraulich", "geheim")


def pages_ordner(cfg: dict) -> str:
    """Ordner für GitHub Pages ([pages] ordner), überall mit derselben Vorgabe «site» (#221)."""
    roh = str(cfg.get("pages", {}).get("ordner", "") or "").strip().replace("\\", "/")
    return posixpath.normpath(roh.strip("/") or ".") if roh else "site"


def pages_ordner_problem(cfg: dict) -> str:
    """Grund, warum dieser Ordner nicht veröffentlicht werden darf; leer, wenn er in Ordnung ist (#221)."""
    ordner = pages_ordner(cfg)
    if ordner == "." or ordner.split("/")[0] == "..":
        return f"[pages] ordner = \"{cfg['pages']['ordner']}\" würde das ganze Repository veröffentlichen"
    if ordner.lower() == "docs":
        return ("[pages] ordner = \"docs\" würde interne Doku veröffentlichen (Übergabe, Projektstand, Datenschutz); "
                "die Seite ist auch bei privaten Repositorys öffentlich")
    return ""


def config() -> dict:
    with open(CONFIG, "rb") as fh:
        return tomllib.load(fh)


def version_file(cfg: dict, root: Path = ROOT) -> Path:
    return root / cfg.get("versionierung", {}).get("datei", "VERSION")


# --- Versionsdatei lesen/schreiben ----------------------------------------------------------------------------

def _patterns(name: str) -> list[re.Pattern]:
    if name.endswith(".py"):
        return [re.compile(r'^(VERSION\s*=\s*["\'])([^"\']+)(["\'])', re.M), re.compile(r'^(__version__\s*=\s*["\'])([^"\']+)(["\'])', re.M)]
    if name.endswith(".toml"):
        return [re.compile(r'^(version\s*=\s*")([^"]+)(")', re.M)]
    return []


def read_version(cfg: dict, root: Path = ROOT) -> str:
    path = version_file(cfg, root)
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return str(json.loads(text).get("version", ""))
    for pattern in _patterns(path.name):
        m = pattern.search(text)
        if m:
            return m.group(2)
    return text.strip()


def write_version(cfg: dict, version: str) -> None:
    path = version_file(cfg)
    if path.suffix == ".json":
        text = path.read_text(encoding="utf-8")
        new, n = re.subn(r'("version"\s*:\s*")[^"]*(")', lambda m: m.group(1) + version + m.group(2), text, count=1)
        if n != 1:
            raise ValueError(f"{path.name}: kein Feld «version» gefunden.")
        path.write_text(new, encoding="utf-8")
        return
    for pattern in _patterns(path.name):
        text = path.read_text(encoding="utf-8")
        new, n = pattern.subn(lambda m: m.group(1) + version + m.group(3), text, count=1)
        if n == 1:
            path.write_text(new, encoding="utf-8")
            return
    if _patterns(path.name):
        raise ValueError(f"{path.name}: keine Versionszeile gefunden.")
    path.write_text(version + "\n", encoding="utf-8")


def lockfile(cfg: dict, root: Path = ROOT) -> Path | None:
    """package-lock.json neben einer package.json als Versionsdatei (#191); sonst None."""
    path = version_file(cfg, root)
    lock = path.with_name("package-lock.json")
    return lock if path.name == "package.json" and lock.exists() else None


def lockfile_versionen(lock: Path) -> tuple[str, str]:
    """(oberste «version», packages[""].version) aus package-lock.json."""
    daten = json.loads(lock.read_text(encoding="utf-8"))
    return str(daten.get("version", "")), str((daten.get("packages") or {}).get("", {}).get("version", ""))


def lockfile_setzen(lock: Path, version: str) -> bool:
    """Version in package-lock.json nachführen (#191), Format wie npm (2 Leerzeichen, Zeilenende); True = geändert."""
    text = lock.read_text(encoding="utf-8")
    daten = json.loads(text)
    vorher = json.dumps(daten)
    if "version" in daten:
        daten["version"] = version
    wurzel = (daten.get("packages") or {}).get("")
    if isinstance(wurzel, dict) and "version" in wurzel:
        wurzel["version"] = version
    if json.dumps(daten) == vorher:
        return False
    lock.write_text(json.dumps(daten, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


# --- SemVer und CHANGELOG ------------------------------------------------------------------------------------

def key(v: str):
    m = SEMVER.match(v or "")
    if not m:
        raise ValueError(f"«{v}» ist keine gültige Version (MAJOR.MINOR.PATCH).")
    pre = m.group(4)
    ids = tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in pre.lstrip("-").split(".")) if pre else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, ids)


def changelog() -> str:
    path = ROOT / "CHANGELOG.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def unreleased_text(text: str) -> str:
    start = text.find(UNRELEASED)
    if start < 0:
        return ""
    rest = text[start + len(UNRELEASED):]
    m = re.search(r"^## \[", rest, re.M)
    return rest[: m.start() if m else len(rest)].strip()


def notes(text: str, version: str) -> str:
    m = re.search(r"^## \[" + re.escape(version) + r"\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def release_text(text: str) -> str:
    """CHANGELOG-Text für GitHub-Releases: Folgezeilen eines Listenpunkts anhängen. Im CHANGELOG sind Zeilen bei 120
    Zeichen umbrochen; GitHub zeigt in Releases jeden Zeilenumbruch an, das ergäbe zerhackte Absätze (#52)."""
    return re.sub(r"\n[ \t]+(?=\S)", " ", text)


TRENNER = "\n\n---\n"


def body_mit_notes(body: str, neu: str) -> str:
    """Release-Text mit neuen Notes; was nach dem Trenner steht (Prüfsummen, SBOM, VirusTotal, «Rückwirkend»), bleibt."""
    i = (body or "").find(TRENNER)
    return neu + (body[i:] if i >= 0 else "")


def notes_nachfuehren(repo: str, text: str) -> list[str]:
    """Texte bestehender Releases aus dem CHANGELOG nachführen, wenn sich dort der Abschnitt der Version geändert hat
    (#52). Angehängte Dateien und der Zusatz nach «---» bleiben. → nachgeführte Tags."""
    geaendert: list[str] = []
    page = 1
    while True:
        r = gh("api", f"repos/{repo}/releases?per_page=100&page={page}", check_ok=False)
        if r.returncode != 0:
            print(f"::warning title=Release-Texte::Releases nicht lesbar ({r.stderr.strip()[:200]})")
            return geaendert
        releases = json.loads(r.stdout or "[]")
        for rel in releases:
            tag = rel.get("tag_name", "")
            n = notes(text, tag[1:]) if tag.startswith("v") else ""
            if not n:
                continue
            neu = body_mit_notes(rel.get("body") or "", release_text(n))
            if neu.strip() != (rel.get("body") or "").replace("\r\n", "\n").strip():
                gh("api", "-X", "PATCH", f"repos/{repo}/releases/{rel['id']}", "-f", f"body={neu}", "--silent")
                geaendert.append(tag)
        if len(releases) < 100:
            break
        page += 1
    for tag in geaendert:
        print(f"✓ Release-Text {tag} aus dem CHANGELOG nachgeführt")
    return geaendert


def planned(version: str, text: str) -> str:
    m = SEMVER.match(version or "")
    if not m:
        return version
    if m.group(4):
        return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
    titles = {t.strip() for t in re.findall(r"^### (.+)$", unreleased_text(text), re.M)}
    if titles and titles <= {"Behoben"}:
        return f"{m.group(1)}.{m.group(2)}.{int(m.group(3)) + 1}"
    return f"{m.group(1)}.{int(m.group(2)) + 1}.0"


def ist_dev(version: str) -> bool:
    """DEV-Version (X.Y.Z-dev.N…): nur für DEV-Instanzen, nie Tag oder Release (#120)."""
    m = SEMVER.match((version or "").split("+", 1)[0])
    return bool(m and m.group(4) and m.group(4)[1:].split(".")[0] == "dev")


BETA_LABEL = "_3 Beta-Test"


def basis(version: str) -> str:
    """X.Y.Z ohne Vorabversion und Build-Info."""
    m = SEMVER.match((version or "").split("+", 1)[0])
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}" if m else ""


def meilenstein_zu(version: str, meilensteine: list[dict]) -> dict | None:
    """Release-Meilenstein «X.Y.Z – …» (oder genau «X.Y.Z») zur Version; der offene zuerst."""
    b = basis(version)
    treffer = [m for m in meilensteine if (t := str(m.get("title", ""))) == b or t.startswith(f"{b} ")]
    return sorted(treffer, key=lambda m: m.get("state") != "open")[0] if treffer else None


def meilenstein_regel(version: str, meilenstein: dict | None, beta_issues: list[int],
                      offene: list[int] | None = None) -> list[str]:
    """Release-Regel (#120) → Gründe, warum (noch) kein Release entsteht; leer = in Ordnung.
    Final: Meilenstein vorhanden, keine offenen Issues, keines mehr auf «_3 Beta-Test». Vorabversion: Meilenstein.
    offene: selbst gezählte offene Issues (#190); None = Zähler des Meilensteins (kann bei GitHub veralten)."""
    b = basis(version)
    if meilenstein is None:
        return [f"Release-Meilenstein «{b} – …» fehlt – anlegen und die Issues dieser Version zuordnen"]
    if "-" in version.split("+", 1)[0]:
        return []
    gruende = []
    offen = len(offene) if offene is not None else int(meilenstein.get("open_issues", 0) or 0)
    if offen:
        nummern = f" ({', '.join(f'#{n}' for n in offene[:10])})" if offene else ""
        gruende.append(f"Meilenstein «{meilenstein.get('title')}» hat noch {offen} offene(s) Issue(s){nummern} – erst "
                       "testen und schliessen (oder in den nächsten Meilenstein verschieben)")
    if beta_issues:
        gruende.append(f"noch auf «{BETA_LABEL}»: " + ", ".join(f"#{n}" for n in beta_issues[:10]))
    return gruende


def naechster_meilenstein(version: str, meilensteine: list[dict]) -> str:
    """Titel des nächsten Release-Meilensteins nach der finalen Version (nächste Minor); leer, wenn schon ein offener
    Release-Meilenstein mit höherer Version existiert."""
    b = basis(version)
    hoeher = [m for m in meilensteine if m.get("state") == "open"
              and (mm := re.match(r"^(\d+\.\d+\.\d+)(?: |$)", str(m.get("title", "")))) and key(mm.group(1)) > key(b)]
    if hoeher:
        return ""
    major, minor, _ = (int(x) for x in b.split("."))
    return f"{major}.{minor + 1}.0"


def kuenftige_version(version: str, text: str, meilensteine: list[dict] | None = None) -> str:
    """Künftige Version für DEV-Builds: der kleinste offene Release-Meilenstein über der aktuellen Version, sonst
    «planned» (Patch, wenn nur «Behoben», sonst Minor)."""
    b = basis(version)
    if not b:
        return version
    if "-" in version.split("+", 1)[0]:
        return b                                        # Vorabversion: die finale Version ist die künftige
    kandidaten = [mm.group(1) for m in meilensteine or [] if m.get("state") == "open"
                  and (mm := re.match(r"^(\d+\.\d+\.\d+)(?: |$)", str(m.get("title", "")))) and key(mm.group(1)) > key(b)]
    return min(kandidaten, key=key) if kandidaten else planned(version, text)


def dev_version(kuenftig: str, build: int, zeit: datetime.datetime, docker: bool = False) -> str:
    """0.10.0-dev.42+20261210.1548 (SemVer: Build-Info nach «+»); für Docker-Tags «_» statt «+»."""
    return f"{kuenftig}-dev.{build}{'_' if docker else '+'}{zeit:%Y%m%d.%H%M}"


STUFEN = ("dev", "beta", "rc", "stabil")


def build_info(stufe: str, version: str, commit: str) -> dict[str, str]:
    """Werte für den Build (#114): APP_VERSION, APP_STUFE (dev | beta | rc | stabil) und APP_COMMIT (7 Zeichen).
    Die Anwendung zeigt «APP_VERSION (APP_COMMIT)» mit Stempel, bei «stabil» nur die Version ohne Stempel.
    DEV gehört nur auf DEV, beta/rc nur auf TEST, stabil auf PROD."""
    if stufe not in STUFEN:
        raise ValueError(f"Stufe «{stufe}» unbekannt – erlaubt: {', '.join(STUFEN)}")
    vorab = "-" in version.split("+", 1)[0]
    if stufe == "stabil" and vorab:
        raise ValueError(f"{version} ist eine Vorabversion – PROD bzw. «stabil» nur mit einer finalen Version")
    if stufe in ("beta", "rc") and not vorab:
        raise ValueError(f"{version} ist final – für «{stufe}» zuerst die Vorabversion setzen (z. B. {version}-{stufe}.1)")
    return {"APP_VERSION": version, "APP_STUFE": stufe, "APP_COMMIT": (commit or "")[:7]}


def stufe_pruefen(stufe: str, version: str) -> None:
    """Regel «beta/rc nur mit Vorabversion, stabil nur final» für die Laufzeit-Variante (#154); dev passt immer."""
    if stufe != "dev":
        build_info(stufe, version, "")


STEMPEL = {"dev": "DEV", "beta": "Beta", "rc": "RC"}


def laufzeit_anzeige(stufe: str | None, app_version: str, release_version: str) -> dict[str, str]:
    """Was die Anwendung bei der Stufe zur Laufzeit zeigt (#154), Vorgabe für die Umsetzung im Projekt.

    APP_STUFE fehlt oder ist unbekannt → dev. dev: APP_VERSION ohne Build-Info nach «+» und Stempel «DEV»;
    beta/rc: Version aus der Versionsdatei mit Stempel; stabil: finale Version ohne Stempel. Steht bei «stabil» eine
    Vorabversion in der Versionsdatei, bleibt der Stempel (nie ein Vorab-Stand ohne Stempel)."""
    stufe = stufe if stufe in STUFEN else "dev"
    if stufe == "dev":
        return {"version": app_version.split("+", 1)[0], "stempel": STEMPEL["dev"]}
    vorab = "-" in release_version.split("+", 1)[0]
    if stufe == "stabil":
        if not vorab:
            return {"version": release_version, "stempel": ""}
        stufe = "rc" if "-rc" in release_version else "beta"
    return {"version": release_version, "stempel": STEMPEL[stufe]}


def jetzt() -> datetime.datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo(os.environ.get("BLUEPRINT_ZEITZONE", "Europe/Zurich")))
    except Exception:  # noqa: BLE001 – ohne Zeitzonendaten UTC
        return datetime.datetime.now(datetime.timezone.utc)


def build_nummer() -> int:
    """GITHUB_RUN_NUMBER, sonst die Commits seit dem letzten Versions-Tag (lokal)."""
    if os.environ.get("GITHUB_RUN_NUMBER", "").isdigit():
        return int(os.environ["GITHUB_RUN_NUMBER"])
    tag = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*")
    n = git("rev-list", "--count", f"{tag}..HEAD" if tag else "HEAD")
    return int(n) if n and n.isdigit() else 0


def meilensteine_lesen(repo: str) -> list[dict] | None:
    r = gh("api", f"repos/{repo}/milestones?state=all&per_page=100", check_ok=False)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout or "[]")
    except ValueError:
        return None


def beta_issues(repo: str, meilenstein: dict) -> list[int]:
    """Offene Issues im Meilenstein auf «_3 Beta-Test». Ein geschlossenes Issue gilt nie als im Beta-Test, auch wenn
    das Label (noch) dran ist (#207)."""
    r = gh("api", f"repos/{repo}/issues?milestone={meilenstein['number']}&state=open&per_page=100",
           "--jq", f'[.[] | select(.pull_request == null) | select(any(.labels[]; .name == "{BETA_LABEL}")) | .number]',
           check_ok=False)
    try:
        return json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except ValueError:
        return []


def offene_issues(repo: str, meilenstein: dict) -> list[int] | None:
    """Offene Issues im Meilenstein, selbst gezählt (ohne Pull Requests); None = nicht lesbar (#190)."""
    r = gh("api", f"repos/{repo}/issues?milestone={meilenstein['number']}&state=open&per_page=100",
           "--jq", "[.[] | select(.pull_request == null) | .number]", check_ok=False)
    try:
        return json.loads(r.stdout or "[]") if r.returncode == 0 else None
    except ValueError:
        return None


def zaehler_hinweis(meilenstein: dict, offene: list[int] | None) -> str:
    """Hinweis, wenn der Zähler offener Issues von GitHub von der eigenen Zählung abweicht (#190); sonst leer."""
    zaehler = int(meilenstein.get("open_issues", 0) or 0)
    if offene is None or zaehler == len(offene):
        return ""
    return (f"::notice title=Meilenstein::GitHub zählt im Meilenstein «{meilenstein.get('title')}» {zaehler} offene(s) "
            f"Issue(s), tatsächlich offen sind {len(offene)} – es gilt die eigene Zählung")


def meilenstein_pruefen(cfg: dict, repo: str, version: str) -> tuple[list[str], dict | None, list[dict]]:
    """Release-Regel gegen GitHub prüfen → (Gründe gegen das Release, Meilenstein, alle Meilensteine)."""
    if not cfg.get("versionierung", {}).get("meilenstein_pflicht", True):
        return [], None, []
    ms = meilensteine_lesen(repo)
    if ms is None:
        return ["Meilensteine nicht lesbar (Workflow braucht «issues: read»)"], None, []
    m = meilenstein_zu(version, ms)
    if not m or "-" in version:
        return meilenstein_regel(version, m, []), m, ms
    offene = offene_issues(repo, m)
    if hinweis := zaehler_hinweis(m, offene):
        print(hinweis)
    return meilenstein_regel(version, m, beta_issues(repo, m), offene), m, ms


def meilenstein_abschliessen(repo: str, version: str, m: dict | None, ms: list[dict]) -> None:
    """Nach dem finalen Release: Meilenstein schliessen und den nächsten anlegen (#120). Fehler nur als Warnung."""
    if m and m.get("state") == "open":
        r = gh("api", "-X", "PATCH", f"repos/{repo}/milestones/{m['number']}", "-f", "state=closed", "--silent", check_ok=False)
        print(f"✓ Meilenstein «{m['title']}» geschlossen" if r.returncode == 0
              else f"::warning title=Meilenstein::«{m['title']}» nicht geschlossen ({r.stderr.strip()[:200]})")
    neu = naechster_meilenstein(version, ms)
    if neu:
        r = gh("api", "-X", "POST", f"repos/{repo}/milestones", "-f", f"title={neu}", "-f",
               f"description=Nächste Version nach {version} – Titel um den Kurztext zum Hauptfokus ergänzen "
               f"(«{neu} – Thema», Pflicht nach docs/GITHUB-ABLAUF.md §7, M2)",
               "--silent", check_ok=False)
        print(f"::warning title=Meilenstein::«{neu}» angelegt – Kurztext zum Hauptfokus ergänzen («{neu} – Thema», M2)"
              if r.returncode == 0 else f"::warning title=Meilenstein::«{neu}» nicht angelegt ({r.stderr.strip()[:200]})")


def nachfolger(version: str, meilensteine: list[dict]) -> list[dict]:
    """Offene Release-Meilensteine mit höherer Version als «version» (Nachfolger nach M7/M8)."""
    b = basis(version)
    return [m for m in meilensteine if m.get("state") == "open"
            and (mm := re.match(r"^(\d+\.\d+\.\d+)(?: |$)", str(m.get("title", "")))) and key(mm.group(1)) > key(b)]


def prs_ohne_nachfolger(version: str, prs: list[dict], meilensteine: list[dict]) -> list[int]:
    """Offene Pull Requests ohne Nachfolge-Meilenstein (M8): gemergt, geschlossen oder verschoben sein muss jeder."""
    ziele = {m.get("number") for m in nachfolger(version, meilensteine)}
    return [p["number"] for p in prs if (p.get("milestone") or {}).get("number") not in ziele]


def branches_offen(branches: list[str], standard: str, mit_pr: set[str], vorsprung) -> list[str]:
    """Branches mit eigenen, nicht gemergten Commits und ohne offenen Pull Request (M9). vorsprung(name) → Anzahl
    Commits vor dem Standard-Branch (None = nicht lesbar, zählt nicht)."""
    return [b for b in branches if b != standard and b not in mit_pr and (vorsprung(b) or 0) > 0]


def aufraeumen_hinweise(repo: str, version: str, meilensteine: list[dict], standard: str = "main",
                        hoechstens: int = 30) -> list[str]:
    """Hinweise vor einer finalen Version (#211, M8, M9) – nie ein Grund gegen das Release."""
    if "-" in version.split("+", 1)[0]:
        return []
    out: list[str] = []
    r = gh("api", f"repos/{repo}/pulls?state=open&per_page=100", check_ok=False)
    try:
        prs = json.loads(r.stdout or "[]") if r.returncode == 0 else None
    except ValueError:
        prs = None
    if prs is None:
        out.append("Offene Pull Requests nicht lesbar – Aufräumen von Hand prüfen (M8)")
        prs = []
    ohne = prs_ohne_nachfolger(version, prs, meilensteine)
    if ohne:
        out.append(f"{len(ohne)} offene(r) Pull Request(s) ohne Nachfolge-Meilenstein: "
                   + ", ".join(f"#{n}" for n in ohne[:10]) + " – mergen, schliessen oder in die nächste Version (M8)")
    r = gh("api", f"repos/{repo}/branches?per_page=100", "--jq", "[.[].name]", check_ok=False)
    try:
        branches = json.loads(r.stdout or "[]") if r.returncode == 0 else None
    except ValueError:
        branches = None
    if branches is None:
        out.append("Branches nicht lesbar – Aufräumen von Hand prüfen (M9)")
        return out
    mit_pr = {(p.get("head") or {}).get("ref") for p in prs}

    def vorsprung(name: str) -> int | None:
        rr = gh("api", f"repos/{repo}/compare/{standard}...{urllib.parse.quote(name, safe='')}", "--jq", ".ahead_by",
                check_ok=False)
        return int(rr.stdout.strip()) if rr.returncode == 0 and rr.stdout.strip().isdigit() else None

    kandidaten = [b for b in branches if b != standard and b not in mit_pr]
    offen = branches_offen(kandidaten[:hoechstens], standard, mit_pr, vorsprung)
    if offen:
        mehr = f" (nur die ersten {hoechstens} geprüft)" if len(kandidaten) > hoechstens else ""
        out.append(f"{len(offen)} Branch(es) mit nicht gemergten Commits und ohne Pull Request{mehr}: "
                   + ", ".join(offen[:10]) + " – nur nach Rückfrage löschen (M9)")
    return out


def pages_starten(cfg: dict, version: str) -> bool:
    """Nach einer finalen Version GitHub Pages neu bauen (#211, M10): «pages.yml» per workflow_dispatch, wenn
    [pages] aktiv ist und der Workflow im Projekt liegt. Fehler nur als Warnung."""
    if "-" in version.split("+", 1)[0] or not cfg.get("pages", {}).get("aktiv"):
        return False
    if not (ROOT / ".github" / "workflows" / "pages.yml").is_file():
        return False
    if problem := pages_ordner_problem(cfg):
        print(f"::warning title=GitHub Pages::Nicht neu gebaut: {problem} – ordner = \"site\" setzen (#221)")
        return False
    ref = cfg.get("repository", {}).get("standard_branch", "main") or "main"
    r = gh("workflow", "run", "pages.yml", "--ref", ref, check_ok=False)
    if r.returncode == 0:
        print(f"✓ GitHub Pages wird für {version} neu gebaut (pages.yml)")
        return True
    print(f"::warning title=GitHub Pages::pages.yml nicht gestartet ({(r.stderr or '').strip()[:200]}) – von Hand "
          "starten (M10)")
    return False


# --- Git -----------------------------------------------------------------------------------------------------

def git(*args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() if r.returncode == 0 else None


def plugin_version(v: str) -> str | None:
    if re.fullmatch(r"\d+\.\d+", v or ""):
        v += ".0"
    return v if SEMVER.match(v or "") else None


def check(cfg: dict) -> list[str]:
    errors = []
    version = read_version(cfg)
    text = changelog()
    if not SEMVER.match(version):
        errors.append(f"{version_file(cfg).name}: «{version}» ist keine gültige Version.")
    if (lock := lockfile(cfg)) is not None:
        for wert in sorted({v for v in lockfile_versionen(lock) if v and v != version}):
            errors.append(f"package-lock.json: Version {wert} statt {version} wie in package.json – "
                          "«release.py set» bzw. «npm install --package-lock-only» nachführen (#191).")
    if UNRELEASED not in text:
        errors.append("CHANGELOG.md: Abschnitt «## [Unveröffentlicht]» fehlt.")
    elif SEMVER.match(version) and "-" not in version and f"## [{version}]" not in text and git("tag", "-l", "v[0-9]*"):
        errors.append(f"CHANGELOG.md: Abschnitt für Version {version} fehlt.")
    patterns = cfg.get("versionierung", {}).get("plugin_manifeste", [])
    patterns = [patterns] if isinstance(patterns, str) else list(patterns)
    patterns = [p for p in patterns if p]
    if patterns:
        tag = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*")
        changed = set((git("diff", "--name-only", tag, "HEAD") or "").splitlines()) if tag else set()
        manifests = sorted({m for p in patterns for m in glob.glob(str(ROOT / p))})
        for manifest in manifests:
            rel = os.path.relpath(manifest, ROOT)
            folder = os.path.dirname(rel)
            current = plugin_version(str(json.loads(Path(manifest).read_text(encoding="utf-8")).get("version", "")))
            if current is None:
                errors.append(f"{rel}: «version» fehlt oder ist ungültig (z. B. 1.0 oder 1.0.1).")
                continue
            if tag and any(f.startswith(folder + "/") for f in changed):
                old = git("show", f"{tag}:{rel}")
                before = plugin_version(str(json.loads(old).get("version", ""))) if old else None
                if before and key(current) <= key(before):
                    errors.append(f"{rel}: geändert seit {tag}, aber «version» ist noch {current} – bitte erhöhen.")
    return errors


def security_table(version: str) -> str:
    """Tabelle «Unterstützte Versionen»: die aktuelle Minor-Reihe wird unterstützt, ältere nicht."""
    m = SEMVER.match(version)
    line = f"{m.group(1)}.{m.group(2)}"
    import formatieren                                   # Tabelle wie Prettier/Oxfmt (#91)
    tabelle = formatieren.markdown(f"| Version | Unterstützt |\n| --- | --- |\n| {line}.x | ✅ |\n| < {line} | ❌ |\n")
    return f"{SEC_START}\n\n{tabelle}\n{SEC_END}"


def update_security(version: str) -> bool:
    path = ROOT / "SECURITY.md"
    if "-" in version or not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    if SEC_START not in text or SEC_END not in text:
        return False
    new = re.sub(re.escape(SEC_START) + r".*?" + re.escape(SEC_END), lambda _m: security_table(version), text, flags=re.S)
    if new == text:
        return False
    path.write_text(new, encoding="utf-8")
    return True


def local_or_remote_tag(tag: str) -> bool:
    """Gibt es den Tag lokal oder auf origin? (Ohne Remote zählt nur der lokale Tag.)"""
    return bool(git("tag", "-l", tag)) or bool(git("ls-remote", "--tags", "origin", f"refs/tags/{tag}"))


def set_version(cfg: dict, version: str, commit: bool) -> None:
    if not SEMVER.match(version):
        raise ValueError(f"«{version}» ist keine gültige Version (z. B. 0.2.0).")
    if ist_dev(version):
        raise ValueError(f"«{version}» ist eine DEV-Version – die steht nie in der Versionsdatei (release.py dev-version).")
    current = read_version(cfg)
    first = SEMVER.match(current or "") and key(version) == key(current) and not local_or_remote_tag(f"v{version}")
    if SEMVER.match(current or "") and key(version) <= key(current) and not first:
        raise ValueError(f"Die neue Version muss grösser sein als die aktuelle ({current}).")
    text = changelog()
    if f"## [{version}]" in text:
        raise ValueError(f"Version {version} steht schon im CHANGELOG.")
    if not unreleased_text(text):
        raise ValueError("Unter «Unveröffentlicht» stehen keine Änderungen – nichts zu veröffentlichen.")
    if "-" not in version:
        today = datetime.date.today().isoformat()
        (ROOT / "CHANGELOG.md").write_text(text.replace(UNRELEASED, f"{UNRELEASED}\n\n## [{version}] – {today}", 1), encoding="utf-8")
    if first:   # erstes Release mit der Startversion: Versionsdatei stimmt schon, nur der CHANGELOG-Abschnitt fehlt
        print(f"✓ {version_file(cfg).name}: {version} (Startversion, noch ohne Tag)")
    else:
        write_version(cfg, version)
        print(f"✓ {version_file(cfg).name}: {current} → {version}")
    files = [str(version_file(cfg).relative_to(ROOT)), "CHANGELOG.md"]
    if (lock := lockfile(cfg)) is not None and lockfile_setzen(lock, version):
        files.append(str(lock.relative_to(ROOT)))
        print(f"✓ {lock.name}: {version}")
    if update_security(version):
        files.append("SECURITY.md")
        print(f"✓ SECURITY.md: unterstützte Versionen ab {version.rsplit('.', 1)[0]}.x")
    if commit:
        if git("add", *files) is None or git("commit", "-q", "-m", f"Version {version}") is None:
            raise RuntimeError("git commit fehlgeschlagen.")
        print(f"✓ Commit «Version {version}» – jetzt pushen; Tag und Release legt der Workflow «release» an.")


# --- GitHub Actions: Tag + Release ---------------------------------------------------------------------------

def gh(*args: str, check_ok: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if check_ok and r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])} …: {r.stderr.strip()}")
    return r


def tag_exists(repo: str, tag: str) -> bool:
    return gh("api", f"repos/{repo}/git/ref/tags/{tag}", "--silent", check_ok=False).returncode == 0


def release_exists(repo: str, tag: str) -> bool:
    """Gibt es zum Tag ein veröffentlichtes Release (Entwürfe zählen nicht)?"""
    return gh("api", f"repos/{repo}/releases/tags/{tag}", "--silent", check_ok=False).returncode == 0


def tag_commit(repo: str, tag: str) -> str:
    """Commit, auf den ein Tag zeigt (auch bei annotierten Tags); leer, wenn unbekannt."""
    r = gh("api", f"repos/{repo}/commits/{tag}", "--jq", ".sha", check_ok=False)
    return r.stdout.strip() if r.returncode == 0 else ""


def wait_for(repo: str, sha: str, workflows: list[str], minutes: int = 45, grace: int = 5) -> list[int] | None:
    """Wartet, bis die genannten Workflows für diesen Commit fertig sind → IDs der grünen Läufe. None = kein Release
    jetzt (Workflow nicht grün oder für diesen Commit gar nicht gelaufen, z. B. reine Doku-Änderung)."""
    start = time.time()
    ids: list[int] = []
    for name in workflows:
        while True:
            r = gh("api", f"repos/{repo}/actions/runs?head_sha={sha}&per_page=50", "--jq",
                   f'[.workflow_runs[] | select(.name == "{name}")][0] | "\\(.status) \\(.conclusion) \\(.id)"', check_ok=False)
            state, _, run_id = r.stdout.strip().rpartition(" ")
            if state.startswith("completed"):
                if state != "completed success":
                    print(f"::notice title=Kein Release::Workflow «{name}» für {sha[:7]} ist nicht grün ({state}). Das Release entsteht beim nächsten grünen Push.")
                    return None
                print(f"✓ {name} grün")
                ids.append(int(run_id))
                break
            if state in ("", "null", "null null") and time.time() - start > grace * 60:
                print(f"::notice title=Kein Release::Workflow «{name}» lief für {sha[:7]} nicht. Das Release entsteht beim nächsten Push mit «{name}» oder von Hand (Run workflow).")
                return None
            if time.time() - start > minutes * 60:
                print(f"::warning title=Kein Release::Workflow «{name}» für {sha[:7]} nicht rechtzeitig fertig.")
                return None
            time.sleep(20)
    return ids


def release_files(cfg: dict, run_ids: list[int], folder: Path) -> tuple[list[Path], str]:
    """Artefakte der grünen Läufe holen, prüfen → (Dateien fürs Release, Zusatztext für die Versionshinweise)."""
    rd = cfg.get("release_dateien", {})
    patterns = [p for p in rd.get("artefakte", []) if p]
    if not patterns:
        return [], ""
    if not run_ids:
        raise RuntimeError("[release_dateien] artefakte gesetzt, aber versionierung.release_nach nennt keinen Workflow, der sie hochlädt.")
    raw = folder / "_artefakte"
    for run_id in run_ids:
        for pattern in patterns:
            gh("run", "download", str(run_id), "-p", pattern, "-D", str(raw), check_ok=False)
    files: list[Path] = []
    for f in sorted(p for p in raw.rglob("*") if p.is_file()) if raw.exists() else []:
        target = folder / f.name
        if target.exists():
            raise RuntimeError(f"Release-Datei {f.name} kommt mehrfach vor – Namen in den Artefakten eindeutig machen.")
        shutil.move(str(f), target)
        files.append(target)
    if not files:
        raise RuntimeError(f"Keine Artefakte zu {', '.join(patterns)} in den Läufen {', '.join(map(str, run_ids))} – kein Release.")
    import release_checks  # noqa: E402  (Prüfsummen, VirusTotal)
    extra = []
    if rd.get("virustotal", False):
        key = os.environ.get("VIRUSTOTAL_API_KEY", "").strip()
        if not key or key == "NOCH-NICHT-GESETZT":                  # Platzhalter aus advanced.py
            print("::notice title=VirusTotal::Kein Secret VIRUSTOTAL_API_KEY – Prüfung übersprungen")
        else:
            results = [release_checks.scan(str(f), key) for f in files]
            bad = [r for r in results if release_checks.flagged(r["stats"])]
            for r in bad:
                print(f"::error title=VirusTotal::{r['name']}: {release_checks.flagged(r['stats'])} Scanner melden etwas ({r['link']})")
            if bad:
                raise RuntimeError("VirusTotal meldet Funde – Release angehalten. Prüfen, danach von Hand «release» starten.")
            extra.append(release_checks.report_md(results).strip())
    if rd.get("pruefsummen", True):
        release_checks.write_sums(str(folder))
        files.append(folder / release_checks.SUMS)
        extra.append(f"Prüfsummen: `{release_checks.SUMS}` (prüfen mit `sha256sum -c {release_checks.SUMS}`).")
    print(f"✓ {len(files)} Release-Datei(en): {', '.join(f.name for f in files)}")
    return files, "\n\n".join(e for e in extra if e)


def title(cfg: dict, version: str) -> str:
    return cfg.get("versionierung", {}).get("release_titel", "{kurz} {version}").format(
        kurz=cfg.get("projekt", {}).get("kurz", "Version"), name=cfg.get("projekt", {}).get("name", ""), version=version)


def eigener_release(cfg: dict) -> str:
    """Name des eigenen Release-Workflows (versionierung.release_workflow, #124); leer = release.yml des Blueprints."""
    name = str(cfg.get("versionierung", {}).get("release_workflow", "release.yml") or "release.yml").strip()
    return "" if name in ("release.yml", ".github/workflows/release.yml") else name


def release_gate(cfg: dict) -> tuple[str, str]:
    """Welche Prüfungen gehen einem Release voraus? → ("ok" | "ausnahme" | "warnung", Text).
    Leeres versionierung.release_nach ist nur mit Begründung in versionierung.ohne_pruefung eine gewollte Ausnahme.
    Mit eigenem Release-Workflow (#124) ist dieser dafür zuständig."""
    v = cfg.get("versionierung", {})
    if eigener_release(cfg):
        return "ok", f"Release über den eigenen Workflow «{eigener_release(cfg)}» (prüft selbst vor dem Release)"
    after = [x for x in v.get("release_nach", []) if x]
    reason = str(v.get("ohne_pruefung", "") or "").strip()
    if after:
        return "ok", "Release erst nach grünen Läufen von " + ", ".join(f"«{x}»" for x in after)
    if reason:
        return "ausnahme", f"Release ohne vorausgehende Prüfung – ausdrückliche Ausnahme: {reason}"
    return "warnung", ("Release ohne vorausgehende Prüfung: versionierung.release_nach ist leer. Workflow eintragen "
                       "(z. B. [\"pruefungen\"]) oder die Ausnahme in versionierung.ohne_pruefung begründen.")


def sbom_file(repo: str, folder: Path) -> Path | None:
    """SBOM (SPDX) aus dem Abhängigkeitsgraphen von GitHub; None, wenn sie nicht verfügbar ist."""
    r = gh("api", f"repos/{repo}/dependency-graph/sbom", check_ok=False)
    if r.returncode != 0:
        print(f"::warning title=SBOM::nicht verfügbar ({(r.stderr or r.stdout).strip()[:200]}) – Abhängigkeitsgraph eingeschaltet?")
        return None
    try:
        data = json.loads(r.stdout).get("sbom")
    except ValueError:
        data = None
    if not data:
        print("::warning title=SBOM::leere Antwort")
        return None
    target = folder / "sbom.spdx.json"
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def start_after_release(cfg: dict, tag: str) -> list[str]:
    """Workflows aus versionierung.nach_release per workflow_dispatch mit der Eingabe «tag» starten (#46).
    Ein mit dem GITHUB_TOKEN angelegtes Release löst «release: published» nicht aus; workflow_dispatch schon.
    Fehler sind nur Warnungen – das Release steht bereits. → Liste der gestarteten Workflows."""
    started = []
    ref = cfg.get("repository", {}).get("standard_branch", "main") or "main"
    for name in cfg.get("versionierung", {}).get("nach_release", []):
        r = gh("workflow", "run", name, "--ref", ref, "-f", f"tag={tag}", check_ok=False)
        if r.returncode == 0:
            started.append(name)
            print(f"✓ Workflow «{name}» für {tag} gestartet")
        else:
            print(f"::warning title=Nach dem Release::Workflow «{name}» nicht gestartet: {r.stderr.strip()}")
    return started


def github_release(cfg: dict, sha: str, backfill: bool) -> None:
    if eigener_release(cfg):
        print(f"::notice title=Kein Release::Tag und Release legt der eigene Workflow «{eigener_release(cfg)}» an "
              "(versionierung.release_workflow) – release.yml wird nicht gebraucht und kann weg.")
        return
    repo = os.environ["GH_REPO"]
    text = changelog()
    if backfill:
        rel = cfg.get("versionierung", {}).get("nachtragen_datei", "")
        lines = [l.split() for l in (ROOT / rel).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")] if rel else []
        # Der GITHUB_TOKEN darf keine Tags auf alte Commits setzen, deren Workflow-Dateien abweichen
        # («Resource not accessible by integration»). Tags darum vorher lokal setzen und pushen:
        #   grep -v '^#' DATEI | while read v s; do git tag "v$v" "$s"; done; git push origin --tags
        # Hier werden nur die Releases zu vorhandenen Tags angelegt.
        for i, (version, commit) in enumerate(lines):
            if gh("release", "view", f"v{version}", check_ok=False).returncode == 0:
                print(f"Release v{version} gibt es schon")
                continue
            if not tag_exists(repo, f"v{version}"):
                print(f"::warning title=Tag fehlt::v{version} – zuerst lokal setzen und pushen (siehe docs/GITHUB-ABLAUF.md)")
                continue
            body = (release_text(notes(text, version)) or "–") + "\n\n---\n_Rückwirkend angelegt._\n"
            gh("release", "create", f"v{version}", "--verify-tag", "--title", title(cfg, version), "--notes", body,
               f"--latest={'true' if i == len(lines) - 1 else 'false'}")
            print(f"✓ Release v{version} ({commit[:7]})")
        return
    version = read_version(cfg)
    if not version:
        print(f"::notice title=Kein Release::Keine Versionsdatei bzw. keine Version in {version_file(cfg).name} – nichts zu tun.")
        return
    if not SEMVER.match(version):
        raise ValueError(f"Ungültige Version «{version}» in {version_file(cfg).name}.")
    if ist_dev(version):
        print(f"::notice title=Kein Release::{version} ist eine DEV-Version – DEV-Versionen bekommen kein Tag und kein Release.")
        return
    notes_nachfuehren(repo, text)
    nachholen = False
    if tag_exists(repo, f"v{version}"):
        if release_exists(repo, f"v{version}"):
            print(f"Tag v{version} gibt es schon – Developer Release, kein neues Release.")
            return
        # Tag ohne veröffentlichtes Release (Abbruch, Tag von Hand): Release zum Tag nachholen (#143, Review REV-010)
        tag_sha = tag_commit(repo, f"v{version}")
        if not tag_sha:
            raise RuntimeError(f"Tag v{version} ohne Release, Commit des Tags nicht lesbar")
        print(f"::notice title=Release nachholen::Tag v{version} gibt es, das Release fehlt – wird zum Tag ({tag_sha[:7]}) angelegt.")
        sha, nachholen = tag_sha, True
    if "-" not in version and f"## [{version}]" not in text:
        print(f"Version {version} hat noch keinen Abschnitt im CHANGELOG – noch nicht freigegeben, kein Release.")
        return
    if cfg.get("versionierung", {}).get("nachtragen_datei") and not git("tag", "-l", "v[0-9]*"):
        print("::notice title=Noch keine Versions-Tags::Zuerst von Hand «release» mit «nachtragen» starten.")
        return
    gruende, meilenstein, alle_meilensteine = meilenstein_pruefen(cfg, repo, version)
    if gruende:
        for g in gruende:
            print(f"::warning title=Kein Release (Release-Regel)::{g}")
        print(f"Version {version} ist noch nicht freigegeben – das Release entsteht beim nächsten Push, sobald die "
              "Release-Regel erfüllt ist (oder von Hand: Run workflow).")
        return
    if "-" not in version:
        standard = cfg.get("repository", {}).get("standard_branch", "main") or "main"
        for h in aufraeumen_hinweise(repo, version, alle_meilensteine, standard):
            print(f"::notice title=Aufräumen vor der Version::{h}")
    state, message = release_gate(cfg)
    print({"ok": "✓ ", "ausnahme": "::notice title=Release-Gate::", "warnung": "::warning title=Release-Gate::"}[state] + message)
    run_ids = wait_for(repo, sha, list(cfg.get("versionierung", {}).get("release_nach", [])))
    if run_ids is None:
        return
    errors = check(cfg)
    if errors:
        raise RuntimeError("Prüfung fehlgeschlagen: " + "; ".join(errors))
    with tempfile.TemporaryDirectory() as tmp:
        files, extra = release_files(cfg, run_ids, Path(tmp))
        if cfg.get("release_dateien", {}).get("sbom", True):
            sbom = sbom_file(repo, Path(tmp))
            if not sbom:      # Pflicht-Anhang fehlt: lieber kein Release als eines ohne SBOM (#143, Review REV-010)
                raise RuntimeError("SBOM nicht verfügbar – kein Release ohne die vorgeschriebene Stückliste. "
                                   "Abhängigkeitsgraph einschalten (Settings → Code security → Dependency graph) und "
                                   "den Workflow erneut starten (das Release wird dann nachgeholt), oder bewusst "
                                   "[release_dateien] sbom = false setzen.")
            files.append(sbom)
            extra = "\n\n".join(e for e in (extra, "Stückliste der Abhängigkeiten: `sbom.spdx.json` (SPDX, aus dem Abhängigkeitsgraphen von GitHub).") if e)
        body = release_text(notes(text, version) or unreleased_text(text)) or "–"
        if extra:
            body += TRENNER + "\n" + extra
        args = ["release", "create", f"v{version}", *(["--verify-tag"] if nachholen else ["--target", sha]),
                "--title", title(cfg, version), "--notes", body]
        if "-" in version:
            args.append("--prerelease")
        gh(*args, *map(str, files))
    print(f"::notice title=Release angelegt::Tag v{version} und «{title(cfg, version)}» auf {sha[:7]}")
    start_after_release(cfg, f"v{version}")
    if "-" not in version and meilenstein is not None:
        meilenstein_abschliessen(repo, version, meilenstein, alle_meilensteine)
    pages_starten(cfg, version)
    if "-" not in version and cfg.get("versionierung", {}).get("vorabversionen_aufraeumen", False):
        import cleanup  # noqa: E402  (liegt neben diesem Skript)
        try:
            cleanup.betas(dry=False)
        except RuntimeError as e:
            print(f"::warning title=Vorabversionen::nicht aufgeräumt ({e})")


def main(argv: list[str]) -> int:
    cfg = config()
    cmd = argv[0] if argv else "--help"
    try:
        if cmd == "version":
            print(read_version(cfg))
        elif cmd == "planned":
            print(planned(read_version(cfg), changelog()))
        elif cmd == "build-info":
            laufzeit = "--laufzeit" in argv
            stufe = "dev" if laufzeit else (argv[argv.index("--stufe") + 1] if "--stufe" in argv else "dev")
            version = release_version = read_version(cfg)
            if stufe == "dev":
                repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "")
                ms = meilensteine_lesen(repo) if repo and shutil.which("gh") else None
                version = dev_version(kuenftige_version(version, changelog(), ms), build_nummer(), jetzt())
            commit = os.environ.get("GITHUB_SHA") or git("rev-parse", "HEAD") or ""
            werte = build_info(stufe, version, commit)
            if laufzeit:            # Stufe zur Laufzeit (#154): APP_STUFE kommt je Umgebung aus dem Stack
                werte = {"APP_VERSION": werte["APP_VERSION"], "APP_VERSION_RELEASE": release_version,
                         "APP_COMMIT": werte["APP_COMMIT"]}
            for k, v in werte.items():
                print(f"{k}={v}")
        elif cmd == "stufe-pruefen":
            stufe = argv[argv.index("--stufe") + 1] if "--stufe" in argv else os.environ.get("APP_STUFE", "dev")
            version = argv[argv.index("--version") + 1] if "--version" in argv else read_version(cfg)
            stufe_pruefen(stufe, version)
            anzeige = laufzeit_anzeige(stufe, version, version)
            print(f"✓ Stufe «{stufe}» passt zu {version} – Anzeige «{anzeige['version']}»"
                  + (f" mit Stempel «{anzeige['stempel']}»" if anzeige["stempel"] else " ohne Stempel"))
        elif cmd == "dev-version":
            repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "")
            ms = meilensteine_lesen(repo) if repo and shutil.which("gh") else None
            build = int(argv[argv.index("--build") + 1]) if "--build" in argv else build_nummer()
            print(dev_version(kuenftige_version(read_version(cfg), changelog(), ms), build, jetzt(), "--docker" in argv))
        elif cmd == "notes":
            version = argv[1] if len(argv) > 1 else read_version(cfg)
            print(notes(changelog(), version) or unreleased_text(changelog()))
        elif cmd == "check":
            errors = check(cfg)
            for e in errors:
                print(f"✗ {e}", file=sys.stderr)
            if errors:
                return 1
            print(f"✓ Version {read_version(cfg)} – CHANGELOG und Manifeste passen.")
        elif cmd == "set" and len(argv) > 1:
            set_version(cfg, argv[1], "--commit" in argv)
        elif cmd in ("regel-pruefen", "meilenstein-abschliessen", "aufraeumen-pruefen"):
            version = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else read_version(cfg)
            if not SEMVER.match(version or ""):
                raise ValueError(f"«{version}» ist keine gültige Version (z. B. 0.2.0).")
            repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "")
            if not repo:
                raise ValueError("GH_REPO bzw. GITHUB_REPOSITORY fehlt (owner/name).")
            if cmd == "regel-pruefen":
                if ist_dev(version):
                    print(f"::error title=Kein Release::{version} ist eine DEV-Version – nie Tag oder Release.")
                    return 1
                gruende, _, ms = meilenstein_pruefen(cfg, repo, version)
                standard = cfg.get("repository", {}).get("standard_branch", "main") or "main"
                for h in aufraeumen_hinweise(repo, version, ms or meilensteine_lesen(repo) or [], standard):
                    print(f"::notice title=Aufräumen vor der Version::{h}")
                for g in gruende:
                    print(f"::error title=Kein Release (Release-Regel)::{g}")
                if gruende:
                    return 1
                print(f"✓ Release-Regel für {version} erfüllt")
            elif cmd == "aufraeumen-pruefen":
                standard = cfg.get("repository", {}).get("standard_branch", "main") or "main"
                hinweise = aufraeumen_hinweise(repo, basis(version), meilensteine_lesen(repo) or [], standard)
                for h in hinweise:
                    print(f"::notice title=Aufräumen vor der Version::{h}")
                if not hinweise:
                    print(f"✓ Keine offenen Pull Requests oder Branches vor {version}")
            elif "-" in version.split("+", 1)[0]:
                print(f"{version} ist eine Vorabversion – Meilenstein bleibt offen.")
            else:
                ms = meilensteine_lesen(repo)
                if ms is None:
                    raise RuntimeError("Meilensteine nicht lesbar (braucht «issues: write»).")
                meilenstein_abschliessen(repo, version, meilenstein_zu(version, ms), ms)
                pages_starten(cfg, version)
        elif cmd == "github-release":
            sha = argv[argv.index("--sha") + 1] if "--sha" in argv else (git("rev-parse", "HEAD") or "")
            github_release(cfg, sha, "--nachtragen" in argv)
        else:
            print(__doc__)
            return 0 if cmd in ("--help", "-h") else 1
    except (ValueError, RuntimeError, OSError) as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
