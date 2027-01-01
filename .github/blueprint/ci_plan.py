#!/usr/bin/env python3
"""Plan für die Workflows «pruefungen», «CodeQL erweitert» und «installer» aus .github/blueprint.toml (nur Standardbibliothek).

    python3 .github/blueprint/ci_plan.py pruefungen   Betriebssysteme, Sprachversionen, Befehle; nur Doku geändert?
    python3 .github/blueprint/ci_plan.py codeql       aktiv? Sprachen (erkannt oder konfiguriert), Build-Modus, Runner; nur Doku?
    python3 .github/blueprint/ci_plan.py installer    Installer bauen? Betriebssysteme, Bau-Befehl, hochzuladende Dateien
    python3 .github/blueprint/ci_plan.py nur-doku     nur Doku geändert? Entwurf? (Baustein für eigene Test-Workflows, #157, #201)
    python3 .github/blueprint/ci_plan.py container    Container-Images (Basis-Image und Module), signieren? (#166)

In GitHub Actions werden die Werte nach $GITHUB_OUTPUT geschrieben, sonst nur angezeigt. Die Workflows selbst
bleiben unverändert; was passiert, steht allein in [ci] bzw. [codeql] der Konfiguration. Vorgaben je nach
projekt.art: «web» (Server/Browser), «desktop» (Installer/App) oder «beides».
"""
from __future__ import annotations

import fnmatch
import itertools
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import release  # noqa: E402  (Konfiguration und Versionsdatei)

ROOT = release.ROOT
OS_BY_ART = {
    "web": ["ubuntu-latest"],
    "desktop": ["windows-latest", "macos-latest"],
    "beides": ["ubuntu-latest", "windows-latest", "macos-latest"],
}
DOC_PATTERNS = ["*.md", "docs/**", "LICENSE", "LICENSE.*", ".github/ISSUE_TEMPLATE/**", ".github/FUNDING.yml"]
OWN_CODEQL = "codeql-erweitert.yml"

# CodeQL: Dateiendung → Sprache; Build-Modus und Runner, wo nötig (PHP unterstützt CodeQL nicht)
LANG_BY_EXT = {
    ".py": "python",
    ".js": "javascript-typescript", ".mjs": "javascript-typescript", ".cjs": "javascript-typescript",
    ".jsx": "javascript-typescript", ".ts": "javascript-typescript", ".tsx": "javascript-typescript",
    ".vue": "javascript-typescript",
    ".rb": "ruby", ".go": "go", ".rs": "rust", ".swift": "swift", ".cs": "csharp",
    ".java": "java-kotlin", ".kt": "java-kotlin", ".kts": "java-kotlin",
    ".c": "c-cpp", ".cc": "c-cpp", ".cpp": "c-cpp", ".cxx": "c-cpp", ".h": "c-cpp", ".hpp": "c-cpp",
}
SKIP_DIRS = ("vendor/", "node_modules/", "dist/", "build/", "third_party/", ".venv/", ".github/blueprint/")  # ohne Blueprint selbst
BUILD_MODE = {"c-cpp": "autobuild", "go": "autobuild", "swift": "autobuild"}
RUNNER = {"swift": "macos-latest"}


def _list(value) -> list:
    if value in (None, "", []):
        return []
    return [value] if isinstance(value, str) else list(value)


def art(cfg: dict) -> str:
    a = cfg.get("projekt", {}).get("art", "web")
    return a if a in OS_BY_ART else "web"


def event() -> dict:
    path = os.environ.get("GITHUB_EVENT_PATH", "")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def is_public(cfg: dict, ev: dict) -> bool:
    repo = ev.get("repository") or {}
    if "private" in repo:
        return not repo["private"]
    return cfg.get("repository", {}).get("sichtbarkeit") == "oeffentlich"


