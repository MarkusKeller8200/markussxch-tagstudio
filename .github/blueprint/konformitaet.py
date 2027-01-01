#!/usr/bin/env python3
"""Konformitätsprüfung: erfüllt ein Repository die Pflichtregeln des GitHub-Blueprints? (nur Standardbibliothek)

    python3 .github/blueprint/konformitaet.py                     dieses Repository prüfen (im Projekt, z. B. Workflow)
    python3 .github/blueprint/konformitaet.py --ziel ../projekt   geklontes Ziel prüfen (vom Blueprint aus)
    python3 .github/blueprint/konformitaet.py --repo owner/name   nur über die GitHub-API prüfen (ohne Klon)
    python3 .github/blueprint/konformitaet.py --alle OWNER        alle eigenen Repositorys von OWNER (Übersicht)
    … --alle OWNER --private anzahl                               private Repositorys nur zählen (öffentliche Ausgabe)
    … --alle OWNER --datei uebersicht.md                          Übersicht zusätzlich in eine Datei
    python3 .github/blueprint/konformitaet.py --uebersicht-issue uebersicht.md   als Issue im Blueprint (Workflow, #53)
    python3 .github/blueprint/konformitaet.py --uebersicht-vergleich ALT NEU     Daten geändert? (Workflow, #133)
    … --issue --melden                                            (Workflow) Ergebnis an den Blueprint melden (#109)
    … --markdown                                                  Bericht als Markdown
    … --issue                                                     (Workflow) Issue anlegen/aktualisieren bzw. schliessen
    … --seite site/einstellungen.html                             (Workflow pages) Seite «Repository-Einstellungen» (#169),
                                                                  dazu Version und Neuerungen auf index.html (#261)

Auch über «apply.py --ziel ../projekt --pruefen». Stufen je Regel: bestanden, nicht bestanden, nicht anwendbar,
nicht prüfbar (z. B. ohne gh-Anmeldung oder ohne API). Exit 1, wenn eine Regel nicht bestanden ist.

Pflichtregeln (Gruppen):
- About: Beschreibung, Website, mindestens drei Topics, «Include in the home page» (von Hand, bestätigt in
  [konformitaet] startseite_geprueft)
- Dokumente: README, CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, LICENSE (öffentlich; privat empfohlen), CHANGELOG mit
  «Unveröffentlicht», Sponsor-Seite (FUNDING.yml, docs/UNTERSTUETZEN.md; nicht bei proprietärer Lizenz)
- Issues und Meilensteine: Formulare Fehler/Verbesserung/Funktion, Status-Labels, Sammlungen bzw. Release-Meilenstein,
  offene Release-Meilensteine mit Kurztext «X.Y.Z – Hauptfokus» (#211)
- Versionierung: Versionsdatei mit SemVer, Release-Gate, Workflow release.yml; Releases geführt (freigegebene
  Versionen und geschlossene Release-Meilensteine mit Release, nach 60 Tagen mindestens eines)
- Umgebungen: DEV/TEST/PROD wie in [betrieb] umgebungen festgelegt (Web); Kanäle über Vorabversionen (Desktop)
- Von Hand: empfohlene Schalter ohne API (von_hand.py), bestätigt in [konformitaet] von_hand_erledigt
- Pages: GitHub-Pages-Seite eingeschaltet und erreichbar (Pflicht, auch privat; freiwillig ab Schutzbedarf «vertraulich»)
- Schutz: Standard-Branch und Versions-Tags per Ruleset geschützt, Pflicht-Prüfungen vor dem Merge (wie
  [repository] branch_schutz und pflicht_pruefungen); fehlt das, wirkt «Einstellungen anwenden» nicht (Secret)
- KI-Übergabe: AGENTS.md mit Abschnitt «GitHub-Ablauf», docs/UEBERGABE.md, docs/PROJEKTSTAND.md
- KI-Agenten (#219): Workflows mit Modellaufruf nur von Hand gestartet, MCP-Server nur von der Liste; geschützte Pfade
  nur mit Bestätigung (Gruppe Schutz)
- Blueprint: Konfiguration mit beantworteter Start-Checkliste und ohne unbekannte Einstellungen (vom Blueprint aus,
  #143), Blueprint-Dateien vollständig übernommen (.github/blueprint/DATEIEN, #139), Actions auf Commit-SHA gepinnt
  (öffentlich)
"""
from __future__ import annotations

import argparse
import base64
import datetime
import difflib
import html as html_modul
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import issue_status  # noqa: E402  (Versions-Meilensteine, #244)
import release  # noqa: E402  (SemVer, Versionsdatei, Release-Gate)

BESTANDEN, NICHT, NA, OFFEN = "bestanden", "nicht bestanden", "nicht anwendbar", "nicht prüfbar"
ICON = {BESTANDEN: "✅", NICHT: "❌", NA: "➖", OFFEN: "❔"}
STATUS_LABELS = ["triage", "_1 bereit", "_2 in Arbeit", "_3 Beta-Test"]
SAMMLUNGEN = ["Fehler", "Verbesserungen", "Funktionen"]
FORMULARE = [".github/ISSUE_TEMPLATE/bug_report.yml", ".github/ISSUE_TEMPLATE/improvement.yml",
             ".github/ISSUE_TEMPLATE/feature_request.yml"]
MIN_THEMEN = 3
MARK = "<!-- blueprint:konformitaet -->"
TITLE = "Konformität: Abweichungen von den Blueprint-Vorgaben"
UMGEBUNGEN = ["entwicklung", "test", "produktion"]
KANAELE = ["entwicklung", "beta", "stabil"]


# --- Zugriff auf Dateien und GitHub -----------------------------------------------------------------------------

class LocalFiles:
    def __init__(self, root: Path):
        self.root = root

    def read(self, rel: str) -> str | None:
        p = self.root / rel
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None

    def listdir(self, rel: str) -> list[str]:
        p = self.root / rel
        return sorted(x.name for x in p.iterdir() if x.is_file()) if p.is_dir() else []


class RemoteFiles:
    """Dateien über die Contents-API (Standard-Branch). Jeder Pfad wird nur einmal abgefragt (#242): die Regeln lesen
    dieselben Workflows mehrfach. Gemerkt werden Inhalte und «nicht vorhanden»; andere Fehler (API-Limit, kein Zugriff)
    nicht, damit ein späterer Zugriff erneut fragt."""
    def __init__(self, repo: str):
        self.repo, self.cache = repo, {}

    def _contents(self, rel: str):
        if rel not in self.cache:
            try:
                self.cache[rel] = gh(f"repos/{self.repo}/contents/{urllib.parse.quote(rel)}")
            except RuntimeError as e:
                if "HTTP 404" not in str(e):
                    raise
                self.cache[rel] = e
        data = self.cache[rel]
        if isinstance(data, RuntimeError):
            raise RuntimeError(str(data))
        return data

    def read(self, rel: str) -> str | None:
        try:
            return self.read_streng(rel)
        except RuntimeError:
            return None

    def read_streng(self, rel: str) -> str | None:
        """Wie read, aber None nur, wenn die Datei nachweislich fehlt (HTTP 404); jeder andere Fehler (API-Limit,
        kein Zugriff) wirft RuntimeError – sonst gälte ein Projekt fälschlich als nicht eingerichtet (#115)."""
        try:
            data = self._contents(rel)
        except RuntimeError as e:
            if "HTTP 404" in str(e):
                return None
            raise RuntimeError(f"{self.repo}: {rel} nicht lesbar ({e})") from e
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        return base64.b64decode(data.get("content", "")).decode("utf-8", "replace")

    def listdir(self, rel: str) -> list[str]:
        try:
            data = self._contents(rel)
        except RuntimeError:
            return []
        return sorted(x["name"] for x in data if x.get("type") == "file") if isinstance(data, list) else []


def gh(path: str, *args: str):
    r = subprocess.run(["gh", "api", path, *args], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:200] or f"gh api {path} fehlgeschlagen")
    return json.loads(r.stdout) if r.stdout.strip() else None


class GitHub:
    """Zwischengespeicherte Lesezugriffe; Fehler → None (Regel «nicht prüfbar»)."""
    def __init__(self, repo: str):
        self.repo, self.cache, self.errors = repo, {}, {}

    def get(self, sub: str = ""):
        path = f"repos/{self.repo}" + (f"/{sub}" if sub else "")
        if path not in self.cache:
            try:
                self.cache[path] = gh(path)
            except (RuntimeError, FileNotFoundError, json.JSONDecodeError) as e:
                self.cache[path], self.errors[path] = None, str(e)
        return self.cache[path]

    def info(self):
        return self.get() if self.repo else None


# --- Regeln ---------------------------------------------------------------------------------------------------

def _result(gruppe: str, regel: str, status: str, hinweis: str = "") -> dict:
    return {"gruppe": gruppe, "regel": regel, "status": status, "hinweis": hinweis}


def load_cfg(files) -> dict | None:
    text = files.read(".github/blueprint.toml")
    if text is None:
        return None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def first(files, names: list[str]) -> str:
    for n in names:
        if files.read(n) is not None:
            return n
    return ""


def public_of(cfg: dict, info: dict | None) -> bool:
    if info:
        return info.get("visibility") == "public" or info.get("private") is False
    return cfg.get("repository", {}).get("sichtbarkeit") == "oeffentlich"


def check_about(cfg: dict, info: dict | None, repo: str) -> list[dict]:
    g = "About"
    if info is None:
        return [_result(g, r, OFFEN, "GitHub nicht erreichbar (gh-Anmeldung bzw. GH_TOKEN)") for r in
                ("Beschreibung", "Website", f"Topics (mind. {MIN_THEMEN})")] + [check_startseite(cfg, repo)]
    out = []
    desc = (info.get("description") or "").strip()
    out.append(_result(g, "Beschreibung", BESTANDEN if desc else NICHT,
                       "" if desc else "repository.beschreibung setzen (Start-Checkliste: Zweck) und apply.py ausführen"))
    home = (info.get("homepage") or "").strip()
    out.append(_result(g, "Website", BESTANDEN if home else NICHT,
                       home if home else 'repository.webseite = "auto" (Pages- bzw. App-Adresse, sonst README) und apply.py ausführen'))
    topics = info.get("topics") or []
    ok = len(topics) >= MIN_THEMEN
    out.append(_result(g, f"Topics (mind. {MIN_THEMEN})", BESTANDEN if ok else NICHT,
                       ", ".join(topics) if ok else f"{len(topics)} gesetzt – repository.themen ergänzen und apply.py ausführen"))
    out.append(check_startseite(cfg, repo))
    return out


STARTSEITE_FRIST = 14   # Tage nach [start] datum, bis eine fehlende Bestätigung als «nicht bestanden» gilt (#55)


def tage_seit_start(cfg: dict, heute: datetime.date | None = None) -> int | None:
    try:
        start = datetime.date.fromisoformat(str(cfg.get("start", {}).get("datum", "")).strip())
    except ValueError:
        return None
    return ((heute or datetime.date.today()) - start).days


def check_startseite(cfg: dict, repo: str, heute: datetime.date | None = None) -> dict:
    done = bool(cfg.get("konformitaet", {}).get("startseite_geprueft", False)) or \
        "startseite" in cfg.get("konformitaet", {}).get("von_hand_erledigt", [])
    regel = "Include in the home page (Releases, Packages, Deployments)"
    if done:
        return _result("About", regel, BESTANDEN)
    hinweis = (f"GitHub bietet keine API: von Hand prüfen (https://github.com/{repo or 'OWNER/REPO'} → Zahnrad bei "
               "«About»), danach [konformitaet] von_hand_erledigt um «startseite» ergänzen")
    tage = tage_seit_start(cfg, heute)
    if tage is not None and tage > STARTSEITE_FRIST:
        return _result("About", regel, NICHT, f"seit {tage} Tagen nicht bestätigt – {hinweis}")
    return _result("About", regel, OFFEN, hinweis)


def abweichungen(cfg: dict) -> dict[str, str]:
    """Bewusste Abweichungen mit Begründung ([konformitaet] abweichungen, #169): Kennung aus von_hand.py
    (z. B. «release_immutability») oder Einstellung «abschnitt.schluessel» → Begründung."""
    roh = cfg.get("konformitaet", {}).get("abweichungen", {}) or {}
    return {str(k): str(v).strip() for k, v in roh.items() if str(v).strip()} if isinstance(roh, dict) else {}


def check_von_hand(cfg: dict, repo: str, public: bool) -> list[dict]:
    """Empfohlene Schalter ohne API (von_hand.py, Art «erledigen»): bestätigt über [konformitaet] von_hand_erledigt.
    Lassen sich im eingebauten Browser mit Zustimmung der verantwortlichen Person setzen (ANLEITUNG Teil D)."""
    import von_hand
    out = []
    grund = abweichungen(cfg)
    for p in von_hand.liste(cfg, repo, public, alle=True):
        if p["art"] != "erledigen" or p["id"] == "startseite":
            continue
        if not p["erledigt"] and grund.get(p["id"]):            # bewusst nicht gesetzt, mit Begründung (#169)
            out.append(_result("Von Hand", p["titel"].split(" (")[0], NA, f"bewusst nicht gesetzt: {grund[p['id']]}"))
            continue
        out.append(_result("Von Hand", p["titel"].split(" (")[0], BESTANDEN if p["erledigt"] else OFFEN,
                           "" if p["erledigt"] else f"Sollwert {p['wert']} – {p['seite']} → {p['ort']}; danach "
                           f"[konformitaet] von_hand_erledigt um «{p['id']}» ergänzen (auch mit Claude im eingebauten Browser)"))
    return out


def check_license(cfg: dict, files, public: bool, info: dict | None = None) -> dict:
    """Lizenz (#56): massgebend ist, was GitHub in der Seitenleiste erkennt (license.spdx_id); ohne API die Datei.
    Öffentlich ist sie Pflicht, privat empfohlen (zeigt, was gilt, und erleichtert das spätere Öffentlich-Stellen)."""
    g = "Dokumente"
    lic = first(files, ["LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"])
    spdx = ((info or {}).get("license") or {}).get("spdx_id") or ""
    if spdx and spdx != "NOASSERTION":
        return _result(g, "Lizenz", BESTANDEN, f"{spdx} (von GitHub erkannt)")
    if lic:
        hinweis = f"{lic} – GitHub erkennt keine Standardlizenz (Seitenleiste)" if info else lic
        return _result(g, "Lizenz", BESTANDEN, hinweis)
    if public:
        return _result(g, "Lizenz", NICHT, "öffentlich ohne LICENSE – projekt.lizenz setzen und apply.py ausführen")
    return _result(g, "Lizenz", NA, "privat: keine Pflicht, aber empfohlen (projekt.lizenz) – zeigt, was gilt, und "
                                    "erleichtert das spätere Öffentlich-Stellen")


def check_sponsoring(files, cfg: dict | None = None) -> list[dict]:
    """Sponsor-Seite (#59): in jedem Repository FUNDING.yml mit mindestens einem Eintrag und docs/UNTERSTUETZEN.md;
    ausgenommen sind Repositorys mit proprietärer Lizenz (#94)."""
    g = "Dokumente"
    if cfg and release.proprietaer(cfg):
        return [_result(g, "Sponsor-Seite", NA, "proprietäre Lizenz: keine Sponsor-Seite nötig")]
    fund = files.read(".github/FUNDING.yml") or ""
    eintraege = [l.split(":", 1)[0].strip() for l in fund.splitlines()
                 if re.match(r"^\s*[a-z_]+\s*:\s*\S", l) and not l.lstrip().startswith("#")]
    out = [_result(g, "Sponsor-Seite: .github/FUNDING.yml", BESTANDEN if eintraege else NICHT,
                   ", ".join(eintraege) if eintraege else ("FUNDING.yml fehlt" if not fund else "ohne Eintrag")
                   + " – [sponsoring] ausfüllen (z. B. github, ko_fi) und apply.py ausführen")]
    ok = files.read("docs/UNTERSTUETZEN.md") is not None
    out.append(_result(g, "Sponsor-Seite: docs/UNTERSTUETZEN.md", BESTANDEN if ok else NICHT,
                       "" if ok else "fehlt – [sponsoring] ausfüllen und apply.py ausführen"))
    return out


