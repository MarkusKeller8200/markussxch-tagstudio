"""#450: gleicher Titel in mehreren Formaten – erkennen, Tags übertragen, Vergleich MP3 ↔ WAV."""
import os
import shutil
import tempfile
import unittest

from helpers import write_mp3, text
from test_chunktags import make_wav, make_aiff
from test_formats import make_flac

import formatpairs
from id3tags import MP3File


class TestFormatPairs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, n):
        return os.path.join(self.d, n)

    def wav(self, n, **tags):
        make_wav(self.p(n))
        f = MP3File(self.p(n))
        for k, v in tags.items():
            f.set_text(k, v)
        f.save()
        return MP3File(self.p(n))

    def mp3(self, n, *frames, seed=1):
        write_mp3(self.p(n), list(frames), audio_seed=seed)
        return MP3File(self.p(n))

    def test_groups(self):
        a = self.mp3("a.mp3", text("TIT2", "Wellen (Extended Mix)"), text("TPE1", "Lia Sand"))
        b = self.wav("b.wav", TIT2="wellen  (extended mix)", TPE1="LIA SAND")       # Schreibweise egal
        c = self.mp3("c.mp3", text("TIT2", "Wellen (Extended Mix)"), text("TPE1", "Lia Sand"), seed=2)  # gleiches Format
        d = self.wav("d.wav", TIT2="Ebbe", TPE1="Kai Ost", TSRC="CH-ABC-26-00001")
        make_aiff(self.p("e.aiff"))
        e = MP3File(self.p("e.aiff"))
        e.set_text("TIT2", "Ganz anders")
        e.set_text("TSRC", "chabc2600001")                                      # ISRC zählt vor Titel
        e.save()
        e = MP3File(self.p("e.aiff"))
        x = self.wav("x.wav", TIT2="Nur einmal", TPE1="Niemand")
        files = [a, b, c, d, e, x]
        g = sorted(sorted(x) for x in formatpairs.groups(files))
        self.assertEqual(g, [[0, 1, 2], [3, 4]])
        self.assertFalse(formatpairs.same_title(a, c))                          # zwei MP3 = Doppel, keine Fassung
        self.assertTrue(formatpairs.same_title(a, b))
        self.assertNotIn(5, formatpairs.others(files))
        self.assertEqual(formatpairs.others(files)[3], [4])

    def test_duration_tolerance(self):
        a = self.mp3("a.mp3", text("TIT2", "T"), text("TPE1", "K"))
        b = self.wav("b.wav", TIT2="T", TPE1="K")
        a.duration, b.duration = 300.0, 302.5
        self.assertTrue(formatpairs.same_title(a, b))
        b.duration = 310.0
        self.assertFalse(formatpairs.same_title(a, b))

    def test_plan_and_apply_mp3_to_wav(self):
        a = self.mp3("a.mp3", text("TIT2", "Wellen"), text("TPE1", "Lia Sand"), text("TKEY", "8A"),
                     text("TCON", "Deep House"))
        a.set_text("TXXX:TAGSTUDIO_ADDED", "2026-11-01T10:00:00+01:00")
        a.set_text("TXXX:LUFS_I", "-8.2")
        b = self.wav("b.wav", TIT2="Wellen", TPE1="Lia Sand")
        audio = __import__("chunktags").audio_hash(self.p("b.wav"))
        pv = formatpairs.plan(a, b)
        self.assertEqual(sorted(pv["copy"]), ["TCON", "TKEY"])
        self.assertIn("TXXX:TAGSTUDIO_ADDED", pv["bound"])
        self.assertIn("TXXX:LUFS_I", pv["bound"])
        self.assertEqual({r["key"]: r["state"] for r in pv["rows"]}["TIT2"], "same")
        self.assertEqual(formatpairs.apply(a, b, ["TKEY"]), 1)
        self.assertEqual(b.text("TKEY"), "8A")
        self.assertEqual(b.text("TCON"), "")                                    # nicht gewählt
        self.assertEqual(formatpairs.apply(a, b, ["TXXX:LUFS_I"]), 0)            # gebunden – nie
        b.save()
        self.assertEqual(MP3File(self.p("b.wav")).text("TKEY"), "8A")
        self.assertEqual(__import__("chunktags").audio_hash(self.p("b.wav")), audio)

    def test_lost_in_flac_and_read_only(self):
        import ratings
        a = self.mp3("a.mp3", text("TIT2", "Wellen"), text("TPE1", "Lia Sand"))
        ratings.set_rating(a, 4)
        make_flac(self.p("b.flac"), ["TITLE=Wellen", "ARTIST=Lia Sand"])
        b = MP3File(self.p("b.flac"))
        st = {r["key"].split(":")[0]: r["state"] for r in formatpairs.plan(a, b)["rows"]}
        self.assertEqual(st.get("POPM"), "lost")                                 # Bewertung in FLAC erst nach #473
        from test_formats import make_ogg
        make_ogg(self.p("c.ogg"), ["TITLE=Wellen"])
        with self.assertRaises(ValueError):
            formatpairs.plan(a, MP3File(self.p("c.ogg")))

    def test_compare_filename_other_ext(self):
        import compare
        l, r = os.path.join(self.d, "L"), os.path.join(self.d, "R")
        os.makedirs(l)
        os.makedirs(r)
        write_mp3(os.path.join(l, "Wellen.mp3"), [text("TIT2", "W")])
        write_mp3(os.path.join(l, "Ebbe.mp3"), [text("TIT2", "E")])
        make_wav(os.path.join(r, "Wellen.wav"))
        write_mp3(os.path.join(r, "Ebbe.mp3"), [text("TIT2", "E")])
        L = [MP3File(os.path.join(l, n)) for n in ("Ebbe.mp3", "Wellen.mp3")]
        R = [MP3File(os.path.join(r, n)) for n in ("Ebbe.mp3", "Wellen.wav")]
        pairs = compare.pair_files(L, R, "filename", l, r)
        names = sorted((os.path.basename(a.path) if a else None, os.path.basename(b.path) if b else None) for a, b in pairs)
        self.assertEqual(names, [("Ebbe.mp3", "Ebbe.mp3"), ("Wellen.mp3", "Wellen.wav")])


