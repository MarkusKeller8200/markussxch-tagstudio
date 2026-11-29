"""Tracks vorbereiten (#109–#116): Workflow mit Rezept, externem Schritt (Schutzregel), Übernahme, Status."""
import os
import time

from helpers import write_mp3, text, txxx
from test_tagger_tools import Base

import prepare
from id3tags import MP3File


class PrepBase(Base):
    def setUp(self):
        super().setUp()
        self.inbox = os.path.join(self.dir, "Neu", "_01_Original")
        self.lib = os.path.join(self.dir, "Library")
        os.makedirs(self.inbox)
        os.makedirs(self.lib)
        write_mp3(os.path.join(self.inbox, "a.mp3"), [text("TIT2", "Golden_Hour"), text("TPE1", "Mara Lind")], audio_seed=81)
        write_mp3(os.path.join(self.inbox, "b.mp3"), [text("TIT2", "Nordlicht"), text("TPE1", "Kai Ost")], audio_seed=82)
        write_mp3(os.path.join(self.lib, "x.mp3"), [text("TIT2", "Nordlicht"), text("TPE1", "Kai Ost")], audio_seed=83)
        from session import Session
        self.s = Session()
        w = prepare.template()
        w.update(inbox=self.inbox, library=self.lib)
        self.w = self.s.prep_workflow_save(w)["workflow"]
        self.wid = self.w["id"]

    def wait(self):
        for _ in range(500):
            st = self.s.task_status()
            if st.get("done"):
                self.assertIsNone(st["error"], st)
                return st["result"]
            time.sleep(0.02)
        self.fail("hängt")

    def cells(self, ov, name):
        return {s["id"]: c for s, c in zip(ov["workflow"]["steps"], next(r for r in ov["rows"] if r["name"] == name)["cells"])}