def check_documents(cfg: dict, files, public: bool, info: dict | None = None) -> list[dict]:
    g = "Dokumente"
    out = []
    readme = files.read("README.md")
    out.append(_result(g, "README", BESTANDEN if readme and len(readme.strip()) > 40 else NICHT,
                       "" if readme else "README.md fehlt"))
    for label, names in (("CONTRIBUTING", ["CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"]),
                         ("Security Policy", ["SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md"]),
                         ("Code of Conduct", ["CODE_OF_CONDUCT.md", ".github/CODE_OF_CONDUCT.md", "docs/CODE_OF_CONDUCT.md"])):
        hit = first(files, names)
        out.append(_result(g, label, BESTANDEN if hit else NICHT, hit or f"{names[0]} fehlt – apply.py anwenden"))
    out.append(check_license(cfg, files, public, info))
    out += check_sponsoring(files, cfg)
    log = files.read("CHANGELOG.md")
    ok = bool(log and release.UNRELEASED in log)
    out.append(_result(g, "CHANGELOG mit «Unveröffentlicht»", BESTANDEN if ok else NICHT,
                       "" if ok else ("CHANGELOG.md fehlt" if log is None else "Abschnitt «## [Unveröffentlicht]» fehlt")))
    return out


def check_issues(cfg: dict, files, gh_: GitHub | None) -> list[dict]:
    g = "Issues und Meilensteine"
    missing = [f for f in FORMULARE if files.read(f) is None]
    out = [_result(g, "Formulare Fehler, Verbesserung, Funktion", NICHT if missing else BESTANDEN,
                   ("fehlt: " + ", ".join(Path(f).name for f in missing)) if missing else "")]
    labels = gh_.get("labels?per_page=100") if gh_ else None
    if labels is None:
        out.append(_result(g, "Status-Labels", OFFEN, "GitHub nicht erreichbar"))
    else:
        names = {l["name"] for l in labels}
        miss = [l for l in STATUS_LABELS if l not in names]
        out.append(_result(g, "Status-Labels", NICHT if miss else BESTANDEN, ("fehlt: " + ", ".join(miss)) if miss else ""))
    ms = gh_.get("milestones?state=all&per_page=100") if gh_ else None
    if ms is None:
        out.append(_result(g, "Meilensteine", OFFEN, "GitHub nicht erreichbar"))
    else:
        titles = {m["title"] for m in ms}
        want = SAMMLUNGEN if cfg.get("meilensteine", {}).get("sammlungen", True) else []
        miss = [t for t in want if t not in titles]
        rel = [t for t in titles if re.match(r"^\d+\.\d+\.\d+", t) or issue_status.VERSIONS_MEILENSTEIN.match(t)]   # auch je Modul (#244)
        hint = ("fehlt: " + ", ".join(miss)) if miss else ("kein Release-Meilenstein «X.Y.Z – Thema»" if not rel else "")
        out.append(_result(g, "Meilensteine (Sammlungen und Release)", NICHT if miss or not rel else BESTANDEN, hint))
        out.append(check_kurztext(ms))
    return out


KURZTEXT = re.compile(r"^\d+\.\d+\.\d+\s*[–—-]\s*\S")


def check_kurztext(meilensteine: list[dict]) -> dict:
    """Offene Release-Meilensteine heissen «X.Y.Z – Kurztext zum Hauptfokus» (#211, docs/GITHUB-ABLAUF.md §7, M2).
    Bei Meilensteinen je Modul («Escola-API 1.20.0», #244) nennt das Modul den Inhalt; der Kurztext ist freiwillig."""
    regel = "Release-Meilensteine mit Kurztext"
    offen = [str(m.get("title", "")) for m in meilensteine if m.get("state", "open") == "open"
             and re.match(r"^\d+\.\d+\.\d+(?:\s|$)", str(m.get("title", "")))]
    if not offen:
        return _result("Issues und Meilensteine", regel, NA, "kein offener Release-Meilenstein")
    ohne = [t for t in offen if not KURZTEXT.match(t)]
    if ohne:
        return _result("Issues und Meilensteine", regel, NICHT, "ohne Kurztext: " + ", ".join(f"«{t}»" for t in ohne[:5])
                       + " – Titel «X.Y.Z – Hauptfokus» setzen (M2)")
    return _result("Issues und Meilensteine", regel, BESTANDEN, ", ".join(f"«{t}»" for t in offen[:3]))


def check_versioning(cfg: dict, files) -> list[dict]:
    g = "Versionierung"
    v = cfg.get("versionierung", {})
    name = v.get("datei", "VERSION")
    text = files.read(name)
    version = ""
    if text is not None:
        if name.endswith(".json"):
            try:
                version = str(json.loads(text).get("version", ""))
            except json.JSONDecodeError:
                version = ""
        else:
            m = re.search(r'''(?:^|\n)\s*(?:version\s*=\s*|VERSION\s*=\s*)?["']?(\d+\.\d+\.\d+[0-9A-Za-z.+-]*)''', text)
            version = m.group(1) if m else ""
    ok = bool(release.SEMVER.match(version))
    out = [_result(g, "Versionsdatei mit SemVer", BESTANDEN if ok else NICHT,
                   f"{name}: {version}" if ok else f"{name} fehlt oder ohne gültige Version (MAJOR.MINOR.PATCH)")]
    state, message = release.release_gate(cfg)
    out.append(_result(g, "Release-Gate", NICHT if state == "warnung" else BESTANDEN, message))
    eigen = release.eigener_release(cfg)                 # eigener Release-Workflow (#124)
    datei = f".github/workflows/{eigen or 'release.yml'}"
    da = files.read(datei) is not None
    out.append(_result(g, "Workflow release.yml" if not eigen else f"Eigener Release-Workflow {eigen}",
                       BESTANDEN if da else NICHT,
                       ("" if not eigen else "versionierung.release_workflow") if da else
                       ("apply.py anwenden" if not eigen else f"{datei} fehlt – versionierung.release_workflow prüfen")))
    if eigen and da and cfg.get("versionierung", {}).get("meilenstein_pflicht", True):
        # Release-Regel (#120) gilt mit eigenem Workflow nur, wenn er release.py aufruft (#124, #136)
        text = files.read(datei) or ""
        fehlt = [a for a in ("regel-pruefen", "meilenstein-abschliessen") if a not in text]
        out.append(_result(g, "Release-Regel im eigenen Workflow", NICHT if fehlt else BESTANDEN,
                           f"{eigen} ruft «release.py {' / '.join(fehlt)}» nicht auf (docs/GITHUB-ABLAUF.md, "
                           "«Eigener Release-Workflow»); sonst versionierung.meilenstein_pflicht = false" if fehlt else
                           "regel-pruefen und meilenstein-abschliessen"))
    return out


RELEASE_FRIST = 60      # Tage: ein Projekt ohne einziges Release gilt danach als «nicht bestanden» (#58)


def check_releases(files, info: dict | None, gh_: GitHub | None, heute: datetime.date | None = None) -> list[dict]:
    """Releases führen (#58): freigegebene Versionen im CHANGELOG und geschlossene Release-Meilensteine haben ein
    Release vX.Y.Z; ein Projekt älter als 60 Tage hat mindestens eines."""
    g = "Versionierung"
    rels = gh_.get("releases?per_page=100") if gh_ else None
    if rels is None or info is None:
        return [_result(g, "Releases geführt", OFFEN, "GitHub nicht erreichbar")]
    tags = {r.get("tag_name", "") for r in rels if not r.get("draft")}
    out = []
    log = files.read("CHANGELOG.md") or ""
    versionen = re.findall(r"(?m)^## \[(\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\]", log)
    fehlt = [v for v in versionen if f"v{v}" not in tags]
    out.append(_result(g, "Freigegebene Versionen (CHANGELOG) mit Release", NICHT if fehlt else BESTANDEN,
                       ("ohne Release: " + ", ".join(f"v{v}" for v in fehlt[:6]) + " – Workflow release.yml prüfen bzw. "
                        "Release von Hand anlegen") if fehlt else (f"{len(versionen)} Version(en)" if versionen else "noch keine Version freigegeben")))
    ms = gh_.get("milestones?state=closed&per_page=100") or []
    offen = [m["title"] for m in ms if (mm := re.match(r"^(\d+\.\d+\.\d+)", m.get("title", ""))) and f"v{mm.group(1)}" not in tags]
    out.append(_result(g, "Geschlossene Release-Meilensteine mit Release", NICHT if offen else BESTANDEN,
                       ("ohne Release: " + ", ".join(offen[:4]) + " – Version freigeben (CHANGELOG, Versionsdatei)") if offen else ""))
    try:
        alter = ((heute or datetime.date.today()) - datetime.date.fromisoformat(str(info.get("created_at", ""))[:10])).days
    except ValueError:
        alter = None
    if tags:
        out.append(_result(g, "Mindestens ein Release", BESTANDEN, f"{len(tags)} Release(s)"))
    elif alter is not None and alter > RELEASE_FRIST:
        out.append(_result(g, "Mindestens ein Release", NICHT, f"Projekt seit {alter} Tagen ohne Release – Startversion "
                                                               "veröffentlichen (CHANGELOG-Abschnitt, release.yml)"))
    else:
        out.append(_result(g, "Mindestens ein Release", NA, f"noch keines (Frist {RELEASE_FRIST} Tage ab Anlage des Repositorys)"))
    return out


def planned_environments(cfg: dict) -> list[str]:
    b = cfg.get("betrieb", {})
    if "umgebungen" in b:
        return [x for x in b.get("umgebungen", []) if x]
    return [e["name"] for e in cfg.get("umgebungen", [])]


def check_environments(cfg: dict, gh_: GitHub | None) -> list[dict]:
    g = "Umgebungen"
    art = cfg.get("projekt", {}).get("art", "web")
    out = []
    planned = planned_environments(cfg)
    if art in ("web", "beides"):
        b = cfg.get("betrieb", {})
        if "umgebungen" not in b and not planned:
            out.append(_result(g, "DEV/TEST/PROD festgelegt", NICHT,
                               "[betrieb] umgebungen fehlt – Start-Checkliste (Frage «Umgebungen») beantworten"))
        elif not planned:
            out.append(_result(g, "DEV/TEST/PROD", NA, "bewusst keine Umgebungen ([betrieb] umgebungen = [])"))
        else:
            data = gh_.get("environments") if gh_ else None
            if data is None:
                out.append(_result(g, "DEV/TEST/PROD auf GitHub", OFFEN,
                                   "GitHub nicht erreichbar (Umgebungen: " + ", ".join(planned) + ")"))
            else:
                have = {e["name"] for e in data.get("environments", [])}
                miss = [x for x in planned if x not in have]
                out.append(_result(g, "DEV/TEST/PROD auf GitHub", NICHT if miss else BESTANDEN,
                                   ("fehlt: " + ", ".join(miss) + " – apply.py als Eigentümer:in ausführen") if miss else ", ".join(planned)))
    if art in ("desktop", "beides"):
        kan = cfg.get("betrieb", {}).get("kanaele", KANAELE)
        ok = "beta" in kan or "stabil" in kan
        out.append(_result(g, "Kanäle (Entwicklung, Beta, Stabil)", BESTANDEN if ok else NICHT,
                           "über Developer Releases, Vorabversionen X.Y.Z-beta.N und finale Versionen" if ok else
                           "[betrieb] kanaele festlegen"))
    return out


SCHUTZ_HINWEIS = ("Secret BLUEPRINT_ADMIN_TOKEN eintragen (bestehendes Token, kein neues; ANLEITUNG-EINSTELLUNGEN.md) "
                  "und Actions → «Einstellungen "
                  "anwenden» starten, bzw. apply.py --ziel ../projekt als Eigentümer:in")


def check_schutz(cfg: dict, gh_: GitHub | None) -> list[dict]:
    """Branch- und Tag-Schutz per Ruleset (settings.rulesets). Fehlt er, hat «Einstellungen anwenden» nie gewirkt –
    meist weil das Secret fehlt; der Workflow selbst endet dann nur mit einem Hinweis."""
    g = "Schutz"
    r = cfg.get("repository", {})
    if not r.get("branch_schutz", True):
        grund = str(r.get("branch_schutz_ohne", "")).strip()
        if grund:
            return [_result(g, "Standard-Branch geschützt", NA, f"bewusst aus (branch_schutz = false): {grund}")]
        return [_result(g, "Standard-Branch geschützt", NICHT, "[repository] branch_schutz = false ohne Begründung – "
                        "branch_schutz = true setzen oder branch_schutz_ohne = \"…\" begründen (#60)")]
    liste = gh_.get("rulesets") if gh_ else None
    if liste is None:
        return [_result(g, "Standard-Branch geschützt", OFFEN, "GitHub nicht erreichbar (Rulesets)")]
    aktiv = []
    for eintrag in liste:
        if eintrag.get("enforcement") != "active":
            continue
        detail = gh_.get(f"rulesets/{eintrag['id']}") or eintrag
        aktiv.append(detail)
    standard = r.get("standard_branch", "main")
    def trifft(rs: dict, ziel: str, muster: tuple[str, ...]) -> bool:
        inc = rs.get("conditions", {}).get("ref_name", {}).get("include", [])
        return rs.get("target") == ziel and any(m in inc for m in muster)
    typen = lambda rs: {x.get("type") for x in rs.get("rules", [])}
    branch = [rs for rs in aktiv if trifft(rs, "branch", ("~DEFAULT_BRANCH", f"refs/heads/{standard}", "~ALL"))]
    ok_branch = any({"deletion", "non_fast_forward"} <= typen(rs) for rs in branch)
    out = [_result(g, "Standard-Branch geschützt (nicht löschen, kein Force-Push)", BESTANDEN if ok_branch else NICHT,
                   ", ".join(rs.get("name", "") for rs in branch) if ok_branch else f"kein aktives Ruleset – {SCHUTZ_HINWEIS}")]
    tags = [rs for rs in aktiv if trifft(rs, "tag", ("refs/tags/v*", "~ALL"))]
    ok_tags = any({"deletion", "update"} <= typen(rs) for rs in tags)
    out.append(_result(g, "Versions-Tags v* unveränderlich", BESTANDEN if ok_tags else NICHT,
                       ", ".join(rs.get("name", "") for rs in tags) if ok_tags else f"kein aktives Ruleset – {SCHUTZ_HINWEIS}"))
    pflicht = list(r.get("pflicht_pruefungen", []))
    if pflicht:
        vorhanden = {c.get("context") for rs in branch for x in rs.get("rules", []) if x.get("type") == "required_status_checks"
                     for c in x.get("parameters", {}).get("required_status_checks", [])}
        fehlt = [c for c in pflicht if c not in vorhanden]
        out.append(_result(g, "Pflicht-Prüfungen vor dem Merge", NICHT if fehlt else BESTANDEN,
                           (f"fehlt: {', '.join(fehlt)} – {SCHUTZ_HINWEIS}") if fehlt else ", ".join(pflicht)))
    pfade = cfg.get("geschuetzte_pfade", {})
    if pfade.get("aktiv") and pfade.get("pflicht"):        # #219, KW5
        verlangt = [rs for rs in branch for x in rs.get("rules", []) if x.get("type") == "required_status_checks"
                    and "Geschützte Pfade" in {c.get("context") for c in x.get("parameters", {}).get("required_status_checks", [])}]
        umgehbar = verlangt and all(rs.get("bypass_actors") for rs in verlangt)
        out.append(_result(g, "Geschützte Pfade nur mit Bestätigung", BESTANDEN if verlangt and not umgehbar else NICHT,
                           "" if verlangt and not umgehbar else ("Ruleset mit Ausnahmen (bypass) – entfernen" if umgehbar
                                                                 else f"kein aktives Ruleset – {SCHUTZ_HINWEIS}")))
    return out