def changed_files(ev: dict) -> list[str] | None:
    """Geänderte Dateien dieses Pushes bzw. Pull Requests; None = unbekannt (dann wird alles geprüft)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "pull_request" in ev:
        base, head = ev["pull_request"]["base"]["sha"], ev["pull_request"]["head"]["sha"]
    elif ev.get("before") and ev.get("after"):
        base, head = ev["before"], ev["after"]
    else:
        return None
    if not repo or set(base) == {"0"}:
        return None
    r = subprocess.run(["gh", "api", f"repos/{repo}/compare/{base}...{head}", "--jq", "[.files[].filename]"],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return None
    files = json.loads(r.stdout or "[]")
    return files if 0 < len(files) < 300 else None   # die API liefert höchstens 300 Dateien


def is_draft(ev: dict) -> bool:
    """Pull Request im Entwurf? (Push, Zeitplan und «Run workflow» sind nie Entwürfe.)"""
    return bool((ev.get("pull_request") or {}).get("draft"))


def hoert_auf_bereit() -> bool:
    """Startet der laufende Workflow beim Wechsel auf «Bereit zur Prüfung» neu (pull_request types mit
    ready_for_review)? Nur dann darf ein Entwurf weniger prüfen – sonst bliebe der eingeschränkte Lauf bis zum Merge
    stehen. Ohne GitHub Actions (lokal, Tests) gilt ja; ist die Datei nicht lesbar, gilt sicherheitshalber nein."""
    ref = os.environ.get("GITHUB_WORKFLOW_REF", "")
    if not ref:
        return True
    m = re.search(r"(\.github/workflows/[^@]+)@", ref)
    try:
        return bool(m) and "ready_for_review" in (ROOT / m.group(1)).read_text(encoding="utf-8")
    except OSError:
        return False


def entwurf_schnell(cfg: dict, ev: dict) -> bool:
    """Entwurf mit Regel «nur schnelle Tests» (#201, [ci] entwurf_schnell): Die langsamen Teile laufen erst, wenn der
    Pull Request auf «Bereit zur Prüfung» wechselt (Ereignis ready_for_review) – vor dem Merge also immer vollständig."""
    return is_draft(ev) and bool(cfg.get("ci", {}).get("entwurf_schnell", True)) and hoert_auf_bereit()


def code_files(files: list[str]) -> list[str]:
    """Dateien, die CodeQL analysiert: Quellcode der erkannten Sprachen und Workflows bzw. Actions (#201)."""
    out = []
    for f in files:
        if f.startswith(SKIP_DIRS):
            continue
        if f.startswith((".github/workflows/", ".github/actions/")) and f.endswith((".yml", ".yaml")):
            out.append(f)
        elif (os.path.basename(f) in ("action.yml", "action.yaml") or LANG_BY_EXT.get(os.path.splitext(f)[1].lower())
              or f.lower().endswith((".html", ".htm"))):   # Skripte in HTML analysiert CodeQL mit JavaScript
            out.append(f)
    return out


def only_docs(files: list[str] | None, patterns: list[str]) -> bool:
    if not files:
        return False
    return all(any(fnmatch.fnmatch(f, p) or fnmatch.fnmatch(os.path.basename(f), p) for p in patterns) for f in files)


def pages_pattern(cfg: dict) -> list[str]:
    """Der Pages-Ordner (z. B. «site/**») zählt als Doku, wenn GitHub Pages aktiv ist (#157)."""
    p = cfg.get("pages", {})
    ordner = str(p.get("ordner", "") or "site").strip().strip("/")
    return [f"{ordner}/**"] if p.get("aktiv", True) and ordner and ordner not in (".", "docs") else []


def doc_patterns(cfg: dict, section: str) -> list[str]:
    """Doku-Muster: eigene des Abschnitts, sonst die aus [ci], sonst die Vorgabe samt Pages-Ordner."""
    return (_list(cfg.get(section, {}).get("doku_muster")) or _list(cfg.get("ci", {}).get("doku_muster"))
            or DOC_PATTERNS + pages_pattern(cfg))


def plan_nur_doku(cfg: dict, ev: dict) -> dict:
    """Baustein für eigene Test-Workflows (#157): Ausgabe nur_doku = true, wenn dieser Push bzw. Pull Request nur
    Doku ändert (Muster wie [ci]). Der eigene Pflicht-Job bleibt grün und überspringt die Tests – ohne paths-ignore,
    denn eine ausbleibende Pflichtprüfung blockiert den Merge. Zeitplan und «Run workflow» prüfen immer alles.
    Seit #201 zusätzlich: entwurf = true bei einem Entwurfs-PR ([ci] entwurf_schnell) und voll = true, wenn die
    langsamen Teile (Datenbank, Barrierefreiheit, Bildvergleich, Mutation) laufen sollen."""
    entwurf = entwurf_schnell(cfg, ev)
    nur_doku = bool(cfg.get("ci", {}).get("nur_doku_ueberspringen", True)) and only_docs(changed_files(ev),
                                                                                         doc_patterns(cfg, "ci"))
    grund = ("nur Dokumentation geändert – Tests übersprungen" if nur_doku else
             "Entwurf – nur schnelle Tests; alle Prüfungen bei «Bereit zur Prüfung»" if entwurf else "")
    return {"nur_doku": str(nur_doku).lower(), "entwurf": str(entwurf).lower(),
            "voll": str(not nur_doku and not entwurf).lower(), "grund": grund}


def plan_pruefungen(cfg: dict, ev: dict) -> dict:
    c = cfg.get("ci", {})
    out = {"aktiv": "false", "matrix": json.dumps({"include": []}), "grund": "", "timeout": "30"}
    if not c.get("aktiv", False):
        out["grund"] = "[ci] aktiv = false"
        return out
    if c.get("nur_doku_ueberspringen", True) and only_docs(changed_files(ev), doc_patterns(cfg, "ci")):
        out["grund"] = "nur Dokumentation geändert"
        return out
    systems = c.get("betriebssysteme", "auto")
    systems = OS_BY_ART[art(cfg)] if systems == "auto" else _list(systems)
    version = release.read_version(cfg)
    beta = _list(c.get("betriebssysteme_beta"))
    if beta and "-" in version:
        systems = [s for s in systems if s in beta] or beta
    entwurf = entwurf_schnell(cfg, ev)
    if entwurf:   # #201: im Entwurf nur das erste System; alle bei «Bereit zur Prüfung»
        systems = systems[:1]
    elif "pull_request" in ev and _list(c.get("betriebssysteme_pr")):
        # #203: im Pull Request nur diese Systeme (z. B. ohne Windows); alle auf main, von Hand und wenn eine Datei nach
        # ci.alle_systeme_bei geändert ist (z. B. Skripte). Unbekannte Dateien: alle Systeme.
        files = changed_files(ev)
        muster = _list(c.get("alle_systeme_bei"))
        alle = files is None or any(fnmatch.fnmatch(f, m) or fnmatch.fnmatch(os.path.basename(f), m)
                                    for f in files for m in muster)
        if not alle:
            systems = [s for s in systems if s in _list(c["betriebssysteme_pr"])] or systems
    langs = {k: _list(c.get(k)) or [""] for k in ("python", "node", "java", "dotnet")}
    include = []
    for os_name in systems:
        for combo in itertools.product(*langs.values()):
            entry = dict(zip(langs, combo), os=os_name)
            label = " · ".join([os_name] + [f"{k} {v}" for k, v in entry.items() if k != "os" and v])
            include.append({**entry, "name": label})
    befehl = c.get("befehl", "") or cfg.get("projekt", {}).get("pruefbefehl", "")
    if entwurf and c.get("befehl_entwurf", ""):
        befehl = c["befehl_entwurf"]
    if not befehl:
        out["grund"] = "kein Prüfbefehl ([ci] befehl bzw. projekt.pruefbefehl)"
        return out
    umgebung = c.get("umgebung", {}) or {}
    falsch = ["(keine Tabelle)"] if not isinstance(umgebung, dict) else [k for k, v in umgebung.items() if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k))
              or str(k).upper().startswith("GITHUB_") or "\n" in str(v)]
    if falsch:
        return {**out, "fehler": "true", "grund": f"[ci] umgebung: ungültige Einträge {', '.join(map(str, falsch))} "
                "(Name aus Buchstaben, Ziffern, _; nicht GITHUB_*; Wert einzeilig)"}
    return {
        "aktiv": "true", "matrix": json.dumps({"include": include}), "entwurf": str(entwurf).lower(),
        "grund": "Entwurf – nur schnelle Tests; alle Prüfungen bei «Bereit zur Prüfung»" if entwurf else "",
        "umgebung": "\n".join(f"{k}={v}" for k, v in umgebung.items()),
        "befehl": befehl, "vorbereiten": c.get("vorbereiten", ""),
        "xvfb": "true" if c.get("virtueller_bildschirm", False) else "false",
        "testausgabe": c.get("testausgabe", ""), "timeout": str(int(c.get("timeout_minuten", 30))),
    }


