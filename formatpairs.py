"""Gleicher Titel in mehreren Formaten (#450, 5.1.0): MP3 für unterwegs, WAV/AIFF/FLAC für den Club.

- **Erkennen:** zwei Dateien gelten als Fassungen desselben Titels, wenn sie in verschiedenen Formaten vorliegen und
  dieselbe ISRC haben oder Künstler und Titel (ohne Gross/klein, Leerzeichen, Satzzeichen) gleich sind und die Länge
  höchstens `DUR_TOL` Sekunden abweicht. Zwei Dateien im selben Format sind keine „Fassungen“ (das sind Doppel – dafür
  gibt es die Duplikatprüfung).
- **Übertragen:** Felder einer Fassung auf eine andere kopieren (z. B. nach dem Taggen der MP3 auf die WAV). Felder, die
  an die Audiodaten bzw. an die Datei gebunden sind (Serato-/DJ-Analysen in GEOB, Wellenform, Beatgrid, Lautheit,
  Aufnahme-/Bearbeitungszeit …), werden nie übertragen; Felder, die das Ziel-Format nicht speichern kann (z. B. POPM in
  FLAC), zeigt die Vorschau als „geht verloren“. Es wird nie ein Feld im Ziel gelöscht, das Audio bleibt unverändert.
- Keine Formatwandlung (dafür: Umwandeln, `convert.py`).
"""
from __future__ import annotations

import copy
import re
import unicodedata

import audioformats

DUR_TOL = 3            # Sekunden
# An Audio bzw. Datei gebunden → nie übertragen (Präfixe von Schlüsseln)
BOUND = ("GEOB", "PRIV", "TLEN", "ETCO", "MCDI", "SEEK", "ASPI", "RVA2", "EQU2",
         "TXXX:TAGSTUDIO_ADDED", "TXXX:TAGSTUDIO_EDITED", "TXXX:TAGSTUDIO_BEATGRID", "TXXX:TAGSTUDIO_SYNC",
         "TXXX:TAGSTUDIO_FORMATCHECK", "TXXX:REPLAYGAIN_", "TXXX:replaygain_", "TXXX:LUFS_I", "TXXX:TRUE_PEAK",
         "TXXX:LOUDNESS_RANGE", "TXXX:CLIPPING", "TXXX:SERATO_", "TXXX:Serato", "TXXX:LEXICON_", "TXXX:ENCODER",
         "TENC", "TSSE")


def fmt_of(f) -> str:
    return audioformats.kind_of(getattr(f, "path", "")) or "mp3"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).casefold()
    s = re.sub(r"[\W_]+", " ", s)
    return " ".join(s.split())


def _dur(f) -> float:
    d = getattr(f, "duration", 0)
    d = d() if callable(d) else d
    try:
        return float(d or 0)
    except (TypeError, ValueError):
        return 0.0


def keys_of(f) -> tuple[str, tuple[str, str]]:
    """(ISRC, (Künstler, Titel)) normalisiert – leere Teile = nicht vergleichbar."""
    isrc = re.sub(r"[^0-9A-Z]", "", str(f.text("TSRC") or "").upper())
    return isrc, (_norm(f.text("TPE1")), _norm(f.text("TIT2")))


def same_title(a, b) -> bool:
    if fmt_of(a) == fmt_of(b):
        return False
    ia, ta = keys_of(a)
    ib, tb = keys_of(b)
    if ia and ib:
        return ia == ib
    if not (ta[0] and ta[1]) or ta != tb:
        return False
    da, db = _dur(a), _dur(b)
    return not (da and db) or abs(da - db) <= DUR_TOL


def groups(files) -> list[list[int]]:
    """Gruppen von Indizes (≥ 2 Formate), die denselben Titel in verschiedenen Formaten enthalten."""
    by_isrc, by_at = {}, {}
    for i, f in enumerate(files):
        isrc, at = keys_of(f)
        if isrc:
            by_isrc.setdefault(isrc, []).append(i)
        if at[0] and at[1]:
            by_at.setdefault(at, []).append(i)
    parent = list(range(len(files)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for bucket in list(by_isrc.values()) + list(by_at.values()):
        if len(bucket) < 2:
            continue
        for a_i, a in enumerate(bucket):
            for b in bucket[a_i + 1:]:
                if find(a) != find(b) and same_title(files[a], files[b]):
                    parent[find(b)] = find(a)
    out: dict[int, list[int]] = {}
    for i in range(len(files)):
        out.setdefault(find(i), []).append(i)
    return [g for g in out.values() if len(g) > 1 and len({fmt_of(files[i]) for i in g}) > 1]


def others(files) -> dict[int, list[int]]:
    """{Index: [Indizes der anderen Fassungen]} – für Hinweis und Filter im Tagger."""
    res = {}
    for g in groups(files):
        for i in g:
            res[i] = [j for j in g if j != i]
    return res


def is_bound(key: str) -> bool:
    return key.startswith(BOUND)


def writable(f) -> bool:
    return not getattr(f, "read_only", False)


def _dry_skipped(f) -> list[str]:
    """Welche Felder das Ziel-Format beim Speichern auslassen würde (ohne zu schreiben)."""
    if hasattr(f, "_items_to_vorbis"):
        f._items_to_vorbis()
    elif hasattr(f, "_build_ilst"):
        f._build_ilst()
    else:
        return []
    return list(getattr(f, "save_skipped", []) or [])


def plan(src, dst) -> dict:
    """Vorschau: welche Felder von src nach dst gehen. → {"rows": [{key, old, new, state}], "copy": [Schlüssel],
    "bound": [Schlüssel]}; state: "copy" | "same" | "lost" (Ziel-Format kann es nicht) | "bound" (nie übertragen)."""
    if not writable(dst):
        raise ValueError(f"{audioformats.label(dst)} wird nur gelesen – keine Übertragung möglich.")
    rows, keys, bound = [], [], []
    for k, it in src.items.items():
        if is_bound(k):
            bound.append(k)
            continue
        cur = dst.get(k)
        state = "same" if cur == it else "copy"
        rows.append({"key": k, "old": cur.display() if cur is not None else "", "new": it.display(), "state": state})
        if state == "copy":
            keys.append(k)
    if keys:                                      # Ziel-Format prüfen: was würde beim Speichern ausgelassen?
        trial = copy.deepcopy(dst)
        for k in keys:
            trial.set(k, src.get(k))
        lost = set()
        for s in _dry_skipped(trial):
            lost.add(str(s).split(" (")[0])
        for r in rows:
            if r["state"] == "copy" and (r["key"] in lost or r["key"].split("#")[0] in lost
                                         or r["key"].split(":")[0] in lost):
                r["state"] = "lost"
        keys = [r["key"] for r in rows if r["state"] == "copy"]
    return {"rows": rows, "copy": keys, "bound": bound, "src_fmt": audioformats.label(src),
            "dst_fmt": audioformats.label(dst)}


def apply(src, dst, keys=None) -> int:
    """Felder übertragen (im Speicher; Speichern macht der Aufrufer). keys: Auswahl aus plan()["copy"] (None = alle).
    Nie gelöschte Felder, nie gebundene Felder."""
    allowed = plan(src, dst)["copy"]
    use = [k for k in (allowed if keys is None else keys) if k in allowed]
    n = 0
    for k in use:
        it = src.get(k)
        if it is not None and dst.get(k) != it:
            dst.set(k, copy.deepcopy(it))
            n += 1
    return n