def erreichbar(url: str) -> bool | None:
    """True/False = Seite antwortet (nicht) mit 2xx/3xx; None = Netz nicht verfügbar (nicht prüfbar)."""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "github-blueprint-konformitaet"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status < 400
    except urllib.error.HTTPError:
        return False
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def check_pages(cfg: dict, info: dict | None, gh_: GitHub | None, fetch=erreichbar) -> list[dict]:
    """GitHub-Pages-Seite (#57): Pflicht in jedem Repository, auch privat (die Seite selbst ist dann öffentlich);
    bei Schutzbedarf «vertraulich» oder «geheim» freiwillig (#94). Ausgeschaltet mit Begründung ([konformitaet]
    abweichungen, Kennung «pages.aktiv»): bewusste Ausnahme. Ordner «docs» oder Wurzel: nicht bestanden (#221)."""
    g = "Pages"
    aktiv = bool(cfg.get("pages", {}).get("aktiv"))
    if aktiv and (problem := release.pages_ordner_problem(cfg)):
        return [_result(g, "GitHub-Pages-Ordner ohne interne Doku", NICHT, f"{problem} – ordner = \"site\" setzen, "
                        "apply.py ausführen und .github/workflows/pages.yml prüfen")]
    grund = abweichungen(cfg).get("pages.aktiv")
    if info is None:
        return [_result(g, "GitHub-Pages-Seite", OFFEN, "GitHub nicht erreichbar")]
    if not info.get("has_pages") and not aktiv and grund:
        return [_result(g, "GitHub-Pages-Seite", NA, f"bewusst ohne Seite: {grund}")]
    if not info.get("has_pages") and release.vertraulich(cfg) and not aktiv:
        return [_result(g, "GitHub-Pages-Seite", NA, "Schutzbedarf vertraulich: freiwillig, weil die Seite öffentlich ist")]
    if not info.get("has_pages"):
        hint = ("[pages] aktiv = true setzen und apply.py ausführen; Ausnahme mit Begründung: [konformitaet] abweichungen "
                "{ \"pages.aktiv\" = \"…\" }") if not aktiv else \
            "Pages ist nicht eingeschaltet – apply.py als Eigentümer:in bzw. «Einstellungen anwenden» (Secret)"
        return [_result(g, "GitHub-Pages-Seite", NICHT, hint)]
    data = gh_.get("pages") if gh_ else None
    url = (data or {}).get("html_url") or ""
    if not url and gh_ and "/" in gh_.repo:                # ohne Leserecht auf /pages: Standardadresse
        owner, name = gh_.repo.split("/", 1)
        url = f"https://{owner.lower()}.github.io/{name}/"
    if not url:
        return [_result(g, "GitHub-Pages-Seite", OFFEN, "Adresse nicht lesbar")]
    ok = fetch(url)
    status = OFFEN if ok is None else (BESTANDEN if ok else NICHT)
    hint = url if ok else (f"{url} nicht erreichbar – Workflow «pages» starten bzw. Ordner [pages] ordner prüfen"
                           if ok is False else f"{url} (Netz nicht verfügbar)")
    return [_result(g, "GitHub-Pages-Seite erreichbar", status, hint)]


def check_handover(cfg: dict, files) -> list[dict]:
    g = "KI-Übergabe"
    agents = files.read("AGENTS.md")
    out = [_result(g, "AGENTS.md mit Abschnitt «GitHub-Ablauf»",
                   BESTANDEN if agents and "blueprint:github-ablauf" in agents else NICHT,
                   "" if agents else "AGENTS.md fehlt – apply.py anwenden")]
    if agents and "blueprint:github-ablauf" not in agents:
        out[0]["hinweis"] = "Abschnitt fehlt – apply.py anwenden"
    for rel in ("docs/UEBERGABE.md", "docs/PROJEKTSTAND.md"):
        ok = files.read(rel) is not None
        out.append(_result(g, rel, BESTANDEN if ok else NICHT, "" if ok else "fehlt – [agenten] uebergabe = true, apply.py"))
    return out


def vorlage_text() -> str:
    """Vorlage .github/blueprint.toml, wenn dieses Skript im Blueprint liegt (sonst leer: Projekte haben sie nicht)."""
    if (ROOT / ".github" / "blueprint-repo.toml").exists() and (ROOT / ".github" / "blueprint.toml").exists():
        return (ROOT / ".github" / "blueprint.toml").read_text(encoding="utf-8")
    return ""


def vorlage_schema(vorlage: str) -> dict[str, set[str]]:
    """Bekannte Abschnitte und Schlüssel der Vorlage, auch auskommentierte (#143) → {Abschnitt: {Schlüssel}}."""
    schema: dict[str, set[str]] = {}
    abschnitt = None
    for zeile in vorlage.splitlines():
        kopf = re.match(r"^#?~?\s*\[\[?([A-Za-z_][\w.]*)\]\]?(?:\s|$)", zeile)
        if kopf:
            abschnitt = kopf.group(1)
            schema.setdefault(abschnitt, set())
            continue
        m = re.match(r"^#?~?\s*([A-Za-z_]\w*)\s*=", zeile)
        if m and abschnitt:
            schema[abschnitt].add(m.group(1))
    return schema


def _typ(wert) -> str:
    return {bool: "Wahrheitswert", int: "Zahl", float: "Zahl", str: "Text", list: "Liste", dict: "Tabelle"}.get(
        type(wert), type(wert).__name__)


def schema_befunde(cfg: dict, vorlage: str) -> list[str]:
    """Unbekannte Abschnitte/Schlüssel (mit Vorschlag bei Tippfehlern) und falsche Typen gegenüber der Vorlage (#143).
    Ein Tippfehler würde sonst still ignoriert. Texte wie "auto" sind auch bei Schaltern erlaubt."""
    if not vorlage:
        return []
    schema = vorlage_schema(vorlage)
    try:
        werte = tomllib.loads(vorlage)
    except tomllib.TOMLDecodeError:
        werte = {}
    out = []
    for abschnitt, inhalt in cfg.items():
        if abschnitt == "renovate" and abschnitt not in schema:      # entfallen (#223); leer steht er noch in Projekten
            if isinstance(inhalt, dict) and inhalt.get("pakete"):
                out.append("[renovate] ist entfallen – Pakete über Dependabot vorschlagen lassen und den Abschnitt entfernen")
            continue
        if abschnitt not in schema:
            tipp = difflib.get_close_matches(abschnitt, list(schema), 1, 0.75)
            out.append(f"[{abschnitt}] ist unbekannt" + (f" – gemeint [{tipp[0]}]?" if tipp else ""))
            continue
        if not isinstance(inhalt, dict):
            continue                                    # Tabellen-Arrays [[…]]
        for key, wert in inhalt.items():
            if key not in schema[abschnitt]:
                tipp = difflib.get_close_matches(key, sorted(schema[abschnitt]), 1, 0.75)
                out.append(f"{abschnitt}.{key} ist unbekannt" + (f" – gemeint {abschnitt}.{tipp[0]}?" if tipp else ""))
                continue
            vorgabe = (werte.get(abschnitt) or {}).get(key)
            if vorgabe is None or isinstance(vorgabe, str):
                continue                                # auskommentiert oder Text (auch «auto» u. ä.): nicht prüfen
            if isinstance(vorgabe, bool):
                passt = isinstance(wert, bool) or wert == "auto"
            elif isinstance(vorgabe, (int, float)):
                passt = isinstance(wert, (int, float)) and not isinstance(wert, bool)
            else:
                passt = isinstance(wert, type(vorgabe))
            if not passt:
                out.append(f"{abschnitt}.{key} ist {_typ(wert)}, erwartet {_typ(vorgabe)}")
    return out


def _dateien(text: str) -> dict[str, str]:
    """.github/blueprint/DATEIEN (apply.py, #139) → {Pfad: Status}."""
    out = {}
    for zeile in text.splitlines():
        teile = zeile.split(None, 2)
        if len(teile) == 3 and not zeile.startswith("#"):
            out[teile[2].strip()] = teile[1]
    return out


def mit_pflicht(text: str, pflicht: list[str]) -> bool:
    """Enthält der Workflow einen Job, der als Pflichtprüfung eingetragen ist (Job-ID oder name)?"""
    return any(re.search(rf"(?m)^  {re.escape(c)}\s*:\s*$", text)
               or re.search(rf"(?m)^\s+name\s*:\s*['\"]?{re.escape(c)}['\"]?\s*$", text) for c in pflicht)


def check_doku_plan(cfg: dict, files, pflicht: list[str]) -> dict:
    """Hinweis (#157): Eigene Test-Workflows mit Pflichtprüfung sollten reine Doku-Änderungen mit
    «ci_plan.py nur-doku» überspringen. Nur ein Hinweis, nie «nicht bestanden»."""
    regel = "Eigene Test-Workflows überspringen reine Doku"
    c = cfg.get("ci", {})
    if c.get("aktiv", False) or not c.get("nur_doku_ueberspringen", True) or not pflicht:
        return _result("Blueprint", regel, NA, "")
    eigene = [n for n in files.listdir(".github/workflows") if n.endswith((".yml", ".yaml"))
              and mit_pflicht(t := files.read(f".github/workflows/{n}") or "", pflicht)
              and re.search(r"(?m)^['\"]?on['\"]?\s*:.*\b(push|pull_request)\b|^\s+(push|pull_request)\s*:", t)
              and not re.search(r"ci_plan\.py (pruefungen|codeql|installer)", t)]     # Workflows des Blueprints planen selbst
    ohne = [n for n in eigene if "ci_plan.py nur-doku" not in (files.read(f".github/workflows/{n}") or "")]
    if not eigene:
        return _result("Blueprint", regel, NA, "")
    if ohne:
        return _result("Blueprint", regel, NA, "Hinweis: " + ", ".join(ohne) + " ohne Schritt «ci_plan.py nur-doku» – "
                       "jede Doku-Änderung startet alle Tests (docs/GITHUB-ABLAUF.md §6)")
    return _result("Blueprint", regel, BESTANDEN, ", ".join(eigene))


def jobs_ohne_timeout(text: str) -> list[str]:
    """Job-IDs ohne «timeout-minutes» auf Job-Ebene (#194); Aufrufe wiederverwendbarer Workflows («uses:») zählen nicht."""
    m = re.search(r"(?m)^jobs:[ \t]*\n", text)
    if not m:
        return []
    ende = re.search(r"(?m)^\S", text[m.end():])
    block = text[m.end():m.end() + ende.start()] if ende else text[m.end():]
    ohne = []
    for job in re.finditer(r"(?m)^  ([\w-]+):[ \t]*(?:#.*)?\n((?:(?:   .*)?\n|[ \t]*#.*\n)*)", block):
        koerper = job.group(2)
        if re.search(r"(?m)^    (timeout-minutes|uses)\s*:", koerper):
            continue
        ohne.append(job.group(1))
    return ohne


def check_timeout(files) -> dict:
    """Hinweis (#194): Jobs ohne Zeitlimit laufen bis zu 6 Stunden, wenn ein Schritt hängt. Nur ein Hinweis."""
    regel = "Jobs mit Zeitlimit (timeout-minutes)"
    funde, anzahl = [], 0
    for name in files.listdir(".github/workflows"):
        if not name.endswith((".yml", ".yaml")):
            continue
        anzahl += 1
        funde += [f"{name}: {j}" for j in jobs_ohne_timeout(files.read(f".github/workflows/{name}") or "")]
    if not anzahl:
        return _result("Blueprint", regel, NA, "")
    if funde:
        return _result("Blueprint", regel, NA, "Hinweis: ohne timeout-minutes " + ", ".join(funde[:6])
                       + (" …" if len(funde) > 6 else "") + " – GitHub bricht erst nach 6 Stunden ab "
                       "(docs/GITHUB-ABLAUF.md)")
    return _result("Blueprint", regel, BESTANDEN, "")


MODELLAUFRUF = re.compile(
    r"anthropics/claude-code|openai/codex-action|actions/ai-inference|google-github-actions/run-gemini|"
    r"api\.anthropic\.com|api\.openai\.com|api\.mistral\.ai|generativelanguage\.googleapis\.com|models\.github\.ai|"
    r"\b(?:ANTHROPIC|OPENAI|MISTRAL|GEMINI)_API_KEY\b|CLAUDE_CODE_OAUTH_TOKEN|(?m:^\s+models:\s*read\b)|"
    r"@anthropic-ai/claude-code|\bclaude\s+(?:-p|--print)\b", re.I)


def ausloeser(text: str) -> set[str]:
    """Namen der Auslöser eines Workflows («on:»), ein- oder mehrzeilig."""
    on = _on_block(text)
    if "\n" not in on.strip() and not re.match(r"\s*[\w-]+\s*:", on):
        return set(re.findall(r"[a-z_]+", on.split("#")[0]))
    zeilen = [z for z in on.splitlines() if z.strip() and not z.lstrip().startswith("#")]
    tiefe = min((len(z) - len(z.lstrip()) for z in zeilen), default=0)
    return {m.group(1) for z in zeilen if (m := re.match(rf"^ {{{tiefe}}}(?:-\s*)?['\"]?([a-z_]+)['\"]?\s*(?::|#|$)", z))}


def check_ki_workflows(files) -> dict:
    """KI in Workflows (#219, KW6): Läufe mit Modellaufruf nur von Hand gestartet, mit eigenen permissions und Zeitlimit."""
    g, regel = "KI-Agenten", "KI in Workflows nur von Hand gestartet, mit wenig Rechten"
    funde, anzahl = [], 0
    for name in files.listdir(".github/workflows"):
        text = files.read(f".github/workflows/{name}") or "" if name.endswith((".yml", ".yaml")) else ""
        ohne_kommentar = "\n".join(z for z in text.splitlines() if not z.lstrip().startswith("#"))
        if not MODELLAUFRUF.search(ohne_kommentar):
            continue
        anzahl += 1
        if fremd := sorted(ausloeser(text) - {"workflow_dispatch", "workflow_call"}):
            funde.append(f"{name}: startet durch {', '.join(fremd)}")
        if not re.search(r"(?m)^\s*permissions\s*:", ohne_kommentar) or re.search(r"(?m)^\s*permissions\s*:\s*write-all", ohne_kommentar):
            funde.append(f"{name}: ohne eigene permissions")
        if ohne := jobs_ohne_timeout(text):
            funde.append(f"{name}: ohne timeout-minutes ({', '.join(ohne)})")
    if not anzahl:
        return _result(g, regel, NA, "kein Workflow mit Modellaufruf")
    return _result(g, regel, NICHT if funde else BESTANDEN, "; ".join(funde[:6]) + " – Regel KW6 in AGENTS.md" if funde else "")


MCP_DATEIEN = (".mcp.json", ".vscode/mcp.json", ".cursor/mcp.json")


def check_werkzeuge(cfg: dict, files) -> dict:
    """Werkzeuge Dritter (#219, KW8): MCP-Server im Repository stehen mit fester Version in der Grundliste
    (.github/blueprint/werkzeuge.toml) oder in [agenten] werkzeuge_zusatz. Connectors im Konto sieht die Prüfung nicht."""
    g, regel = "KI-Agenten", "Werkzeuge Dritter (MCP) auf der Liste, mit fester Version"
    try:
        grund = tomllib.loads(files.read(".github/blueprint/werkzeuge.toml") or "").get("werkzeug", [])
    except tomllib.TOMLDecodeError:
        return _result(g, regel, NICHT, ".github/blueprint/werkzeuge.toml ist kein gültiges TOML")
    zusatz = cfg.get("agenten", {}).get("werkzeuge_zusatz", []) or []
    liste = {str(w.get("name")): str(w.get("version") or "") for w in [*grund, *zusatz] if isinstance(w, dict)}
    funde, anzahl = [], 0
    for datei in MCP_DATEIEN:
        text = files.read(datei)
        if text is None:
            continue
        try:
            daten = json.loads(text)
            server = {**(daten.get("mcpServers") or {}), **(daten.get("servers") or {})}
        except (ValueError, AttributeError, TypeError):
            funde.append(f"{datei}: nicht lesbar")
            continue
        for name, wert in server.items():
            anzahl += 1
            aufruf = json.dumps(wert, ensure_ascii=False)
            if name not in liste:
                funde.append(f"{datei}: «{name}» steht nicht auf der Liste")
            elif not liste[name] or not re.search(rf"(?<![\w.]){re.escape(liste[name])}(?![\w.])", aufruf):
                funde.append(f"{datei}: «{name}» ohne die zugelassene feste Version {liste[name] or '(fehlt in der Liste)'}")
    if funde:
        return _result(g, regel, NICHT, "; ".join(funde[:6]) + " – Regel KW8 in AGENTS.md")
    return _result(g, regel, BESTANDEN if anzahl else NA, "" if anzahl else "keine MCP-Server im Repository")