ARTEFAKT = {"windows-latest": "windows", "macos-latest": "macos", "ubuntu-latest": "linux"}


def tag_exists(tag: str) -> bool:
    r = subprocess.run(["git", "-C", str(ROOT), "tag", "-l", tag], capture_output=True, text=True, encoding="utf-8")
    return r.returncode == 0 and r.stdout.strip() == tag


def plan_installer(cfg: dict, ev: dict) -> dict:
    i, c = cfg.get("installer", {}), cfg.get("ci", {})
    out = {"aktiv": "false", "matrix": json.dumps({"include": []}), "grund": "", "timeout": "60"}
    rd = [p for p in cfg.get("release_dateien", {}).get("artefakte", []) if p]
    if not rd or "installer" not in cfg.get("versionierung", {}).get("release_nach", []):
        out["grund"] = "kein Installer konfiguriert (release_dateien.artefakte bzw. versionierung.release_nach)"
        return out
    version = release.read_version(cfg)
    manual = os.environ.get("EREIGNIS", "") == "workflow_dispatch"
    if i.get("nur_neue_version", True) and not manual and version and tag_exists(f"v{version}"):
        out["grund"] = f"Version {version} hat schon einen Tag – kein neuer Installer nötig (Developer Release)"
        return out
    befehl = i.get("befehl", "").strip()
    if not befehl:
        out["grund"] = "[installer] befehl fehlt – ohne Bau-Befehl entsteht kein Installer und damit kein Release"
        out["fehler"] = "true"
        return out
    systems = i.get("betriebssysteme", "auto")
    if systems == "auto":
        systems = c.get("betriebssysteme", "auto")
    systems = OS_BY_ART[art(cfg)] if systems == "auto" else _list(systems)
    langs = {k: (_list(c.get(k)) or [""])[0] for k in ("python", "node", "java", "dotnet")}
    include = [{**langs, "os": s, "artefakt": ARTEFAKT.get(s, s), "name": f"Installer · {s}"} for s in systems]
    return {"aktiv": "true", "grund": "", "matrix": json.dumps({"include": include}), "befehl": befehl,
            "vorbereiten": i.get("vorbereiten", "") or c.get("vorbereiten", ""),
            "dateien": i.get("dateien", "dist/*"), "timeout": str(int(i.get("timeout_minuten", 60))),
            "herkunft": "true" if herkunftsnachweis(cfg) else "false"}


