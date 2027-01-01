#!/usr/bin/env python3
"""Repository-Einstellungen aus .github/blueprint.toml per Action setzen (GitHub-Blueprint, Workflow einstellungen.yml).

Holt den Blueprint im Stand aus .github/blueprint/VERSION («0.1.0 abc1234») und führt dessen
«apply.py --ziel . --nur-github» aus: Labels, Meilensteine und Repository-Einstellungen, keine Dateien.
Braucht in GH_TOKEN ein Token mit Admin-Rechten (Secret BLUEPRINT_ADMIN_TOKEN); ohne Token nur ein Hinweis.
PROBELAUF=1 zeigt nur an, was geändert würde. Nur Python-Standardbibliothek.

API-Limit (#237): Das Limit gilt für das Konto, nicht für das Repository. Ist es erreicht, wartet der Lauf bis zur
Freigabe, höchstens WARTEN_HOECHSTENS Sekunden; sonst endet er rot und nennt Grund, Zeitpunkt und das Nachholen.

Ohne geänderte Einstellungen (#237) fragt ein Lauf nach einem Push nichts bei GitHub ab: Der Workflow bewahrt den Stand
des letzten Laufs im Actions-Cache auf (STAND_DATEI). Von Hand gestartet, läuft er immer ganz.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BLUEPRINT = "MarkusKeller8200/my-github-blueprint"
ZUGANG_NAME = "BLUEPRINT_ADMIN_TOKEN"   # nur der Name für Hinweise, nie der Wert
ANFRAGEN_RESERVE = 100     # so viele Anfragen müssen übrig sein, sonst bliebe der Lauf auf halbem Weg stehen
WARTEN_HOECHSTENS = 300    # Sekunden insgesamt; der Job hat 10 Minuten, und Wartezeit kostet Actions-Minuten
WARTEN_KURZ = 60           # Sekunden bei «secondary rate limit» (zu viele Anfragen auf einmal, ohne Zeitpunkt)
LIMIT_TEXT = re.compile(r"API rate limit exceeded|secondary rate limit", re.IGNORECASE)


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def load_config() -> dict:
    path = ROOT / ".github" / "blueprint.toml"
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def blueprint_ref(text: str) -> tuple[str, str]:
    """Version und Commit aus .github/blueprint/VERSION; ohne Commit «main»."""
    parts = text.split()
    version = parts[0] if parts else ""
    commit = parts[1] if len(parts) > 1 and re.fullmatch(r"[0-9a-f]{7,40}", parts[1]) else ""
    return version, commit or "main"


def problems(cfg: dict) -> list[str]:
    """Gründe, warum der Lauf nicht starten darf (sonst entstünden Doppel)."""
    out = []
    if not cfg.get("start", {}).get("erledigt", False):
        out.append("Start-Checkliste noch nicht beantwortet ([start] erledigt = false) – zuerst lokal start.py/apply.py")
    # admin_issue = 0 hält den Lauf nicht mehr auf (#92): apply.py sucht ein bestehendes Admin-Issue, legt sonst eines
    # an und meldet die Nummer zum Eintragen – ein zweites entsteht nicht.
    return out


def stand_der_einstellungen(cfg: dict, blueprint: str, root: Path = ROOT) -> str:
    """Prüfsumme über alles, was apply.py --nur-github auswertet: Konfiguration ohne Kommentare, Blueprint-Stand und
    Workflows (CodeQL, SHA-Pinning). Ohne [konformitaet] und eigene_dateien – beide setzen nichts auf GitHub."""
    werte = {k: v for k, v in cfg.items() if k != "konformitaet"}
    if "aktualisieren" in werte:
        werte["aktualisieren"] = {k: v for k, v in werte["aktualisieren"].items() if k != "eigene_dateien"}
    summe = hashlib.sha256(json.dumps([blueprint, werte], sort_keys=True, default=str).encode("utf-8"))
    for p in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        summe.update(p.name.encode("utf-8") + b"\0" + p.read_bytes())
    return summe.hexdigest()


def vollstaendig(code: int, out: str) -> bool:
    """Hat apply.py wirklich alles gesetzt? Einzelne gescheiterte Schritte lassen den Exit-Code bei 0."""
    return code == 0 and ", 0 fehlgeschlagen," in out and "ohne Admin-Rechte" not in out


def stand_merken(datei: str, wert: str) -> None:
    """Stand für den nächsten Lauf ablegen; der Workflow speichert ihn nur mit der Ausgabe merken=1."""
    if not datei:
        return
    Path(datei).write_text(wert + "\n", encoding="utf-8")
    ausgabe = os.environ.get("GITHUB_OUTPUT")
    if ausgabe:
        with open(ausgabe, "a", encoding="utf-8") as fh:
            fh.write("merken=1\n")


def api_limit() -> tuple[int, int, int] | None:
    """(übrig, Limit, Freigabe als Unix-Zeit) des Kontos; die Abfrage zählt selbst nicht. None = nicht lesbar."""
    r = subprocess.run(["gh", "api", "rate_limit"], capture_output=True, text=True, encoding="utf-8")
    try:
        core = json.loads(r.stdout)["resources"]["core"]
        return int(core["remaining"]), int(core["limit"]), int(core["reset"])
    except (ValueError, KeyError, TypeError):
        return None


def uhrzeit(unix: int) -> str:
    try:
        return datetime.fromtimestamp(unix, ZoneInfo("Europe/Zurich")).strftime("%d.%m.%Y, %H:%M Uhr (Zürich)")
    except ZoneInfoNotFoundError:
        return datetime.fromtimestamp(unix, timezone.utc).strftime("%d.%m.%Y, %H:%M Uhr (UTC)")


def limit_meldung(stand: tuple[int, int, int] | None) -> str:
    """Grund, Zeitpunkt der Freigabe und wie sich der Lauf nachholen lässt."""
    if stand and stand[0] < ANFRAGEN_RESERVE:
        grund = (f"API-Limit von GitHub für das Konto des Tokens erreicht (noch {stand[0]} von {stand[1]} Anfragen). "
                 f"Freigabe: {uhrzeit(stand[2] + 60)}")    # auf die nächste volle Minute, nie zu früh
    else:
        grund = "GitHub bremst das Konto des Tokens vorübergehend (zu viele Anfragen). Freigabe: in einigen Minuten"
    return (f"{grund}. Die Einstellungen sind nicht oder nur teilweise gesetzt. Nachholen: danach Actions → «Einstellungen "
            "anwenden» → «Run workflow»; schon Gesetztes bleibt. Mehrere Projekte nacheinander nachholen.")


def mit_limit(ausfuehren, stand=api_limit, warten=time.sleep, jetzt=time.time) -> tuple[int, str, str]:
    """ausfuehren() → (Exit-Code, Ausgabe) unter Rücksicht auf das API-Limit: (Exit-Code, Ausgabe, Meldung).
    Höchstens zwei Versuche und WARTEN_HOECHSTENS Sekunden Wartezeit; apply.py setzt nur, was noch fehlt."""
    code, out, rest = 1, "", WARTEN_HOECHSTENS
    for versuch in (1, 2):
        s = stand()
        if s and s[0] < ANFRAGEN_RESERVE:
            pause = max(0, int(s[2] - jetzt())) + 5
        else:
            pause = WARTEN_KURZ if versuch == 2 else 0
        if pause > rest:
            return 1, out, limit_meldung(s)
        if pause:
            print(f"API-Limit: warte {pause} Sekunden bis zur Freigabe …", flush=True)
            warten(pause)
            rest -= pause
        code, out = ausfuehren()
        if not LIMIT_TEXT.search(out):
            return code, out, ""
    return 1, out, limit_meldung(stand())


def main() -> int:
    dry = bool(os.environ.get("PROBELAUF"))
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if (ROOT / ".github" / "blueprint-repo.toml").exists():
        print("Blueprint selbst – nichts zu tun.")
        return 0
    cfg = load_config()
    if not os.environ.get("GH_TOKEN"):
        msg = (f"Secret {ZUGANG_NAME} fehlt – Einstellungen nicht gesetzt. Das bestehende Token (gilt für mehrere "
               f"Repositorys) unter Settings → Secrets and variables → Actions als {ZUGANG_NAME} eintragen – kein neues "
               "erzeugen; neu nur, wenn keins existiert oder es abgelaufen ist (Fine-grained PAT, «Administration» und "
               "«Issues»: Read and write, ANLEITUNG-EINSTELLUNGEN.md). Danach den Workflow von Hand starten.")
        print(f"::warning title=Einstellungen anwenden::{msg}")
        summary(f"### Einstellungen anwenden\n\n⚠ {msg}")
        return 0
    blocked = problems(cfg)
    if blocked:
        for p in blocked:
            print(f"::error title=Einstellungen anwenden::{p}")
        summary("### Einstellungen anwenden\n\n" + "\n".join(f"- ✗ {p}" for p in blocked))
        return 1
    source = cfg.get("einstellungen", {}).get("blueprint", "") or DEFAULT_BLUEPRINT
    version_file = ROOT / ".github" / "blueprint" / "VERSION"
    version, ref = blueprint_ref(version_file.read_text(encoding="utf-8") if version_file.exists() else "")
    if ref == "main":
        print("::warning::.github/blueprint/VERSION nennt keinen Commit – verwende den aktuellen Blueprint (main)")
    stand = stand_der_einstellungen(cfg, f"{source}@{version}@{ref}")
    datei = "" if dry or ref == "main" else os.environ.get("STAND_DATEI", "")    # «main» bewegt sich: nie überspringen
    if datei and os.environ.get("GITHUB_EVENT_NAME") == "push" and Path(datei).is_file() \
            and Path(datei).read_text(encoding="utf-8").strip() == stand:
        msg = ("Keine Einstellung geändert seit dem letzten vollständigen Lauf – nichts abgefragt. Ganz prüfen: den "
               "Workflow von Hand starten.")
        print(msg)
        summary(f"### Einstellungen anwenden\n\n✓ {msg}")
        return 0
    stand_merken(datei, "unvollständig")            # gilt, falls dieser Lauf abbricht oder nur einen Teil setzt
    with tempfile.TemporaryDirectory() as tmp:
        bp = Path(tmp) / "blueprint"
        env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}   # Blueprint ist öffentlich: ohne Token klonen
        subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                        f"https://github.com/{source}.git", str(bp)], check=True, env=env)
        subprocess.run(["git", "-C", str(bp), "checkout", "--quiet", ref], check=True, env=env)
        cmd = [sys.executable, str(bp / ".github" / "blueprint" / "apply.py"), "--ziel", str(ROOT), "--nur-github"]
        if repo:
            cmd += ["--repo", repo]
        if dry:
            cmd.append("--probelauf")
        print(f"Blueprint {source} @ {ref} (Stand {version or '–'}){' – Probelauf' if dry else ''}")

        def ausfuehren() -> tuple[int, str]:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            text = (r.stdout + r.stderr).strip()
            print(text, flush=True)
            return r.returncode, text
        code, out, meldung = mit_limit(ausfuehren)
    title = "Einstellungen anwenden" + (" (Probelauf)" if dry else "")
    if not meldung and vollstaendig(code, out):
        stand_merken(datei, stand)
    if meldung:
        print(f"::error title=Einstellungen anwenden::{meldung}")
    summary(f"### {title}\n\n" + (f"✗ {meldung}\n\n" if meldung else "") + f"Blueprint `{source}` @ `{ref}`"
            + (f"\n\n```\n{out}\n```" if out else ""))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