def _on_block(text: str) -> str:
    """Der «on:»-Block eines Workflows (auch einzeilig «on: [push, pull_request]») als Text."""
    m = re.search(r"(?m)^['\"]?on['\"]?\s*:(.*)$", text)
    if not m:
        return ""
    if m.group(1).strip() and not m.group(1).strip().startswith("#"):
        return m.group(1)
    rest = text[m.end():]
    ende = re.search(r"(?m)^\S", rest)
    return rest[:ende.start()] if ende else rest


def ci_spar_funde(text: str) -> list[str]:
    """Sparregeln für CI (#201): S2 Push nur auf main (Branches laufen über den Pull Request) und S1 bei Pull
    Requests «concurrency» mit cancel-in-progress. → Liste kurzer Befunde."""
    on = _on_block(text)
    if not on:
        return []
    funde = []
    if "\n" not in on.strip():   # einzeilig: on: push bzw. on: [push, pull_request]
        if re.search(r"\bpush\b", on):
            funde.append("push auf allen Branches")
    else:
        push = re.search(r"(?ms)^  push:[ \t]*(?:#.*)?$(.*?)(?=^  \S|\Z)", on)
        if push:
            koerper = push.group(1)
            zweige = re.search(r"(?m)^\s+branches:\s*(.*)$", koerper)
            if not zweige and not re.search(r"(?m)^\s+tags:", koerper):
                funde.append("push auf allen Branches")
            elif zweige:
                folgend = re.match(r"(?:\n[ \t]+-[^\n]*)*", koerper[zweige.end():]).group(0)   # nur die Liste unter branches
                liste = zweige.group(1) + "\n" + "\n".join(re.findall(r"(?m)^\s+-\s*(.+)$", folgend))
                if re.search(r"""(?:^|[\s\[,'"])\*{1,2}(?:$|[\s\],'"])""", liste, re.M):
                    funde.append("push auf allen Branches")
    pr = re.search(r"(?ms)^  pull_request:[ \t]*(?:#.*)?$(.*?)(?=^  \S|\Z)", on) if "\n" in on.strip() else None
    pr_einzeilig = "\n" not in on.strip() and re.search(r"\bpull_request\b", on)
    if pr or pr_einzeilig:
        typen = re.search(r"(?m)^\s+types:\s*\[(.*?)\]", pr.group(1)) if pr else None
        laeuft_bei_push = not typen or "synchronize" in typen.group(1)
        if laeuft_bei_push and not re.search(r"(?m)^\s*concurrency\s*:", text):
            funde.append("ohne concurrency")
    return funde


def check_ci_sparen(files) -> dict:
    """Hinweis (#201): Workflows, die doppelt oder veraltet laufen (Push auf Feature-Branches zusätzlich zum Pull
    Request; ohne concurrency läuft ein überholter Stand zu Ende). Nur ein Hinweis, nie «nicht bestanden»."""
    regel = "CI sparsam (Push nur auf main, concurrency)"
    funde, anzahl = [], 0
    for name in files.listdir(".github/workflows"):
        if not name.endswith((".yml", ".yaml")):
            continue
        anzahl += 1
        funde += [f"{name}: {f}" for f in ci_spar_funde(files.read(f".github/workflows/{name}") or "")]
    if not anzahl:
        return _result("Blueprint", regel, NA, "")
    if funde:
        return _result("Blueprint", regel, NA, "Hinweis: " + ", ".join(funde[:6]) + (" …" if len(funde) > 6 else "")
                       + " – Branches laufen über den Pull Request, ein neuer Push bricht den alten Lauf ab "
                       "(docs/GITHUB-ABLAUF.md §6)")
    return _result("Blueprint", regel, BESTANDEN, "")


REFERENZ_UNTERSTUETZT = ("issue-status.yml", "issue-milestone.yml", "milestone-admin.yml", "branch-aufraeumen.yml",
                         "aufraeumen.yml", "fremdkomponenten.yml", "konformitaet.yml", "einstellungen.yml",
                         "paket-releases.yml", "codeql-erweitert.yml", "release.yml")   # wie apply.REFERENZ_WORKFLOWS


def check_referenz(cfg: dict, files, stand: list[str]) -> dict:
    """Workflows als Referenz (#165): Aufrufe zeigen auf den Blueprint-Commit in .github/blueprint/VERSION; bei
    [aktualisieren] workflows_als = "referenz" ist keiner der unterstützten Workflows mehr eine Kopie."""
    regel = "Workflows als Referenz auf dem Blueprint-Stand"
    referenz = str(cfg.get("aktualisieren", {}).get("workflows_als", "kopie") or "kopie").strip().lower() == "referenz"
    aufrufe, kopien = {}, []
    for name in files.listdir(".github/workflows"):
        if not name.endswith((".yml", ".yaml")):
            continue
        text = files.read(f".github/workflows/{name}") or ""
        m = re.search(r"(?m)^\s+uses:\s*[\w.-]+/[\w.-]+/\.github/workflows/([\w.-]+)@([0-9a-f]{7,40})", text)
        if m and "GitHub-Blueprint (#165)" in text:
            aufrufe[name] = m.group(2)
        elif name in REFERENZ_UNTERSTUETZT:
            kopien.append(name)
    if not aufrufe and not referenz:
        return _result("Blueprint", regel, NA, "Workflows als Kopie ([aktualisieren] workflows_als = \"kopie\")")
    commit = stand[1] if len(stand) > 1 else ""
    falsch = sorted(n for n, c in aufrufe.items() if not commit or not (c.startswith(commit) or commit.startswith(c)))
    befunde = []
    if falsch:
        befunde.append(f"{', '.join(falsch[:4])} {'zeigt' if len(falsch) == 1 else 'zeigen'} nicht auf den Stand "
                       f"{' '.join(stand) or '–'}")
    if referenz and kopien:
        befunde.append(f"noch als Kopie: {', '.join(sorted(kopien)[:4])}" + (" …" if len(kopien) > 4 else ""))
    if befunde:
        return _result("Blueprint", regel, NICHT, "; ".join(befunde) + " – apply.py --aktualisieren")
    return _result("Blueprint", regel, BESTANDEN, f"{len(aufrufe)} Workflows als Referenz auf {commit}")


def profil(cfg: dict) -> str:
    """Prüfprofil ([konformitaet] profil, #198). «auto»: «eduksx-modul», wenn [agenten] architektur_repo auf
    EduKSX-Architektur zeigt; sonst kein Profil. Leer = kein Profil."""
    wert = str(cfg.get("konformitaet", {}).get("profil", "auto") or "").strip().lower()
    if wert != "auto":
        return wert
    arch = str(cfg.get("agenten", {}).get("architektur_repo", "") or "").strip().lower()
    return "eduksx-modul" if arch.endswith("/eduksx-architektur") else ""


SITEMAP_ROUTE = re.compile(r"""Route::(?:get|view|inertia)\(\s*['"]/?sitemap['"]""")


def check_sitemap(cfg: dict, files) -> list[dict]:
    """Sitemap vorhanden (#198, EduKSX-Architektur KONZEPT-MODULVORLAGE §4.5, S1 und S7): Module mit Oberfläche
    haben die Seite /sitemap und einen Test, der alle GET-Routen gegen die Sitemap prüft. Nur im Profil
    «eduksx-modul»; ohne routes/web.php (reiner Dienst wie Core) bzw. mit Begründung in [konformitaet] abweichungen
    (Kennung «sitemap») nicht anwendbar."""
    if profil(cfg) != "eduksx-modul":
        return []
    regel = "Sitemap vorhanden (Profil eduksx-modul)"
    g = "Profil eduksx-modul"
    routen = [n for n in files.listdir("routes") if n.endswith(".php")]
    if "web.php" not in routen:
        return [_result(g, regel, NA, "ausgenommen: keine eigene Oberfläche (routes/web.php fehlt)")]
    grund = abweichungen(cfg).get("sitemap")
    if grund:
        return [_result(g, regel, NA, f"bewusst ohne Sitemap: {grund}")]
    seite = any(SITEMAP_ROUTE.search(files.read(f"routes/{n}") or "") for n in routen)
    test = ""
    for ordner in ("tests/Feature", "tests/Browser", "tests"):
        for name in files.listdir(ordner):
            if "sitemap" in name.lower() and "getRoutes" in (files.read(f"{ordner}/{name}") or ""):
                test = f"{ordner}/{name}"
                break
        if test:
            break
    befunde = []
    if not seite:
        befunde.append("Seite /sitemap fehlt in routes/*.php (S1)")
    if not test:
        befunde.append("Vollständigkeitstest fehlt (S7: ein Test mit «sitemap» im Dateinamen unter tests/Feature, der "
                       "alle GET-Routen durchgeht, z. B. tests/Feature/SitemapTest.php)")
    if befunde:
        return [_result(g, regel, NICHT, "; ".join(befunde) + " – Regel S1–S7 in EduKSX-Architektur "
                        "docs/KONZEPT-MODULVORLAGE.md §4.5; Ausnahme mit Begründung: [konformitaet] abweichungen "
                        "{ sitemap = \"…\" }")]
    return [_result(g, regel, BESTANDEN, f"/sitemap und {test}")]


# Pflichtseiten eines Moduls (#211, EduKSX-Architektur KONZEPT-MODULVORLAGE §4.7, MV8): Seiten in der Anwendung
# (W1–W8), gesucht als Pfad in routes/*.php. Die Pfade sind dort nur empfohlen, darum auch übliche andere Namen.
PFLICHTSEITEN = [
    ("w1", "Version", r"versionen|version|neuigkeiten|was-ist-neu|release-?notes|changelog"),
    ("w2", "API-Beschreibung", r"api/docs|api-docs|docs/api|api/dokumentation"),
    ("w3", "Entwicklerhinweise", r"entwickler|entwicklung|developer|developers"),
    ("w4", "KI-Hinweise", r"ki|mit-ki[\w-]*|ki-[\w-]+|ai"),
    ("w5", "Hilfe", r"hilfe|help"),
    ("w6", "Datenschutzhinweise", r"datenschutz|privacy"),
    ("w7", "Rechtliches", r"rechtliches|recht|legals?|nutzungsbedingungen"),
    ("w8", "Impressum", r"impressum|imprint"),
]


def pflichtseiten_fehlen(routen_text: str) -> list[tuple[str, str]]:
    """(Kennung, Name) der Pflichtseiten W1–W8 ohne passende öffentliche Route (Pfad als erster Teil, z. B. '/hilfe'
    oder 'api/docs'). Routen mit Anmeldung bzw. Recht auf derselben Zeile (middleware auth/can) zählen nicht: die
    Seiten sind ohne Anmeldung lesbar (MV8), die Entwicklerseite der Administration ersetzt W3 nicht."""
    zeilen = [z for z in routen_text.splitlines() if not re.search(r"middleware\([^)]*['\"](?:auth|can:)", z)]
    text = "\n".join(zeilen)
    fehlen = []
    for kennung, name, muster in PFLICHTSEITEN:
        if not re.search(rf"""Route::(?:get|view|inertia|redirect|permanentRedirect)\(\s*['"]/?(?:{muster})(?:['"/.{{]|$)""",
                         text, re.I):
            fehlen.append((kennung, name))
    return fehlen


def check_pflichtseiten(cfg: dict, files) -> list[dict]:
    """Hinweis (#211, A6): Modul mit eigener Oberfläche ohne Pflichtseite nach MV8. Nur im Profil «eduksx-modul», nur
    Seiten mit Route (W1–W8); Links in der Fusszeile (W9–W13) prüft das Review. Nie «nicht bestanden»: die Pfade sind
    nur empfohlen. Abweichung mit Begründung: [konformitaet] abweichungen { pflichtseiten = "…" } für alle bzw.
    { pflichtseite_w4 = "…" } für eine."""
    if profil(cfg) != "eduksx-modul":
        return []
    regel = "Pflichtseiten eines Moduls (MV8)"
    g = "Profil eduksx-modul"
    routen = [n for n in files.listdir("routes") if n.endswith(".php")]
    if "web.php" not in routen:
        return [_result(g, regel, NA, "ausgenommen: keine eigene Oberfläche (routes/web.php fehlt)")]
    grund = abweichungen(cfg)
    if grund.get("pflichtseiten"):
        return [_result(g, regel, NA, f"bewusst abweichend: {grund['pflichtseiten']}")]
    text = "\n".join(files.read(f"routes/{n}") or "" for n in routen)
    fehlen = [(k, n) for k, n in pflichtseiten_fehlen(text) if not grund.get(f"pflichtseite_{k}")]
    if fehlen:
        return [_result(g, regel, NA, "Hinweis: keine Seite gefunden für " + ", ".join(f"{k.upper()} {n}" for k, n in fehlen)
                        + " – EduKSX-Architektur docs/KONZEPT-MODULVORLAGE.md §4.7; anderer Pfad oder Ausnahme: "
                        "[konformitaet] abweichungen { pflichtseite_w4 = \"…\" }")]
    return [_result(g, regel, BESTANDEN, "W1–W8 als Seiten vorhanden")]


def check_lokal(cfg: dict, files) -> dict:
    """Hinweis (#246): Projekt mit Container, aber ohne den einheitlichen Einstieg docker/lokal.sh. Nie «nicht
    bestanden»: er dient nur dem eigenen Rechner. [lokal] aktiv = false: bewusst ohne lokalen Container (Bibliothek)."""
    regel = "Einheitlicher Einstieg für lokales Docker (docker/lokal.sh)"
    aktiv = cfg.get("lokal", {}).get("aktiv", "auto")
    if aktiv is False:
        return _result("Blueprint", regel, NA, "kein lokaler Container ([lokal] aktiv = false)")
    text = files.read("docker/lokal.sh")
    if text is None:
        wurzel = {*files.listdir("."), *(f"docker/{n}" for n in files.listdir("docker"))}
        container = any(re.fullmatch(r"(docker/)?(Dockerfile|(docker-)?compose[\w.-]*\.ya?ml)", n) for n in wurzel)
        if aktiv is not True and not container:
            return _result("Blueprint", regel, NA, "kein Dockerfile und keine Compose-Datei gefunden")
        return _result("Blueprint", regel, NA, "Hinweis: docker/lokal.sh fehlt – [lokal] in .github/blueprint.toml ausfüllen "
                       "und apply.py ausführen; ohne lokalen Container aktiv = false (docs/GITHUB-ABLAUF.md §6)")
    fehlt = [o for o in ("--ohne-pull", "--nur-bauen") if o not in text]
    if "Bereit: " not in text:
        fehlt.append("letzte Zeile «Bereit: …»")
    if fehlt:
        return _result("Blueprint", regel, NA, "Hinweis: docker/lokal.sh erfüllt den Vertrag nicht, es fehlt: "
                       + ", ".join(fehlt) + " (docs/GITHUB-ABLAUF.md §6)")
    return _result("Blueprint", regel, BESTANDEN, "docker/lokal.sh")