def plan_container(cfg: dict, ev: dict) -> dict:
    """Container-Images (#166): gemeinsames Basis-Image (docker/basis/) und Module aus [container] images."""
    c = cfg.get("container", {})
    out = {"aktiv": "false", "matrix": json.dumps({"include": []}), "grund": "", "signieren": "false"}
    if not c.get("aktiv", False):
        out["grund"] = "[container] aktiv = false"
        return out
    include = [{"name": "basis", "dockerfile": "docker/basis/Dockerfile", "kontext": "docker/basis"}] \
        if c.get("basis", False) else []
    for img in c.get("images", []) or []:
        name = str(img.get("name", "")).strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            out["grund"] = f"[container] images: Name «{name}» ungültig (Kleinbuchstaben, Ziffern, . _ -)"
            out["fehler"] = "true"
            return out
        include.append({"name": name, "dockerfile": str(img.get("dockerfile", "Dockerfile")),
                        "kontext": str(img.get("kontext", "."))})
    if not include:
        out["grund"] = "[container] weder basis = true noch images"
        return out
    return {"aktiv": "true", "grund": "", "matrix": json.dumps({"include": include}),
            "signieren": "true" if c.get("signieren", True) else "false"}


def herkunftsnachweis(cfg: dict) -> bool:
    """Herkunftsnachweis (Build Provenance) für Installer: auto = bei öffentlichen Repositorys (privat braucht GitHub
    Enterprise Cloud)."""
    v = cfg.get("release_dateien", {}).get("herkunftsnachweis", "auto")
    return cfg.get("repository", {}).get("sichtbarkeit") == "oeffentlich" if v == "auto" else bool(v)


