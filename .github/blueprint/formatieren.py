#!/usr/bin/env python3
"""Erzeugte Markdown- und JSON-Dateien so schreiben, wie Prettier bzw. Oxfmt sie ausgeben (#91).

    python3 .github/blueprint/formatieren.py DATEI.md …      Dateien im Projekt nachformatieren (nur Tabellen, Leerzeilen)

Projekte prüfen ihre Dateien oft mit «prettier --check», «vp check» o. ä. Dateien, die der Blueprint erzeugt oder
monatlich neu schreibt (docs/*.md, docs/third-party.json), sollen diese Prüfung bestehen. Nach dem Einsetzen der
Platzhalter stimmen die Spaltenbreiten der Tabellen nicht mehr; markdown() richtet sie wieder aus und fasst mehrere
Leerzeilen zusammen (ausserhalb von Code-Blöcken). Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

ZAUN = re.compile(r"^\s*(```|~~~)")
TRENNER = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def breite(text: str) -> int:
    """Anzeigebreite wie Prettier (getStringWidth): breite Zeichen und Emoji zählen doppelt, kombinierende nicht."""
    n = 0
    for z in text:
        if unicodedata.combining(z) or z in "‍️":
            continue
        n += 2 if unicodedata.east_asian_width(z) in ("W", "F") else 1
    return n


def _zellen(zeile: str) -> list[str]:
    s = zeile.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    zellen, aktuell, code = [], "", False
    i = 0
    while i < len(s):
        z = s[i]
        if z == "\\" and i + 1 < len(s):
            aktuell += s[i:i + 2]
            i += 2
            continue
        if z == "`":
            code = not code
        if z == "|" and not code:
            zellen.append(aktuell.strip())
            aktuell = ""
        else:
            aktuell += z
        i += 1
    zellen.append(aktuell.strip())
    return zellen


def _tabelle(zeilen: list[str]) -> list[str]:
    kopf, trenner, *rumpf = [_zellen(z) for z in zeilen]
    spalten = len(kopf)
    ausr = []
    for t in (trenner + [""] * spalten)[:spalten]:
        t = t.strip()
        ausr.append("c" if t.startswith(":") and t.endswith(":") else "r" if t.endswith(":") else
                    "l" if t.startswith(":") else "")
    reihen = [kopf] + [(r + [""] * spalten)[:spalten] for r in rumpf]
    w = [max(3, *(breite(r[i]) for r in reihen)) for i in range(spalten)]

    def zelle(text: str, i: int) -> str:
        luecke = w[i] - breite(text)
        if ausr[i] == "r":
            return " " * luecke + text
        if ausr[i] == "c":
            return " " * (luecke // 2) + text + " " * (luecke - luecke // 2)
        return text + " " * luecke

    def strich(i: int) -> str:
        a = ausr[i]
        if a == "c":
            return ":" + "-" * (w[i] - 2) + ":"
        if a == "r":
            return "-" * (w[i] - 1) + ":"
        if a == "l":
            return ":" + "-" * (w[i] - 1)
        return "-" * w[i]

    aus = ["| " + " | ".join(zelle(c, i) for i, c in enumerate(kopf)) + " |",
           "| " + " | ".join(strich(i) for i in range(spalten)) + " |"]
    aus += ["| " + " | ".join(zelle(c, i) for i, c in enumerate(r)) + " |" for r in reihen[1:]]
    return aus


def markdown(text: str) -> str:
    """Tabellen ausrichten, Leerzeilen zusammenfassen, Leerzeichen am Zeilenende (ausser Zeilenumbruch) und am Dateiende."""
    zeilen = text.split("\n")
    aus: list[str] = []
    im_code = False
    i = 0
    while i < len(zeilen):
        z = zeilen[i]
        if ZAUN.match(z):
            im_code = not im_code
            aus.append(z)
            i += 1
            continue
        if im_code:
            aus.append(z)
            i += 1
            continue
        if ("|" in z and i + 1 < len(zeilen) and TRENNER.match(zeilen[i + 1]) and "|" in zeilen[i + 1]
                and not z.startswith((" " * 4, "\t"))):
            j = i + 2
            while j < len(zeilen) and zeilen[j].strip() and "|" in zeilen[j]:
                j += 1
            einzug = re.match(r"\s*", z).group(0)
            aus += [einzug + t for t in _tabelle([x.strip() for x in zeilen[i:j]])]
            i = j
            continue
        if not z.strip():
            if aus and not aus[-1].strip():
                i += 1
                continue
            z = ""
        elif z.endswith(" ") and not z.endswith("  "):
            z = z.rstrip()
        aus.append(z)
        i += 1
    while aus and not aus[0].strip():
        aus.pop(0)
    return "\n".join(aus).rstrip() + "\n"


def json_text(daten, breite_max: int = 80) -> str:
    """JSON wie Prettier: 2 Leerzeichen, Objekte aufgeklappt (ausser leer), Listen auf einer Zeile, wenn sie passen."""
    def wert(v, einzug: int, vor: int) -> str:
        if isinstance(v, dict):
            if not v:
                return "{}"
            innen = " " * (einzug + 2)
            teile = [f"{innen}{json.dumps(k, ensure_ascii=False)}: "
                     + wert(x, einzug + 2, len(innen) + len(json.dumps(k, ensure_ascii=False)) + 2) for k, x in v.items()]
            return "{\n" + ",\n".join(teile) + "\n" + " " * einzug + "}"
        if isinstance(v, list):
            if not v:
                return "[]"
            if not any(isinstance(x, dict) for x in v):
                kurz = "[" + ", ".join(wert(x, einzug, 0) for x in v) + "]"
                if "\n" not in kurz and vor + len(kurz) + 1 <= breite_max:
                    return kurz
            innen = " " * (einzug + 2)
            return "[\n" + ",\n".join(innen + wert(x, einzug + 2, len(innen)) for x in v) + "\n" + " " * einzug + "]"
        return json.dumps(v, ensure_ascii=False)
    return wert(daten, 0, 0) + "\n"


def datei(pfad: str | Path, inhalt: str) -> str:
    """Inhalt passend zum Dateityp formatieren (nur .md; alles andere unverändert)."""
    return markdown(inhalt) if str(pfad).lower().endswith(".md") else inhalt


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    for name in argv:
        p = Path(name)
        alt = p.read_text(encoding="utf-8")
        neu = datei(p, alt)
        if neu != alt:
            p.write_text(neu, encoding="utf-8")
            print(f"formatiert: {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