def check_blueprint(cfg: dict | None, files, public: bool, blueprint_version: str) -> list[dict]:
    g = "Blueprint"
    if cfg is None:
        return [_result(g, "Konfiguration .github/blueprint.toml", NICHT,
                        "fehlt – Blueprint anwenden (start.py, apply.py)")]
    out = [_result(g, "Start-Checkliste beantwortet", BESTANDEN if cfg.get("start", {}).get("erledigt") else NICHT,
                   "" if cfg.get("start", {}).get("erledigt") else "start.py --ziel … ausführen")]
    stand = (files.read(".github/blueprint/VERSION") or "").split()
    if not blueprint_version:
        out.append(_result(g, "Blueprint-Stand", NA if stand else NICHT,
                           f"Stand {' '.join(stand)} (Vergleich nur vom Blueprint aus)" if stand else ".github/blueprint/VERSION fehlt"))
    else:
        same = bool(stand) and aktuell(stand[0], blueprint_version)
        out.append(_result(g, "Blueprint-Stand", BESTANDEN if same else NICHT,
                           f"{stand[0] if stand else '–'} (aktuell {blueprint_version})" + ("" if same else " – apply.py --aktualisieren")))
    vorlage = vorlage_text()
    if not vorlage:
        out.append(_result(g, "Konfiguration ohne unbekannte Einstellungen", NA, "Vergleich nur vom Blueprint aus"))
    else:
        befunde = schema_befunde(cfg, vorlage)
        out.append(_result(g, "Konfiguration ohne unbekannte Einstellungen", NICHT if befunde else BESTANDEN,
                           ("; ".join(befunde[:4]) + (" …" if len(befunde) > 4 else "") + " – .github/blueprint.toml "
                            "korrigieren (Tippfehler werden sonst still ignoriert)") if befunde else ""))
    dateien = files.read(".github/blueprint/DATEIEN")
    if dateien is None:
        out.append(_result(g, "Blueprint-Dateien vollständig übernommen", NA if stand else NICHT,
                           "noch ohne .github/blueprint/DATEIEN – das nächste Update legt sie an" if stand else ""))
    else:                           # #139: Konflikte und nicht übernommene Workflows bleiben sichtbar
        offen = sorted(rel for rel, z in (_dateien(dateien)).items() if z == "offen")
        out.append(_result(g, "Blueprint-Dateien vollständig übernommen", NICHT if offen else BESTANDEN,
                           (f"teilweise aktualisiert, {len(offen)} offen: " + ", ".join(offen[:4]) + (", …" if len(offen) > 4 else "")
                            + " – zusammenführen und in [aktualisieren] eigene_dateien eintragen bzw. apply.py --aktualisieren "
                            "(--ueberschreiben)") if offen else ""))
    pflicht = list(cfg.get("repository", {}).get("pflicht_pruefungen", []))
    if pflicht:
        # nur Workflows mit einem Pflicht-Job zählen: paths-ignore anderswo blockiert keinen Merge (#111)
        ignore = [n for n in files.listdir(".github/workflows") if n.endswith((".yml", ".yaml"))
                  and re.search(r"(?m)^\s+paths-ignore\s*:", t := files.read(f".github/workflows/{n}") or "")
                  and mit_pflicht(t, pflicht)]
        out.append(_result(g, "Pflichtprüfungen ohne paths-ignore", NICHT if ignore else BESTANDEN,
                           ("paths-ignore in " + ", ".join(ignore) + " – fehlt der Lauf, blockiert die Pflichtprüfung den "
                            "Merge; Doku-Änderungen im Job überspringen (docs/GITHUB-ABLAUF.md §6, #63)") if ignore else ""))
    out.append(check_doku_plan(cfg, files, pflicht))
    out.append(check_timeout(files))
    out.append(check_ci_sparen(files))
    out.append(check_referenz(cfg, files, stand))
    out.append(check_lokal(cfg, files))
    pin = cfg.get("actions", {}).get("sha_pinning", "auto")
    needed = public if pin == "auto" else bool(pin)
    unpinned = []
    for name in files.listdir(".github/workflows"):
        if not name.endswith((".yml", ".yaml")):
            continue
        for action, ref in re.findall(r"uses:\s*([\w.-]+/[\w./-]+)@([\w.-]+)", files.read(f".github/workflows/{name}") or ""):
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                unpinned.append(f"{name}: {action}@{ref}")
    if not needed:
        out.append(_result(g, "Actions auf Commit-SHA gepinnt", NA if unpinned else BESTANDEN,
                           f"privat: keine Pflicht ({len(unpinned)} ungepinnt)" if unpinned else ""))
    else:
        out.append(_result(g, "Actions auf Commit-SHA gepinnt", NICHT if unpinned else BESTANDEN, "; ".join(unpinned[:5])))
    return out


def run_checks(files, repo: str, blueprint_version: str = "", use_github: bool = True) -> list[dict]:
    cfg = load_cfg(files)
    gh_ = GitHub(repo) if repo and use_github else None
    info = gh_.info() if gh_ else None
    public = public_of(cfg or {}, info)
    base = check_blueprint(cfg, files, public, blueprint_version)
    cfg = cfg or {}
    return (check_about(cfg, info, repo) + check_documents(cfg, files, public, info) + check_issues(cfg, files, gh_)
            + check_versioning(cfg, files) + check_releases(files, info, gh_) + check_environments(cfg, gh_) + check_schutz(cfg, gh_)
            + check_pages(cfg, info, gh_) + check_von_hand(cfg, repo, public) + check_handover(cfg, files)
            + [check_ki_workflows(files), check_werkzeuge(cfg, files)]
            + check_sitemap(cfg, files) + check_pflichtseiten(cfg, files) + base)


# --- Bericht -------------------------------------------------------------------------------------------------

def counts(results: list[dict]) -> dict[str, int]:
    out = {BESTANDEN: 0, NICHT: 0, NA: 0, OFFEN: 0}
    for r in results:
        out[r["status"]] += 1
    return out


def summary_line(results: list[dict]) -> str:
    c = counts(results)
    return f"{c[BESTANDEN]} bestanden, {c[NICHT]} nicht bestanden, {c[OFFEN]} nicht prüfbar, {c[NA]} nicht anwendbar"


def text_report(results: list[dict], repo: str) -> str:
    lines = [f"Konformität {repo or '(lokal)'}: {summary_line(results)}"]
    group = None
    for r in results:
        if r["gruppe"] != group:
            group = r["gruppe"]
            lines.append(f"\n{group}")
        lines.append(f"  {ICON[r['status']]} {r['regel']}" + (f" – {r['hinweis']}" if r["hinweis"] else ""))
    return "\n".join(lines)


def markdown_report(results: list[dict], repo: str) -> str:
    rows = "\n".join(f"| {r['gruppe']} | {r['regel']} | {ICON[r['status']]} {r['status']} | {r['hinweis'] or ''} |"
                     for r in results)
    todo = [r for r in results if r["status"] in (NICHT, OFFEN)]
    tasks = "\n".join(f"- [ ] {r['gruppe']}: {r['regel']}" + (f" – {r['hinweis']}" if r["hinweis"] else "") for r in todo)
    return (f"{MARK}\n## Konformität mit dem GitHub-Blueprint – {repo}\n\n{summary_line(results)}.\n\n"
            + (f"**Zu erledigen:**\n\n{tasks}\n\n" if tasks else "Alle Pflichtregeln erfüllt.\n\n")
            + "| Gruppe | Regel | Status | Hinweis |\n|---|---|---|---|\n" + rows + "\n\n"
            "Erneut prüfen: Actions → «Konformität prüfen» → Run workflow, bzw. im Blueprint "
            "`python3 .github/blueprint/apply.py --ziel ../projekt --pruefen`.\n")


# --- Seite «Repository-Einstellungen» für GitHub Pages (#169) ------------------------------------------------------

SEITE_DATEI = "einstellungen.html"


def _an(wert) -> str:
    if isinstance(wert, bool):
        return "an" if wert else "aus"
    if isinstance(wert, list):
        return ", ".join(str(x) for x in wert) if wert else "keine"
    return str(wert) if str(wert).strip() else "–"


def einstellungen_liste(cfg: dict, public: bool) -> list[dict]:
    """Wichtige Einstellungen: Vorgabe des Blueprints (für diese Sichtbarkeit) und Wert im Projekt. «abweichend»,
    wenn sie sich unterscheiden; Begründung aus den Begründungsfeldern bzw. [konformitaet] abweichungen."""
    import von_hand
    a = lambda wert, ja, nein: (ja if public else nein) if wert == "auto" else wert
    r, v, s = cfg.get("repository", {}), cfg.get("versionierung", {}), cfg.get("sicherheit", {})
    rd, ac, ds = cfg.get("release_dateien", {}), cfg.get("actions", {}), cfg.get("datenschutz", {})
    grund = abweichungen(cfg)
    art = cfg.get("projekt", {}).get("art", "web")
    zeilen: list[tuple] = [
        # (Bereich, Einstellung, Schlüssel, Vorgabe, Wert, Begründung)
        ("Repository", "Sichtbarkeit", "repository.sichtbarkeit", None, "öffentlich" if public else "privat", ""),
        ("Repository", "Pull Requests (Profil)", "repository.pr_profil", "team" if public else "solo",
         a(r.get("pr_profil", "auto"), "team", "solo"), ""),
        ("Repository", "Änderungen nur über Pull Request", "repository.pr_pflicht", public,
         a(r.get("pr_pflicht", "auto"), True, False), ""),
        ("Repository", "Lineare Historie", "repository.lineare_historie", public,
         a(r.get("lineare_historie", "auto"), True, False), ""),
        ("Schutz", "Branch- und Tag-Schutz (Rulesets)", "repository.branch_schutz", True, r.get("branch_schutz", True),
         str(r.get("branch_schutz_ohne", "")).strip()),
        ("Schutz", "Pflicht-Prüfungen vor dem Merge", "repository.pflicht_pruefungen", ["pruefungen"] if public else None,
         list(r.get("pflicht_pruefungen", [])), ""),
        ("Sicherheit", "Secret Scanning und Push-Schutz", "repository.secret_scanning", public,
         a(r.get("secret_scanning", "auto"), True, False), ""),
        ("Sicherheit", "Code Scanning (CodeQL)", "sicherheit.code_scanning", public,
         a(s.get("code_scanning", "auto"), True, False), ""),
        ("Sicherheit", "Dependabot-Warnungen", "sicherheit.dependabot_warnungen", True,
         s.get("dependabot_warnungen", True), ""),
        ("Sicherheit", "Dependabot-Sicherheitsupdates", "sicherheit.dependabot_sicherheitsupdates", True,
         s.get("dependabot_sicherheitsupdates", True), ""),
        ("Actions", "Nur Actions mit Commit-SHA", "actions.sha_pinning", public, a(ac.get("sha_pinning", "auto"), True, False), ""),
        ("Actions", "Erlaubte Actions", "actions.erlaubte_actions", "ausgewaehlt", ac.get("erlaubte_actions", "ausgewaehlt"), ""),
        ("Releases", "Prüfung vor dem Release", "versionierung.release_nach", "Prüfungen (z. B. pruefungen)",
         "eigener Workflow" if release.eigener_release(cfg) else (list(v.get("release_nach", [])) or "keine"),
         str(v.get("ohne_pruefung", "")).strip()),
        ("Releases", "Release-Workflow", "versionierung.release_workflow", "release.yml",
         release.eigener_release(cfg) or "release.yml", ""),
        ("Releases", "Release erst mit erledigtem Meilenstein", "versionierung.meilenstein_pflicht", True,
         v.get("meilenstein_pflicht", True), ""),
        ("Releases", "SBOM am Release", "release_dateien.sbom", True, rd.get("sbom", True), ""),
        ("Releases", "Prüfsummen am Release", "release_dateien.pruefsummen", True, rd.get("pruefsummen", True), ""),
    ]
    if art in ("web", "beides"):
        geplant = planned_environments(cfg)
        zeilen.append(("Betrieb", "Umgebungen DEV/TEST/PROD", "betrieb.umgebungen", UMGEBUNGEN, geplant or "keine", ""))
    if art in ("desktop", "beides"):
        zeilen.append(("Betrieb", "Kanäle", "betrieb.kanaele", KANAELE,
                       list(cfg.get("betrieb", {}).get("kanaele", KANAELE)), ""))
    zeilen += [
        ("Auftritt", "GitHub Pages", "pages.aktiv", "freiwillig" if release.vertraulich(cfg) else True,
         cfg.get("pages", {}).get("aktiv", True), ""),
        ("Auftritt", "Sponsor-Seite", "sponsoring", "keine (proprietär)" if release.proprietaer(cfg) else True,
         "keine (proprietär)" if release.proprietaer(cfg) else bool(settings_funding(cfg)), ""),
        ("Auftritt", "Lizenz", "projekt.lizenz", "Pflicht" if public else "empfohlen",
         cfg.get("projekt", {}).get("lizenz", "") or "keine", ""),
        ("Ablauf", "Verhaltenskodex", "projekt.verhaltenskodex", True, cfg.get("projekt", {}).get("verhaltenskodex", True), ""),
        ("Ablauf", "KI-Übergabe", "agenten.uebergabe", True, cfg.get("agenten", {}).get("uebergabe", True), ""),
        ("Ablauf", "Sammel-Meilensteine", "meilensteine.sammlungen", True, cfg.get("meilensteine", {}).get("sammlungen", True), ""),
        ("Automatik", "Konformität prüfen (monatlich)", "konformitaet.workflow", True,
         cfg.get("konformitaet", {}).get("workflow", True), ""),
        ("Automatik", "Einstellungen anwenden", "einstellungen.workflow", True,
         cfg.get("einstellungen", {}).get("workflow", True), ""),
        ("Automatik", "Blueprint aktualisieren", "aktualisieren.workflow", True,
         cfg.get("aktualisieren", {}).get("workflow", True), ""),
        ("Automatik", "Update-Kanal", "aktualisieren.kanal", "stabil", cfg.get("aktualisieren", {}).get("kanal", "stabil"), ""),
        ("Automatik", "Update-PR selbst mergen", "aktualisieren.auto_merge", True,
         cfg.get("aktualisieren", {}).get("auto_merge", True), ""),
        ("Automatik", "Selbst gepflegte Blueprint-Dateien", "aktualisieren.eigene_dateien", [],
         list(cfg.get("aktualisieren", {}).get("eigene_dateien", [])), ""),
    ]
    out = []
    for bereich, name, key, vorgabe, wert, begr in zeilen:
        frei = vorgabe is None or vorgabe == "freiwillig"
        abw = not frei and _an(vorgabe) != _an(wert) and not (vorgabe == "Prüfungen (z. B. pruefungen)" and wert != "keine")
        if key == "projekt.lizenz":
            abw = wert == "keine" and public
        if key == "repository.pflicht_pruefungen" and public:
            abw = not wert
        out.append({"bereich": bereich, "name": name, "schluessel": key,
                    "vorgabe": "frei wählbar" if vorgabe is None else _an(vorgabe), "wert": _an(wert),
                    "abweichend": abw, "begruendung": begr or grund.get(key, "")})
    for p in von_hand.liste(cfg, "", public, alle=True):
        if p["art"] != "erledigen" or p["id"] == "startseite":
            continue
        out.append({"bereich": "Von Hand", "name": p["titel"].split(" (")[0].split(": ", 1)[-1], "schluessel": p["id"],
                    "vorgabe": str(p["wert"]), "wert": "gesetzt" if p["erledigt"] else
                    ("bewusst nicht gesetzt" if grund.get(p["id"]) else "nicht bestätigt"),
                    "abweichend": not p["erledigt"], "begruendung": grund.get(p["id"], "")})
    return out


def settings_funding(cfg: dict) -> bool:
    """Mindestens ein Eintrag in [sponsoring] (settings.py gibt es im Projekt nicht)."""
    return any(str(v).strip() if not isinstance(v, list) else any(str(x).strip() for x in v)
               for v in cfg.get("sponsoring", {}).values())