def detect_languages() -> list[str]:
    r = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, encoding="utf-8")
    found = set()
    for f in r.stdout.splitlines():
        if f.startswith(SKIP_DIRS):
            continue
        if f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")):
            found.add("actions")
        lang = LANG_BY_EXT.get(os.path.splitext(f)[1].lower())
        if lang:
            found.add(lang)
    return sorted(found)


def other_codeql_workflows() -> list[str]:
    folder = ROOT / ".github" / "workflows"
    hits = []
    for p in sorted(folder.glob("*.y*ml")) if folder.exists() else []:
        if p.name != OWN_CODEQL and "github/codeql-action/analyze" in p.read_text(encoding="utf-8", errors="replace"):
            hits.append(p.name)
    return hits


def _gh_json(path: str, token: str = ""):
    env = dict(os.environ, GH_TOKEN=token) if token else None
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout or "null")
    except json.JSONDecodeError:
        return None


def default_setup_active(abfrage=_gh_json) -> bool | None:
    """Ist das Standard-Setup von CodeQL eingeschaltet? True/False, None = nicht feststellbar (#90).

    Die Einstellung lesen braucht «Administration: read» – der GITHUB_TOKEN hat das nicht. Darum zuerst mit
    BLUEPRINT_ADMIN_TOKEN (falls als Secret vorhanden), sonst anhand der letzten Analyse: Läufe des Standard-Setups
    haben den analysis_key «dynamic/github-code-scanning/…» (dafür reicht security-events: read)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        return False
    admin = os.environ.get("BLUEPRINT_ADMIN_TOKEN", "")
    for token in ([admin] if admin else []) + [""]:
        daten = abfrage(f"repos/{repo}/code-scanning/default-setup", token)
        if isinstance(daten, dict) and daten.get("state"):
            return daten["state"] == "configured"
    analysen = abfrage(f"repos/{repo}/code-scanning/analyses?per_page=5", "")
    if isinstance(analysen, list):
        if not analysen:
            return False
        return str(analysen[0].get("analysis_key", "")).startswith("dynamic/github-code-scanning")
    return None


def plan_codeql(cfg: dict, ev: dict) -> dict:
    q, s = cfg.get("codeql", {}), cfg.get("sicherheit", {})
    out = {"aktiv": "false", "matrix": json.dumps({"include": []}), "issues": "false", "grund": ""}
    mode = q.get("workflow", "auto")
    public = is_public(cfg, ev)
    scanning = s.get("code_scanning", "auto")
    scanning = public if scanning == "auto" else bool(scanning)
    if mode is False or (mode == "auto" and not scanning):
        out["grund"] = "[codeql] workflow bzw. sicherheit.code_scanning aus (privat nur mit GitHub Advanced Security)"
        return out
    if (ev.get("repository") or {}).get("is_template"):
        out["grund"] = "Template-Repository (my-github-blueprint selbst) – nur in Projekten aktiv"
        return out
    # Reine Doku-Änderungen: kein Code, also nichts zu analysieren. Der Job «plan» bleibt grün, die Analyse-Jobs
    # werden übersprungen (kein paths-ignore: ein ganz ausbleibender Workflow würde Pflichtprüfungen blockieren).
    # Zeitplan und «Run workflow» prüfen immer alles (geänderte Dateien unbekannt).
    if is_draft(ev) and q.get("entwurf_ueberspringen", True) and hoert_auf_bereit():
        out["grund"] = "Entwurf – CodeQL läuft bei «Bereit zur Prüfung» (#201)"
        return out
    files = changed_files(ev)
    if q.get("nur_doku_ueberspringen", True) and only_docs(files, doc_patterns(cfg, "codeql")):
        out["grund"] = "nur Dokumentation geändert – kein Code zu analysieren"
        return out
    if q.get("nur_bei_code", True) and files and not code_files(files):
        out["grund"] = "kein Code und keine Workflows geändert – nichts zu analysieren (#201)"
        return out
    standard = default_setup_active()
    if standard:
        out["grund"] = ("Standard-Setup von CodeQL ist eingeschaltet – beides zusammen geht nicht. apply.py (vom Blueprint aus) schaltet es um "
                        "(Repository-Einstellungen), oder [codeql] workflow = false")
        return out
    if standard is None:
        print("::warning title=CodeQL erweitert::Nicht feststellbar, ob das Standard-Setup eingeschaltet ist (Secret "
              "BLUEPRINT_ADMIN_TOKEN fehlt, Code Scanning nicht lesbar). Ist es an, scheitert der Upload – dann "
              "«Einstellungen anwenden» oder [codeql] workflow = false.")
    others = other_codeql_workflows()
    if others and mode == "auto":
        out["grund"] = f"eigener CodeQL-Workflow vorhanden ({', '.join(others)}) – [codeql] workflow = true erzwingt diesen"
        return out
    langs = q.get("sprachen", "auto")
    langs = detect_languages() if langs == "auto" else _list(langs)
    if not langs:
        out["grund"] = "keine von CodeQL unterstützte Sprache gefunden"
        return out
    modes, runners = dict(BUILD_MODE, **q.get("build_modus", {})), dict(RUNNER, **q.get("runner", {}))
    include = [{"language": l, "build_mode": modes.get(l, "none"), "os": runners.get(l, "ubuntu-latest")} for l in langs]
    return {"aktiv": "true", "grund": "", "matrix": json.dumps({"include": include}),
            "issues": "true" if q.get("issues", True) else "false", "bau_befehl": q.get("bau_befehl", "")}


def write_outputs(values: dict) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    lines = []
    for k, v in values.items():
        v = str(v)
        if "\n" in v:
            mark = f"EOF_{uuid.uuid4().hex}"
            lines.append(f"{k}<<{mark}\n{v}\n{mark}")
        else:
            lines.append(f"{k}={v}")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    for k, v in values.items():
        print(f"{k}: {v}")


def main(argv: list[str]) -> int:
    plans = {"pruefungen": plan_pruefungen, "codeql": plan_codeql, "installer": plan_installer, "nur-doku": plan_nur_doku,
             "container": plan_container}
    if not argv or argv[0] not in plans:
        print(__doc__)
        return 1
    cfg, ev = release.config(), event()
    values = plans[argv[0]](cfg, ev)
    failed = values.pop("fehler", "") == "true"
    if values.get("grund"):
        teil = values.get("entwurf") == "true" and values.get("nur_doku") != "true" and values.get("aktiv") != "false"
        wort = "fehlgeschlagen" if failed else "eingeschränkt" if teil else "übersprungen"
        print(f"::{'error' if failed else 'notice'} title={argv[0]} {wort}::{values['grund']}")
    if argv[0] == "nur-doku" and values.get("grund") and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(f"{'Tests übersprungen' if values.get('nur_doku') == 'true' else 'Nur schnelle Tests'}: {values['grund']}\n")
    write_outputs(values)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