class TestSessionVersions(unittest.TestCase):
    def setUp(self):
        import core
        self.home = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ["HOME"] = os.environ["USERPROFILE"] = self.home
        self._cfg = (core.CONFIG, core.CONFIG_OLD)
        core.CONFIG = os.path.join(self.home, ".tagstudio.json")
        core.CONFIG_OLD = os.path.join(self.home, ".mp3tagcompare.json")

    def tearDown(self):
        import core
        core.CONFIG, core.CONFIG_OLD = self._cfg
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.home, ignore_errors=True)

    def test_session_api(self):
        from session import Session
        lib = os.path.join(self.home, "lib")
        os.makedirs(lib)
        write_mp3(os.path.join(lib, "a.mp3"), [text("TIT2", "Wellen"), text("TPE1", "Lia Sand"), text("TKEY", "8A")])
        make_wav(os.path.join(lib, "b.wav"))
        f = MP3File(os.path.join(lib, "b.wav"))
        f.set_text("TIT2", "Wellen")
        f.set_text("TPE1", "Lia Sand")
        f.save()
        s = Session()
        s.cfg["tag_formats"] = ["wav"]
        s.tag_files = [MP3File(os.path.join(lib, "a.mp3")), MP3File(os.path.join(lib, "b.wav"))]
        v = s.tag_versions()
        self.assertEqual((v["of"], v["groups"]), ({"0": [1], "1": [0]}, 1))
        self.assertEqual(s.tag_field_filter("@versions")["has"], [0, 1])
        pv = s.tag_version_plan(0, 1)
        self.assertEqual(pv["copy"], ["TKEY"])
        d = s.tag_version_apply(0, 1, ["TKEY"])
        self.assertEqual(d["changed"], 1)
        self.assertTrue(s.tag_files[1].is_modified())
        self.assertEqual(s.tag_files[1].text("TKEY"), "8A")
        self.assertEqual(MP3File(os.path.join(lib, "b.wav")).text("TKEY"), "")      # noch nicht gespeichert


if __name__ == "__main__":
    unittest.main()