def seite_html(results: list[dict], repo: str, cfg: dict, public: bool, stand: str = "", geprueft: str = "") -> str:
    """Statische Seite «Repository-Einstellungen» (ohne Skripte, ohne fremde Server): Abweichungen zuerst."""
    from html import escape as e
    name = cfg.get("projekt", {}).get("name") or (repo.split("/")[-1] if repo else "Projekt")
    zeilen = einstellungen_liste(cfg, public)
    offen = [r for r in results if r["status"] in (NICHT, OFFEN)]
    bewusst = [z for z in zeilen if z["abweichend"] and z["begruendung"]]
    bewusst_regeln = [r for r in results if r["status"] == NA and r["hinweis"].startswith("bewusst")]
    ohne_grund = [z for z in zeilen if z["abweichend"] and not z["begruendung"] and z["bereich"] != "Von Hand"]
    c = counts(results)

    def liste(items: list[str], leer: str) -> str:
        return "<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>" if items else f'<p class="ok">{leer}</p>'

    befunde = [f"<strong>{e(r['gruppe'])}: {e(r['regel'])}</strong> "
               + ('<span class="st nicht">' if r["status"] == NICHT else '<span class="st offen">')
               + f"{e(r['status'])}</span>" + (f"<br><small>{e(r['hinweis'])}</small>" if r["hinweis"] else "")
               for r in offen]
    ausn = [f"<strong>{e(z['bereich'])}: {e(z['name'])}</strong> – Vorgabe {e(z['vorgabe'])}, hier {e(z['wert'])}"
            f"<br><small>Begründung: {e(z['begruendung'])}</small>" for z in bewusst]
    ausn += [f"<strong>{e(r['gruppe'])}: {e(r['regel'])}</strong><br><small>{e(r['hinweis'])}</small>" for r in bewusst_regeln
             if not any(z["name"] in r["regel"] or r["regel"] in z["name"] for z in bewusst)]
    andere = [f"<strong>{e(z['bereich'])}: {e(z['name'])}</strong> – Vorgabe {e(z['vorgabe'])}, hier {e(z['wert'])}"
              f" <small>(<code>{e(z['schluessel'])}</code>)</small>" for z in ohne_grund]
    tab_e = "".join(('<tr class="abw">' if z["abweichend"] else "<tr>") + f"<td>{e(z['bereich'])}</td><td>{e(z['name'])}</td>"
                    f"<td>{e(z['vorgabe'])}</td><td>{e(z['wert'])}</td><td>{'Abweichung' if z['abweichend'] else 'wie Vorgabe'}"
                    f"{(' – ' + e(z['begruendung'])) if z['begruendung'] else ''}</td></tr>" for z in zeilen)
    tab_r = "".join(f"<tr><td>{e(r['gruppe'])}</td><td>{e(r['regel'])}</td><td>{ICON[r['status']]} {e(r['status'])}</td>"
                    f"<td>{e(r['hinweis'])}</td></tr>" for r in results)
    meta = " · ".join(x for x in (f"Blueprint {e(stand)}" if stand else "", f"geprüft {e(geprueft)}" if geprueft else "",
                                  "öffentlich" if public else "privat") if x)
    quelle = f'<a href="https://github.com/{e(repo)}">{e(repo)}</a>' if repo and public else e(name)
    return f"""<!doctype html>
<html lang="de-CH">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Repository-Einstellungen – {e(name)}</title>
<meta name="robots" content="noindex">
<!-- Erzeugt vom GitHub-Blueprint (konformitaet.py --seite, #169) bei jedem Deploy der Pages-Seite. Nicht von Hand
     bearbeiten: Ausnahmen mit Begründung gehören in .github/blueprint.toml ([konformitaet] abweichungen). -->
<style>
  :root {{ --bg: #f7f9fb; --fg: #13202b; --muted: #526170; --card: #fff; --line: #dde4ea; --brand: #0b3d63; --accent: #f2b705;
          --rot: #b42318; --gelb: #8a6100; --gruen: #1f7a3d; --abw: #fff6dd; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg: #0d1620; --fg: #e6edf3; --muted: #9fb0c0; --card: #14212e; --line: #22344a;
          --brand: #7cb8e8; --rot: #ff8a80; --gelb: #f2c94c; --gruen: #6fd08c; --abw: #2a2610; }} }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  a {{ color: var(--brand); }}
  header {{ background: #0b3d63; color: #fff; padding: 40px 16px 32px; }}
  header a {{ color: #fff; }}
  .wrap {{ max-width: 1000px; margin: 0 auto; padding: 0 16px; }}
  header .wrap {{ padding: 0; }}
  h1 {{ font-size: clamp(1.6rem, 5vw, 2.3rem); line-height: 1.15; margin: 0 0 10px; border-left: 8px solid var(--accent); padding-left: 16px; }}
  header p {{ color: #dbe7f0; margin: 0; }}
  main.wrap {{ padding-top: 28px; padding-bottom: 48px; }}
  .zahlen {{ display: flex; flex-wrap: wrap; gap: 10px; margin: 0 0 8px; padding: 0; list-style: none; }}
  .zahlen li {{ background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 8px 14px; }}
  .zahlen b {{ font-size: 1.3rem; margin-right: 6px; }}
  section {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 4px 20px 12px; margin: 18px 0; }}
  section ul {{ padding-left: 20px; }} section li {{ margin: 8px 0; }}
  small {{ color: var(--muted); }}
  .ok {{ color: var(--gruen); }}
  .st {{ font-size: .8rem; border-radius: 99px; padding: 1px 8px; border: 1px solid; margin-left: 4px; }}
  .st.nicht {{ color: var(--rot); }} .st.offen {{ color: var(--gelb); }}
  .tab {{ overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .92rem; }}
  th, td {{ text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid var(--line); }}
  tr.abw td {{ background: var(--abw); }}
  td:nth-child(5) {{ min-width: 9rem; }}
  footer {{ color: var(--muted); font-size: .9rem; padding: 24px 16px; border-top: 1px solid var(--line); }}
</style>
</head>
<body>
<header><div class="wrap">
  <h1>Repository-Einstellungen</h1>
  <p>{e(name)} – Einstellungen nach den Vorgaben des GitHub-Blueprints. {meta}</p>
</div></header>
<main class="wrap">
  <ul class="zahlen">
    <li><b>{c[BESTANDEN]}</b>erfüllt</li><li><b>{c[NICHT]}</b>nicht erfüllt</li><li><b>{c[OFFEN]}</b>nicht prüfbar</li>
    <li><b>{len(ausn)}</b>bewusste Ausnahmen</li>
  </ul>
  <section><h2>Offene Abweichungen</h2>
  {liste(befunde, "Keine – alle prüfbaren Pflichtregeln sind erfüllt.")}</section>
  <section><h2>Bewusste Ausnahmen</h2>
  <p><small>Vom Projekt so entschieden und begründet (in <code>.github/blueprint.toml</code>).</small></p>
  {liste(ausn, "Keine – das Projekt folgt den Vorgaben.")}</section>
  <section><h2>Weitere Abweichungen von der Vorgabe</h2>
  <p><small>Erlaubt, aber ohne Begründung. Begründen mit <code>[konformitaet] abweichungen = {{ "abschnitt.schluessel" = "…" }}</code>.</small></p>
  {liste(andere, "Keine.")}</section>
  <section><h2>Einstellungen im Überblick</h2><div class="tab"><table>
  <thead><tr><th>Bereich</th><th>Einstellung</th><th>Vorgabe Blueprint</th><th>Projekt</th><th>Bemerkung</th></tr></thead>
  <tbody>{tab_e}</tbody></table></div></section>
  <section><h2>Alle geprüften Regeln</h2><div class="tab"><table>
  <thead><tr><th>Gruppe</th><th>Regel</th><th>Status</th><th>Hinweis</th></tr></thead>
  <tbody>{tab_r}</tbody></table></div></section>
</main>
<footer><div class="wrap"><a href="./">Zur Projektseite</a> · Quelle: {quelle} · Vorgaben:
<a href="https://markuskeller8200.github.io/my-github-blueprint/">GitHub-Blueprint</a></div></footer>
</body>
</html>
"""


NEU_START, NEU_ENDE = "<!-- blueprint:neuerungen -->", "<!-- /blueprint:neuerungen -->"


def _inline(text: str) -> str:
    """Markdown einer CHANGELOG-Zeile als HTML: escapen, `Code`, **fett**; Links nur als Text."""
    t = html_modul.escape(re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", text), quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)


def _kurz(text: str, hoechstens: int = 220) -> str:
    """Ganze Sätze bis etwa 220 Zeichen, mindestens der erste."""
    saetze = re.split(r"(?<=[.!?]) (?=[A-ZÄÖÜ«])", text)
    out = saetze[0]
    for s in saetze[1:]:
        if len(out) + len(s) > hoechstens:
            break
        out += " " + s
    return out


def neuerungen_html(log: str, repo: str, public: bool, hoechstens: int = 5) -> str:
    """Neueste freigegebene Version mit Datum und wichtigsten Neuerungen aus dem CHANGELOG (#261): «In Kürze», sonst die
    ersten Punkte. Die Seite ist immer öffentlich: bei privaten Repositorys darum nur Version und Datum, ohne Link."""
    m = re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\](?:[^\n\d]*(\d{4})-(\d{2})-(\d{2}))?", log)
    if not m:
        return ""
    v = m.group(1)
    datum = f" vom {int(m.group(4))}.{int(m.group(3))}.{m.group(2)}" if m.group(2) else ""
    teile = ["  <h2>Aktuelle Version</h2>", f"  <p><strong>Version {v}</strong>{datum}</p>"]
    if public:
        text = release.release_text(release.notes(log, v))
        kurz = re.search(r"(?ms)^\*\*In Kürze:\*\*\s*(.+?)(?=\n\s*\n|\Z)", text)
        punkte = re.findall(r"(?m)^[-*] (.+)$", text)
        if kurz:
            teile.append(f"  <p>{_inline(' '.join(kurz.group(1).split()))}</p>")
        elif punkte:
            teile += ["  <ul>", *[f"    <li>{_inline(_kurz(p))}</li>" for p in punkte[:hoechstens]], "  </ul>"]
        if repo:
            teile.append(f'  <p><a href="https://github.com/{repo}/blob/HEAD/CHANGELOG.md">Alle Änderungen</a></p>')
    return "\n".join(teile) + "\n"


def startseite_nachfuehren(text: str, neu: str) -> str | None:
    """Startseite mit dem Block «Aktuelle Version» (#261): zwischen den Marken ersetzt, in der Projektseite aus dem Blueprint
    sonst vor «Links» eingefügt. None: eigene Seite ohne Marken, sie bleibt unverändert."""
    block = f"{NEU_START}\n{neu}{NEU_ENDE}"
    a, e = text.find(NEU_START), text.find(NEU_ENDE)
    if 0 <= a < e:
        return text[:a] + block + text[e + len(NEU_ENDE):]
    m = re.search(r"<h2>\s*Links\s*</h2>", text)
    if "Projektseite aus dem GitHub-Blueprint" in text and m:
        return text[:m.start()] + block + "\n  " + text[m.start():]
    return None


def startseite_schreiben(index: Path, cfg: dict, log: str, repo: str, public: bool) -> None:
    """(Workflow pages) index.html vor dem Veröffentlichen nachführen; die Datei im Repository bleibt, wie sie ist (#261)."""
    if not cfg.get("pages", {}).get("neuerungen", True) or release.vertraulich(cfg) or not index.is_file():
        return
    neu = neuerungen_html(log, repo, public)
    if not neu:
        print("Startseite: noch keine freigegebene Version im CHANGELOG")
        return
    text = startseite_nachfuehren(index.read_text(encoding="utf-8"), neu)
    if text is None:
        print(f"::notice title=Startseite::{index} ist eine eigene Seite ohne Marken – Version und Neuerungen nicht "
              f"eingesetzt. Dafür an der gewünschten Stelle {NEU_START}{NEU_ENDE} einfügen.")
        return
    index.write_text(text, encoding="utf-8")
    print(f"Startseite {index}: Version und Neuerungen eingesetzt")


def seite_schreiben(ziel: Path, files, repo: str, bp_version: str, use_github: bool = True) -> int:
    """(Workflow pages) Seite erzeugen; Fehler halten den Deploy nie auf. [pages] einstellungen = false: keine Seite."""
    cfg = load_cfg(files) or {}
    try:
        info = GitHub(repo).info() if repo and use_github else None
        public = bool(info) and not info.get("private", True)      # nicht lesbar: wie privat behandeln
        startseite_schreiben(ziel.parent / "index.html", cfg, files.read("CHANGELOG.md") or "", repo, public)
    except Exception as ex:                              # noqa: BLE001 – die Seite geht trotzdem online
        print(f"::warning title=Startseite::nicht nachgeführt ({ex})")
    if not cfg.get("pages", {}).get("einstellungen", True):
        print("::notice title=Einstellungen-Seite::[pages] einstellungen = false – keine Seite")
        return 0
    try:
        results = run_checks(files, repo, bp_version, use_github)
        info = GitHub(repo).info() if repo and use_github else None
        stand = ((files.read(".github/blueprint/VERSION") or "").split() or [""])[0]
        geprueft = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        ziel.parent.mkdir(parents=True, exist_ok=True)
        ziel.write_text(seite_html(results, repo, cfg, public_of(cfg, info), stand, geprueft), encoding="utf-8")
        print(f"Seite {ziel} geschrieben ({summary_line(results)})")
    except Exception as ex:                              # noqa: BLE001 – die Projektseite geht trotzdem online
        print(f"::warning title=Einstellungen-Seite::nicht erzeugt ({ex})")
    return 0


def publish_issue(repo: str, results: list[dict], label: str) -> None:
    """Ein Issue mit den Abweichungen anlegen bzw. aktualisieren; ohne Abweichungen schliessen."""
    failing = counts(results)[NICHT] > 0
    body = markdown_report(results, repo)
    try:
        issues = gh(f"repos/{repo}/issues?state=open&per_page=100&labels={urllib.parse.quote(label)}") or []
    except RuntimeError as e:
        print(f"::warning title=Konformität::Issues nicht lesbar ({e})")
        return
    cur = next((i for i in issues if MARK in (i.get("body") or "")), None)
    try:
        if cur and not failing:
            gh(f"repos/{repo}/issues/{cur['number']}", "-X", "PATCH", "-f", f"body={body}", "-f", "state=closed",
               "-f", "state_reason=completed")
            print(f"Issue #{cur['number']} geschlossen – alle Pflichtregeln erfüllt.")
        elif cur:
            if (cur.get("body") or "") != body:
                gh(f"repos/{repo}/issues/{cur['number']}", "-X", "PATCH", "-f", f"body={body}")
                gh(f"repos/{repo}/issues/{cur['number']}/comments", "-X", "POST", "-f", "body=Neue Prüfung – Liste oben aktualisiert.")
            print(f"Issue #{cur['number']} aktualisiert.")
        elif failing:
            new = gh(f"repos/{repo}/issues", "-X", "POST", "-f", f"title={TITLE}", "-f", f"body={body}",
                     "-f", f"labels[]={label}", "-f", "labels[]=triage")
            print(f"Issue #{new and new.get('number')} angelegt.")
    except RuntimeError as e:
        print(f"::warning title=Konformität::Issue nicht geschrieben ({e})")


def all_repos(owner: str) -> list[str]:
    return [r["full_name"] for r in all_repo_infos(owner)]


def all_repo_infos(owner: str) -> list[dict]:
    """Eigene, nicht archivierte Repositorys (keine Forks) von OWNER – zuerst als angemeldete:r Nutzer:in."""
    try:
        me = (gh("user") or {}).get("login", "")
    except RuntimeError:
        me = ""
    bases = (["user/repos?affiliation=owner"] if me.lower() == owner.lower() else []) + [f"users/{owner}/repos?type=owner",
                                                                                         f"orgs/{owner}/repos?type=all"]
    repos, last = None, ""
    for base in bases:
        try:
            repos, page = [], 1
            while True:
                batch = gh(f"{base}&per_page=100&page={page}") or []
                repos += batch
                if len(batch) < 100:
                    break
                page += 1
            break
        except RuntimeError as e:
            repos, last = None, str(e)
    if repos is None:
        raise RuntimeError(f"Repositorys von {owner} nicht lesbar: {last}")
    return sorted((r for r in repos if not r.get("archived") and not r.get("fork")
                   and r["owner"]["login"].lower() == owner.lower()), key=lambda r: r["full_name"])


# --- Meldung an den Blueprint (#109) ----------------------------------------------------------------------------