class TestPrepare(PrepBase):
    def test_flow(self):
        ov = self.s.prep_overview(self.wid)
        self.assertEqual([r["name"] for r in ov["rows"]], ["a.mp3", "b.mp3"])
        self.assertEqual(self.cells(ov, "a.mp3")["s02"]["state"], "open")
        self.assertEqual(self.cells(ov, "a.mp3")["s03"]["state"], "blocked")
        # 02 Rezept: Kopie im Stufen-Ordner, Original unverändert
        self.assertTrue(self.s.start_prep_run(self.wid, "s02")["ok"])
        r = self.wait()
        self.assertEqual(r["done"], 2)
        stage = os.path.join(self.dir, "Neu", "_02_MP3Tag", "a.mp3")
        self.assertEqual(MP3File(stage).text("TIT2"), "Golden Hour")
        self.assertEqual(MP3File(os.path.join(self.inbox, "a.mp3")).text("TIT2"), "Golden_Hour")
        self.assertTrue(MP3File(stage).had_v1)
        # 03 Platinum Notes: Kopie, wartet, ohne Programm; Erkennung über Herkunft
        self.s.start_prep_run(self.wid, "s03")
        r = self.wait()
        self.assertEqual(r["launched"], "")
        pn = os.path.join(self.dir, "Neu", "_03_PlatinumNotes", "a.mp3")
        self.assertEqual(self.cells(self.s.prep_overview(self.wid), "a.mp3")["s03"]["state"], "waiting")
        f = MP3File(pn)
        f.set_text("TXXX:PlatinumNotes", "1")
        f.save()
        ov = self.s.prep_refresh(self.wid)
        self.assertEqual(self.cells(ov, "a.mp3")["s03"]["state"], "done")
        self.assertEqual(self.cells(ov, "b.mp3")["s03"]["state"], "waiting")
        self.s.prep_mark(self.wid, "s03", ["b.mp3"], "done")
        # 04 Picard mit Schutzregel: Titel geändert → Warnung, zurücksetzen
        self.s.start_prep_run(self.wid, "s04")
        self.wait()
        f = MP3File(pn)
        f.set_text("TIT2", "Golden Hour (Picard)")
        f.set_text("TXXX:MusicBrainz Album Id", "123")
        f.save()
        ov = self.s.prep_refresh(self.wid)
        c = self.cells(ov, "a.mp3")["s04"]
        self.assertEqual(c["state"], "warn")
        self.assertEqual([v["key"] for v in c["viol"]], ["TIT2"])
        ov = self.s.prep_revert(self.wid, "s04", "a.mp3")
        self.assertEqual(MP3File(pn).text("TIT2"), "Golden Hour")
        self.assertEqual(MP3File(pn).text("TXXX:MusicBrainz Album Id"), "123")      # Ergänzung bleibt
        self.assertEqual(self.cells(ov, "a.mp3")["s04"]["state"], "done")
        for sid in ("s05", "s06"):
            self.s.prep_mark(self.wid, sid, ["a.mp3", "b.mp3"], "skipped")
        self.s.prep_mark(self.wid, "s04", ["b.mp3"], "done")
        # Übernahme: b ist ein mögliches Doppel (gleicher Künstler + Titel)
        self.s.start_prep_run(self.wid, "s07")
        r = self.wait()
        self.assertEqual(r["done"], 1)
        self.assertIn("gleicher Künstler und Titel", r["errors"][0])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "a.mp3")))
        self.assertFalse(os.path.isfile(os.path.join(self.lib, "b.mp3")))
        self.s.start_prep_run(self.wid, "s07", ["b.mp3"], True)       # trotzdem übernehmen
        self.assertEqual(self.wait()["done"], 1)
        # #184: Übernahme setzt „In Bibliothek aufgenommen“, die Rohdaten im Eingang bleiben ohne
        import tsmeta
        self.assertTrue(tsmeta.parse(MP3File(os.path.join(self.lib, "a.mp3")).text(tsmeta.ADDED)))
        self.assertEqual(MP3File(os.path.join(self.inbox, "a.mp3")).text(tsmeta.ADDED), "")
        # Status: Mixed In Key erkannt (EnergyLevel) – erlaubte Felder
        f = MP3File(os.path.join(self.lib, "a.mp3"))
        f.set_text("TXXX:EnergyLevel", "7")
        f.set_text("TKEY", "8A")
        f.save()
        ov = self.s.prep_refresh(self.wid)
        self.assertEqual(self.cells(ov, "a.mp3")["s08"]["state"], "done")
        self.assertEqual(self.cells(ov, "b.mp3")["s08"]["state"], "open")
        # Aufräumen der Stufen-Kopien (Liste, dann löschen)
        lst = self.s.prep_cleanup(self.wid)
        self.assertEqual(lst["count"], 4)
        self.assertEqual(self.s.prep_cleanup(self.wid, None, True)["removed"], 4)
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, "a.mp3")))   # Rohdaten bleiben

    def test_verify_step(self):
        w = dict(self.w)
        w["steps"] = [{"id": "v1", "type": "verify", "label": "Pflichtfelder", "fields": ["TIT2", "TKEY"]}]
        self.s.prep_workflow_save(w)
        self.s.start_prep_run(self.wid, "v1")
        r = self.wait()
        self.assertEqual(r["done"], 0)
        c = self.cells(self.s.prep_overview(self.wid), "a.mp3")["v1"]
        self.assertEqual((c["state"], c["note"]), ("error", "fehlt: TKEY"))
        f = MP3File(os.path.join(self.inbox, "a.mp3"))
        f.set_text("TKEY", "8A")
        f.save()
        self.s.start_prep_run(self.wid, "v1", ["a.mp3"])
        self.assertEqual(self.wait()["done"], 1)
        self.assertEqual(self.cells(self.s.prep_overview(self.wid), "a.mp3")["v1"]["state"], "done")
        self.assertEqual(prepare.clean_workflow({"steps": [{"type": "verify"}]})["steps"][0]["fields"], prepare.VERIFY_DEFAULT)

    def test_sources(self):
        import zipfile
        dl = os.path.join(self.dir, "Downloads")
        os.makedirs(dl)
        write_mp3(os.path.join(dl, "Beatport - c.mp3"), [text("TIT2", "C")], audio_seed=91)
        write_mp3(os.path.join(dl, "andere.mp3"), [text("TIT2", "X")], audio_seed=92)
        tmp = os.path.join(self.dir, "d.mp3")
        write_mp3(tmp, [text("TIT2", "D")], audio_seed=93)
        with zipfile.ZipFile(os.path.join(dl, "Bandcamp-Album.zip"), "w") as z:
            z.write(tmp, "Album/d.mp3")
            z.writestr("Album/cover.jpg", b"jpg")
            z.writestr("__MACOSX/._d.mp3", b"x")
        w = dict(self.w)
        w["sources"] = [{"name": "Beatport", "folder": dl, "pattern": "*Beatport*", "zip": False},
                        {"name": "Bandcamp", "folder": dl, "pattern": "", "zip": True, "sub": "Bandcamp"},
                        {"name": "leer", "folder": ""}]
        self.s.prep_workflow_save(w)
        ov = self.s.prep_overview(self.wid)
        self.assertEqual(len(ov["workflow"]["sources"]), 2)
        self.assertEqual(sorted(ov["sources_new"].values()), [1, 3])   # Bandcamp: 2 MP3 direkt + 1 aus ZIP
        self.assertEqual(self.s.prep_pending()["sources"], 4)
        self.assertTrue(self.s.start_prep_fetch(self.wid)["ok"])
        r = self.wait()
        # eine Datei, die zu zwei Quellen passt, wird nur einmal geholt (von der ersten)
        self.assertEqual(sorted(r["got"]), ["Bandcamp/andere.mp3", "Bandcamp/d.mp3", "Beatport - c.mp3"])
        self.assertTrue(os.path.isfile(os.path.join(dl, "Beatport - c.mp3")))     # Download bleibt
        ov = self.s.prep_overview(self.wid)
        row = next(x for x in ov["rows"] if x["name"] == "Bandcamp/d.mp3")
        self.assertEqual((row["source"], row["origin_file"]), ("Bandcamp", "Bandcamp-Album.zip › Album/d.mp3"))
        self.assertEqual(MP3File(os.path.join(self.inbox, "Bandcamp", "d.mp3")).text("TIT2"), "D")
        self.assertEqual(sum(ov["sources_new"].values()), 0)
        # nochmals: nichts Neues; geänderter Download wird neu geholt, gleicher Name + andere Grösse → (2)
        self.s.start_prep_fetch(self.wid)
        self.assertEqual(self.wait()["got"], [])
        write_mp3(os.path.join(dl, "Beatport - c.mp3"), [text("TIT2", "C2"), text("TPE1", "neu")], audio_seed=94)
        os.utime(os.path.join(dl, "Beatport - c.mp3"), (time.time() + 5, time.time() + 5))
        self.s.start_prep_fetch(self.wid)
        self.assertIn("Beatport - c (2).mp3", self.wait()["got"])
        self.assertNotIn(self.dir, self.s.prep_export(self.wid).replace("\\\\", "\\"))

    def test_pending(self):
        self.assertEqual(self.s.prep_pending(), {"count": 2, "new": 2, "sources": 0})
        self.s.prep_mark(self.wid, "s02", ["a.mp3"], "skipped")
        self.assertEqual(self.s.prep_pending(), {"count": 2, "new": 1, "sources": 0})

    def test_export_import(self):
        txt = self.s.prep_export(self.wid)
        self.assertNotIn(self.inbox.replace("\\", "\\\\"), txt)
        d = self.s.prep_import(txt)
        self.assertEqual(len(d["workflows"]), 2)
        self.assertEqual(d["workflow"]["inbox"], "")
        with self.assertRaises(ValueError):
            self.s.prep_import("{kaputt")

    def test_plugin_step(self):
        """Plugin-Schritt: Kopie im Stufen-Ordner, Vorschläge je Modus übernehmen, Schutzregel."""
        import plugins
        from test_plugins import make_plugin
        code = (
            "ACTIONS = [{'id': 'go', 'label': 'Go', 'where': 'tagger', 'options': []}]\n"
            "def run(action, ctx, files, opts):\n"
            "    for f in files:\n"
            "        ctx.propose(f, 'TXXX:LUFS_I', '-9.1')\n"
            "        ctx.propose(f, 'TIT2', 'Anders', checked=False)\n"
            "        ctx.propose(f, 'TPE1', 'Neu', checked=True)\n"
            "    return {'message': 'ok'}\n")
        make_plugin(plugins.user_dir(), "fake", code=code)
        self.s.plugins.scan()
        w = dict(self.w)
        w["steps"] = [{"id": "p1", "type": "plugin", "label": "01 Messen", "plugin": "fake", "action": "go"},
                      {"id": "p2", "type": "plugin", "label": "02 Alles", "plugin": "fake", "action": "go",
                       "mode": "checked", "protect": True}]
        self.s.prep_workflow_save(w)
        self.assertEqual(self.s._prep_get(self.wid)["steps"][0]["folder"], "_p1")
        self.assertTrue(self.s.start_prep_run(self.wid, "p1")["ok"])
        r = self.wait()
        self.assertEqual(r["done"], 2, r)
        f = MP3File(os.path.join(self.dir, "Neu", "_p1", "a.mp3"))
        self.assertEqual(f.text("TXXX:LUFS_I"), "-9.1")       # leeres Feld gefüllt
        self.assertEqual(f.text("TPE1"), "Mara Lind")          # gefülltes Feld bleibt
        self.assertIsNone(MP3File(os.path.join(self.inbox, "a.mp3")).get("TXXX:LUFS_I"))
        c = self.cells(self.s.prep_overview(self.wid), "a.mp3")["p1"]
        self.assertEqual(c["state"], "done")
        self.assertIn("1 Feld", c["note"])
        # Modus „alle vorausgewählten“ mit Schutzregel: TPE1 geändert → Warnung, TIT2 nicht (nicht vorausgewählt)
        self.s.start_prep_run(self.wid, "p2")
        self.wait()
        f = MP3File(os.path.join(self.dir, "Neu", "_p2", "a.mp3"))
        self.assertEqual(f.text("TPE1"), "Neu")
        self.assertEqual(f.text("TIT2"), "Golden_Hour")
        c = self.cells(self.s.prep_overview(self.wid), "a.mp3")["p2"]
        self.assertEqual(c["state"], "warn")
        self.assertEqual([v["key"] for v in c["viol"]], ["TPE1"])

    def test_own_timestamps_never_violate(self):
        """#184/#185: Ändert sich nur TagStudios Zeitstempel (z. B. zwei Schritte in verschiedenen Sekunden), ist das kein
        Verstoss gegen die Schutzregel – auch wenn das Feld vorher schon da war."""
        import tsmeta
        w = {"protect": {"variant": "A", "fields": [], "free": []}}
        before = {tsmeta.EDITED: "2026-10-16T01:00:00+02:00", tsmeta.ADDED: "2026-01-01T00:00:00+01:00", "TPE1": "A"}
        after = {tsmeta.EDITED: "2026-10-16T01:00:01+02:00", tsmeta.ADDED: "2026-01-02T00:00:00+01:00", "TPE1": "B"}
        self.assertEqual([v["key"] for v in prepare.violations(w, {}, before, after)], ["TPE1"])

    def test_pick_proposals(self):
        props = [{"old": "", "checked": False, "kind": "text"}, {"old": "x", "checked": True, "kind": "text"},
                 {"old": "", "checked": True, "kind": "text", "same": True}, {"old": "", "kind": "cover", "data": None, "checked": True}]
        self.assertEqual(prepare.pick_proposals(props, "fill"), [props[0]])
        self.assertEqual(prepare.pick_proposals(props, "checked"), [props[1], props[3]])
        self.assertEqual(prepare.pick_proposals(props, "none"), [])


    # Bugfix-Runde 4.9.1: Übernahme ersetzt nie eine Bibliotheksdatei; Stufen-Ordner „..“; Aufräumen nur Stufen

    def test_import_never_overwrites(self):
        old = os.path.join(self.lib, "a.mp3")
        write_mp3(old, [text("TIT2", "Schon da")], audio_seed=90)
        with open(old, "rb") as fh:
            before = fh.read()
        for sid in ("s02", "s03", "s04", "s05", "s06"):
            self.s.prep_mark(self.wid, sid, ["a.mp3"], "skipped")
        self.s.start_prep_run(self.wid, "s07", ["a.mp3"], True)       # auch „trotzdem“ ersetzt nicht
        r = self.wait()
        self.assertEqual(r["done"], 0)
        self.assertIn("existiert bereits", r["errors"][0])
        with open(old, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_dot_folders_and_cleanup_scope(self):
        w = dict(self.w)
        steps = [dict(s) for s in w["steps"]]
        for s in steps:
            if s["type"] == "recipe":
                s["folder"] = ".."
        w["steps"] = steps
        w2 = self.s.prep_workflow_save(w)["workflow"]
        rec = next(s for s in w2["steps"] if s["type"] == "recipe")
        self.assertNotIn(rec["folder"], ("..", "."))
        # ein Stufen-Ordner mit dem Namen des Eingangs wird beim Aufräumen nie angefasst
        for s in steps:
            if s["type"] == "recipe":
                s["folder"] = os.path.basename(self.inbox)
        w["steps"] = steps
        self.s.prep_workflow_save(w)
        for sid in ("s02", "s03", "s04", "s05", "s06"):
            self.s.prep_mark(self.wid, sid, ["a.mp3"], "skipped")
        self.s.start_prep_run(self.wid, "s07", ["a.mp3"])
        self.wait()
        files = self.s.prep_cleanup(self.wid)["files"]
        self.assertFalse(any(os.path.dirname(f) == self.inbox for f in files), files)

    def test_free_name_checks_content(self):
        """4.9.1: gleicher Name und gleiche Grösse, aber anderer Inhalt → wird nicht als „schon da“ übersprungen."""
        d = os.path.join(self.dir, "Eingang2")
        os.makedirs(d)
        with open(os.path.join(d, "t.mp3"), "wb") as fh:
            fh.write(b"A" * 100)
        src = os.path.join(self.dir, "src.mp3")
        with open(src, "wb") as fh:
            fh.write(b"B" * 100)
        self.assertEqual(prepare._free_name(d, "t.mp3", 100, lambda: prepare._crc(src)), ("t (2).mp3", False))
        with open(src, "wb") as fh:
            fh.write(b"A" * 100)
        self.assertEqual(prepare._free_name(d, "t.mp3", 100, lambda: prepare._crc(src)), ("t.mp3", True))


if __name__ == "__main__":
    import unittest
    unittest.main()


class TestPrepareFormats(PrepBase):
    """#447: WAV/AIFF (Beatport-Downloads) durch Vorbereiten, gesteuert über „Weitere Formate“ (tag_formats)."""

    def setUp(self):
        super().setUp()
        from test_chunktags import make_wav, make_aiff
        make_wav(os.path.join(self.inbox, "c.wav"))
        make_aiff(os.path.join(self.inbox, "d.aiff"))
        for n, t in (("c.wav", "Wellen"), ("d.aiff", "Ebbe")):
            f = MP3File(os.path.join(self.inbox, n))
            f.set_text("TIT2", t)
            f.set_text("TPE1", "Lia Sand")
            f.save()

    def test_mp3_only_by_default(self):
        names = [r["name"] for r in self.s.prep_overview(self.wid)["rows"]]
        self.assertEqual(names, ["a.mp3", "b.mp3"])                 # ohne Einstellung wie bisher

    def test_wav_aiff_through_workflow(self):
        import plugins
        import tsmeta
        import zipfile
        from test_plugins import make_plugin
        self.s.cfg["tag_formats"] = ["wav", "aiff", "ogg"]          # OGG nur lesen → nie aufgenommen
        make_plugin(plugins.user_dir(), "fake", code=(
            "ACTIONS = [{'id': 'go', 'label': 'Go', 'where': 'tagger', 'options': []}]\n"
            "def run(action, ctx, files, opts):\n"
            "    for f in files:\n"
            "        ctx.propose(f, 'TXXX:LUFS_I', '-9.1')\n"
            "    return {'message': 'ok'}\n"))
        self.s.plugins.scan()
        w = dict(self.w)
        w["steps"] = [{"id": "p1", "type": "plugin", "label": "01 Messen", "plugin": "fake", "action": "go"},
                      {"id": "i1", "type": "import", "label": "02 Übernehmen"}]
        self.s.prep_workflow_save(w)
        self.assertEqual(self.s._prep_exts(), (".mp3", ".wav", ".aif", ".aiff", ".aifc"))
        ov = self.s.prep_overview(self.wid)
        self.assertEqual([r["name"] for r in ov["rows"]], ["a.mp3", "b.mp3", "c.wav", "d.aiff"])
        self.s.start_prep_run(self.wid, "p1")
        r = self.wait()
        self.assertEqual(r["done"], 4, r)
        c = self.cells(self.s.prep_overview(self.wid), "c.wav")["p1"]
        self.assertEqual(c["state"], "done")
        self.assertIn("übersprungen", c["note"])                    # Plugin kann nur MP3
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Neu", "_p1", "c.wav")))
        self.s.start_prep_run(self.wid, "i1", ["c.wav", "d.aiff"])
        r = self.wait()
        self.assertEqual(r["done"], 2, r)
        for n in ("c.wav", "d.aiff"):
            g = MP3File(os.path.join(self.lib, n))                    # aus dem Eingang, nicht aus dem Stufen-Ordner
            self.assertTrue(tsmeta.parse(g.text(tsmeta.ADDED)), n)    # #184 auch in WAV/AIFF
            self.assertEqual(g.text("TPE1"), "Lia Sand")
        # Doppelprüfung mit WAV in der Bibliothek: gleicher Künstler + Titel, gleiches Audio
        dup = prepare.duplicates(os.path.join(self.inbox, "c.wav"), [MP3File(os.path.join(self.lib, "c.wav"))],
                                 os.path.join(self.lib, "c2.wav"))
        self.assertTrue(any("gleiches Audio" in x for x in dup), dup)
        # Quelle mit Beatport-ZIP: WAV/AIFF werden mit abgeholt
        src = os.path.join(self.dir, "Downloads")
        os.makedirs(src)
        with zipfile.ZipFile(os.path.join(src, "bp.zip"), "w") as z:
            z.write(os.path.join(self.inbox, "c.wav"), "Beatport/e.wav")
            z.write(os.path.join(self.inbox, "a.mp3"), "Beatport/e.mp3")
            z.writestr("Beatport/info.txt", "x")
        q = {"id": "q1", "name": "Beatport", "folder": src, "zip": True}
        got = sorted(c["name"] for c in prepare.source_candidates(q, {}, self.s._prep_exts()))
        self.assertEqual(got, ["e.mp3", "e.wav"])
        self.assertEqual([c["name"] for c in prepare.source_candidates(q, {})], ["e.mp3"])   # Standard nur MP3
        self.assertNotIn("_exts", self.s.prep_export(self.wid))