MELDE_EVENT = "projekt-gemeldet"
DEFAULT_BLUEPRINT = "MarkusKeller8200/my-github-blueprint"
ANLASS = {"push": "nach Änderung auf main", "schedule": "monatliche Prüfung", "workflow_dispatch": "von Hand gestartet"}


def melde_inhalt(repo: str, privat: bool, stand: str, results: list[dict], anlass: str) -> dict:
    """Inhalt der Meldung. Private Repositorys melden nur «privat», ohne Namen und Zahlen: der Blueprint ist
    öffentlich. Der Blueprint übernimmt nichts ungeprüft, er prüft nach der Meldung selbst (Übersicht)."""
    if privat:
        return {"privat": True}
    z = counts(results)
    return {"privat": False, "repo": repo, "stand": stand, "bestanden": z[BESTANDEN], "nicht": z[NICHT],
            "anlass": anlass}


def melden(blueprint: str, inhalt: dict, token: str) -> bool:
    """Meldung als repository_dispatch «projekt-gemeldet» an den Blueprint (Token braucht dort «Contents: Read and
    write», so verlangt es GitHub). Fehler → Hinweis, nie ein roter Lauf."""
    if not token:
        print("::notice title=Meldung an den Blueprint::Secret BLUEPRINT_MELDE_TOKEN bzw. BLUEPRINT_ADMIN_TOKEN fehlt – "
              "nicht gemeldet; die Seite «Projekte» zeigt das Ergebnis nach der nächsten zentralen Prüfung.")
        return False
    daten = json.dumps({"event_type": MELDE_EVENT, "client_payload": inhalt})
    r = subprocess.run(["gh", "api", f"repos/{blueprint}/dispatches", "-X", "POST", "--input", "-"], input=daten,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "GH_TOKEN": token})
    if r.returncode != 0:
        print(f"::notice title=Meldung an den Blueprint::nicht gemeldet ({(r.stderr or r.stdout).strip()[:160]}). "
              f"Das Token braucht Zugriff auf {blueprint} mit «Contents: Read and write».")
        return False
    print(f"An {blueprint} gemeldet – die Seite «Projekte» wird in einigen Minuten nachgeführt.")
    return True


def letzte_meldung(repo: str) -> dict | None:
    """Letzter Lauf von «Konformität prüfen» im Projekt (auch noch laufend): so meldet ein Projekt seinen Stand (#109)."""
    try:
        runs = (gh(f"repos/{repo}/actions/workflows/konformitaet.yml/runs?per_page=1") or {}).get("workflow_runs") or []
    except RuntimeError:
        return None
    if not runs:
        return None
    run = runs[0]
    zeit = (run.get("created_at") or "").replace("T", " ").rstrip("Z")[:16]
    nachricht = ((run.get("head_commit") or {}).get("message") or "").splitlines()[:1]
    if run.get("event") == "push" and nachricht and re.match(r"Blueprint \S+ übernehmen", nachricht[0]):
        anlass = "Blueprint-Stand übernommen"
    else:
        anlass = ANLASS.get(run.get("event", ""), run.get("event", ""))
    return {"zeit": f"{zeit} UTC" if zeit else "", "anlass": anlass}


# --- Betrieb: gescheiterte Meldungen, ausbleibende Updates, Ablauf der Tokens (#265–#267) ----------------------------

TOKEN_WARNTAGE = 60            # «Konformität prüfen» läuft monatlich: so warnt mindestens ein Lauf rechtzeitig
UNGUELTIG = "ungültig"
SCHRITT_MELDUNG = "Meldung an den Blueprint gescheitert"      # Namen wie in konformitaet.yml: Ein ausgeführter
SCHRITT_TOKEN = "Token bald ersetzen – "                      # Schritt ist der Befund, sonst ist er übersprungen


def token_ablauf(token: str, repo: str) -> str:
    """Ablaufdatum JJJJ-MM-TT eines Tokens aus der Antwort von GitHub, «ungültig» (abgelaufen oder gelöscht) oder leer
    (ohne Ablauf bzw. nicht feststellbar). Der Wert des Tokens wird nie ausgegeben."""
    if not token:
        return ""
    r = subprocess.run(["gh", "api", "-i", f"repos/{repo}"], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "GH_TOKEN": token})
    kopf = re.split(r"\r?\n\r?\n", r.stdout or "", maxsplit=1)[0]
    if re.match(r"HTTP/\S+ 401\b", kopf) or (r.returncode != 0 and "HTTP 401" in (r.stderr or "")):
        return UNGUELTIG
    m = re.search(r"(?im)^github-authentication-token-expiration:\s*(\d{4}-\d{2}-\d{2})", kopf)
    return m.group(1) if m else ""


def token_faellig(ablauf: str, heute: datetime.date | None = None) -> bool:
    """Läuft das Token in den nächsten 60 Tagen ab oder gilt es schon nicht mehr?"""
    if not ablauf or ablauf == UNGUELTIG:
        return bool(ablauf)
    heute = heute or datetime.datetime.now(datetime.timezone.utc).date()
    return (datetime.date.fromisoformat(ablauf) - heute).days <= TOKEN_WARNTAGE


def ablauf_text(name: str, ablauf: str) -> str:
    if ablauf == UNGUELTIG:
        return f"{name}: gilt nicht mehr"
    return f"{name}: " + (f"läuft am {ablauf} ab" if ablauf else "ohne Ablauf bzw. Ablauf nicht lesbar")


def tokens_pruefen(repo: str, blueprint: str) -> list[str]:
    """Namen der Secrets, die bald ablaufen oder nicht mehr gelten; das Datum steht im Protokoll des Laufs."""
    admin, melde = os.environ.get("BLUEPRINT_ADMIN_TOKEN", ""), os.environ.get("BLUEPRINT_MELDE_TOKEN", "")
    faellig = []
    for name, token, ziel in (("BLUEPRINT_MELDE_TOKEN", melde if melde != admin else "", blueprint),
                              ("BLUEPRINT_ADMIN_TOKEN", admin, repo)):
        ablauf = token_ablauf(token, ziel)
        if token:
            print(ablauf_text(name, ablauf))
        if token_faellig(ablauf):
            faellig.append(name)
    return faellig


def ausgabe_schreiben(**werte: str) -> None:
    """Ergebnisse für spätere Schritte des Workflows (GITHUB_OUTPUT)."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={w}\n" for k, w in werte.items())


def letzter_lauf(repo: str, workflow: str) -> dict | None:
    """Letzter Lauf eines Workflows; {} ohne Lauf; None, wenn es den Workflow nicht gibt. Andere Fehler: RuntimeError."""
    try:
        runs = (gh(f"repos/{repo}/actions/workflows/{workflow}/runs?per_page=1") or {}).get("workflow_runs") or []
    except RuntimeError as e:
        if "HTTP 404" in str(e):
            return None
        raise
    return runs[0] if runs else {}


GESCHEITERT = {"failure", "timed_out", "startup_failure"}


def melde_hinweise(repo: str) -> list[str]:
    """Kam die letzte Meldung des Projekts an (#265), und laufen seine Tokens bald ab (#267)? Abgelesen an den Schritten
    des letzten Laufs von «Konformität prüfen»; Projekte vor 0.18.0 haben diese Schritte noch nicht."""
    lauf = letzter_lauf(repo, "konformitaet.yml")
    if not lauf or lauf.get("status") != "completed":
        return []
    tag = (lauf.get("created_at") or "")[:10]
    if lauf.get("conclusion") in GESCHEITERT:
        return [f"«Konformität prüfen» ist am {tag} gescheitert"]
    jobs = (gh(f"repos/{repo}/actions/runs/{lauf['id']}/jobs?per_page=100") or {}).get("jobs") or []
    namen = [s.get("name") or "" for j in jobs for s in j.get("steps") or [] if s.get("conclusion") == "success"]
    return ([f"Meldung an den Blueprint ist am {tag} gescheitert"] if SCHRITT_MELDUNG in namen else []) \
        + [f"{n[len(SCHRITT_TOKEN):]} läuft bald ab oder gilt nicht mehr (Lauf vom {tag})"
           for n in namen if n.startswith(SCHRITT_TOKEN)]


def update_hinweis(repo: str, cfg: dict, stand: str, bp_version: str, seit: str, heute: datetime.date | None = None) -> str:
    """Warum bekommt ein Projekt mit älterem Stand keinen Update-PR (#266)? Leer, wenn einer offen ist, der nächste Lauf
    nach der Veröffentlichung (seit) noch aussteht oder [aktualisieren] workflow = false gesetzt ist."""
    if not bp_version or aktuell(stand, bp_version) or cfg.get("aktualisieren", {}).get("workflow", True) is False:
        return ""
    prs = gh(f"repos/{repo}/pulls?state=open&sort=created&direction=desc&per_page=100") or []
    if any(((p.get("head") or {}).get("ref") or "").startswith("blueprint/") for p in prs):
        return ""
    lauf = letzter_lauf(repo, "blueprint-aktualisieren.yml")
    if lauf is None:
        return "Workflow «Blueprint aktualisieren» fehlt"
    if not lauf:
        return "«Blueprint aktualisieren» ist noch nie gelaufen"
    tag = (lauf.get("created_at") or "")[:10]
    if lauf.get("conclusion") in GESCHEITERT:
        return f"«Blueprint aktualisieren» ist am {tag} gescheitert, kein Update-PR"
    heute = heute or datetime.datetime.now(datetime.timezone.utc).date()
    if tag and (heute - datetime.date.fromisoformat(tag)).days > 10:          # läuft sonst jeden Montag
        return f"«Blueprint aktualisieren» läuft nicht mehr (zuletzt am {tag})"
    if lauf.get("status") == "completed" and seit and tag > seit:
        return f"kein Update-PR offen, obwohl «Blueprint aktualisieren» am {tag} lief"
    return ""


def betrieb_hinweise(repo: str, cfg: dict, stand: str, bp_version: str, seit: str) -> list[str]:
    """Hinweise zu Update, Meldung und Tokens; was sich nicht lesen lässt, ergibt keinen Hinweis."""
    out: list[str] = []
    for pruefen in (lambda: [update_hinweis(repo, cfg, stand, bp_version, seit)], lambda: melde_hinweise(repo)):
        try:
            out += [h for h in pruefen() if h]
        except RuntimeError as e:
            print(f"Hinweise zu einem Projekt nicht lesbar ({str(e)[-40:]})", file=sys.stderr)
    return out


def release_datum(version: str) -> str:
    """Datum einer Version aus dem CHANGELOG des Blueprints (JJJJ-MM-TT), sonst leer."""
    log = ROOT / "CHANGELOG.md"
    m = re.search(rf"(?m)^## \[{re.escape(version)}\]\D*(\d{{4}}-\d{{2}}-\d{{2}})",
                  log.read_text(encoding="utf-8")) if version and log.exists() else None
    return m.group(1) if m else ""


PR_ALT_TAGE = 14


def prs_offen(repo: str, jetzt: datetime.datetime | None = None) -> dict | None:
    """Offene Pull Requests und davon länger als 14 Tage offene (#262); None, wenn nicht lesbar (dem Token fehlt bei
    privaten Repositorys «Pull requests: Read»). Ab 100 offenen zählt die Abfrage nur die ältesten 100."""
    try:
        prs = gh(f"repos/{repo}/pulls?state=open&sort=created&direction=asc&per_page=100") or []
    except RuntimeError:
        return None
    grenze = (jetzt or datetime.datetime.now(datetime.timezone.utc)) - datetime.timedelta(days=PR_ALT_TAGE)
    zeit = lambda p: datetime.datetime.fromisoformat(p["created_at"].replace("Z", "+00:00"))
    return {"offen": len(prs), "alt": sum(1 for p in prs if zeit(p) < grenze)}


def prs_text(prs: dict | None) -> str:
    return f"{prs['alt']} von {prs['offen']}" if prs else "–"


# --- Übersicht über alle Projekte (#53) ------------------------------------------------------------------------

UEBERSICHT_MARK = "<!-- blueprint:uebersicht -->"
UEBERSICHT_TITEL = "Projekte: Übersicht"
UEBERSICHT_LABEL = "uebersicht"
DATEN_MARK = "<!-- blueprint:uebersicht-daten "      # maschinenlesbar für die Webseite (#101)
SEITE_PROJEKTE = "https://markuskeller8200.github.io/my-github-blueprint/projekte.html"


def uebersicht(owner: str, bp_version: str) -> list[dict]:
    """Je eigenem Repository: Sichtbarkeit, Blueprint-Stand, Zahlen und nicht bestandene Regeln."""
    rows, seit = [], release_datum(bp_version)
    for info in all_repo_infos(owner):
        repo = info["full_name"]
        files = RemoteFiles(repo)
        if files.read_streng(".github/blueprint-repo.toml") is not None:
            continue                                   # der Blueprint selbst ist eine Vorlage, kein Projekt
        stand = (files.read_streng(".github/blueprint/VERSION") or "").split()
        if files.read_streng(".github/blueprint.toml") is None and not stand:
            rows.append({"repo": repo, "privat": bool(info.get("private")), "stand": "", "eingerichtet": False,
                         "zahlen": {BESTANDEN: 0, NICHT: 0, NA: 0, OFFEN: 0}, "offen": []})
            continue                                   # nie mit dem Blueprint eingerichtet: nur auflisten
        res = run_checks(files, repo, bp_version)
        rows.append({"repo": repo, "privat": bool(info.get("private")), "stand": stand[0] if stand else "",
                     "eingerichtet": True, "zahlen": counts(res), "offen": [r["regel"] for r in res if r["status"] == NICHT],
                     "gemeldet": letzte_meldung(repo), "prs": prs_offen(repo),
                     "hinweise": betrieb_hinweise(repo, load_cfg(files) or {}, stand[0] if stand else "", bp_version, seit)})
    limit_pruefen()
    return rows


def limit_pruefen() -> None:
    """Nach der Übersicht: ist das API-Kontingent erschöpft, sind spätere Prüfungen unvollständig (Regeln «nicht
    prüfbar») – Ergebnis verwerfen statt veröffentlichen (#115). Die Abfrage selbst zählt nicht gegen das Limit."""
    try:
        core = ((gh("rate_limit") or {}).get("resources") or {}).get("core") or {}
    except RuntimeError:
        return
    if core.get("limit") and core.get("remaining", 1) <= 0:
        zeit = datetime.datetime.fromtimestamp(int(core.get("reset") or 0), datetime.timezone.utc).strftime("%H:%M UTC")
        raise RuntimeError(f"API-Limit erschöpft (wieder frei ab {zeit}) – Ergebnis unvollständig")


def uebersicht_daten(rows: list[dict], bp_version: str, private: str = "zeigen", geprueft: str = "",
                     lese_ablauf: str = "") -> dict:
    """Übersicht als Daten (für die Webseite, #101); mit private = «anzahl» ohne Namen und Befunde privater Repos."""
    projekte = [r for r in rows if r.get("eingerichtet", True)]
    ohne = [r for r in rows if not r.get("eingerichtet", True)]
    zeigen = lambda r: private == "zeigen" or not r["privat"]
    versteckt = [r for r in projekte if not zeigen(r)]
    return {
        "blueprint": bp_version, "vorab": vorabversion() if bp_version else "", "geprueft": geprueft,
        "projekte": [{"repo": r["repo"], "privat": r["privat"], "stand": r["stand"], "bestanden": r["zahlen"][BESTANDEN],
                      "nicht": r["zahlen"][NICHT], "offen": r["offen"], "gemeldet": r.get("gemeldet"), "prs": r.get("prs"),
                      "hinweise": r.get("hinweise") or []}
                     for r in projekte if zeigen(r)],
        "privat": {"anzahl": len(versteckt), "offen": sum(1 for r in versteckt if r["zahlen"][NICHT]),
                   "alt": sum(1 for r in versteckt if bp_version and not aktuell(r["stand"], bp_version)),
                   "prs_alt": sum((r.get("prs") or {}).get("alt", 0) for r in versteckt),
                   "hinweise": sum(1 for r in versteckt if r.get("hinweise"))},
        "lese_ablauf": lese_ablauf,
        "ohne": {"namen": [r["repo"] for r in ohne if zeigen(r)], "privat": sum(1 for r in ohne if not zeigen(r))},
    }


def daten_kommentar(daten: dict) -> str:
    """Daten als unsichtbarer HTML-Kommentar im Issue; «>» escapt, damit der Kommentar nicht vorzeitig endet."""
    return DATEN_MARK + json.dumps(daten, ensure_ascii=False, separators=(",", ":")).replace(">", "\\u003e") + " -->"


def uebersicht_markdown(rows: list[dict], bp_version: str, private: str = "zeigen", geprueft: str = "",
                        lese_ablauf: str = "") -> str:
    """private = «zeigen» (alles) oder «anzahl» (private Repositorys nur gezählt – für öffentliche Ausgaben)."""
    alle = rows
    ohne = [r for r in rows if not r.get("eingerichtet", True)]
    rows = [r for r in rows if r.get("eingerichtet", True)]
    sichtbar = [r for r in rows if private == "zeigen" or not r["privat"]]
    versteckt = [r for r in rows if r not in sichtbar]

    def kurz(regeln: list[str], n: int = 300) -> str:
        text = ", ".join(regeln)
        return text if len(text) <= n else text[:n].rsplit(", ", 1)[0] + ", …"

    def meldung(r: dict) -> str:
        g = r.get("gemeldet") or {}
        return f"{g.get('zeit', '')} ({g['anlass']})".strip() if g.get("anlass") else (g.get("zeit") or "–")

    tab = "\n".join(
        f"| {r['repo']}{' 🔒' if r['privat'] else ''} | {r['stand'] or '–'}"
        f"{'' if not bp_version or aktuell(r['stand'], bp_version) else ' ⚠'} | {r['zahlen'][BESTANDEN]} | {r['zahlen'][NICHT]} | "
        f"{kurz(r['offen']) or '–'} | {prs_text(r.get('prs'))} | {meldung(r)} |" for r in sichtbar)
    teile = [UEBERSICHT_MARK, "## Projekte: Blueprint-Stand und Konformität", "",
             f"Aktueller Blueprint: **{bp_version or '?'}** · {len(rows)} Projekte, davon "
             f"{sum(1 for r in rows if r['zahlen'][NICHT])} mit offenen Pflichtregeln und "
             f"{sum(1 for r in rows if bp_version and not aktuell(r['stand'], bp_version))} nicht auf dem aktuellen Stand.", ""]
    if sichtbar:
        teile += [f"| Repository | Stand | bestanden | nicht bestanden | offene Regeln | PRs über {PR_ALT_TAGE} Tage | letzte Meldung |",
                  "|---|---|---|---|---|---|---|", tab, ""]
    zu_tun = [f"- {r['repo']}: {h}" for r in sichtbar for h in r.get("hinweise") or []]
    if lese_ablauf:
        zu_tun.insert(0, f"- my-github-blueprint: BLUEPRINT_LESE_TOKEN läuft am {lese_ablauf} ab")
    if zu_tun:
        teile += ["### Updates, Meldungen und Tokens", "", *zu_tun, ""]
    if versteckt:
        offen = sum(1 for r in versteckt if r["zahlen"][NICHT])
        alt = sum(1 for r in versteckt if bp_version and not aktuell(r["stand"], bp_version))
        prs_alt = sum((r.get("prs") or {}).get("alt", 0) for r in versteckt)
        hinweise = sum(1 for r in versteckt if r.get("hinweise"))
        teile += [f"Dazu {len(versteckt)} private Repositorys ({offen} mit offenen Pflichtregeln, {alt} nicht aktuell"
                  + (f", {prs_alt} Pull Requests länger als {PR_ALT_TAGE} Tage offen" if prs_alt else "")
                  + (f", {hinweise} mit Hinweisen zu Updates, Meldung oder Tokens" if hinweise else "") + ") – "
                  "Namen und Befunde hier nicht öffentlich. Vollständig lokal: "
                  "`python3 .github/blueprint/konformitaet.py --alle OWNER`.", ""]
    if ohne:
        namen = [r["repo"] for r in ohne if private == "zeigen" or not r["privat"]]
        rest = len(ohne) - len(namen)
        teile += [f"Nicht mit dem Blueprint eingerichtet ({len(ohne)}): " + ", ".join(namen)
                  + (f"{', ' if namen else ''}{rest} private" if rest else "") + ".", ""]
    teile += ["Archivierte Repositorys und Forks sind nicht aufgeführt, der Blueprint selbst ist ausgenommen. "
              "Aktualisieren: `apply.py --ziel ../projekt --aktualisieren`."]
    if geprueft:
        teile += ["", f"Geprüft: {geprueft} · auch auf der Webseite: {SEITE_PROJEKTE}",
                  "", daten_kommentar(uebersicht_daten(alle, bp_version, private, geprueft, lese_ablauf))]
    return "\n".join(teile) + "\n"


def uebersicht_aus(body: str) -> dict | None:
    """Daten der Übersicht aus einem Issue-Text bzw. einer Datei; None, wenn keine lesbar sind."""
    m = re.search(re.escape(DATEN_MARK) + r"(.*?) -->", body or "", re.S)
    try:
        return json.loads(m.group(1)) if m else None
    except json.JSONDecodeError:
        return None


def uebersicht_geaendert(alt: str, neu: str) -> bool:
    """Haben sich die Daten der Übersicht geändert, abgesehen von der Prüfzeit (#133)? Ohne lesbare Daten: ja."""
    a, b = uebersicht_aus(alt), uebersicht_aus(neu)
    if a is None or b is None:
        return True
    ohne = lambda d: {k: v for k, v in d.items() if k != "geprueft"}
    return ohne(a) != ohne(b)


def hat_befunde(body: str) -> bool:
    """Besteht mindestens ein Projekt (auch privat gezählt) Pflichtregeln nicht, oder gibt es Hinweise zu Updates,
    Meldungen oder Tokens (#265–#267)? Aus den Daten im Text (#105)."""
    m = re.search(re.escape(DATEN_MARK) + r"(.*?) -->", body, re.S)
    if not m:
        return True                                    # ohne Daten lieber offen lassen
    try:
        d = json.loads(m.group(1))
    except json.JSONDecodeError:
        return True
    privat = d.get("privat") or {}
    return any(int(p.get("nicht", 0)) or p.get("hinweise") for p in d.get("projekte", [])) or bool(d.get("lese_ablauf")) \
        or int(privat.get("offen", 0)) + int(privat.get("hinweise", 0)) > 0


def publish_uebersicht(repo: str, body: str, label: str) -> None:
    """Issue «Projekte: Übersicht» im Blueprint: offen und aktualisiert, solange ein Projekt Pflichtregeln nicht
    besteht; ohne Befunde aktualisiert und geschlossen (#105). Die Webseite liest die Daten auch aus dem geschlossenen."""
    befunde = hat_befunde(body)
    try:
        gh(f"repos/{repo}/labels", "-X", "POST", "-f", f"name={label}", "-f", "color=0b3d63",
           "-f", "description=Übersicht über alle Projekte (Blueprint-Stand, Konformität)")
    except RuntimeError:
        pass                                           # gibt es schon
    try:
        issues = gh(f"repos/{repo}/issues?state=all&per_page=100&labels={urllib.parse.quote(label)}") or []
        alle = sorted((i for i in issues if UEBERSICHT_MARK in (i.get("body") or "") and not i.get("pull_request")),
                      key=lambda i: (i.get("state") != "open", -i["number"]))
        cur = alle[0] if alle else None
        if cur:
            args = ["-f", f"body={body}"]
            if befunde and cur.get("state") != "open":
                args += ["-f", "state=open"]
            elif not befunde and cur.get("state") == "open":
                args += ["-f", "state=closed", "-f", "state_reason=completed"]
            if (cur.get("body") or "") != body or len(args) > 2:
                gh(f"repos/{repo}/issues/{cur['number']}", "-X", "PATCH", *args)
            zustand = "offen – Befunde" if befunde else "geschlossen – alle Projekte in Ordnung"
            print(f"Issue #{cur['number']} aktualisiert ({zustand}).")
        elif befunde:
            new = gh(f"repos/{repo}/issues", "-X", "POST", "-f", f"title={UEBERSICHT_TITEL}", "-f", f"body={body}",
                     "-f", f"labels[]={label}")
            print(f"Issue #{new and new.get('number')} angelegt.")
        else:
            print("Alle Projekte in Ordnung – kein Issue nötig.")
    except RuntimeError as e:
        print(f"::warning title=Übersicht::Issue nicht geschrieben ({e})")


def vorabversion() -> str:
    """Aktuelle Vorabversion X.Y.Z-beta.N, wenn dieses Skript im Blueprint liegt und dort eine gilt (sonst leer)."""
    if (ROOT / ".github" / "blueprint-repo.toml").exists():
        version = ((HERE / "VERSION").read_text(encoding="utf-8").split() or [""])[0]
        return version if "-" in version else ""
    return ""


def aktuell(stand: str, bp_version: str) -> bool:
    """Gilt der Blueprint-Stand eines Projekts als aktuell? Der letzte finale Stand oder – für Testprojekte mit
    [aktualisieren] kanal = "beta" – die aktuelle Vorabversion (#138, REV-005)."""
    return bool(stand) and stand in {bp_version, vorabversion()} - {""}


def own_blueprint_version() -> str:
    """Version des Blueprints, wenn dieses Skript im Blueprint selbst liegt (sonst leer)."""
    if (ROOT / ".github" / "blueprint-repo.toml").exists():
        version = (HERE / "VERSION").read_text(encoding="utf-8").split()[0]
        if "-" in version:     # Vorabversion (#120): Projekte vergleichen sich mit dem letzten finalen Stand
            log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8") if (ROOT / "CHANGELOG.md").exists() else ""
            final = re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\]", log)
            return final.group(1) if final else version
        return version
    return ""


def detect_repo(root: Path) -> str:
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    r = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8")
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", r.stdout.strip())
    return m.group(1) if m else ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Konformitätsprüfung nach dem GitHub-Blueprint")
    ap.add_argument("--ziel", default="", help="Ordner eines geklonten Repositorys (Standard: dieses)")
    ap.add_argument("--repo", default="", help="owner/name (Standard: aus git remote); ohne --ziel nur über die API")
    ap.add_argument("--alle", default="", metavar="OWNER", help="alle eigenen Repositorys von OWNER prüfen")
    ap.add_argument("--ohne-github", action="store_true", help="nur Dateien prüfen")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--issue", action="store_true", help="Issue anlegen/aktualisieren/schliessen (Workflow)")
    ap.add_argument("--private", choices=["zeigen", "anzahl"], default="zeigen",
                    help="mit --alle: private Repositorys zeigen oder nur zählen")
    ap.add_argument("--uebersicht-issue", default="", metavar="DATEI",
                    help="Übersicht aus DATEI als Issue «Projekte: Übersicht» in diesem Repository (Workflow)")
    ap.add_argument("--datei", default="", help="mit --alle: Übersicht (Markdown) zusätzlich in diese Datei schreiben")
    ap.add_argument("--uebersicht-vergleich", nargs=2, metavar=("ALT", "NEU"),
                    help="(Workflow) «geaendert=ja|nein»: unterscheiden sich die Daten zweier Übersichten (#133)?")
    ap.add_argument("--melden", action="store_true",
                    help="(Workflow) Ergebnis an den Blueprint melden, Token aus BLUEPRINT_MELDE_TOKEN (#109)")
    ap.add_argument("--seite", default="", metavar="DATEI",
                    help="(Workflow pages) Seite «Repository-Einstellungen» als HTML schreiben (#169)")
    args = ap.parse_args(argv)
    bp_version = own_blueprint_version()

    if args.uebersicht_vergleich:
        alt, neu = (Path(x).read_text(encoding="utf-8") if Path(x).exists() else "" for x in args.uebersicht_vergleich)
        print(f"geaendert={'ja' if uebersicht_geaendert(alt, neu) else 'nein'}")
        return 0

    if args.uebersicht_issue:
        repo = args.repo or detect_repo(ROOT)
        publish_uebersicht(repo, Path(args.uebersicht_issue).read_text(encoding="utf-8"), UEBERSICHT_LABEL)
        return 0

    if args.alle:
        actions = bool(os.environ.get("GITHUB_ACTIONS"))
        ablauf = token_ablauf(os.environ.get("GH_TOKEN", ""), DEFAULT_BLUEPRINT) if actions else ""
        if ablauf == UNGUELTIG:                        # sonst bliebe die Übersicht unbemerkt stehen (#267)
            print("::error title=Projekte-Übersicht::BLUEPRINT_LESE_TOKEN gilt nicht mehr – Token erneuern und das Secret "
                  "ersetzen.")
            return 1
        if actions:
            print(ablauf_text("BLUEPRINT_LESE_TOKEN", ablauf), file=sys.stderr)
        try:
            rows = uebersicht(args.alle, bp_version)
        except RuntimeError as e:
            if os.environ.get("GITHUB_ACTIONS"):       # Issue und Seite bleiben, nächster Lauf holt es nach (#115)
                print(f"::warning title=Projekte-Übersicht::Abgebrochen, Übersicht bleibt unverändert: {e}")
                return 0
            print(f"✗ {e}", file=sys.stderr)
            return 2
        geprueft = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        body = uebersicht_markdown(rows, bp_version, args.private, geprueft, ablauf if token_faellig(ablauf) else "")
        print(body)
        if args.datei:
            Path(args.datei).write_text(body, encoding="utf-8")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(re.sub(r"\n*<!-- blueprint:uebersicht-daten .*-->", "", body.replace(UEBERSICHT_MARK, "")) + "\n")
        return 1 if any(r["zahlen"][NICHT] for r in rows) and not os.environ.get("GITHUB_ACTIONS") else 0

    if args.repo and not args.ziel:
        files, repo = RemoteFiles(args.repo), args.repo
        if files.read(".github/blueprint-repo.toml") is not None:
            print(f"{repo} ist der Blueprint selbst (Vorlage) – geprüft werden die Projekte.")
            return 0
    else:
        root = Path(args.ziel).resolve() if args.ziel else ROOT
        if (root / ".github" / "blueprint-repo.toml").exists():
            print("::notice title=Konformität::Das ist der Blueprint selbst – geprüft werden die Projekte "
                  "(--ziel, --repo oder --alle).")
            return 0
        files, repo = LocalFiles(root), args.repo or detect_repo(root)
    if args.seite:
        return seite_schreiben(Path(args.seite), files, repo, bp_version, not args.ohne_github)
    cfg = load_cfg(files) or {}
    if os.environ.get("GITHUB_ACTIONS") and not cfg.get("konformitaet", {}).get("workflow", True):
        print("::notice title=Konformität::[konformitaet] workflow = false – nichts zu tun")
        return 0
    results = run_checks(files, repo, bp_version, not args.ohne_github)
    print(markdown_report(results, repo) if args.markdown else text_report(results, repo))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(markdown_report(results, repo).replace(MARK, "") + "\n")
    if args.melden and repo and cfg.get("konformitaet", {}).get("melden", True):
        info = GitHub(repo).info() or {}
        stand = ((files.read(".github/blueprint/VERSION") or "").split() or [""])[0]
        anlass = ANLASS.get(os.environ.get("GITHUB_EVENT_NAME", ""), "")
        blueprint = cfg.get("einstellungen", {}).get("blueprint", "") or DEFAULT_BLUEPRINT
        ok = melden(blueprint, melde_inhalt(repo, info.get("private", True), stand, results, anlass),
                    os.environ.get("BLUEPRINT_MELDE_TOKEN", ""))
        ausgabe_schreiben(meldung="ok" if ok else "gescheitert", token=" ".join(tokens_pruefen(repo, blueprint)))
    if args.issue and repo:
        publish_issue(repo, results, cfg.get("konformitaet", {}).get("label", "blueprint"))
        return 0                                          # im Workflow meldet das Issue, nicht ein roter Lauf
    return 1 if counts(results)[NICHT] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
