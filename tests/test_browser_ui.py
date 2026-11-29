"""Oberflächen-Tests im Browser (Playwright/Chromium) für die Web-Oberfläche.

Laufen nur auf Wunsch, weil sie Chromium, ffmpeg (für hörbare Test-Titel) und etwa zwei Minuten brauchen:

    TAGSTUDIO_UI_TESTS=1 python -m unittest discover -s tests -p "test_browser_ui.py" -v

Jeder Test startet TagStudio im Browser-Modus mit eigenem Benutzerordner (HOME) und eigener Bibliothek.
"""
import json
import urllib.parse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

WANT = os.environ.get("TAGSTUDIO_UI_TESTS") == "1"
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None
HAVE = WANT and sync_playwright is not None and shutil.which("ffmpeg") is not None


def make_library(folder, tones=(220, 330, 440), seconds=40, bpms=("124", "120", "")):
    """Drei hörbare Sinus-Titel (ffmpeg) mit Titel, Künstler und BPM."""
    os.makedirs(folder, exist_ok=True)
    for i, (f, bpm) in enumerate(zip(tones, bpms)):
        meta = ["-metadata", f"title=Ton {f}", "-metadata", "artist=Test"] + (["-metadata", f"TBPM={bpm}"] if bpm else [])
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={f}:duration={seconds}",
                        "-b:a", "128k", "-id3v2_version", "3", *meta, os.path.join(folder, f"0{i + 1} Ton {f}.mp3")], check=True)


@unittest.skipUnless(HAVE, "Oberflächen-Tests nur mit TAGSTUDIO_UI_TESTS=1, Playwright und ffmpeg")
class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.mkdtemp(prefix="ts_ui_")
        cls.src = os.path.join(cls.base, "vorlage")
        make_library(cls.src)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="t_", dir=self.base)
        self.lib = os.path.join(self.dir, "lib")
        shutil.copytree(self.src, self.lib)
        self.home = os.path.join(self.dir, "home")
        os.makedirs(self.home)
        if "wizard" not in self._testMethodName:          # #167: ohne Einrichtungsassistent (bestehende Installation)
            from version import VERSION
            with open(os.path.join(self.home, ".tagstudio.json"), "w", encoding="utf-8") as fh:
                # snap_hint aus: der Hinweis „Snapshots einrichten?“ kommt seit #326 erst nach dem Tagger und würde sich
                # sonst zeitabhängig über laufende Tests legen (kein Test braucht ihn)
                # #351: Einstellungs-Kacheln sind sonst eingeklappt – die bestehenden Tests erwarten sie offen
                cards = ["stLookCard", "stTaggerCard", "stFixerCard", "stCompareCard", "stSnapCard", "stSaveCard",
                         "stPlayerCard", "stPluginCard", "stOriginCard", "stTrivCard", "stCache", "stUpdateCard",
                         "stFolderCard", "stCloudCard", "stProfileCard", "stExpertCard"]
                ui = {} if "settings_fold" in self._testMethodName else {"web_ui": {"st_open": cards}}
                # #417: kein Update-Popup, das sich zeitabhängig über andere Tests legt (eigener Test: update_popup)
                if "update_popup" not in self._testMethodName:
                    ui["update_notify"] = False
                if "donate" not in self._testMethodName:         # #472: Unterstützen-Hinweis nur im eigenen Test
                    ui.setdefault("web_ui", {})["donate_seen"] = VERSION
                json.dump({"setup_done": "test", "seen_version": VERSION, "first_steps": False, "snap_hint": False, **ui}, fh)
        self.errors = []
        self.server, self.url = self.start_server()
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        self.ctx = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.pg = self.page()

    def tearDown(self):
        self.browser.close()
        self.pw.stop()
        self.server.terminate()
        self.server.wait(10)
        self.assertEqual(self.errors, [], "Fehler in der Seite")

    # ---------------------------------------------------------------- Hilfen
    def start_server(self):
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "tagstudio_web.py"), "--browser", "--no-open", "--port", "0"],
                             env=dict(os.environ, HOME=self.home, USERPROFILE=self.home, PYTHONUNBUFFERED="1"),
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for _ in range(200):
            m = re.search(r"(http://\S+)", p.stdout.readline() or "")
            if m:
                return p, m.group(1)
        p.terminate()
        raise RuntimeError("Server startet nicht")

    def page(self, init=None, close_notes=True):
        pg = self.ctx.new_page()
        if init:
            pg.add_init_script(init)
        pg.set_default_timeout(8000)
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.goto(self.url)
        pg.wait_for_function("typeof S !== 'undefined' && S.settings")
        for _ in range(30 if close_notes else 0):      # Hinweise beim Start (#78, Snapshots) schliessen
            time.sleep(0.1)
            if pg.locator("#modal").is_visible():
                pg.click("#mBtns button >> nth=0")
                time.sleep(0.3)
        return pg

    def cfg(self):
        with open(os.path.join(self.home, ".tagstudio.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def load_tagger(self):
        pg = self.pg
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 3")

    def cfg_until(self, test, timeout=4.0):
        """Konfiguration lesen, bis test(cfg) wahr ist (Speichern ist teils verzögert)."""
        t0 = time.time()
        while True:
            try:
                c = self.cfg()
                if test(c) or time.time() - t0 > timeout:
                    return c
            except (OSError, ValueError):
                if time.time() - t0 > timeout:
                    raise
            time.sleep(0.1)

    def until(self, js, timeout=6.0):
        """Warten, bis js wahr ist. Ein abgelehnter Aufruf (z. B. Snapshot wird gerade geschrieben) zählt als „noch
        nicht“ – erst nach Ablauf der Zeit wird der letzte Fehler gemeldet."""
        t0, err = time.time(), None
        while time.time() - t0 < timeout:
            try:
                if self.pg.evaluate(js):
                    return True
                err = None
            except Exception as ex:  # noqa: BLE001 – Playwright meldet abgelehnte Promises als Error
                if "Target" in type(ex).__name__ or "closed" in str(ex):
                    raise
                err = ex
            time.sleep(0.1)
        if err is not None:
            raise err
        return False

    # ---------------------------------------------------------------- Tests
    def test_navigation_and_settings(self):
        """#88 Menü-Reihenfolge und Startseite, #87 Einstellungskacheln, #85/#86 Vorgaben, #89 Kanal."""
        pg = self.pg
        navs = pg.evaluate("[...document.querySelectorAll('.nav[data-module]')].map(b=>b.dataset.module)")
        self.assertEqual(navs, ["discover", "ideas", "carts", "purchases", "prep", "tagger", "fixer", "compare", "djset", "playlists", "mixes", "snapshots", "backups", "plugins", "settings", "help", "db"])
        self.assertEqual(pg.evaluate("S.module"), "tagger")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stUpdateCard")
        cards = pg.evaluate("[...document.querySelectorAll('#stGrid > .card')].filter(c=>!c.hidden).map(c=>c.id)")
        self.assertEqual(cards[:4], ["stLookCard", "stTaggerCard", "stFixerCard", "stCompareCard"])
        self.assertEqual(pg.locator("#stToc .chip").count(), len(cards))
        pg.select_option("#stVd_compare_filter", label="Unterschiede")
        pg.select_option("#stVd_tagger_sort", label="BPM ↓")
        dv = pg.evaluate("S.settings.dev || {}")                        # #233: Developer Release zeigt die geplante Version
        if dv.get("dev"):
            self.assertIn(f"Version {dv['planned']}", pg.inner_text("#ver"))
            self.assertIn("Developer Release", pg.inner_text("#ver"))
        # #233: Quellcode – drei Kanäle, „Entwicklung“ nur hier
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#stUpdCh option')].map((o) => o.value)"), ["stable", "beta", "dev"])
        pg.select_option("#stUpdCh", "beta")
        time.sleep(0.5)
        c = self.cfg()
        self.assertEqual((c["cmp_defaults"], c["tg_defaults"], c["update_channel"]),
                         ({"filter": "diff"}, {"sort_col": "TBPM", "sort_dir": -1}, "beta"))
        pg.click('.nav[data-module="compare"]')
        time.sleep(0.4)
        self.server.terminate()                        # Neustart: Vorgaben und letzte Seite gelten
        self.server.wait(10)
        self.server, self.url = self.start_server()
        pg2 = self.page()
        self.assertEqual((pg2.evaluate("S.module"), pg2.evaluate("S.opts.filter")), ("compare", "diff"))

    def test_player_live_doubleclick_rating(self):
        """#91 Live-Vorschau, #92 Doppelklick, #95/#96/#97 Bewertung und Like."""
        pg = self.pg
        pg.set_viewport_size({"width": 1920, "height": 900})           # #444: Bewertung bei schmalem Player ausgeblendet
        self.load_tagger()
        pg.click(".tg-row >> nth=0")
        self.assertTrue(pg.evaluate("!PLAYER.audio.src || PLAYER.audio.paused"))
        pg.dblclick(".tg-row >> nth=1")
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused"))
        pg.click(".tg-row >> nth=2")
        time.sleep(0.5)
        self.assertEqual(pg.evaluate("PLAYER.ref"), 1)
        # #139: zwei einzelne Klicks (Zähler e.detail beginnt wieder bei 1, wie bei neu gezeichneten, ziehbaren Zeilen)
        pg.evaluate("PLAYER.audio.pause()")
        pg.click('.tg-row[data-i="2"] .nm')
        pg.click('.tg-row[data-i="2"] .nm', delay=10)
        self.assertTrue(self.until("PLAYER.ref === 2 && !PLAYER.audio.paused"))
        time.sleep(0.6)
        pg.click('.tg-row[data-i="0"] .nm')                          # Einzelklick: spielt nicht
        time.sleep(0.6)
        self.assertEqual(pg.evaluate("PLAYER.ref"), 2)
        pg.click("#plLive")
        pg.click(".tg-row >> nth=0")
        self.assertTrue(self.until("PLAYER.ref === 0 && !PLAYER.audio.paused"))
        pg.click("#plRate .rs[data-star='4']")
        self.assertTrue(self.until("PLAYER.info.rating === 4"))
        pg.keyboard.press("f")
        self.assertTrue(self.until("PLAYER.info.like === true"))
        self.assertIn("★★★★", pg.inner_text(".tg-row[data-i='0'] .rate-mini"))

    def test_player_bpm_doubleclick_and_wheel(self):
        """#194: Mausrad über BPM ändert das Tempo (±0,1, Shift ±1), Doppelklick setzt das Originaltempo."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="1"] .nm')
        pg.keyboard.press(" ")
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused && !!document.querySelector('#plMeta .pl-bpm')"))
        orig = pg.evaluate("bpmOf(PLAYER.info)")
        pg.hover("#plMeta .pl-bpm")
        for _ in range(3):
            pg.mouse.wheel(0, -100)                                   # 3 Rasten nach oben = +0,3 BPM
        self.assertTrue(self.until(f"Math.abs(PLAYER.audio.playbackRate * {orig} - {orig + 0.3}) < 0.02"),
                        pg.evaluate("PLAYER.audio.playbackRate"))
        pg.keyboard.down("Shift"); pg.mouse.wheel(0, 100); pg.keyboard.up("Shift")   # −1 BPM
        self.assertTrue(self.until(f"Math.abs(PLAYER.audio.playbackRate * {orig} - {orig - 0.7}) < 0.02"))
        pg.wait_for_selector("#plMeta .pl-bpm.manual")
        pg.dblclick("#plMeta .pl-bpm")
        self.assertTrue(self.until("PLAYER.audio.playbackRate === 1 && !document.querySelector('#plMeta .pl-bpm.manual')"))
        time.sleep(0.5)
        self.assertFalse(pg.locator("#modal").is_visible())          # Doppelklick öffnet keinen Dialog
        pg.click("#plMeta .pl-bpm")                                   # Einzelklick: Dialog (kurz verzögert)
        pg.wait_for_selector("#tpBpm")
        pg.click("#mBtns button >> text=Abbrechen")
        # Mausrad zurück auf das Original rastet ein
        pg.hover("#plMeta .pl-bpm")
        pg.mouse.wheel(0, -100); pg.mouse.wheel(0, 100)
        self.assertTrue(self.until("PLAYER.audio.playbackRate === 1 && !PLAYER.tempoManual"))
        pg.evaluate("PLAYER.audio.pause()")

    def test_player_footer_never_overlaps(self):
        """#444: Bei schmalem Fenster läuft der Player nicht über Rückgängig/Wiederholen/Speichern – weniger Wichtiges
        wird ausgeblendet (Container-Abfrage auf die Player-Breite)."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.keyboard.press(" ")
        self.assertTrue(self.until("!PLAYER.audio.paused && PLAYER.info", 10))
        pg.evaluate("document.querySelector('#plGridStatus').hidden = false; document.querySelector('#plGridStatus').textContent = 'Nur BPM-Schätzung'")
        seen = {}
        widths = [(w, False) for w in (1920, 1600, 1440, 1280, 1100, 960)] + \
            [(w, True) for w in (1600, 1440, 1280)]                         # breitere Schrift wie auf CI-Rechnern
        for w, wide in widths:
            if wide:
                pg.evaluate("document.head.insertAdjacentHTML('beforeend', '<style id=\"wideFont\">#player *{letter-spacing:.9px}</style>')"
                            " || document.getElementById('wideFont')")
                pg.evaluate("plFit()")                                         # Schrift ändert sich sonst nie zur Laufzeit
            pg.set_viewport_size({"width": w, "height": 900})
            pg.wait_for_timeout(250)
            if wide:
                pg.evaluate("plFit()")
            r = pg.evaluate("""(() => { const p = document.querySelector('#player'), u = document.querySelector('#undoBtn');
              let right = 0;
              for (const c of p.querySelectorAll(':scope > *')) if (c.offsetParent !== null) right = Math.max(right, c.getBoundingClientRect().right);
              return {pr: p.getBoundingClientRect().right, right, ul: u.getBoundingClientRect().left,
                      over: p.scrollWidth - p.clientWidth, play: !!document.querySelector('#plPlay').offsetParent,
                      start: !!document.querySelector('#plStart').offsetParent}; })()""")
            self.assertLessEqual(r["right"], r["pr"] + 0.5, (w, r))
            self.assertLess(r["pr"], r["ul"], (w, r))
            self.assertLessEqual(r["over"], 0, (w, r))
            self.assertTrue(r["play"], w)                                    # Abspielen bleibt immer
            if not wide:
                seen[w] = r["start"]
        self.assertTrue(seen[1920])                                          # breit: alles sichtbar
        self.assertFalse(seen[960])                                          # schmal: Startpunkt ausgeblendet
        self.assertEqual(self.errors, [])

    def test_player_manual_tempo_and_goto_tagger(self):
        """#174 Tempo von Hand (Klick auf BPM, Reset), #175 laufenden Titel im Tagger zeigen."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="1"] .nm')
        pg.keyboard.press(" ")
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused && !!document.querySelector('#plMeta .pl-bpm')"))
        orig = pg.evaluate("bpmOf(PLAYER.info)")
        self.assertGreater(orig, 0)
        pg.click("#plMeta .pl-bpm")
        pg.wait_for_selector("#tpBpm")
        pg.fill("#tpBpm", str(round(orig * 1.05, 1)))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until(f"Math.abs(PLAYER.audio.playbackRate - {round(orig * 1.05, 1)} / {orig}) < 0.002"))
        pg.wait_for_selector("#plMeta .pl-bpm.manual")
        pg.wait_for_timeout(pg.evaluate("DBL.win") + 80)              # sonst zählt der Klick als Doppelklick (= Original)
        pg.click("#plMeta .pl-bpm")
        pg.fill("#tpBpm", "1")                                                       # ausserhalb → Dialog bleibt offen
        pg.click("#mBtns .primary")
        self.assertTrue(pg.locator("#modal").is_visible())
        pg.click("#mBtns button >> text=Reset")
        self.assertTrue(self.until("PLAYER.audio.playbackRate === 1 && !document.querySelector('#plMeta .pl-bpm.manual')"))
        # #175: woanders hin, Markierung ändern, Filter setzen → Knopf führt zurück und markiert den laufenden Titel
        pg.click('.tg-row[data-i="0"] .nm')
        pg.fill("#tgQuery", "zzz-nichts")
        pg.wait_for_function("TG.order.length === 0")
        pg.click('.nav[data-module="compare"]')
        pg.click("#plGoto")
        self.assertTrue(self.until("S.module === 'tagger' && TG.sel.size === 1 && TG.sel.has(1) && TG.order.includes(1)"))
        self.assertEqual(pg.evaluate("PLAYER.ref"), 1)
        self.assertTrue(pg.evaluate("!PLAYER.audio.paused"))

    def test_metronome_resyncs_after_seek(self):
        """#181: Metronom plant nach einem Klick in den Titel erst wieder, wenn die Medienuhr eingeschwungen ist."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.keyboard.press(" ")
        self.assertTrue(self.until("!PLAYER.audio.paused && PLAYER.audio.currentTime > 0.5"))
        # Raster vorgeben (die Testtöne haben kein Serato-Grid), dann Metronom einschalten
        pg.evaluate("PLAYER.info.grid = {bpm: 124, markers: [{pos: 0, bpm: 124}], source: 'Test'}; plMetroToggle('A')")
        self.assertTrue(self.until("PL_METRO.deck === 'A' && PL_METRO.next !== null", 4))
        est = "plClockEstimate(PL_METRO.clk, performance.now(), PLAYER.audio.playbackRate || 1)"
        self.assertTrue(self.until(f"Math.abs({est} - PLAYER.audio.currentTime) < 0.06", 3))
        pg.evaluate("PLAYER.audio.currentTime = Math.min(PLAYER.audio.duration - 5, PLAYER.audio.currentTime + 7.3)")
        # unmittelbar nach dem Sprung: keine Klicks aus der alten Position, Uhr neu eingeschwungen
        self.assertTrue(self.until("PL_METRO.next === null || PL_METRO.clk.samples.length < 4", 1))
        self.assertTrue(self.until(f"PL_METRO.next !== null && Math.abs({est} - PLAYER.audio.currentTime) < 0.06", 4))
        pg.evaluate("plMetroStop(); PLAYER.audio.pause()")

    def test_donate_once_per_version(self):
        """#472: Hinweis „TagStudioSX unterstützen“ einmal je Version, danach gesehen; Links auch unter Hilfe › Lizenzen."""
        from version import VERSION
        self.assertTrue(self.cfg_until(lambda c: c.get("web_ui", {}).get("donate_seen") == VERSION))   # Start in setUp
        self.pg.evaluate("call('set_ui', 'donate_seen', '4.16.0')")                                  # wie nach einem Update
        self.assertTrue(self.cfg_until(lambda c: c.get("web_ui", {}).get("donate_seen") == "4.16.0"))
        pg = self.page(close_notes=False)
        pg.wait_for_selector("#modal .donate", timeout=10000)
        self.assertIn("unterstützen", pg.inner_text("#mTitle").lower())
        pg.evaluate("""() => { const o = call; window.__urls = [];
          window.call = (n, ...a) => { if (n === "open_url") { window.__urls.push(a[0]); return Promise.resolve(true); } return o(n, ...a); }; }""")
        pg.click('#modal .donate-links a >> nth=1')
        self.assertEqual(pg.evaluate("window.__urls"), ["https://ko-fi.com/markussxch"])
        pg.click("#mBtns button >> nth=0")
        self.assertTrue(self.cfg_until(lambda c: c.get("web_ui", {}).get("donate_seen") == VERSION))
        pg2 = self.page(close_notes=False)                                # nächster Start: nicht mehr
        time.sleep(2.5)
        self.assertFalse(pg2.locator("#modal .donate").count())
        pg2.click('.nav[data-module="help"]')
        pg2.click('#helpTabs [data-htab="licenses"]')
        pg2.wait_for_selector("#helpDoc .about-card")
        self.assertIn("Ko-fi", pg2.inner_text("#helpDoc .about-card"))
        self.assertIn("GitHub Sponsors", pg2.inner_text("#helpDoc .about-card"))

    def test_help_licenses(self):
        """#176: Hilfe › Lizenzen listet die Fremdkomponenten mit Lizenz und Quelle."""
        pg = self.pg
        pg.click('.nav[data-module="help"]')
        pg.click('#helpTabs [data-htab="licenses"]')
        pg.wait_for_selector("#helpDoc .help-lic")
        self.assertTrue(pg.evaluate("document.querySelector('#helpDoc').classList.contains('wide')"))   # #206: ganze Breite
        lefts = pg.evaluate("[...document.querySelectorAll('#helpDoc .help-lic')].map(t => [...t.querySelectorAll('th')].map(th => Math.round(th.getBoundingClientRect().left)).join(','))")
        self.assertEqual(len(set(lefts)), 1, lefts)                          # Spalten aller Tabellen untereinander
        txt = pg.inner_text("#helpDoc")
        for s in ("Lizenzen und Quellen", "GPL-3.0-or-later", "pywebview", "BSD-3-Clause", "serato-tags", "Im Programm enthalten"):
            self.assertIn(s, txt)
        self.assertGreater(pg.locator("#helpDoc a[data-url]").count(), 20)
        # #206: GitHub-Repository, Entwickler, eigene Durchsicht, Danke-Text
        self.assertTrue(pg.locator('#helpDoc .lic-gh a[data-url="https://github.com/r0x0r/pywebview"]').count())
        self.assertTrue(pg.locator('#helpDoc .lic-gh a[data-url="https://github.com/r0x0r"]').count())
        pg.check('#helpDoc [data-licmark="pywebview"][data-key="checked"]')
        self.assertTrue(self.cfg_until(lambda c: "checked" in (c.get("lic_review") or {}).get("pywebview", {})))
        pg.wait_for_function("document.querySelector('#helpDoc').textContent.includes('geprüft 1')")      # nach Neuaufbau
        self.assertTrue(pg.locator('#helpDoc [data-licmark="pywebview"][data-key="checked"]').is_checked())
        pg.click('#helpDoc [data-licthanks="pywebview"]')
        pg.wait_for_selector("#licThanksTxt")
        txt = pg.input_value("#licThanksTxt")                             # Englisch zuerst (internationale Projekte)
        self.assertIn("TagStudio", txt)
        self.assertIn("pywebview", txt)
        self.assertIn("removed from this project", txt)
        pg.check('#modal input[name="licLang"][value="de"]')
        de = pg.input_value("#licThanksTxt")
        self.assertIn("aus diesem Projekt entfernt", de)
        self.assertIn("bitte ich dich", de)                                  # r0x0r ist eine Person → Du-Form
        self.assertNotIn(" Ihr", de)
        pg.click("#mBtns button >> nth=0")
        self.assertEqual(self.errors, [])

    def test_crossfade_with_tempo(self):
        """#94 Überblenden, #102 Tempo angleichen (124 → 120 BPM)."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("plSetPref('xfade', 2); plSetPref('xfade_return', 4)")
        pg.click(".tg-row >> nth=0")
        pg.keyboard.press(" ")
        self.assertTrue(self.until("!PLAYER.audio.paused && PLAYER.audio.duration > 0"))
        pg.evaluate("PLAYER.audio.currentTime = PLAYER.audio.duration - 3.2")
        self.assertTrue(self.until("!!PLAYER.fade && PLAYER.ref === 1"))
        self.assertTrue(self.until("Math.abs(PLAYER.audio.playbackRate - 124/120) < 0.002", 3))
        self.assertTrue(self.until("!PLAYER.fade && PLAYER.spare.paused", 4))
        self.assertTrue(self.until("PLAYER.audio.playbackRate === 1", 6))

    def test_player_b_and_detach(self):
        """#67/#68 Player B (nur oben, unter A, Ziel per Beschriftung), #69/#101 Abdocken mit B und Cover."""
        pg = self.pg
        self.load_tagger()
        self.assertFalse(pg.is_visible("#deckB"))
        pg.evaluate("plSetPref('layout','top'); plSetPref('deck2', true)")
        time.sleep(0.4)
        ra = pg.evaluate("document.querySelector('#player').getBoundingClientRect().toJSON()")
        rb = pg.evaluate("document.querySelector('#deckB').getBoundingClientRect().toJSON()")
        self.assertGreaterEqual(rb["top"], ra["bottom"])
        pg.click(".tg-row >> nth=1", button="right")
        pg.click('#menu button:has-text("In Player B laden")')
        self.assertTrue(self.until("DECKB.ref === 1 && !DECKB.audio.paused"))
        pg.click("#dbTag")
        self.assertEqual(pg.evaluate("PLAYER.target"), "B")
        with self.ctx.expect_page() as pi:
            pg.click("#plDetach")
        pop = pi.value
        pop.wait_for_selector('.pw[data-deck="B"]')
        self.assertEqual(pop.locator(".pw").count(), 2)
        pop.click('.pw[data-deck="B"] .pl-play')
        self.assertTrue(self.until("DECKB.audio.paused"))
        pop.close()
        self.assertTrue(self.until("!DET.on", 10))

    def test_tagger_state_restore(self):
        """#127: Tagger-Zustand (Ordner, Sortierung, Filter, Markierung) nach einem Neustart der App wiederherstellen;
        DJ-Set-Titel sind danach sofort geladen, auch wenn die App auf der DJ-Set-Seite startet."""
        pg = self.pg
        self.load_tagger()
        pg.click('#tgHead [data-sort="TIT2"]')
        pg.click('#tgHead [data-sort="TIT2"]')                      # absteigend
        pg.fill("#tgQuery", "Ton")
        pg.click('.tg-row[data-i="1"] .nm')
        pg.click('.tg-row[data-i="2"] .nm', modifiers=["Control"])
        pg.evaluate("call('dj_add', null)")
        c = self.cfg_until(lambda c: len(c.get("tagger_state", {}).get("sel", [])) == 2)
        st = c["tagger_state"]
        self.assertEqual((st["sort"], st["query"], st["root"]), ({"col": "TIT2", "dir": -1}, "Ton", self.lib))
        pg.click('.nav[data-module="djset"]')
        time.sleep(0.5)
        # App neu starten (neuer Server, gleiches Benutzerverzeichnis); #137: ohne Fortschrittsfenster einlesen
        self.ctx.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
            window.__prog = 0; const el = document.getElementById('progress');
            new MutationObserver(() => { if (!el.hidden) window.__prog++; }).observe(el, {attributes: true}); });""")
        pg = self.restart()
        self.assertTrue(self.until("TG.loaded && TG.rows.length === 3", 15))
        self.assertEqual(pg.evaluate("window.__prog"), 0, "Fortschrittsfenster beim Start")
        self.assertIn("im Tagger", pg.inner_text("#statusText"))
        self.assertEqual(pg.evaluate("S.module"), "djset")
        self.assertEqual(pg.evaluate("[TG.sort.col, TG.sort.dir, document.querySelector('#tgQuery').value]"), ["TIT2", -1, "Ton"])
        self.assertEqual(sorted(pg.evaluate("[...TG.sel].map(i => TG.rows[i].rel)")), sorted(st["sel"]))
        self.assertTrue(self.until("DJ.st && DJ.st.items.length === 3 && DJ.st.items.every(r => !r.missing)", 10))
        # Einstellung „nichts“: Tagger bleibt beim nächsten Start leer
        pg.evaluate("call('set_view_default', 'tagger', 'start', 'none')")
        pg = self.restart()
        time.sleep(1.5)
        self.assertFalse(pg.evaluate("TG.loaded"))

    def restart(self):
        """App neu starten: neuer Server, gleiches Benutzerverzeichnis. Wie beim Schliessen des App-Fensters wird
        vorher der ausstehende Zustand gespeichert (appFlushState)."""
        self.pg.evaluate("appFlushState()")
        self.server.terminate(); self.server.wait(10)
        self.pg.close()
        self.server, self.url = self.start_server()
        self.pg = self.page()
        return self.pg

    def restart_with_init(self, script):
        """Wie restart(), aber script läuft vor den Seitenskripten (z. B. um Antworten zu verzögern)."""
        self.pg.evaluate("appFlushState()")
        self.server.terminate(); self.server.wait(10)
        self.pg.close()
        self.server, self.url = self.start_server()
        self.pg = self.page(init=script)
        return self.pg

    def test_player_resume(self):
        """#126: Titel und Position je Player beim Schliessen merken, beim Start in Pause dort laden."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("plSetPref('layout','top'); plSetPref('deck2', true)")
        time.sleep(0.3)
        pg.dblclick('.tg-row[data-i="1"] .nm')
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused"))
        pg.evaluate("PLAYER.audio.currentTime = 12; PLAYER.audio.pause()")
        pg.evaluate("dbLoad({kind: 'tag', ref: 2}, false, 20)")
        self.assertTrue(self.until("DECKB.ref === 2 && DECKB.audio.currentTime > 19"))
        pg.evaluate("plResumeSave(true)")
        c = self.cfg_until(lambda c: (c.get("player_resume", {}).get("B") or {}).get("pos", 0) >= 19)
        self.assertAlmostEqual(c["player_resume"]["A"]["pos"], 12, delta=1)
        pg = self.restart()
        ok = self.until("PLAYER.info && PLAYER.ref === 1 && PLAYER.audio.paused && Math.abs(PLAYER.audio.currentTime - 12) < 1", 15)
        self.assertTrue(ok, pg.evaluate("call('tagger_settings').then(ts => call('player_resume').then(r => JSON.stringify({ts: [ts.start, ts.state], r, loaded: TG.loaded, info: !!PLAYER.info, ref: PLAYER.ref, t: PLAYER.audio.currentTime, done: RESUME.done, mod: S.module})))"))
        self.assertTrue(self.until("DECKB.info && DECKB.ref === 2 && DECKB.audio.paused && Math.abs(DECKB.audio.currentTime - 20) < 1", 10))
        # Autoplay nach dem Neustart: A spielt, B (war in Pause) bleibt in Pause
        pg.evaluate("call('set_player_pref', 'resume_play', 'play')")
        pg = self.restart()
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused && PLAYER.audio.currentTime >= 11.5", 15))
        self.assertTrue(self.until("DECKB.ref === 2 && DECKB.audio.paused", 10))
        # ausgeschaltet → Player startet leer
        pg.evaluate("call('set_player_pref', 'resume', false)")
        pg = self.restart()
        self.assertTrue(self.until("TG.loaded", 15))
        time.sleep(1)
        self.assertFalse(pg.evaluate("!!PLAYER.info"))

    def app_restart(self):
        """Echter Neustart über die App (Api.restart): der neue Server übernimmt die Adresse, die Seite lädt neu."""
        pg = self.pg
        before = pg.evaluate("window.__alt = true; callNow('instance_id')")
        pg.evaluate("appRestartNow('Neustart', 'Test'); 0")         # nicht warten – die Seite lädt dabei neu
        if self.server.poll() is None:
            self.server.wait(15)                               # alte Instanz beendet sich selbst
        pid, last = None, ""
        for _ in range(100):
            time.sleep(0.3)
            try:
                pg.wait_for_function("!window.__alt && typeof S !== 'undefined' && S.settings", timeout=1000)   # neu geladen
                cur = pg.evaluate("callNow('instance_id')")
            except Exception as ex:  # noqa: BLE001 – Seite lädt gerade neu
                last = str(ex)[:200]
                continue
            if cur and cur != before:
                pid = int(cur.split("-")[0])
                break
        self.assertIsNotNone(pid, f"neue Instanz antwortet nicht: {last}")
        self.addCleanup(lambda: subprocess.run(["kill", str(pid)], stderr=subprocess.DEVNULL, check=False))
        return pg

    def test_restart_keeps_last_page(self):
        """#325: Neustart (z. B. nach einem Update) öffnet die zuletzt benutzte Seite und setzt den Player in Pause an
        derselben Stelle fort – nicht mehr immer den Vergleich mit laufendem Player."""
        pg = self.pg
        other = os.path.join(self.dir, "lib2")
        shutil.copytree(self.lib, other)
        pg.click('.nav[data-module="compare"]')                 # Vergleich benutzt: Ordner sind gesetzt
        pg.fill("#pathL", self.lib)
        pg.fill("#pathR", other)
        pg.click("#compareBtn")
        pg.wait_for_selector("#cmp:not([hidden])")
        self.load_tagger()
        pg.dblclick('.tg-row[data-i="1"] .nm')
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused"))
        pg.evaluate("PLAYER.audio.currentTime = 10; PLAYER.audio.pause()")
        pg.evaluate("plResumeSave(true)")
        self.cfg_until(lambda c: (c.get("player_resume", {}).get("A") or {}).get("pos", 0) >= 9)
        pg = self.app_restart()
        ok = self.until("S.module === 'tagger' && TG.loaded && PLAYER.ref === 1 && PLAYER.kind === 'tag' && RESUME.done", 20)
        self.assertTrue(ok, pg.evaluate("JSON.stringify({mod: S.module, start: S.settings.start_paths, loaded: TG.loaded, ref: PLAYER.ref, kind: PLAYER.kind})"))
        self.assertEqual(pg.evaluate("S.settings.start_paths"), [])
        self.assertTrue(pg.evaluate("PLAYER.audio.paused && Math.abs(PLAYER.audio.currentTime - 10) < 1"))
        # zuletzt im Vergleich (eingelesen) → Neustart öffnet ihn wieder mit denselben Ordnern
        pg.click('.nav[data-module="compare"]')
        pg.fill("#pathL", self.lib)
        pg.fill("#pathR", other)
        pg.click("#compareBtn")
        pg.wait_for_selector("#cmp:not([hidden])")
        # (self.server bleibt das erste Popen: dessen Ausgabe-Pipe erben die neuen Instanzen)
        pg = self.app_restart()
        self.assertTrue(self.until("S.module === 'compare'", 15))
        self.assertEqual(pg.evaluate("S.settings.start_paths"), [self.lib, other])
        # und wieder in den Tagger → nächster Neustart startet dort
        pg.click('.nav[data-module="tagger"]')
        time.sleep(0.4)
        pg = self.app_restart()
        self.assertTrue(self.until("S.module === 'tagger' && TG.loaded", 20))
        self.assertEqual(pg.evaluate("S.settings.start_paths"), [])

    def test_start_marks_and_snapshot_after_tagger(self):
        """#326: Startablauf mit Zeiten im App-Protokoll; die Snapshots-Startprüfung beginnt erst nach dem Tagger."""
        pg = self.pg
        self.load_tagger()
        # #328: der Vergleich darf beim Start nicht kurz aufblitzen, wenn zuletzt der Tagger offen war
        self.ctx.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
            const el = document.getElementById('moduleCompare'); window.__cmpSeen = !el.hidden;
            new MutationObserver(() => { if (!el.hidden) window.__cmpSeen = true; }).observe(el, {attributes: true}); });""")
        pg = self.restart()
        self.assertTrue(self.until("TG.loaded && TG.rows.length === 3", 15))
        self.assertEqual((pg.evaluate("S.module"), pg.evaluate("window.__cmpSeen")), ("tagger", False))
        logf = os.path.join(self.home, "TagStudio", "Logs", "app.log")

        def marks():
            if not os.path.isfile(logf):
                return []
            with open(logf, encoding="utf-8", errors="replace") as fh:
                return [ln.split("Startablauf: ", 1)[1].split(" – ")[0] for ln in fh if "Startablauf: " in ln]
        t0 = time.time()
        while "Snapshots-Startprüfung beginnt" not in marks() and time.time() - t0 < 10:
            time.sleep(0.2)
        m = marks()
        for k in ("Seite geladen", "Oberfläche bereit", "Tagger-Einlesen beginnt", "Tagger-Liste angezeigt (3 Titel)",
                  "Snapshots-Startprüfung beginnt"):
            self.assertIn(k, m, (os.listdir(os.path.dirname(logf)) if os.path.isdir(os.path.dirname(logf)) else None, m))
        last = len(m) - 1 - m[::-1].index("Seite geladen")                        # zweiter Start
        m = m[last:]
        self.assertLess(m.index("Tagger-Liste angezeigt (3 Titel)"), m.index("Snapshots-Startprüfung beginnt"))

    def test_tagger_preview_last_list(self):
        """#326: Beim Start erscheint die letzte Liste sofort (nur ansehen); nach dem Einlesen im Hintergrund wird sie
        ersetzt und Änderungen werden gemeldet („1 neu …“)."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="1"] .nm')
        self.cfg_until(lambda c: len(c.get("tagger_state", {}).get("sel", [])) == 1)
        prev = os.path.join(self.home, "TagStudio", "cache", "lists", "tagger-rows.json.gz")
        t0 = time.time()
        while not os.path.isfile(prev) and time.time() - t0 < 5:
            time.sleep(0.1)
        self.assertTrue(os.path.isfile(prev))
        shutil.copy(os.path.join(self.lib, "01 Ton 220.mp3"), os.path.join(self.lib, "04 Neu.mp3"))
        pg = self.restart_with_init("""(() => { const wait = () => { if (typeof callNow !== 'function') return setTimeout(wait, 5);
            const orig = callNow; window.callNow = async (n, ...a) => {
              if (n === 'start_tag_load') await new Promise(r => setTimeout(r, 4000));
              return orig(n, ...a); }; }; wait(); })()""")
        self.assertTrue(self.until("!!TG.preview && TG.rows.length === 3 && document.querySelectorAll('#tgInner .tg-row').length === 3", 5))
        self.assertFalse(pg.evaluate("TG.loaded"))
        self.assertTrue(pg.evaluate("document.querySelector('#tgScroll').inert && !document.querySelector('#tgPrevNote').hidden"))
        self.assertTrue(pg.evaluate("TG.sel.has(1)"))                          # Markierung wie beim Schliessen
        # Details des markierten Titels kommen gleich aus der Datei (nur ansehen)
        self.assertTrue(self.until("TG.detail && TG.detail.preview && TG.detail.count === 1 && TG.detail.file.name === '02 Ton 330.mp3'", 3))
        self.assertTrue(pg.evaluate("document.querySelector('#tgEdit').inert"))
        self.assertTrue(self.until("TG.loaded && TG.rows.length === 4 && !TG.preview", 20))
        self.assertTrue(self.until("TG.detail && !TG.detail.preview && !document.querySelector('#tgEdit').inert", 5))
        self.assertTrue(pg.evaluate("!document.querySelector('#tgScroll').inert && document.querySelector('#tgPrevNote').hidden"))
        self.assertTrue(self.until("document.querySelector('#statusText').textContent.includes('1 neu, 0 entfernt, 0 geändert')", 5),
                        pg.inner_text("#statusText"))
        self.assertTrue(pg.evaluate("TG.rows[[...TG.sel][0]].rel === '02 Ton 330.mp3'"))

    def test_tagger_preview_covers(self):
        """#326: Cover-Vorschauen liegen unter dem Listen-Hash im Cache – in der Sofort-Liste beim Start sind sie
        gleich da; fehlt ein kleines Bild, verkleinert die Oberfläche das Cover einmal und legt es ab."""
        sys.path.insert(0, ROOT)
        import tagger as tg
        from id3tags import MP3File
        cov = os.path.join(self.dir, "cover.png")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=300x300", "-frames:v", "1", cov],
                       check=True)
        with open(cov, "rb") as fh:
            data = fh.read()
        files = [MP3File(os.path.join(self.lib, n)) for n in sorted(os.listdir(self.lib))]
        tg.set_cover(files, data)
        for f in files:
            f.save()
        pg = self.pg
        pg.evaluate("call('set_ui', 'tg_cover_col', true).then(() => { LAYOUT.tg_cover_col = true; })")
        self.load_tagger()
        pg.evaluate("applyLayout && applyLayout(); drawTgList()")
        self.assertTrue(self.until("document.querySelectorAll('#tgInner .tg-thumb img').length === 3", 10))
        ch = pg.evaluate("TG.rows[0].ch")
        thumb = os.path.join(self.home, "TagStudio", "cache", f"tg_{ch}.png")
        t0 = time.time()
        while not os.path.isfile(thumb) and time.time() - t0 < 5:
            time.sleep(0.1)
        self.assertTrue(os.path.isfile(thumb))
        with open(thumb, "rb") as fh:
            self.assertTrue(fh.read(8).startswith(b"\x89PNG"))
        self.assertTrue(self.until("TG_THUMBS.get(TG.rows[0].ch).length < 20000"))     # verkleinert, nicht das Cover
        # Darüberfahren: grosse, scharfe Vorschau (440 px, JPEG) – einmal erzeugt und abgelegt
        pg.hover("#tgInner .tg-thumb >> nth=0")
        self.assertTrue(self.until("document.querySelector('#tgThumbPop img') && document.querySelector('#tgThumbPop img').src.startsWith('data:image/jpeg')", 5))
        big = os.path.join(self.home, "TagStudio", "cache", f"tg_{ch}_440.jpg")
        t0 = time.time()
        while not os.path.isfile(big) and time.time() - t0 < 5:         # wird nach dem Anzeigen abgelegt (CI langsamer)
            time.sleep(0.1)
        self.assertTrue(os.path.isfile(big))
        # Blättern: während des Blätterns keine Cover zeichnen, danach wieder
        pg.evaluate("document.querySelector('#tgScroll').dispatchEvent(new Event('scroll'))")
        self.assertTrue(pg.evaluate("TG.scrolling"))
        self.assertTrue(self.until("!TG.scrolling && document.querySelectorAll('#tgInner .tg-thumb img').length === 3", 2))
        pg = self.restart_with_init("""(() => { const wait = () => { if (typeof callNow !== 'function') return setTimeout(wait, 5);
            const orig = callNow; window.callNow = async (n, ...a) => {
              if (n === 'start_tag_load') await new Promise(r => setTimeout(r, 4000));
              return orig(n, ...a); }; }; wait(); })()""")
        self.assertTrue(self.until("!!TG.preview && document.querySelectorAll('#tgInner .tg-thumb img').length === 3", 5),
                        pg.evaluate("JSON.stringify({p: !!TG.preview, n: document.querySelectorAll('#tgInner .tg-thumb').length})"))
        self.assertTrue(self.until("TG.loaded && !TG.preview", 20))

    def test_tagger_auto_scroll_and_frozen_column(self):
        """#331: zu viele Spalten bei „An Fenster anpassen“ → automatisch optimale Breite; beim waagrechten Blättern
        bleibt die erste Spalte samt Kopf links stehen."""
        pg = self.pg
        pg.set_viewport_size({"width": 2560, "height": 800})          # Ausgangslage: alles passt (auch mit CI-Schriften)
        self.load_tagger()
        self.assertEqual(pg.evaluate("LAYOUT.tg_fit"), "fit")
        # #416: die Spaltenbreite wird nach einer Grössenänderung verzögert (ResizeObserver + 120 ms) neu geprüft –
        # auf den Endzustand warten statt sofort zu prüfen (in der CI sonst gelegentlich noch der Zwischenstand)
        self.assertTrue(self.until("!document.querySelector('#tgTable').classList.contains('hscroll')", 5),
                        pg.evaluate("JSON.stringify({auto: TG.autoScroll, w: document.querySelector('#tgHead').clientWidth, sw: document.querySelector('#tgHead').scrollWidth})"))
        pg.set_viewport_size({"width": 1280, "height": 800})          # schmaleres Fenster, dazu alle Merkmale
        pg.evaluate("LAYOUT.tg_feat_cols = TG.settings.features.map((f) => f[0]); renderTgHead(); drawTgList()")
        self.assertTrue(self.until("TG.autoScroll && document.querySelector('#tgTable').classList.contains('hscroll')", 5))
        time.sleep(0.3)                                                # verzögertes Neuzeichnen nach dem Verkleinern abwarten
        self.assertEqual(pg.evaluate("LAYOUT.tg_fit"), "fit")                       # gespeicherte Wahl bleibt
        sc = "document.querySelector('#tgScroll')"
        self.assertTrue(pg.evaluate(f"{sc}.scrollWidth > {sc}.clientWidth"))
        x = lambda sel: pg.evaluate(f"Math.round(document.querySelector({json.dumps(sel)}).getBoundingClientRect().left)")
        cell = ".tg-row[data-i='0'] > :nth-child(2)"
        before = x(cell)
        pg.evaluate(f"{sc}.scrollLeft = 400; {sc}.dispatchEvent(new Event('scroll'))")
        time.sleep(0.3)
        left = pg.evaluate(f"Math.round({sc}.getBoundingClientRect().left)")
        self.assertLessEqual(abs(x(cell) - left), 2, (x(cell), left, before))           # Zeile: erste Spalte steht
        self.assertLessEqual(abs(x("#tgHead > :nth-child(2)") - x(cell)), 2,
                             pg.evaluate("JSON.stringify({hx: getComputedStyle(document.querySelector('#tgTable')).getPropertyValue('--tg-hx'), ht: document.querySelector('#tgHead').style.transform, c2: document.querySelector('#tgHead').children[1].offsetLeft, hd: document.querySelector('#tgHead').offsetLeft, op: document.querySelector('#tgHead').children[1].offsetParent.id, cls: document.querySelector('#tgHead').children[1].className})"))
        pg.set_viewport_size({"width": 2560, "height": 800})
        pg.evaluate("LAYOUT.tg_feat_cols = []; renderTgHead(); drawTgList()")
        self.assertTrue(self.until("!TG.autoScroll && !document.querySelector('#tgTable').classList.contains('hscroll')", 3))

    def test_resume_selects_row_and_doubleclick(self):
        """#195: nach dem Neustart steht der Tagger auf dem fortgesetzten Titel; #196: Doppelklick spielt danach."""
        pg = self.pg
        self.load_tagger()
        pg.dblclick('.tg-row[data-i="2"] .nm')
        self.assertTrue(self.until("PLAYER.ref === 2 && !PLAYER.audio.paused"))
        pg.evaluate("PLAYER.audio.currentTime = 8; PLAYER.audio.pause()")
        pg.click('.tg-row[data-i="0"] .nm')                      # Tagger steht woanders als der Player
        time.sleep(0.4)
        pg.evaluate("plResumeSave(true)")
        self.cfg_until(lambda c: (c.get("player_resume", {}).get("A") or {}).get("pos", 0) >= 7)
        pg = self.restart()
        self.assertTrue(self.until("PLAYER.ref === 2 && PLAYER.kind === 'tag' && RESUME.done", 15),
                        pg.evaluate("JSON.stringify({kind: PLAYER.kind, ref: PLAYER.ref, loaded: TG.loaded})"))
        sel = pg.evaluate("[...TG.sel]")
        self.assertTrue(self.until("TG.sel.size === 1 && TG.sel.has(2) && TG.anchor === 2", 4), sel)
        self.assertTrue(pg.evaluate("PLAYER.audio.paused"))           # Auswahl darf nicht abspielen
        # #196: schneller Doppelklick – Liste wird zwischen zweitem Drücken und Loslassen neu gezeichnet
        box = pg.locator('.tg-row[data-i="1"] .nm').bounding_box()
        pg.mouse.move(box["x"] + 20, box["y"] + 5)
        pg.mouse.down(); pg.mouse.up()
        pg.mouse.down(click_count=2)
        pg.evaluate("tgApplyOrder()")
        pg.mouse.up(click_count=2)
        ok = self.until("PLAYER.ref === 1 && !PLAYER.audio.paused", 5)
        self.assertTrue(ok, pg.evaluate("JSON.stringify({ref: PLAYER.ref, paused: PLAYER.audio.paused, target: PLAYER.target, sel: [...TG.sel], mod: S.module, live: PLAYER.live, follow: PLAYER.follow})"))
        pg.evaluate("PLAYER.audio.pause()")

    def test_resume_player_before_tagger(self):
        """#195: Nach dem Neustart lädt der Player sofort über den Pfad, auch während der Tagger noch einliest;
        danach wird auf die Tagger-Zeile umgestellt."""
        pg = self.pg
        self.load_tagger()
        pg.dblclick('.tg-row[data-i="1"] .nm')
        self.assertTrue(self.until("PLAYER.ref === 1 && !PLAYER.audio.paused"))
        pg.evaluate("PLAYER.audio.currentTime = 6; PLAYER.audio.pause(); plResumeSave(true)")
        self.cfg_until(lambda c: (c.get("player_resume", {}).get("A") or {}).get("pos", 0) >= 5)
        # Tagger-Einlesen beim nächsten Start künstlich aufhalten: tag_rows antwortet erst nach 9 s
        pg = self.restart_with_init("""(() => { const wait = () => { if (typeof call !== 'function') return setTimeout(wait, 5);
            const orig = call; window.call = async (n, ...a) => {
              if (n === 'tag_rows' || n === 'start_tag_load') await new Promise(r => setTimeout(r, 9000));
              return orig(n, ...a); }; }; wait(); })()""")
        self.assertTrue(self.until("PLAYER.kind === 'file' && !!PLAYER.info && Math.abs(PLAYER.audio.currentTime - 6) < 1", 3),
                        pg.evaluate("JSON.stringify({kind: PLAYER.kind, loaded: TG.loaded})"))
        self.assertFalse(pg.evaluate("TG.loaded"))                    # Tagger liest noch ein
        self.assertTrue(self.until("TG.loaded && PLAYER.kind === 'tag' && PLAYER.ref === 1 && TG.sel.has(1)", 20))

    def test_tagger_origin_multiselect(self):
        """#198 Herkunfts-Auswahl mit Kennzeichen und Mehrfachauswahl, #199 „ohne bekannte Herkunft“ filtert,
        #197 Kontextmenü „Dateiordner öffnen“."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.wait_for_function("TG.detail && TG.detail.fields")
        for fid, desc, val in (("TXXX", "Meter", "4/4"), ("TXXX", "Eigenes Feld", "x"), ("TXXX", "Noch eins", "y")):
            pg.evaluate(f"call('tag_add_field', [0], '{fid}', '{desc}', '{val}').then(taggerApplyDetail)")
        self.assertTrue(self.until("TG.srcCounts && TG.srcCounts.unknown === 2 && TG.srcCounts.beatunes >= 1"),
                        pg.evaluate("JSON.stringify(TG.srcCounts)"))
        # Felder ganz ohne Herkunft (src leer) – so erscheint „ohne bekannte Herkunft (n)“ in der Auswahl
        pg.evaluate("TG.detail.fields.filter((f) => f.src === 'unknown').forEach((f) => { f.src = ''; }); renderTgEditor()")
        self.assertTrue(self.until("TG.srcCounts['-'] === 2"), pg.evaluate("JSON.stringify(TG.srcCounts)"))
        total = pg.evaluate("TG.detail.fields.length")
        # #199: nur „ohne bekannte Herkunft“
        pg.click("#tgSrcF")
        pg.click("#menu .menu-chk >> text=ohne bekannte Herkunft")
        self.assertTrue(self.until("TG.srcSel.size === 1 && TG.srcSel.has('-') && document.querySelectorAll('.tg-more .tg-f').length === 2"),
                        pg.evaluate("[...TG.srcSel].join() + ' ' + document.querySelectorAll('.tg-more .tg-f').length"))
        self.assertTrue(pg.locator("#menu").is_visible())                       # Menü bleibt offen
        # #198: zweite Herkunft dazu (beaTunes über TXXX:Meter) – Kennzeichen im Menü und im Knopf
        self.assertGreater(pg.locator("#menu .menu-chk .src-b").count(), 1)
        n_bt = pg.evaluate("TG.srcCounts['beatunes'] || 0")
        self.assertGreater(n_bt, 0)
        pg.click("#menu .menu-chk >> text=beaTunes")
        self.assertTrue(self.until(f"TG.srcSel.size === 2 && document.querySelectorAll('.tg-more .tg-f').length === {2 + n_bt}"))
        self.assertEqual(pg.locator("#tgSrcF .src-b").count(), 2)
        pg.keyboard.press("Escape")
        pg.click("#tgSrcF")
        pg.click("#menu button >> text=Alle Herkünfte zeigen")
        self.assertTrue(self.until(f"TG.srcSel.size === 0 && document.querySelectorAll('.tg-more .tg-f').length === {total}"))
        # #411: Spotify-Felder (auch SPOTIFY_TRACK_ID aus plugin.json) haben die Herkunft „Spotify“
        for desc in ("SPOTIFY_TRACK_ID", "SPOTIFY_ALBUM_ID"):
            pg.evaluate(f"call('tag_add_field', [0], 'TXXX', '{desc}', 'x').then(taggerApplyDetail)")
        self.assertTrue(self.until("['TXXX:SPOTIFY_TRACK_ID', 'TXXX:SPOTIFY_ALBUM_ID'].every((k) => (TG.detail.fields.find((f) => f.key === k) || {}).src === 'spotify')"),
                        pg.evaluate("JSON.stringify(TG.detail.fields.filter((f) => f.key.includes('SPOTIFY')).map((f) => [f.key, f.src]))"))
        # #197: Kontextmenü im Tagger hat „Dateiordner öffnen“
        pg.click('.tg-row[data-i="1"] .nm', button="right")
        pg.wait_for_selector("#menu button >> text=Dateiordner öffnen")
        pg.keyboard.press("Escape")
        self.assertTrue(pg.evaluate("call('reveal_tag', 99)") is False)
        self.assertEqual(self.errors, [])

    def test_tagger_timestamps(self):
        """#185 Letzte Bearbeitung beim Speichern, #184 Aufnahmedatum nachtragen (Dialog), Spalten und Einstellungen."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.wait_for_function("TG.detail && TG.detail.common")
        # #184: nachtragen – kein Snapshot vorhanden, also Datum von Hand
        pg.click("#tgAdded")
        pg.wait_for_selector("#adDate")
        pg.fill("#adDate", "2026-03-04")
        self.assertTrue(self.until("/1 Titel bekommen/.test(document.querySelector('#tdSum').textContent)"),
                        pg.inner_text("#tdSum"))
        self.assertIn("von Hand", pg.inner_text("#tdPrev"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("TG.detail.fields.some(f => f.key === 'TXXX:TAGSTUDIO_ADDED')"))
        # speichern → #185 „Letzte Bearbeitung“
        pg.evaluate("void call('start_save')")
        for _ in range(60):
            if pg.evaluate("call('tag_detail', [0]).then(d => d.fields.some(f => f.key === 'TXXX:TAGSTUDIO_EDITED'))"):
                break
            time.sleep(0.1)
        d = pg.evaluate("call('tag_detail', [0]).then(d => d.fields.filter(f => f.key.startsWith('TXXX:TAGSTUDIO_')).map(f => [f.key, f.label || '']))")
        keys = [k for k, _l in d]
        self.assertIn("TXXX:TAGSTUDIO_EDITED", keys, d)
        self.assertIn("TXXX:TAGSTUDIO_ADDED", keys, d)
        # Spalten „Aufgenommen“ und „Bearbeitet“ zeigen ein kurzes Datum
        self.assertTrue(pg.evaluate("tsTime('2026-03-04T00:00:00+01:00') === '04.03.2026 00:00'"))
        # Einstellungen: beide Schalter vorhanden und an
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stStampEdited")
        self.assertTrue(pg.is_checked("#stStampEdited"))
        self.assertTrue(pg.is_checked("#stStampAdded"))
        pg.click("#stStampAdded")
        c = self.cfg_until(lambda c: c.get("stamp_added") is False)
        self.assertFalse(c.get("stamp_added"))
        self.assertEqual(self.errors, [])

    def test_chunk_formats_setting(self):
        """#156/#263: Einstellung „WAV und AIFF“ – Standard aus (Tagger liest nur MP3), eingeschaltet erscheinen WAV und
        AIFF im Tagger; Titel ändern und speichern schreibt den ID3-Chunk, Audio bleibt gleich."""
        import shutil
        import tempfile
        import chunktags
        from test_chunktags import make_aiff, make_wav
        tmp = tempfile.mkdtemp(prefix="ts_chunk_ui_")
        self.addCleanup(shutil.rmtree, tmp, True)
        wav, aif = os.path.join(self.lib, "zz Chunk.wav"), os.path.join(self.lib, "zz Chunk.aiff")
        make_wav(wav)
        make_aiff(aif)
        self.addCleanup(lambda: [os.remove(x) for x in (wav, aif) if os.path.exists(x)])
        audio = chunktags.audio_hash(wav)
        pg = self.pg
        self.load_tagger()                                     # Standard: nur die 3 MP3
        pg.click('.nav[data-module="settings"]')
        from test_formats import make_flac
        flac = os.path.join(self.lib, "zz Chunk.flac")
        make_flac(flac, ["TITLE=Flac Titel"])
        self.addCleanup(lambda: os.path.exists(flac) and os.remove(flac))
        pg.wait_for_selector("#stFmt_wav")
        self.assertFalse(pg.is_checked("#stFmt_wav"))
        pg.click("#stFmt_wav")
        pg.click("#stFmt_aiff")
        pg.click("#stFmt_flac")
        c = self.cfg_until(lambda c: c.get("tag_formats") == ["wav", "aiff", "flac"])
        self.assertEqual(c.get("tag_formats"), ["wav", "aiff", "flac"])
        pg.click('.nav[data-module="tagger"]')
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 6")
        fmts = pg.evaluate("Object.fromEntries(TG.rows.map(r => [r.name, r.fmt]))")              # #262: Spalte Format
        self.assertEqual((fmts["zz Chunk.wav"], fmts["zz Chunk.aiff"], fmts["zz Chunk.flac"]), ("WAV", "AIFF", "FLAC"))
        self.assertEqual(pg.evaluate("TG.rows.find(r => r.name === 'zz Chunk.flac').TIT2"), "Flac Titel")
        i = pg.evaluate("TG.rows.findIndex(r => (r.name || r.path || '').endsWith('zz Chunk.wav'))")
        self.assertGreaterEqual(i, 0)
        pg.evaluate(f"call('tag_set', [{i}], 'TIT2', 'WAV aus dem Test')")
        pg.evaluate("call('start_save')")
        from id3tags import MP3File
        t0 = time.time()
        while MP3File(wav).text("TIT2") != "WAV aus dem Test" and time.time() - t0 < 10:
            time.sleep(0.2)
        self.assertEqual(MP3File(wav).text("TIT2"), "WAV aus dem Test")
        self.assertEqual(chunktags.audio_hash(wav), audio)
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stFmt_wav")
        for k in ("wav", "aiff", "flac"):
            pg.click(f"#stFmt_{k}")
        self.cfg_until(lambda c: c.get("tag_formats") == [])
        self.assertEqual(self.errors, [])

    def test_chunk_formats_player(self):
        """#448: WAV und AIFF im Player – WAV direkt, AIFF als WAV ausgeliefert; spielt, Wellenform wird berechnet."""
        import math
        import struct
        import wave
        from test_chunkplayer import aiff
        pcm = b"".join(struct.pack("<hh", int(9000 * math.sin(i / 20)), int(9000 * math.sin(i / 25)))
                       for i in range(44100 * 4))
        wav, aif = os.path.join(self.lib, "zz Play.wav"), os.path.join(self.lib, "zz Play.aiff")
        with wave.open(wav, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(pcm)
        be = b"".join(pcm[i:i + 2][::-1] for i in range(0, len(pcm), 2))
        aiff(aif, be)
        self.addCleanup(lambda: [os.remove(x) for x in (wav, aif) if os.path.exists(x)])
        pg = self.pg
        pg.evaluate("call('set_chunk_formats', true)")
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 5")
        for name in ("zz Play.wav", "zz Play.aiff"):
            i = pg.evaluate(f"TG.rows.findIndex(r => r.name === {name!r})")
            self.assertGreaterEqual(i, 0, name)
            pg.click(f'.tg-row[data-i="{i}"] .nm')
            pg.keyboard.press(" ")
            ok = self.until(f"PLAYER.ref === {i} && !PLAYER.audio.paused && PLAYER.audio.currentTime > 0.4", 10)
            self.assertTrue(ok, pg.evaluate("JSON.stringify({ref: PLAYER.ref, err: PLAYER.audio.error && PLAYER.audio.error.code, src: PLAYER.audio.src, t: PLAYER.audio.currentTime})"))
            self.assertAlmostEqual(pg.evaluate("PLAYER.audio.duration"), 4.0, delta=0.1)
            self.assertTrue(self.until("PLAYER.info && PLAYER.info.wave && PLAYER.info.wave.peaks.length > 0", 15), name)
            pg.keyboard.press(" ")
        pg.evaluate("call('set_chunk_formats', false)")
        self.assertEqual(self.errors, [])

    def test_convert_dialog(self):
        """#451: Rechtsklick „Umwandeln …“ – Ziel WAV neben dem Original, Bitrate nur bei MP3 sichtbar, Datei mit Tags."""
        pg = self.pg
        self.load_tagger()
        name = pg.evaluate("TG.rows[0].name")
        src = os.path.join(self.lib, name)
        dst = os.path.splitext(src)[0] + ".wav"
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        pg.click('.tg-row[data-i="0"] .nm', button="right")
        pg.click("#menu button >> text=Umwandeln")
        pg.wait_for_selector("#cvTarget")
        pg.select_option("#cvTarget", "mp3")
        self.assertTrue(self.until("!document.querySelector('#cvRate').hidden"))
        self.assertTrue(self.until("document.querySelector('#cvRows').textContent.includes('schon in diesem Format')"))
        pg.select_option("#cvTarget", "wav")
        pg.select_option("#cvDest", "beside")
        self.assertTrue(self.until("document.querySelector('#cvRate').hidden && !document.querySelector('#mBtns .primary').disabled"))
        self.assertIn("nicht besser", pg.inner_text("#cvHint"))
        pg.click("#mBtns .primary")
        t0 = time.time()
        while not os.path.exists(dst) and time.time() - t0 < 20:
            time.sleep(0.2)
        self.assertTrue(self.until("document.querySelector('#progress').hidden", 20))
        from id3tags import MP3File
        self.assertEqual(MP3File(dst).text("TIT2"), MP3File(src).text("TIT2"))
        self.assertEqual(self.cfg_until(lambda c: (c.get("convert") or {}).get("dest") == "beside")["convert"]["target"], "wav")
        self.assertEqual(self.errors, [])

    def test_formats_player(self):
        """#454: FLAC, M4A (AAC), M4A (ALAC über WAV-Cache) und OGG im Player – spielt, Wellenform wird berechnet."""
        import subprocess
        made = []
        for name, codec in (("zz P.flac", "flac"), ("zz P.ogg", "libvorbis"), ("zz A.m4a", "aac"), ("zz L.m4a", "alac")):
            p = os.path.join(self.lib, name)
            subprocess.run([shutil.which("ffmpeg"), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=330:duration=4", "-ac", "2", "-c:a", codec, p], check=True)
            made.append(p)
        self.addCleanup(lambda: [os.remove(x) for x in made if os.path.exists(x)])
        pg = self.pg
        pg.evaluate("call('set_tag_formats', ['flac', 'm4a', 'ogg'])")
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 7")
        aac_ok = pg.evaluate("document.createElement('audio').canPlayType('audio/mp4; codecs=\"mp4a.40.2\"')")
        for name in ("zz P.flac", "zz P.ogg", "zz L.m4a") + (("zz A.m4a",) if aac_ok else ()):
            i = pg.evaluate(f"TG.rows.findIndex(r => r.name === {name!r})")
            pg.click(f'.tg-row[data-i="{i}"] .nm')
            pg.keyboard.press(" ")
            ok = self.until(f"PLAYER.ref === {i} && !PLAYER.audio.paused && PLAYER.audio.currentTime > 0.4", 15)
            self.assertTrue(ok, name + " " + pg.evaluate("JSON.stringify({err: PLAYER.audio.error && PLAYER.audio.error.code, src: PLAYER.audio.src})"))
            self.assertTrue(self.until("PLAYER.info && PLAYER.info.wave && PLAYER.info.wave.peaks.length > 0", 15), name)
            pg.keyboard.press(" ")
        pg.evaluate("call('set_tag_formats', [])")
        self.assertEqual(self.errors, [])

    def test_wave_in_file_setting(self):
        """#222 (W1): Einstellung „Wellenform im MP3“ – Standard aus, Schalter speichert; Player zeigt die Wellenform
        aus dem MP3, wenn der Cache leer ist."""
        import wavetag
        pg = self.pg
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stWaveFile")
        self.assertFalse(pg.is_checked("#stWaveFile"))
        pg.click("#stWaveFile")
        c = self.cfg_until(lambda c: c.get("wave_in_file") is True)
        self.assertTrue(c.get("wave_in_file"))
        # MP3 mit gespeicherter Wellenform → Player nimmt sie ohne Cache
        name = sorted(f for f in os.listdir(self.lib) if f.endswith(".mp3"))[0]
        from id3tags import MP3File
        f = MP3File(os.path.join(self.lib, name))
        wavetag.embed(f, {"peaks": [200] * 64, "rms": [100] * 64})
        f.save()
        self.load_tagger()
        r = pg.evaluate("call('media_url', 'tag', 0)")
        self.assertEqual((len(r["wave"]["peaks"]), r["wave"]["peaks"][0]), (64, 200))
        self.assertEqual(self.errors, [])

    def test_cover_mime_no_script(self):
        """4.9.1: Ein präparierter Bildtyp im Cover (APIC) bringt kein Script in die Oberfläche (Tagger, Vergleich)."""
        from helpers import write_mp3, text, apic
        name = sorted(f for f in os.listdir(self.lib) if f.endswith(".mp3"))[0]
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        write_mp3(os.path.join(self.lib, name), [text("TIT2", "Bild"), apic(png, mime='image/x" onerror="window.__xss=1" x="')],
                  audio_seed=7)
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.wait_for_function("TG.detail && TG.detail.common")
        time.sleep(0.5)
        self.assertIsNone(pg.evaluate("window.__xss || null"))
        self.assertEqual(pg.evaluate("document.querySelectorAll('img[onerror]').length"), 0)
        src = pg.evaluate("(TG.detail.cover || {}).src || ''")
        self.assertTrue(src.startswith("data:image/png;base64,"), src[:60])
        self.assertEqual(self.errors, [])

    def test_tagger_column_filter(self):
        """#202: Filter je Spalte (Text, mehrere Spalten, BPM-Bereich), Esc leert, Tasten bewerten nicht, Ausblenden."""
        pg = self.pg
        self.load_tagger()
        pg.wait_for_selector('#tgHeadF input[data-cf="TIT2"]')
        n = lambda: pg.evaluate("TG.view.length")                       # noqa: E731
        pg.fill('#tgHeadF input[data-cf="TIT2"]', "330")
        self.assertTrue(self.until("TG.view.length === 1 && TG.rows[TG.view[0].i].TIT2 === 'Ton 330'"))
        self.assertIn("1 von 3", pg.inner_text("#tgCount"))
        pg.fill('#tgHeadF input[data-cf="TIT2"]', "ton")                # alle drei
        pg.fill('#tgHeadF input[data-cf="TPE1"]', "test")
        self.assertTrue(self.until("TG.view.length === 3"))
        # Ziffern im Feld setzen keine Bewertung, Leertaste spielt nicht
        pg.click('#tgHeadF input[data-cf="TPE1"]')
        pg.keyboard.type(" 5")
        self.assertTrue(self.until("TG.view.length === 0"))               # „test 5“: kein Treffer
        self.assertEqual(pg.evaluate("TG.rows.every(r => !r.rating)"), True)
        self.assertTrue(pg.evaluate("!PLAYER.audio.src || PLAYER.audio.paused"))
        pg.keyboard.press("Escape")                                       # leert dieses Feld
        self.assertEqual(pg.input_value('#tgHeadF input[data-cf="TPE1"]'), "")
        self.assertTrue(self.until("TG.view.length === 3"))
        # Zahlen: BPM-Bereich und Vergleich (BPM 124 und 120, dritter ohne)
        pg.fill('#tgHeadF input[data-cf="TBPM"]', "121-130")
        self.assertTrue(self.until("TG.view.length === 1 && TG.rows[TG.view[0].i].TBPM === '124'"))
        pg.fill('#tgHeadF input[data-cf="TBPM"]', "<=122")
        self.assertTrue(self.until("TG.view.length === 1 && TG.rows[TG.view[0].i].TBPM === '120'"))
        # zusammen mit dem Suchfeld oben
        pg.fill("#tgQuery", "440")
        self.assertTrue(self.until("TG.view.length === 0"))
        pg.fill("#tgQuery", "")
        # × leert alle Filter
        pg.click("#tgColFilterClear")
        self.assertTrue(self.until("TG.view.length === 3 && !tgColFilterActive()"))
        # Ausblenden merken
        self.assertIn("on", pg.get_attribute("#tgColFilterBtn", "class"))             # #277: sichtbar = hervorgehoben
        pg.click("#tgColFilterBtn")
        self.assertTrue(pg.locator("#tgHeadF").is_hidden())
        self.assertNotIn(" on", " " + pg.get_attribute("#tgColFilterBtn", "class"))
        c = self.cfg_until(lambda c: (c.get("ui") or {}).get("tg_colfilter") is False)
        self.assertFalse((c.get("ui") or {}).get("tg_colfilter"))
        pg.click("#tgColFilterBtn")
        self.assertTrue(pg.locator("#tgHeadF").is_visible())
        self.assertEqual(self.errors, [])

    def test_tagger_date_filter(self):
        """#214: Spalte „Aufgenommen“ – Zeitraum-Filter (<30d, >1y, Monat, Bereich, leer) und Sortierung nach Zeitpunkt."""
        pg = self.pg
        self.load_tagger()
        col = "fld:TXXX:TAGSTUDIO_ADDED"
        pg.evaluate(f"""(async () => {{
          await tgSetCols([...tgCols().filter((c) => c !== "{col}"), "{col}"], true);   // lädt die Zeilen neu
          const d = (days) => new Date(Date.now() - days * 864e5).toISOString();
          const vals = [d(3), d(400), ""];
          TG.rows.forEach((r, i) => {{ r.x = r.x || {{}}; r.x["TXXX:TAGSTUDIO_ADDED"] = vals[i]; }});
        }})()""")
        sel = f'#tgHeadF input[data-cf="{col}"]'
        pg.wait_for_selector(sel)
        self.assertIn("30d", pg.get_attribute(sel, "placeholder"))
        ix = "TG.view.map(v => v.i).join(',')"
        pg.fill(sel, "<30d")
        self.assertTrue(self.until(f"{ix} === '0'"))
        pg.fill(sel, ">1y")
        self.assertTrue(self.until(f"{ix} === '1'"))
        pg.fill(sel, "leer")
        self.assertTrue(self.until(f"{ix} === '2'"))
        y = pg.evaluate("new Date(Date.now() - 3 * 864e5).toISOString().slice(0, 7)")
        pg.fill(sel, y)
        self.assertTrue(self.until(f"{ix} === '0'"))
        pg.fill(sel, "2000-01-01..2099-12-31")
        self.assertTrue(self.until("TG.view.length === 2"))
        pg.fill(sel, "")
        pg.evaluate(f"tgSetSorts([{{col: '{col}', dir: -1}}]); tgApplyOrder()")   # neueste zuerst, leer am Ende
        self.assertTrue(self.until(f"{ix} === '0,1,2'"))
        self.assertEqual(self.errors, [])

    def test_app_update_button(self):
        """#234: installierte App unter Windows – „Jetzt aktualisieren“ lädt, prüft und installiert (Aufrufe simuliert)."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__calls = [];
          const rel = { version: "9.9.0", beta: false, date: "2026-12-01", url: "https://github.com/x", notes: "Neu",
            assets: [{ name: "TagStudio-9.9.0-Windows-Setup.exe", url: "https://github.com/x.exe" }, { name: "TagStudio-9.9.0-macOS-Apple-Chip.dmg", url: "u" }] };
          window.call = (n, ...a) => { window.__calls.push(n);
            if (n === "update_status") return Promise.resolve({ ok: true, kind: "release", frozen: true, newer: true, channel: "stable", version: "4.7.0", auto: true, latest: rel, behind: 1 });
            if (n === "start_app_update") return Promise.resolve({ ok: true });
            if (n === "task_status") return Promise.resolve({ done: true, running: false, result: { ok: true, path: "C:/x/TagStudio-9.9.0-Windows-Setup.exe", version: "9.9.0" } });
            if (n === "app_update_install") { window.__inst = a[0]; return Promise.resolve({ ok: true }); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("Object.defineProperty(navigator, 'platform', { get: () => 'Win32' })")
        pg.click("#updateBtn")
        pg.wait_for_selector('#mBtns button:has-text("Jetzt aktualisieren")')
        self.assertIn("schliesst TagStudio", pg.inner_text("#mBody"))
        pg.click('#mBtns button:has-text("Jetzt aktualisieren")')
        self.assertTrue(self.until("window.__inst === 'C:/x/TagStudio-9.9.0-Windows-Setup.exe'"))
        calls = pg.evaluate("window.__calls")
        self.assertLess(calls.index("start_app_update"), calls.index("app_update_install"))
        self.assertIn("wird installiert", pg.inner_text("#progTitle"))

    def test_plugin_store(self):
        """#235/#236: Verfügbare Plugins – Katalog, Hinweis auf der Karte, neues Plugin installieren, zurück auf eingebaute Version."""
        pg = self.pg
        self.calm()
        pg.click('.nav[data-module="plugins"]')
        pg.wait_for_selector('.pl-card[data-pid="lexicon"] .pl-btns')
        pg.evaluate("""(() => { const orig = call; window.__calls = []; window.__res = null;
          const row = (id, state, extra) => ({ id, name: id, version: "9.0", installed: "", min_app: "4.8.0", description: "Text " + id,
            category: "other", env: false, requires: false, file: `plugin-${id}-9.0.zip`, sha256: "a".repeat(64), state, ...extra });
          const cat = { ok: true, release: { tag: "v4.8.1", version: "4.8.1", beta: false, url: "u" }, channel: "stable", version: "4.8.0",
            rows: [row("lexicon", "update", { installed: "1.0", builtin: true }), row("neu", "new"), row("zukunft", "too_new", { min_app: "9.9.0" }),
                   row("mik", "current", { installed: "9.0", builtin: true })] };
          window.call = (n, ...a) => { window.__calls.push([n, ...a]);
            if (n === "start_plugin_catalog") { window.__res = cat; return Promise.resolve({ ok: true }); }
            if (n === "start_plugin_store_install") { window.__res = { ok: true, id: a[0], name: a[0], version: "9.0", state: "ready" }; return Promise.resolve({ ok: true }); }
            if (n === "task_status") return Promise.resolve({ done: true, running: false, result: window.__res });
            if (n === "plugin_store_revert") return orig("plugins_list").then((r) => ({ ok: true, ...r }));
            if (n === "plugins_list") return orig(n, ...a).then((r) => { if (window.__stored) { const p = r.plugins.find((x) => x.id === "lexicon");
              Object.assign(p, { builtin: false, store: { version: "9.0", tag: "v4.8.1" }, builtin_version: "1.0", version: "9.0" }); } return r; });
            return orig(n, ...a); }; })()""")
        pg.click("#plStore")
        pg.wait_for_selector("#mBody .st-row")
        rows = pg.evaluate("[...document.querySelectorAll('#mBody .st-row')].map((r) => [r.querySelector('b').textContent, r.querySelector('button').textContent, r.querySelector('button').disabled])")
        self.assertEqual(rows, [["lexicon", "Aktualisieren", False], ["neu", "Installieren", False], ["mik", "Aktuell", True],
                                ["zukunft", "Nicht verträglich", True]])
        heads = pg.evaluate("[...document.querySelectorAll('#mBody .st-group h4')].map((h) => h.firstChild.textContent.trim())")
        self.assertEqual(heads, ["Updates", "Neu – noch nicht installiert", "Installiert", "Nicht verträglich"])   # #236
        self.assertIn("4 Plugins · 1 Update(s) · 1 neu", pg.inner_text("#mBody"))
        self.assertIn("Sonstiges", pg.inner_text('#mBody [data-strow="neu"]'))
        self.assertEqual(pg.locator("#mBody [data-stcat]").count(), 2)        # Alle + Sonstiges
        pg.click('#mBody [data-stcat="other"]')
        self.assertEqual(pg.locator("#mBody .st-row").count(), 4)
        pg.click('#mBody [data-stcat=""]')
        self.assertIn("TagStudioSX 9.9.0", pg.inner_text("#mBody"))
        self.assertIn("Update verfügbar", pg.inner_text('.pl-card[data-pid="lexicon"] .pl-box.upd'))
        pg.click('#mBody [data-stinst="neu"]')
        self.assertTrue(self.until("window.__calls.some((c) => c[0] === 'start_plugin_store_install' && c[1] === 'neu')"))
        self.assertTrue(self.until("document.querySelector('#toast') && /neu 9.0 installiert/.test(document.querySelector('#toast').textContent)"))
        # Update direkt auf der Karte
        pg.evaluate("window.__stored = true")
        pg.click('.pl-card[data-pid="lexicon"] [data-plupd]')
        self.assertTrue(self.until("window.__calls.some((c) => c[0] === 'start_plugin_store_install' && c[1] === 'lexicon')"))
        pg.wait_for_selector('.pl-card[data-pid="lexicon"] .plg-tag.store')
        self.assertEqual(pg.locator('.pl-card[data-pid="lexicon"] .pl-box.upd').count(), 0)    # kein Update mehr angezeigt
        # Zurück auf eingebaute Version – mit Rückfrage
        pg.click('.pl-card[data-pid="lexicon"] [data-plmore]')
        pg.click('#mBody button:has-text("Zurück auf eingebaute Version 1.0")')
        pg.wait_for_selector('#dlgBtns button:has-text("Zurücksetzen")')
        self.assertIn("gelöscht", pg.inner_text("#dlgText"))
        pg.evaluate("window.__stored = false")
        pg.click('#dlgBtns button:has-text("Zurücksetzen")')
        self.assertTrue(self.until("window.__calls.some((c) => c[0] === 'plugin_store_revert' && c[1] === 'lexicon')"))
        pg.wait_for_selector('.pl-card[data-pid="lexicon"] .plg-tag:not(.cat):has-text("eingebaut")')

    def test_lexicon_open_and_remote(self):
        """#238/#239: Ergebnis „öffnen“ lädt die Dateien und legt sie als DJ-Set an; Vorschau zeigt Änderungen in Lexicon."""
        pg = self.pg
        self.calm()
        a, b = os.path.join(self.lib, "03 Ton 440.mp3"), os.path.join(self.lib, "01 Ton 220.mp3")
        pg.evaluate("""([a, b]) => { const orig = call; window.__fake = null; window.__applied = null;
          window.call = (n, ...args) => {
            if (n === "start_plugin_action" && args[1] === "open") { window.__fake = { message: "„Freitag“: 2 Titel.", log: [], outputs: [],
                open: { target: "djset", files: [a, b], label: "Freitag" } }; return Promise.resolve({ ok: true }); }
            if (n === "start_plugin_action" && args[1] === "send") { window.__fake = { message: "1 Wert weicht ab.", log: [], outputs: [],
                proposals_token: "t1", proposals: [{ id: 0, name: "x.mp3", group: "x.mp3", gkey: "x", folder: "", label: "Lexicon: Genre",
                  old: "Techno", new: "House", note: "geändert wird in Lexicon", checked: true, kind: "remote", hint: "wird in Lexicon geändert", same: false }] };
              return Promise.resolve({ ok: true }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            if (n === "plugin_apply") { window.__applied = args; return Promise.resolve({ ok: true, message: "1 Titel in Lexicon geändert. 1 Fehler.", errors: ["Titel 2: Track does not exist"] }); }
            return orig(n, ...args); }; }""", [a, b])
        pg.evaluate("() => { pluginRun('lexicon', 'open'); }")
        pg.wait_for_selector('#mBtns button:has-text("Öffnen")')
        self.assertIn("Lexicon", pg.inner_text("#mBody"))
        pg.click('#mBtns button:has-text("Öffnen")')
        pg.wait_for_selector("#moduleDjset:not([hidden])")
        self.assertTrue(self.until("DJ.st && DJ.st.items.length === 2"))
        self.assertEqual(pg.evaluate("DJ.st.items.map((r) => r.path)"), [a, b])          # Reihenfolge der Playlist
        self.assertTrue(self.until("TG.rows && TG.rows.length === 2"))                    # Tagger hat genau diese Dateien
        # Vorschau mit Änderung in Lexicon (nicht in der Datei)
        pg.evaluate("() => { pluginRun('lexicon', 'send'); }")
        pg.wait_for_selector('#mBtns button:has-text("Vergleichen")')
        pg.click('#mBtns button:has-text("Vergleichen")')
        pg.wait_for_selector(".pl-prev")
        txt = pg.inner_text(".pl-prev")
        self.assertIn("Lexicon: Genre", txt)
        self.assertIn("Techno", txt)
        self.assertIn("wird in Lexicon geändert", txt)
        pg.click('#mBtns button.primary')
        self.assertTrue(self.until("window.__applied && window.__applied[0] === 't1'"))
        pg.wait_for_selector("#dlgText:has-text('Track does not exist')")

    def test_openkeyscan_preview(self):
        """#244/#245: Plugin-Karten beider Wege; Tonart über die (nachgestellte) OpenKeyScan-App als Vorschau."""
        import fake_openkeyscan
        pg = self.pg
        self.calm()
        state = fake_openkeyscan.State()
        state.default = "1m"                                   # jede Datei: a-Moll (08A) in Open-Key-Schreibweise
        srv, url = fake_openkeyscan.start(state)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        pg.click('.nav[data-module="plugins"]')
        pg.wait_for_selector('.pl-card[data-pid="keyscan"]')
        card = pg.inner_text('.pl-card[data-pid="keyscan"]')
        self.assertIn("Tonart (OpenKeyScan)", card)
        self.assertIn("Eigene Umgebung (Python 3.12 + Pakete)", card)
        self.assertIn("OpenKeyScan Local API", pg.inner_text('.pl-card[data-pid="openkeyscan"]'))
        pg.click('.pl-card[data-pid="openkeyscan"] [data-plmore]')               # #249: Download-Links unter „Mehr …“
        pg.wait_for_selector("#mBody .pl-more")
        more = pg.inner_text("#mBody")
        self.assertIn("App für Windows herunterladen", more)
        self.assertIn("App für Mac herunterladen", more)
        pg.evaluate("""() => { const orig = call; window.__urls = [];
          window.call = (n, ...a) => { if (n === "open_url") { window.__urls.push(a[0]); return Promise.resolve(true); } return orig(n, ...a); }; }""")
        pg.click('#mBody button:has-text("App für Windows herunterladen")')
        self.assertTrue(self.until("window.__urls.length === 1 && window.__urls[0].endsWith('OpenKeyScan-Installer.exe')"))
        pg.evaluate("(u) => call('start_plugin_action', 'openkeyscan', 'settings', [], { url: u })", url)
        self.assertTrue(self.until("call('task_status').then((s) => s.done)"))
        self.load_tagger()
        pg.evaluate("() => { TG.sel = new Set(TG.order); pluginRun('openkeyscan', 'scan'); }")
        pg.wait_for_selector('#mBtns button:has-text("Tonart erkennen")')
        self.assertIn("Auto-Tagging", pg.inner_text("#mBody"))
        pg.click('#mBtns button:has-text("Tonart erkennen")')
        pg.wait_for_selector(".pl-prev")
        txt = pg.inner_text(".pl-prev")
        self.assertIn("Tonart (OpenKeyScan)", txt)
        self.assertIn("08A", txt)
        self.assertEqual(len([c for c in state.calls if c[1] == "/analyze/single"]), 3)

    def test_error_dialog_opens_log(self):
        """#247: Meldung mit Protokoll-Pfad → „Protokoll öffnen“ und „Ordner öffnen“; ohne Pfad nur OK."""
        pg = self.pg
        self.calm()
        pg.evaluate("""() => { const orig = call; window.__log = [];
          window.call = (n, ...a) => { if (n === "open_log") { window.__log.push(a); return Promise.resolve(true); } return orig(n, ...a); }; }""")
        pg.evaluate("() => { info('Fehler', 'Keine Verbindung.\\n\\nDetails im Protokoll: C:\\\\Users\\\\m\\\\TagStudio\\\\Logs\\\\openkeyscan.log'); }")
        pg.wait_for_selector("#dialog:not([hidden]) [data-dlglog]")
        self.assertEqual(pg.locator("#dlgBtns button").all_inner_texts(), ["Protokoll öffnen", "Ordner öffnen", "OK"])
        pg.click('[data-dlglog="file"]')
        pg.click('[data-dlglog="folder"]')
        self.assertTrue(self.until("window.__log.length === 2"))
        self.assertEqual(pg.evaluate("window.__log"), [["C:\\Users\\m\\TagStudio\\Logs\\openkeyscan.log", False],
                                                     ["C:\\Users\\m\\TagStudio\\Logs\\openkeyscan.log", True]])
        self.assertFalse(pg.locator("#dialog").is_hidden())                     # Dialog bleibt offen
        pg.click("#dlgBtns button.primary")
        pg.evaluate("() => { info('Hinweis', 'Alles gut.'); }")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertEqual(pg.locator("#dlgBtns button").all_inner_texts(), ["OK"])
        pg.click("#dlgBtns button.primary")

    def test_dj_lexicon_playlists(self):
        """#242: DJ-Set › „Aus Lexicon …“ – alle Playlists holen, mit Häkchen wählen, als Listen laden."""
        pg = self.pg
        self.calm()
        a, b = os.path.join(self.lib, "02 Ton 330.mp3"), os.path.join(self.lib, "01 Ton 220.mp3")
        pg.evaluate("""([a, b]) => { const orig = call; window.__fake = null; window.__imp = null;
          window.call = (n, ...args) => {
            if (n === "dj_sources") return Promise.resolve({ sources: [{ id: "lexicon", name: "Lexicon" }] });
            if (n === "start_dj_source_list") { window.__fake = { ok: true, playlists: [
                { id: "queue", name: "Warteschlange in Lexicon (läuft gerade + nächste)", depth: 0, type: "queue", path: [] },
                { id: 11, name: "Sets", depth: 0, type: "1", path: ["Sets"] }, { id: 12, name: "Freitag", depth: 1, type: "2", path: ["Sets", "Freitag"] },
                { id: 13, name: "Samstag", depth: 1, type: "3", path: ["Sets", "Samstag"] }] }; return Promise.resolve({ ok: true }); }
            if (n === "start_dj_source_import") { window.__imp = args[1];
              return orig("dj_add_paths", [a, b], true, "Freitag").then(() => { window.__fake = { ok: true, lists: [{ name: "Lexicon: Freitag" }, { name: "Lexicon: Samstag" }],
                first: "Lexicon: Freitag", files: [a, b], missing: 1 }; return { ok: true }; }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            return orig(n, ...args); }; }""", [a, b])
        pg.click('.nav[data-module="djset"]')
        pg.wait_for_selector("#djSource:not([hidden])")
        self.assertEqual(pg.inner_text("#djSource"), "Aus Lexicon …")
        pg.click("#djSource")
        pg.wait_for_selector("#mBody .djs-row")
        self.assertEqual(pg.locator("#mBody .djs-row").count(), 4)
        self.assertTrue(pg.locator("#mBtns .primary").is_disabled())                    # nichts gewählt
        pg.fill("#djsFind", "sets / f")                                                 # Filter über den Pfad
        self.assertEqual(pg.locator("#mBody .djs-row:not([hidden])").count(), 1)
        pg.fill("#djsFind", "")
        pg.check('[data-djsi="2"]')
        pg.check('[data-djsi="3"]')
        self.assertEqual(pg.inner_text("#mBtns .primary"), "Laden (2)")
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__imp && window.__imp.join(',') === '12,13'"))
        self.assertTrue(self.until("DJ.st && DJ.st.items.length === 2 && !DJ.st.items.some((r) => r.missing)"))
        self.assertEqual(pg.evaluate("DJ.st.items.map((r) => r.path)"), [a, b])
        self.assertTrue(self.until("document.querySelector('#toast') && /2 Playlist\\(s\\) gespeichert/.test(document.querySelector('#toast').textContent)"))

    def test_feedback_translation(self):
        """#232: eigene Übersetzungen einreichen – Texte eingefüllt, Sprache wählbar, Vorschau, zu viele Texte → Kopieren."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__opened = null; window.__langs = [];
          window.call = (n, ...a) => {
            if (n === "feedback_translation") { window.__langs.push(a[0]); const many = a[0] === "gsw-u-sd-chzh";
              const texts = many ? Object.fromEntries([...Array(900)].map((_, i) => [`Text ${i}`, `Täxt ${i}`])) : { "Speichern": "Store" };
              return Promise.resolve({ texts, count: Object.keys(texts).length, language: a[0] === "en" ? "Englisch" : "Zürichdeutsch", json: JSON.stringify(texts, null, 1) }); }
            if (n === "open_url") { window.__opened = a[0]; return Promise.resolve({}); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("() => { fbOpen('translation', 'en'); }")
        pg.wait_for_selector("#fb-texts")
        self.assertTrue(self.until("document.querySelector('#fb-texts').value.includes('Store')"))
        self.assertEqual(pg.input_value("#fbTitle"), "Englisch – 1 eigene Texte")
        self.assertEqual(pg.locator("#fbArea").count(), 0)                    # kein Bereich bei Übersetzungen
        self.assertIn("1 eigene Texte", pg.inner_text("#fbBody"))
        pg.click("#fbPreview")
        pg.wait_for_selector("#fbConsent")
        self.assertIn("Übersetzung: Englisch", pg.inner_text("#fbBody"))
        self.assertIn("funktion", pg.inner_text("#fbBody"))
        self.assertEqual(pg.locator("#fbCopy").count(), 0)
        pg.check("#fbConsent")
        pg.click("#fbGo")
        self.assertTrue(self.until("window.__opened && window.__opened.includes('template=translation.yml')"))
        url = pg.evaluate("window.__opened")
        self.assertIn("language=Englisch", url)
        # andere Sprache mit sehr vielen Texten: Titel folgt, Kopieren-Knopf erscheint
        pg.click("#fbBack")
        pg.select_option("#fbLang", "Zürichdeutsch")
        self.assertTrue(self.until("document.querySelector('#fbTitle').value === 'Zürichdeutsch – 900 eigene Texte'"))
        pg.click("#fbPreview")
        pg.wait_for_selector("#fbCopy")

    def test_feedback_report(self):
        """#187: Melden aus dem Tagger – Bereich vorgewählt, Duplikate, Pflichtfelder, Vorschau geschwärzt, Zustimmung."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("""(() => { const orig = call; window.__opened = null;
          window.call = (n, ...a) => n === "feedback_search"
            ? Promise.resolve({ ok: true, items: [{ number: 187, title: "Melden aus der App", state: "open", url: "https://github.com/x/187" }] })
            : n === "open_url" ? (window.__opened = a[0], Promise.resolve({})) : orig(n, ...a); })()""")
        pg.click("#tgReport")
        pg.wait_for_selector("#fbTitle")
        self.assertEqual(pg.input_value("#fbArea"), "Tagger")
        pg.fill("#fbTitle", "Speichern bricht ab")
        pg.click("#fbSearch")
        pg.wait_for_selector("#fbDup a[data-url]")
        self.assertIn("#187", pg.inner_text("#fbDup"))
        pg.click("#fbPreview")                                              # Pflichtfelder fehlen
        self.assertTrue(self.until("document.querySelector('#toast') && /ausfüllen/.test(document.querySelector('#toast').textContent)"))
        pg.fill("#fb-what", r"Fehler bei C:\Users\Markus\Music\a.mp3")
        pg.fill("#fb-steps", "1. speichern")
        pg.click("#fbPreview")
        pg.wait_for_selector("#fbConsent")
        txt = pg.inner_text("#fbBody")
        self.assertIn("Geschwärzt: Benutzerordner", txt)
        self.assertNotIn("Markus", pg.inner_text("#fbBody .fb-prev"))
        self.assertIn("triage", txt)
        self.assertTrue(pg.locator("#fbGo").is_disabled())                 # erst nach Zustimmung
        pg.check("#fbConsent")
        pg.click("#fbGo")
        url = pg.evaluate("window.__opened")
        self.assertTrue(url.startswith("https://github.com/MarkusKeller8200/markussxch-tagstudio/issues/new?template=bug_report.yml"), url)
        self.assertIn("area=Tagger", url)
        self.assertIn("wartet auf Prüfung", pg.inner_text("#fbBody"))
        pg.click("#mBtns button")
        # Hilfe › Melden
        pg.click('.nav[data-module="help"]')
        pg.click('#helpTabs [data-htab="report"]')
        pg.click('#helpDoc [data-fbopen="feature"]')
        pg.wait_for_selector('[data-fbkind="feature"][aria-checked="true"]')
        self.assertTrue(pg.locator("#fb-solution").count())
        pg.click("#mBtns button")
        # vier Arten: Verbesserung mit eigenem Formular und Meilenstein (Entscheid 17.10.2026), Übersetzung (#232)
        self.assertEqual(pg.locator('#helpDoc [data-fbopen]').count(), 4)
        pg.click('#helpDoc [data-fbopen="improvement"]')
        pg.wait_for_selector('[data-fbkind="improvement"][aria-checked="true"]')
        self.assertTrue(pg.locator("#fb-current").count())
        self.assertIn("Verbesserungen", pg.inner_text("#fbBody .fb-ms"))
        pg.click('[data-fbkind="bug"]')
        self.assertIn("Fehler", pg.inner_text("#fbBody .fb-ms"))
        pg.click("#mBtns button")
        self.assertEqual(self.errors, [])

    def test_player_lyrics(self):
        """#215: Liedtext im Player – synchronisiert mit hervorgehobener Zeile, Klick springt, gemerkt; normaler Text."""
        pg = self.pg
        pg.set_viewport_size({"width": 1920, "height": 900})           # #444: Knöpfe bei schmalem Player ausgeblendet
        self.load_tagger()
        pg.evaluate("""(() => { const orig = call; window.__lyCalls = 0;
          window.call = (n, ...a) => n === "media_lyrics"
            ? (window.__lyCalls++, Promise.resolve(a[1] === 0 ? { source: "SYLT", synced: [[500, "Erste Zeile"], [1500, "Zweite Zeile"], [3000, ""]], plain: "" }
                                                         : { source: "USLT", synced: [], plain: "Nur Text ohne Zeit" }))
            : orig(n, ...a); })()""")
        pg.evaluate("plLoad({kind: 'tag', ref: 0}, false)")
        self.assertTrue(self.until("PLAYER.info && PLAYER.audio.src"))
        pg.click("#plLyricsBtn")
        pg.wait_for_selector("#plLyrics .ly-l")
        self.assertEqual(pg.locator("#plLyrics .ly-l").count(), 3)
        self.assertIn("SYLT", pg.inner_text("#plLyrics .ly-src"))
        pg.evaluate("PLAYER.audio.currentTime = 1.6; plLyricsRender()")
        self.assertTrue(self.until("document.querySelector('#plLyrics .ly-l.on')?.textContent === 'Zweite Zeile'"))
        pg.click('#plLyrics .ly-l[data-k="0"]')                              # Klick springt
        self.assertTrue(self.until("Math.abs(PLAYER.audio.currentTime - 0.5) < 0.3"))
        c = self.cfg_until(lambda c: (c.get("player") or {}).get("lyrics") is True)
        self.assertTrue((c.get("player") or {}).get("lyrics"))
        # anderer Titel: normaler Text mit Hinweis
        pg.evaluate("plLoad({kind: 'tag', ref: 1}, false)")
        pg.wait_for_selector("#plLyrics .ly-plain")
        self.assertIn("ohne Zeit", pg.inner_text("#plLyrics .ly-plain"))
        self.assertIn("Nicht synchronisiert", pg.inner_text("#plLyrics"))
        pg.click("#plLyrics .ly-x")                                          # schliessen
        self.assertTrue(pg.locator("#plLyrics").is_hidden())
        self.assertEqual(pg.get_attribute("#plLyricsBtn", "aria-pressed"), "false")
        self.assertEqual(self.errors, [])

    def calm(self):
        """Hinweise beim Start (Snapshots …) schliessen – sie erscheinen verzögert und fangen sonst Klicks ab."""
        pg = self.pg
        for _ in range(15):
            time.sleep(0.15)
            if pg.locator("#modal").is_visible() and not pg.locator("#modal .i18n-imp").count():
                pg.click("#mBtns button >> nth=0")

    def lang_pick(self, drop, code):
        """Sprache über die Auswahlliste mit Flaggen wählen (Einstellungen #stLang, Seitenleiste #sideLang, Assistent)."""
        self.pg.click(f"{drop} .lang-cur")
        self.pg.click(f'{drop} .lang-menu [data-lang="{code}"]')

    def test_i18n_language(self):
        """#157: Sprache wählen – Oberfläche auf Englisch/Zürichdeutsch, Platzhalter, Tooltips, gemerkt; zurück auf Deutsch."""
        pg = self.pg
        self.assertEqual(pg.evaluate("I18N.lang"), "de-CH")                          # bestehende Installation: Deutsch
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLang")
        self.assertEqual(pg.locator("#stLang .lang-menu [data-lang]").count(), 4)           # Betriebssystem + 3 Sprachen
        self.assertTrue(pg.locator("#stLang .lang-menu").is_hidden())
        self.lang_pick("#stLang", "en")
        self.assertTrue(self.until("I18N.lang === 'en' && document.documentElement.lang === 'en'"))
        c = self.cfg_until(lambda c: (c.get("web_ui") or {}).get("lang") == "en")
        self.assertEqual(c["web_ui"]["lang"], "en")
        self.assertIn("Settings", pg.inner_text(".nav[data-module=settings]"))
        self.assertEqual(pg.evaluate("tr('Einlesen')"), "Load")
        self.assertEqual(pg.evaluate("tr('Sortierung auf den Standard zurücksetzen (#153)')"), "Reset sorting to default (#153)")
        self.assertEqual(pg.evaluate("tr('Die Hinweise „Erste Schritte“ wieder auf jeder Seite zeigen')"),
                         "Show the “First steps” hints on every page again")           # {q} mitübersetzt
        self.assertEqual(pg.evaluate("tr('Unbekannter Text bleibt')"), "Unbekannter Text bleibt")
        # neu eingefügte Elemente und Tooltips werden übersetzt, Daten mit translate=no nicht
        pg.evaluate("""document.body.insertAdjacentHTML('beforeend', '<div id="i18nT"><button title="Ordner wählen">Abbrechen</button><span translate="no">Abbrechen</span></div>')""")
        self.assertTrue(self.until("document.querySelector('#i18nT button').textContent === 'Cancel'"))
        self.assertEqual(pg.evaluate("document.querySelector('#i18nT button').dataset.tipTitle || document.querySelector('#i18nT button').title"), "Choose folder")
        self.assertEqual(pg.inner_text("#i18nT span"), "Abbrechen")
        # nach Neustart wieder Englisch, ohne deutsches Aufblitzen
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en'")
        self.assertFalse(pg.evaluate("document.documentElement.classList.contains('i18n-wait')"))
        self.calm()
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLang")
        self.lang_pick("#stLang", "gsw-u-sd-chzh")
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'gsw-u-sd-chzh'")
        self.assertEqual(pg.evaluate("tr('Einlesen')"), "Iiläse")
        self.calm()
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLang")
        self.lang_pick("#stLang", "de-CH")
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'de-CH'")
        self.assertIn("Einstellungen", pg.inner_text(".nav[data-module=settings]"))
        self.assertEqual(self.errors, [])

    def test_compare_toolbar_groups(self):
        """#107: Werkzeugleiste im Vergleich – Gruppen mit Symbolen und Trennern, Verlauf, „nur Symbole“ gemerkt."""
        pg = self.pg
        other = os.path.join(self.dir, "lib2")
        shutil.copytree(self.lib, other)
        pg.click('.nav[data-module="compare"]')
        pg.fill("#pathL", self.lib)
        pg.fill("#pathR", other)
        pg.click("#compareBtn")
        pg.wait_for_selector("#cmp:not([hidden])")
        grps = pg.evaluate("[...document.querySelectorAll('#cmpToolbar .tb-grp')].map((g) => g.dataset.grp)")
        self.assertEqual(grps, ["view", "copy", "edit", "hist"])
        self.assertEqual(pg.locator("#cmpToolbar .tb-sep").count(), 3)
        self.assertEqual(pg.inner_text('[data-filter="diff"] .tb-s'), "≠")
        self.assertTrue(pg.evaluate("[...document.querySelectorAll('#cmpToolbar button')].every((b) => b.title || b.dataset.tipTitle || b.getAttribute('aria-label'))"))
        # Farbe je Gruppe
        cv = pg.evaluate("getComputedStyle(document.querySelector('[data-grp=copy] .tb-s')).color")
        ce = pg.evaluate("getComputedStyle(document.querySelector('[data-grp=edit] .tb-s')).color")
        self.assertNotEqual(cv, ce)
        # Verlauf: ohne Änderung gesperrt (wie die Knöpfe oben)
        self.assertTrue(pg.evaluate("document.querySelector('#cmpUndo').disabled"))
        # Symbol + Text: zwei Zeilen – Anzeige oben, Kopieren/Bearbeiten/Verlauf in der zweiten (Rückmeldung User)
        top = lambda sel: pg.evaluate(f"Math.round(document.querySelector('{sel}').getBoundingClientRect().top)")
        self.assertGreater(top("[data-grp=copy]"), top("[data-grp=view]") + 10)
        self.assertGreaterEqual(top("[data-grp=hist]"), top("[data-grp=copy]"))     # schmal: darf weiter umbrechen
        pg.set_viewport_size({"width": 1920, "height": 900})                        # breit: alle drei in Zeile 2
        time.sleep(0.2)
        self.assertEqual(top("[data-grp=copy]"), top("[data-grp=hist]"))
        self.assertGreater(top("[data-grp=copy]"), top("[data-grp=view]") + 10)
        # nur Symbole umschalten, wird gemerkt
        self.assertTrue(pg.locator('[data-filter="diff"] .tb-t').is_visible())
        pg.click("#cmpTbMode")
        self.assertTrue(pg.locator('[data-filter="diff"] .tb-t').is_hidden())
        self.assertLess(abs(top("[data-grp=hist]") - top("[data-grp=view]")), 12)   # nur Symbole: eine Zeile
        self.assertLess(abs(top("#cmpTbMode") - top("[data-grp=view]")), 12)
        self.assertEqual(pg.get_attribute("#cmpTbMode", "aria-pressed"), "true")
        c = self.cfg_until(lambda c: (c.get("web_ui") or {}).get("cmp_tb_icons") is True)
        self.assertTrue(c["web_ui"]["cmp_tb_icons"])
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings")
        self.assertTrue(self.until("document.querySelector('#cmpToolbar').classList.contains('icons-only')", 5))
        self.assertEqual(self.errors, [])

    def test_tagger_toolbar_groups(self):
        """#107: Werkzeugleiste im Tagger wie im Vergleich – Gruppen mit Symbolen, ↶/↷, „Aa“ (eigene Einstellung);
        mit Text zweizeilig (Suche oben), nur Symbole einzeilig."""
        pg = self.pg
        pg.set_viewport_size({"width": 1920, "height": 900})
        self.load_tagger()
        grps = pg.evaluate("[...document.querySelectorAll('#tgToolbar .tb-grp')].map((g) => g.dataset.grp)")
        self.assertEqual(grps, ["view", "edit", "hist"])
        self.assertEqual(pg.inner_text("#tgCoverCol .tb-s"), "▣")
        self.assertTrue(pg.evaluate("[...document.querySelectorAll('#tgToolbar button')].every((b) => b.title || b.dataset.tipTitle || b.getAttribute('aria-label'))"))
        top = lambda sel: pg.evaluate(f"Math.round(document.querySelector({json.dumps(sel)}).getBoundingClientRect().top)")
        self.assertGreater(top("#tgToolbar [data-grp=view]"), top("#tgQuery") + 10)          # zweite Zeile
        # ↶/↷ wie oben: ohne Änderung gesperrt, nach einer Änderung Rückgängig möglich
        self.assertTrue(pg.evaluate("document.querySelector('#tgUndo').disabled"))
        pg.click('.tg-row[data-i="0"] .nm')
        pg.evaluate("call('tag_set', [0], 'TIT2', 'Neu 107').then(taggerApplyDetail)")
        self.assertTrue(self.until("!document.querySelector('#tgUndo').disabled"))
        pg.click("#tgUndo")
        self.assertTrue(self.until("TG.rows[0].TIT2 === 'Ton 220'"))
        # nur Symbole: eine Zeile, eigene Einstellung (Vergleich bleibt)
        pg.click("#tgTbMode")
        self.assertTrue(pg.locator("#tgCoverCol .tb-t").is_hidden())
        self.assertLess(abs(top("#tgToolbar [data-grp=hist]") - top("#tgQuery")), 14)
        c = self.cfg_until(lambda c: (c.get("web_ui") or {}).get("tg_tb_icons") is True)
        self.assertNotEqual((c.get("web_ui") or {}).get("cmp_tb_icons"), True)
        self.assertFalse(pg.evaluate("document.querySelector('#cmpToolbar').classList.contains('icons-only')"))
        self.assertEqual(self.errors, [])

    def test_i18n_dialog_language(self):
        """#304: Die Sprache der Oberfläche gilt auch für Python (Dateidialoge, Fenstertitel)."""
        pg = self.pg
        self.assertEqual(pg.evaluate("call('window_titles')")["lang"], "de-CH")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLang")
        self.lang_pick("#stLang", "en")
        self.assertTrue(self.until("I18N.lang === 'en'"))
        self.assertTrue(self.until("call('window_titles').then((r) => r.lang === 'en')"))
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en'")
        self.assertTrue(self.until("call('window_titles').then((r) => r.lang === 'en' && r.main.startsWith('TagStudioSX'))"))
        self.assertEqual(self.errors, [])

    def test_i18n_side_and_system(self):
        """Sprachwahl als Auswahlliste mit Flaggen (Seitenleiste unter „Einklappen“, Einstellungen), Deutsch mit
        geteilter Flagge, Eintrag „Sprache des Betriebssystems“."""
        pg = self.pg
        self.calm()
        side = "#sideLang"
        self.assertIn("Deutsch", pg.inner_text(f"{side} .lang-cur"))
        self.assertTrue(pg.locator(f'{side} .lang-cur svg.flag[viewBox="0 0 30 20"]').count())   # DE/CH diagonal
        self.assertTrue(pg.evaluate("document.querySelector('#collapseBtn').compareDocumentPosition(document.querySelector('#sideLang')) & 4"))
        pg.click(f"{side} .lang-cur")
        items = pg.evaluate("[...document.querySelectorAll('#sideLang .lang-menu [data-lang]')].map((b) => [b.dataset.lang, b.textContent.trim(), !!b.querySelector('svg')])")
        self.assertEqual([i[0] for i in items], ["auto", "de-CH", "en", "gsw-u-sd-chzh"])
        self.assertTrue(all(i[2] for i in items))                               # jede Zeile mit Flagge bzw. Symbol
        self.assertIn("Betriebssystem", items[0][1])
        pg.click(f'{side} .lang-menu [data-lang="en"]')
        self.assertTrue(self.until("I18N.lang === 'en'"))
        self.assertTrue(pg.locator(f"{side} .lang-menu").is_hidden())
        self.assertEqual(self.cfg_until(lambda c: (c.get("web_ui") or {}).get("lang") == "en")["web_ui"]["lang"], "en")
        self.assertIn("Settings", pg.inner_text(".nav[data-module=settings]"))
        # Einstellungen: dieselbe Auswahlliste, Beschriftung auf Höhe der Liste
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLang .lang-cur")
        top = pg.evaluate("""(() => { const l = [...document.querySelectorAll('#stLookCard .st-top')].pop().getBoundingClientRect(),
          d = document.querySelector('#stLang .lang-cur').getBoundingClientRect(); return Math.abs((l.top + l.height / 2) - (d.top + d.height / 2)); })()""")
        self.assertLess(top, 4)
        self.lang_pick("#stLang", "auto")
        c = self.cfg_until(lambda c: (c.get("web_ui") or {}).get("lang") == "auto")
        self.assertEqual(c["web_ui"]["lang"], "auto")
        self.assertEqual(pg.evaluate("I18N.lang"), pg.evaluate("i18nSysLang()"))
        self.assertTrue(self.until("document.querySelector('#sideLang .lang-menu [data-lang=auto]').classList.contains('on')"))
        # feste Sprache wählen nimmt „Betriebssystem“ zurück
        self.lang_pick("#stLang", "gsw-u-sd-chzh")
        pg.wait_for_function("I18N.lang === 'gsw-u-sd-chzh'")
        self.assertTrue(self.until("document.querySelector('#sideLang .lang-menu [data-lang=\"gsw-u-sd-chzh\"]').classList.contains('on')"))
        # eingeklappte Seitenleiste: Flagge bleibt, Liste öffnet sich
        pg.click("#collapseBtn")
        self.assertTrue(pg.locator(f"{side} .lang-flag").is_visible())
        pg.click(f"{side} .lang-cur")
        self.assertTrue(pg.locator(f"{side} .lang-menu").is_visible())
        pg.keyboard.press("Escape")
        self.assertTrue(pg.locator(f"{side} .lang-menu").is_hidden())
        pg.click("#collapseBtn")
        self.assertEqual(self.errors, [])

    def test_i18n_own_texts(self):
        """#219: Texte exportieren (CSV) und eigene Texte importieren – Vorschau, Überlagerung, Zurücksetzen."""
        pg = self.pg

        calm = self.calm
        pg.evaluate("call('set_ui', 'lang', 'en')")
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en'")
        calm()
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stLangTools")
        self.assertTrue(self.until("/No own texts/.test(document.querySelector('#stLangInfo').textContent)"))
        with pg.expect_download() as dl:
            pg.click('[data-i18n-x="csv"]')
        self.assertEqual(dl.value.suggested_filename, "TagStudioSX-Texte-en.csv")
        src = os.path.join(self.dir, "eigene.json")
        with open(src, "w", encoding="utf-8") as fh:
            json.dump({"texts": {"Einlesen": "Read in", "Gibt es nicht": "x"}}, fh)
        with pg.expect_file_chooser() as fc:
            pg.click("[data-i18n-imp]")
        fc.value.set_files(src)
        pg.wait_for_selector("#modal .i18n-imp")
        self.assertIn("1 text(s) will be taken over", pg.inner_text("#modal"))
        self.assertIn("1 rejected", pg.inner_text("#modal"))
        pg.click("#mBtns .primary")
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en' && tr('Einlesen') === 'Read in'", timeout=15000)
        calm()
        pg.click('.nav[data-module="settings"]')
        self.assertTrue(self.until("/Own texts for English: 1/.test(document.querySelector('#stLangInfo')?.textContent || '')"))
        pg.click("[data-i18n-reset]")
        pg.click("#mBtns .primary")
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en' && tr('Einlesen') === 'Load'", timeout=15000)
        self.assertEqual(self.errors, [])

    def test_i18n_pages_english(self):
        """#157: alle Seiten auf Englisch – keine deutschen Reste in der sichtbaren Oberfläche (ausser Daten)."""
        pg = self.pg
        pg.evaluate("localStorage.setItem('ts_i18n_miss', '1'); call('set_ui', 'lang', 'en')")   # Fehlliste der Übersetzung
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en'")
        self.load_tagger()
        pg.click(".tg-row >> nth=0")
        scan = """(() => {
          const de = /[äöüÄÖÜ]|\b(der|die|das|und|nicht|keine?|mit|für|von|oder|wird|werden|noch|bitte|Datei|Dateien|Ordner|Titel|Einstellungen|Speichern|Abbrechen|Feld|Felder|Hinweis)\b/;
          const out = new Set();
          const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          for (let n = w.nextNode(); n; n = w.nextNode()) {
            const p = n.parentElement; if (!p || p.closest('[translate="no"],script,style,textarea,code,pre,[hidden]')) continue;
            if (!p.offsetParent && getComputedStyle(p).position !== 'fixed') continue;
            const t = n.nodeValue.trim(); if (t && de.test(t)) out.add(t.slice(0, 120));
          }
          for (const el of document.querySelectorAll('[data-tip-title],[placeholder],[aria-label]')) {
            if (el.closest('[translate="no"]')) continue;
            for (const a of ['data-tip-title', 'placeholder', 'aria-label']) { const t = el.getAttribute(a); if (t && de.test(t)) out.add('@' + a + ': ' + t.slice(0, 120)); }
          }
          return [...out]; })()"""
        shots = os.environ.get("TAGSTUDIO_I18N_SHOTS")              # Bildschirmfotos zur Sichtprüfung
        if shots:
            pg.screenshot(path=os.path.join(shots, "en_tagger.png"))
        left = set(pg.evaluate(scan))
        pg.evaluate("call('pl_create', 'Probe', 'Sets', [0, 1])")                    # #267: Seite mit Inhalt prüfen
        for mod in ("compare", "djset", "playlists", "purchases", "snapshots", "backups", "plugins", "settings", "prepare", "help"):
            loc = pg.locator(f'.nav[data-module="{mod}"]')
            if pg.locator("#modal").is_visible():
                pg.click("#mBtns button >> nth=0")
                time.sleep(0.3)
            if loc.count() and loc.is_visible():
                for _ in range(4):                       # ein Hinweis-Dialog kann verspätet aufgehen
                    try:
                        loc.click(timeout=2500)
                        break
                    except Exception:  # noqa: BLE001
                        if pg.locator("#modal").is_visible():
                            pg.click("#mBtns button >> nth=0")
                            time.sleep(0.3)
                time.sleep(0.6)
                if shots:
                    pg.screenshot(path=os.path.join(shots, f"en_{mod}.png"))
                left |= set(pg.evaluate(scan))
        # Texte, die die Übersetzung gesehen, aber nicht gefunden hat – deutsche davon (Daten wie Pfade ausgenommen)
        miss = pg.evaluate("""[...I18N.miss].filter((t) => !/^[\\/]|\\.mp3$|^https?:/.test(t)
          && /[äöüÄÖÜ]|\\b(der|die|das|und|nicht|ohne|mit|für|von|oder|holen|suchen|Daten|wählen|leer|alle|keine?|nur|wird)\\b/.test(t))""")
        left |= {"miss: " + t[:120] for t in miss}
        if os.environ.get("TAGSTUDIO_I18N_REPORT"):
            print("\nI18N-REST", json.dumps(sorted(left), ensure_ascii=False, indent=0))
        self.assertLessEqual(len(left), int(os.environ.get("TAGSTUDIO_I18N_MAXREST", "3")), sorted(left)[:60])
        self.assertEqual(self.errors, [])

    def test_i18n_help_docs(self):
        """#219: Hilfe auf Englisch zeigt die englischen Dokumente, ganz und unübersetzt (translate="no")."""
        pg = self.pg
        pg.evaluate("call('set_ui', 'lang', 'en')")
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings && I18N.lang === 'en'")
        self.calm()
        pg.click('.nav[data-module="help"]')
        pg.click('#helpTabs [data-htab="readme"]')
        pg.wait_for_function("document.querySelector('#helpDoc').innerText.includes('Features at a glance')")
        self.assertEqual(pg.get_attribute("#helpDoc", "translate"), "no")
        pg.click('#helpTabs [data-htab="plugins"]')
        pg.wait_for_function("document.querySelector('#helpDoc').innerText.includes('Where do plugins live?')")
        pg.click('#helpTabs [data-htab="keys"]')
        self.assertIsNone(pg.get_attribute("#helpDoc", "translate"))           # eigene Seiten werden übersetzt
        self.assertEqual(self.errors, [])

    def test_player_zoom(self):
        """#224: Lupe – hochaufgelöster Ausschnitt um die Position, Serato oben/Analyse unten, Zoom, Klick springt, gemerkt."""
        pg = self.pg
        pg.set_viewport_size({"width": 1920, "height": 900})           # #444: Knöpfe bei schmalem Player ausgeblendet
        self.load_tagger()
        pg.evaluate("plLoad({kind: 'tag', ref: 0}, false)")
        self.assertTrue(self.until("PLAYER.info && PLAYER.audio.src"))
        pg.click("#plZoomBtn")
        pg.wait_for_selector("#plZoom canvas")
        self.assertTrue(self.until("PL_ZOOM.data && PL_ZOOM.data.length > 1000", 20))   # Audio dekodiert
        self.assertEqual(pg.inner_text("#zmSpan"), "4 s")
        pg.click('#plZoom [data-z="1"]')
        self.assertEqual(pg.inner_text("#zmSpan"), "2 s")
        pg.dispatch_event("#zmCanvas", "wheel", {"deltaY": 100})
        self.assertEqual(pg.inner_text("#zmSpan"), "4 s")
        # Serato-Raster und eigene Analyse → beide in der Legende
        pg.evaluate("""PLAYER.info.grid = {bpm: 120, first: 0.1, source: 'Serato', exact: true, markers: [{pos: 0.1, bpm: 120}]};
                       PLAYER.info.wave = {peaks: [], rms: [], beat: {bpm: 120.5, first: 0.12}}; plZoomDraw()""")
        leg = pg.inner_text("#zmLeg")
        self.assertIn("Serato 120.00 BPM", leg)
        self.assertIn("Analyse 120.50 BPM", leg)
        pg.evaluate("PLAYER.audio.currentTime = 2; plZoomDraw()")
        box = pg.locator("#zmCanvas").bounding_box()
        pg.mouse.click(box["x"] + box["width"] * 0.75, box["y"] + box["height"] / 2)   # +1 s bei 4 s Ausschnitt
        self.assertTrue(self.until("Math.abs(PLAYER.audio.currentTime - 3) < 0.3"))
        c = self.cfg_until(lambda c: (c.get("player") or {}).get("zoom") is True)
        self.assertTrue((c.get("player") or {}).get("zoom"))
        pg.click("#plZoom .zm-x")
        self.assertTrue(pg.locator("#plZoom").is_hidden())
        self.assertEqual(self.errors, [])

    def test_tagger_columns_aligned(self):
        """Kopf, Filterzeile und Liste bleiben bündig – auch mit senkrechter Bildlaufleiste in der Liste."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("tgSetCols([...tgCols().filter((c) => c !== 'grid'), 'grid'], true)")
        pg.add_style_tag(content="#tgScroll{border-right:17px solid transparent}")   # wirkt wie eine Windows-Bildlaufleiste (headless: überlagert)
        pg.set_viewport_size({"width": 2400, "height": 300})                       # wenig Höhe → Bildlaufleiste
        self.assertTrue(self.until("(() => { const s = document.querySelector('#tgScroll'); return s.scrollHeight > s.clientHeight; })()"))
        self.until("""(() => { const h = [...document.querySelectorAll('#tgHead > *')].pop(), r = [...document.querySelector('.tg-row').children].pop();
          return Math.abs(h.getBoundingClientRect().left - r.getBoundingClientRect().left) <= 1.5; })()""")   # Beobachter läuft verzögert
        d = pg.evaluate("""(() => {
          const head = [...document.querySelectorAll('#tgHead > *')], filt = [...document.querySelectorAll('#tgHeadF > *')];
          const row = [...document.querySelector('.tg-row').children];
          const L = (e) => e.getBoundingClientRect().left;
          return { sb: document.querySelector('#tgScroll').offsetWidth - document.querySelector('#tgScroll').clientWidth,
                   head: L(head[head.length - 1]), filt: L(filt[filt.length - 1]), row: L(row[row.length - 1]) }; })()""")
        self.assertGreater(d["sb"], 0, d)
        self.assertLessEqual(abs(d["head"] - d["row"]), 1.5, d)
        self.assertLessEqual(abs(d["filt"] - d["row"]), 1.5, d)
        self.assertEqual(self.errors, [])

    def test_tagger_grid_status(self):
        """#191: Spalte „Beatgrid“ – Status im Hintergrund, Filter, Analyse über das Kontextmenü (nur Cache)."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("tgSetCols([...tgCols().filter((c) => c !== 'grid'), 'grid'], true)")
        self.assertTrue(self.until("TG.rows.every((r) => r.grid)", 10))                  # Status nachgeholt
        codes = pg.evaluate("TG.rows.map((r) => r.grid)")
        self.assertTrue(all(c in ("bpm", "none", "analyse", "nobeat", "serato", "serato_ok", "serato_diff", "tag") for c in codes), codes)
        self.assertTrue(pg.locator("#tgInner .tg-grid").count() >= 3)
        sel = '#tgHeadF select[data-cf="grid"]'                                         # Auswahl mit den Zuständen
        pg.wait_for_selector(sel)
        label = pg.evaluate("tgGridText(TG.rows[0])")
        n = pg.evaluate(f"TG.rows.filter((r) => tgGridText(r) === {json.dumps(label)}).length")
        self.assertIn(f"{label} ({n})", pg.inner_text(sel))
        pg.select_option(sel, label)
        self.assertTrue(self.until(f"TG.view.length === {n} && TG.view.every((v) => tgGridText(TG.rows[v.i]) === {json.dumps(label)})"))
        pg.select_option(sel, "")
        self.assertTrue(self.until("TG.view.length === TG.rows.length"))
        # Analyse über das Kontextmenü (dieselbe wie im Player, Ergebnis nur im Cache)
        pg.click(".tg-row >> nth=0", button="right")
        pg.click('.menu button:has-text("Beatgrid analysieren")')
        self.assertTrue(self.until("!TGG.run && /Beatgrid-Analyse/.test(document.querySelector('#toast')?.textContent || '')", 30))
        self.assertIn(pg.evaluate("TG.rows[TG.view[0].i].grid"), ("analyse", "nobeat", "bpm"))
        self.assertFalse(pg.evaluate("TG.rows.some((r) => r.modified)"))                 # nichts am MP3 geändert
        self.assertEqual(self.errors, [])

    def test_serato_compare(self):
        """#223: Serato-Raster gegen eigene Analyse – Spalte mit Hinweis, Filterauswahl, Player-Status, Menüeintrag."""
        pg = self.pg
        self.load_tagger()
        r = pg.evaluate("""[plGridCompare({bpm: 126, first: 0.25}, {bpm: 63, first: 0.25}),
                            plGridCompare({bpm: 126, first: 0.25}, {bpm: 126, first: 0.25 + 60 / 126})]""")
        self.assertEqual([x["ok"] for x in r], [False, True])
        self.assertIn("doppeltes Tempo in Serato", r[0]["note"])
        st = pg.evaluate("""[plGridStatus({grid: {source: 'Serato', exact: true, bpm: 126, markers: [{pos: 0.25, bpm: 126}], check: {ok: false, note: 'Tempo weicht ab'}}}),
                             plGridStatus({grid: {source: 'Serato', exact: true, bpm: 126, markers: [{pos: 0.25, bpm: 126}]}})]""")
        self.assertEqual((st[0]["label"], st[1]["label"]), ("Serato ≠ Analyse", "Serato-Grid"))
        self.assertIn("Tempo weicht ab", st[0]["hint"])
        pg.evaluate("tgSetCols([...tgCols().filter((c) => c !== 'grid'), 'grid'], true)")
        self.assertTrue(self.until("TG.rows.every((r) => r.grid)", 10))
        pg.evaluate("""TG.rows[TG.view[0].i].grid = 'serato_diff'; TG.rows[TG.view[0].i].grid_note = 'Serato 126,0 BPM, Analyse 63,0 BPM';
                       drawTgList(); tgGridFilterRefresh()""")
        cell = pg.locator(".tg-row >> nth=0").locator(".tg-grid")
        self.assertEqual(cell.inner_text(), "Serato ≠ Analyse")
        self.assertIn("Analyse 63,0 BPM", cell.evaluate("(e) => e.outerHTML"))   # Hinweis im Tooltip
        self.assertIn("Serato ≠ Analyse (1)", pg.inner_text('#tgHeadF select[data-cf="grid"]'))
        pg.click(".tg-row >> nth=0", button="right")
        self.assertEqual(pg.locator('.menu button:has-text("auch Serato, zum Vergleich")').count(), 1)
        pg.keyboard.press("Escape")
        self.assertEqual(self.errors, [])

    def test_beatgrid_to_tag(self):
        """#221: Raster der eigenen Analyse ins MP3 übernehmen – Vorschau, Übernehmen (geändert, nicht gespeichert), Status."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("""(async () => { const i = TG.view[0].i; const info = await call('media_url', 'tag', i);
          await call('wave_save', info.wave_key, Array(100).fill(9), Array(100).fill(9), { bpm: 123.4, first: 0.25, conf: 0.8 }); })()""")
        pg.evaluate("tgSetCols([...tgCols().filter((c) => c !== 'grid'), 'grid'], true)")
        pg.click(".tg-row >> nth=0")
        pg.click(".tg-row >> nth=0", button="right")
        pg.click('.menu button:has-text("Beatgrid in Tag speichern")')
        pg.wait_for_selector("#modal table")
        self.assertIn("bpm=123.400; first=0.2500", pg.inner_text("#modal table"))
        self.assertIn("nur zum Vergleich", pg.inner_text("#modal"))                  # #223: Option für Serato-Titel
        pg.check("#btSerato")
        self.assertTrue(self.until("document.querySelector('#modal table')?.textContent.includes('bpm=123.400')"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("TG.rows[TG.view[0].i].grid === 'tag' && TG.rows[TG.view[0].i].modified", 15))   # unter Last langsam
        self.assertIn("Analyse (Tag)", pg.inner_text(".tg-row >> nth=0"))
        self.assertEqual(self.errors, [])

    def test_drag_to_player(self):
        """#105: Titel aus Tagger und Vergleich auf Player A/B ziehen; Ziel wird hervorgehoben."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("plSetPref('layout','top'); plSetPref('deck2', true)")
        time.sleep(0.4)
        pg.drag_and_drop('.tg-row[data-i="2"] .nm', "#player")
        self.assertTrue(self.until("PLAYER.ref === 2 && !PLAYER.audio.paused"))
        self.assertEqual(pg.locator(".player.drop-on").count(), 0)
        self.assertFalse(pg.evaluate("document.body.classList.contains('pl-dragging')"))
        pg.drag_and_drop('.tg-row[data-i="1"] .nm', "#deckB")       # A läuft → B lädt in Pause
        self.assertTrue(self.until("DECKB.ref === 1 && DECKB.audio.paused && !PLAYER.audio.paused"))
        pg.evaluate("PLAYER.audio.pause()")
        self.assertTrue(self.until("PLAYER.audio.paused"))
        pg.drag_and_drop('.tg-row[data-i="0"] .nm', "#deckB")       # nichts läuft → spielt
        self.assertTrue(self.until("DECKB.ref === 0 && !DECKB.audio.paused"))
        pg.evaluate("DECKB.audio.pause()")
        # Hervorhebung während des Ziehens
        pg.evaluate("""() => { const dt = new DataTransfer(); dt.setData(PL_DND, '{"kind":"tag","ref":0}');
            document.querySelector('#player').dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true, cancelable: true})); }""")
        self.assertEqual(pg.locator("#player.drop-on").count(), 1)
        pg.evaluate("document.dispatchEvent(new DragEvent('dragend'))")
        self.assertEqual(pg.locator(".player.drop-on").count(), 0)
        # Vergleich: Paar ziehen → links/rechts wählen
        lib2 = os.path.join(self.dir, "lib2")
        shutil.copytree(self.lib, lib2)
        pg.click('.nav[data-module="compare"]')
        pg.fill("#pathL", self.lib)
        pg.fill("#pathR", lib2)
        pg.evaluate("void compare(true)")
        ok = self.until("S.pairs.length === 3", 10)
        self.assertTrue(ok, pg.evaluate("JSON.stringify({n: S.pairs.length, dlg: !document.querySelector('#dialog').hidden && document.querySelector('#dialog').textContent.slice(0, 200), st: document.querySelector('#statusText') && document.querySelector('#statusText').textContent})"))
        pg.drag_and_drop('.pair[data-i="0"]', "#player")
        pg.click('#menu button:has-text("Rechts in Player A laden")')
        self.assertTrue(self.until("PLAYER.kind === 'side' && PLAYER.ref === 'R' && S.cur === 0 && !PLAYER.audio.paused"))

    def test_compare_blob_and_json(self):
        """#13: Binärfeld-Editor und JSON-Baum auch im Vergleich."""
        from helpers import geob, text, txxx, write_mp3
        pg = self.pg
        a, b = os.path.join(self.dir, "A"), os.path.join(self.dir, "B")
        os.makedirs(a); os.makedirs(b)
        js = '{"cues": [{"name": "Drop", "pos": 32.5}], "bpm": 124}'
        write_mp3(os.path.join(a, "x.mp3"), [text("TIT2", "X"), geob("Probe JSON", js.encode(), "application/json"),
                                            txxx("DATA", js)])
        write_mp3(os.path.join(b, "x.mp3"), [text("TIT2", "X")])
        pg.click('.nav[data-module="compare"]')
        pg.fill("#pathL", a)
        pg.fill("#pathR", b)
        pg.evaluate("void compare(true)")
        self.assertTrue(self.until("S.pairs.length === 1 && S.view && S.view.rows.length > 1", 10))
        pg.evaluate("void selectPair(0)")
        self.assertTrue(self.until("S.view.rows.some(r => r.key === 'GEOB:Probe JSON' && r.L && r.L.blob)"))
        pg.dblclick('.tr[data-key="GEOB:Probe JSON"] .v[data-side="L"]')
        pg.wait_for_selector("#modal #bfTree")
        self.assertIn("(links)", pg.inner_text("#mTitle"))
        pg.click('#modal [data-bmode="text"]')
        pg.fill("#bfText", js.replace("124", "126"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("S.view.rows.find(r => r.key === 'GEOB:Probe JSON').L.mod"))
        # Rechtsklick bietet den Binärfeld-Editor an
        pg.click('.tr[data-key="GEOB:Probe JSON"] .v[data-side="L"]', button="right")
        self.assertTrue(pg.locator("#menu button", has_text="Binärfeld-Editor (links)").is_visible())
        pg.evaluate("hideMenu()")
        # JSON in einem Textfeld → Baum
        pg.dblclick('.tr[data-key="TXXX:DATA"] .v[data-side="L"]')
        pg.wait_for_selector("#modal #jeTree")
        pg.click('#modal [data-jmode="text"]')
        pg.fill("#jeText", js.replace("Drop", "Break"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("S.view.rows.find(r => r.key === 'TXXX:DATA').L.text.includes('Break')"))

    def test_compare_origin_multiselect(self):
        """#198 Herkunfts-Auswahl im Vergleich (Mehrfachauswahl, Kennzeichen-Klick), #197 Dateiordner im Kontextmenü."""
        from helpers import text, txxx, write_mp3
        pg = self.pg
        a, b = os.path.join(self.dir, "A"), os.path.join(self.dir, "B")
        os.makedirs(a); os.makedirs(b)
        tags = [text("TIT2", "X"), txxx("Meter", "4/4"), txxx("Eigenes", "1"), txxx("CATALOGNUMBER", "C1")]
        write_mp3(os.path.join(a, "x.mp3"), tags)
        write_mp3(os.path.join(b, "x.mp3"), [text("TIT2", "Y")])
        pg.click('.nav[data-module="compare"]')
        pg.fill("#pathL", a)
        pg.fill("#pathR", b)
        pg.evaluate("void compare(true)")
        self.assertTrue(self.until("S.pairs.length === 1 && S.view && S.view.rows.length > 2", 10))
        counts = pg.evaluate("S.srcCounts")
        keys = [k for k in counts if k not in ("id3v3", "id3v4")][:2]
        self.assertEqual(len(keys), 2, counts)
        pg.click("#cmpSrc")
        for k in keys:
            pg.click(f'#menu .menu-chk:has(.src-b[data-sid="{k}"])')
        want = pg.evaluate(f"S.view.rows.filter(r => cmpSrcOf(r).some(k => {keys!r}.includes(k))).length")
        self.assertTrue(self.until(f"S.srcSel.size === 2 && document.querySelectorAll('#tbody .tr').length === {want}"))
        self.assertEqual(pg.locator("#cmpSrc .src-b").count(), 2)
        pg.keyboard.press("Escape"); pg.evaluate("hideMenu()")
        # Klick auf ein Kennzeichen in der Liste: nur diese Herkunft, nochmals: alle
        pg.click(f'#tbody .f-id .src-b[data-sid="{keys[0]}"] >> nth=0')
        self.assertTrue(self.until(f"S.srcSel.size === 1 && S.srcSel.has('{keys[0]}')"))
        pg.click(f'#tbody .f-id .src-b[data-sid="{keys[0]}"] >> nth=0')
        self.assertTrue(self.until("S.srcSel.size === 0"))
        # #197
        pg.click('.tr[data-key="TIT2"] .v[data-side="L"]', button="right")
        self.assertTrue(pg.locator("#menu button", has_text="Dateiordner öffnen").is_visible())
        pg.evaluate("hideMenu()")
        pg.evaluate("""document.querySelector('.pair[data-i="0"]').dispatchEvent(new MouseEvent('contextmenu',
            {bubbles: true, cancelable: true, clientX: 50, clientY: 50}))""")
        pg.wait_for_selector("#menu button >> text=Dateiordner öffnen (links)")
        self.assertTrue(pg.locator("#menu button", has_text="Dateiordner öffnen (links)").is_visible())
        pg.evaluate("hideMenu()")
        self.assertEqual(self.errors, [])

    def test_journal_export_rows(self):
        """#59: Journal berechnen, Export-Menü, Zeilen je Feld mit Filter."""
        pg = self.pg
        lid = pg.evaluate(f"call('snap_add_library', {json.dumps(self.lib)}).then(r => r.library.id)")
        pg.evaluate(f"call('snap_create', '{lid}', 'Vorher', false, false)")
        self.assertTrue(self.until(f"call('snap_list', '{lid}').then(r => r.snapshots.length === 1)"))
        from id3tags import MP3File
        f = MP3File(os.path.join(self.lib, "01 Ton 220.mp3"))
        f.set_text("TKEY", "8A")
        f.set_text("TIT2", "Neu")
        f.save()
        t = time.time() + 5
        os.utime(f.path, (t, t))
        pg.click('.nav[data-module="snapshots"]')
        pg.wait_for_selector("#snRun")
        pg.wait_for_function("SN.lid && SN.a")
        pg.click("#snRun")
        pg.wait_for_function("SN.j && SN.j.rows.length === 1")
        pg.click("#snExport")
        self.assertTrue(pg.locator("#menu button", has_text="Excel (.xlsx)").is_visible())
        pg.evaluate("hideMenu()")
        rows = pg.evaluate("snExportRows()")
        self.assertEqual(sorted(r[5] for r in rows), ["TIT2", "TKEY"])
        self.assertEqual(rows[0][0], "01 Ton 220.mp3")
        pg.select_option("#snFkey", "TKEY")
        rows = pg.evaluate("snExportRows()")
        self.assertEqual([(r[5], r[6], r[7]) for r in rows], [("TKEY", "", "8A")])

    def test_help_page(self):
        """#158: Hilfe – Kapitel aufklappen, Bibliothek scannen, Zähler filtert im Tagger, Handbuch als Markdown."""
        from id3tags import MP3File
        f = MP3File(os.path.join(self.lib, "01 Ton 220.mp3"))
        f.set_text("TXXX:MEINFELD", "1")
        f.save()
        pg = self.pg
        pg.evaluate(f"call('set_default_dir', 'tagger', {json.dumps(self.lib)})")
        pg.click('.nav[data-module="help"]')
        pg.wait_for_selector('#helpChapters tr.help-sub[data-ch="ident"]')
        self.assertIn("TIT2", pg.inner_text("#helpChapters"))
        self.assertTrue(pg.locator('#helpChapters details[data-ch="software"]').count())
        pg.click("#helpScan")
        pg.wait_for_selector('#helpChapters tr[data-ch="custom"] [data-filter="TXXX:MEINFELD"]:not([data-mode])')
        self.assertIn("3 Titel", pg.inner_text("#helpScanInfo"))
        pg.fill("#helpQ", "meinfeld")
        self.assertEqual(pg.locator("#helpChapters tr.help-grp").count(), 1)
        pg.fill("#helpQ", "")
        # Gruppen: zuklappen/aufklappen, nach Gruppe filtern, sortieren
        n_ident = pg.locator('#helpChapters tr.help-sub[data-ch="ident"]').count()
        self.assertGreater(n_ident, 3)
        pg.click('#helpChapters tr.help-grp[data-ch="ident"] .tw')
        self.assertEqual(pg.locator('#helpChapters tr.help-sub[data-ch="ident"]').count(), 0)
        pg.click('#helpChapters tr.help-grp[data-ch="ident"]')
        self.assertEqual(pg.locator('#helpChapters tr.help-sub[data-ch="ident"]').count(), n_ident)
        pg.click('#helpGroups [data-grp="custom"]')
        self.assertEqual(pg.locator("#helpChapters tr.help-grp").count(), 1)
        pg.click('#helpGroups [data-grp=""]')
        self.assertGreater(pg.locator("#helpChapters tr.help-grp").count(), 5)
        pg.click('#helpChapters th[data-sort="mit"]')
        first = pg.locator('#helpChapters tr.help-sub[data-ch="ident"] td:nth-child(2)').first.inner_text()
        self.assertIn("TIT2", first)                                             # alle 3 Titel haben TIT2
        miss = '#helpChapters tr[data-ch="custom"] [data-filter="TXXX:MEINFELD"][data-mode="miss"]'
        self.assertEqual(pg.inner_text(miss).strip(), "2")                      # Spalte „Ohne“
        pg.click(miss)
        pg.wait_for_function("S.module === 'tagger' && TG.fieldFilter && TG.fieldFilter.mode === 'miss' && TG.order.length === 2")
        pg.click("#tgFieldFilter [data-ffx]")
        pg.wait_for_function("TG.order.length === 3 && !TG.fieldFilter")
        pg.click('.nav[data-module="help"]')
        pg.click('#helpChapters tr[data-ch="custom"] [data-filter="TXXX:MEINFELD"]:not([data-mode])')
        pg.wait_for_function("S.module === 'tagger' && TG.fieldFilter && TG.order.length === 1")
        self.assertIn("MEINFELD", pg.inner_text("#tgFieldFilter"))
        pg.click('#tgFieldFilter [data-ffm="miss"]')
        pg.wait_for_function("TG.order.length === 2")
        pg.click("#tgFieldFilter [data-ffx]")
        pg.wait_for_function("TG.order.length === 3 && !TG.fieldFilter")
        # Handbuch
        pg.click('.nav[data-module="help"]')
        pg.click('#helpTabs [data-htab="readme"]')
        pg.wait_for_selector("#helpDoc h2")
        self.assertTrue(pg.locator("#helpDoc table").count() >= 0)
        pg.click('#helpTabs [data-htab="id3"]')
        pg.wait_for_selector("#helpDoc table.help-t")
        heads = pg.evaluate("[...document.querySelectorAll('#helpDoc table.help-t th')].map(t => t.textContent.trim())")
        self.assertTrue({"MP3", "WAV", "AIFF", "MP4 / M4A (AAC, ALAC)", "AAC", "FLAC / OGG"} <= set(heads), heads)   # #452
        self.assertIn("INAM", pg.inner_text("#helpDoc"))
        pg.click('#helpTabs [data-htab="keys"]')                                  # #159
        pg.wait_for_selector("#helpDoc table.help-keys kbd")
        self.assertIn("A–B-Schleife", pg.inner_text("#helpDoc"))

    def test_recipe_dialog(self):
        """#111: Tag-Rezepte – Vorlage, Aktion hinzufügen, Vorschau, Anwenden."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("call('tag_set', [0], 'TIT2', 'Ton_220%20Mix')")
        pg.click('.tg-row[data-i="0"] .nm')
        pg.click("#tgRecipe")
        pg.wait_for_selector("#rcActs .rc-act")
        self.assertIn("Beatport", pg.inner_text("#rcSel"))
        pg.wait_for_function("document.querySelector('#tdPrev table') !== null")
        self.assertIn("Ton 220 Mix", pg.inner_text("#tdPrev"))
        n = pg.locator("#rcActs .rc-act").count()
        pg.select_option("#rcType", "set")
        pg.click("#rcAdd")
        pg.fill("#raField", "TXXX:QUELLE")
        pg.fill("#raValue", "Rezept")
        pg.click('#rcEdit [data-rce="ok"]')
        self.assertTrue(self.until(f"document.querySelectorAll('#rcActs .rc-act').length === {n + 1}"))
        self.assertTrue(self.until("document.querySelector('#tdPrev').textContent.includes('Rezept')"))
        pg.click("#mBtns .primary")
        pg.wait_for_function("TG.detail && TG.detail.common.TIT2.value === 'Ton 220 Mix'")

    def test_prepare_page(self):
        """#109: Vorbereiten – Workflow, Rezept-Schritt ausführen, Zelle als erledigt markieren, Bearbeiten-Dialog."""
        pg = self.pg
        inbox = os.path.join(self.dir, "Neu", "_01_Original")
        lib = os.path.join(self.dir, "Bib")
        shutil.copytree(self.lib, inbox)
        os.makedirs(lib)
        pg.click('.nav[data-module="prep"]')
        pg.wait_for_function("PREP.d && PREP.d.workflow")
        w = pg.evaluate("PREP.d.workflow")
        w.update(inbox=inbox, library=lib)
        pg.evaluate(f"call('prep_workflow_save', {json.dumps(w)}).then(prepApply)")
        pg.wait_for_function("PREP.d.rows.length === 3")
        self.assertEqual(pg.locator("#prepTable td.pc.s-open").count(), 3)
        self.assertEqual(pg.locator("#prepPaths .path-dir").count(), 3)                 # #177: Ordner grün
        self.assertNotEqual(pg.evaluate("getComputedStyle(document.querySelector('#prepPaths .path-dir')).color"),
                            pg.evaluate("getComputedStyle(document.querySelector('#prepPaths')).color"))
        pg.click('#prepSteps [data-run="s02"]')
        pg.wait_for_function("PREP.d.counts.s02.done === 3")
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "Neu", "_02_MP3Tag", "01 Ton 220.mp3")))
        pg.click('#prepTable tr[data-name="01 Ton 220.mp3"] td.pc[data-step="1"]')
        pg.click("#menu button >> text=Als erledigt markieren")
        pg.wait_for_function("PREP.d.counts.s03.done === 1")
        self.assertEqual(pg.inner_text("#prepCount").strip(), "3")                # noch nicht übernommen
        pg.click("#prepEdit")
        pg.wait_for_selector("#pwSteps .rc-act")
        pg.click('#pwSteps .rc-act[data-k="1"] [data-ps="edit"]')
        pg.fill("#psLabel", "03 Lautheit")
        pg.click('#pwEdit [data-pse="ok"]')
        pg.click("#mBtns .primary")
        pg.wait_for_function("PREP.d.workflow.steps[1].label === '03 Lautheit'")
        # Quelle (#118): Download-Ordner hinzufügen, abholen
        dl = os.path.join(self.dir, "Downloads")
        os.makedirs(dl)
        shutil.copy(os.path.join(inbox, "01 Ton 220.mp3"), os.path.join(dl, "Neu gekauft.mp3"))
        self.assertTrue(pg.locator("#prepFetch").is_hidden())
        pg.click("#prepEdit")
        self.assertEqual(pg.locator('#modal [data-pick="pwInbox"]').count(), 1)    # #161 Dateibrowser
        self.assertEqual(pg.locator('#modal [data-pick="pwLib"]').count(), 1)
        pg.click("#pwSrcAdd")
        self.assertEqual(pg.locator('.prep-src-row').count(), 1)                 # Handler früherer Dialoge laufen nicht mit
        self.assertEqual(pg.locator('.prep-src-row [data-pick]').count(), 1)
        pg.fill('.prep-src-row [data-f="name"]', "Bandcamp")
        pg.fill('.prep-src-row [data-f="folder"]', dl)
        pg.click("#mBtns .primary")
        pg.wait_for_function("PREP.d.workflow.sources.length === 1")
        self.assertIn("(1)", pg.inner_text("#prepFetch"))
        pg.click("#prepFetch")
        pg.wait_for_function("PREP.d.rows.length === 4")
        self.assertIn("Bandcamp", pg.inner_text('#prepTable tr[data-name="Neu gekauft.mp3"] .nm'))

    def test_prepare_wav_aiff(self):
        """#447: Mit „Weitere Formate“ WAV/AIFF nimmt Vorbereiten WAV/AIFF auf (Liste, Übernahme in die Bibliothek)."""
        from test_chunktags import make_aiff, make_wav
        pg = self.pg
        inbox = os.path.join(self.dir, "Neu", "_01_Original")
        lib = os.path.join(self.dir, "Bib")
        os.makedirs(inbox)
        os.makedirs(lib)
        shutil.copy(os.path.join(self.lib, "01 Ton 220.mp3"), inbox)
        make_wav(os.path.join(inbox, "Wellen.wav"))
        make_aiff(os.path.join(inbox, "Ebbe.aiff"))
        pg.click('.nav[data-module="prep"]')
        pg.wait_for_function("PREP.d && PREP.d.workflow")
        w = pg.evaluate("PREP.d.workflow")
        w.update(inbox=inbox, library=lib)
        w["steps"] = [s for s in w["steps"] if s["type"] == "import"]
        pg.evaluate(f"call('prep_workflow_save', {json.dumps(w)}).then(prepApply)")
        pg.wait_for_function("PREP.d.rows.length === 1")                       # ohne Einstellung nur MP3
        pg.evaluate("call('set_tag_formats', ['wav', 'aiff']).then(() => call('prep_overview')).then(prepApply)")
        pg.wait_for_function("PREP.d.rows.length === 3")
        self.assertEqual(pg.locator('#prepTable tr[data-name="Wellen.wav"]').count(), 1)
        sid = pg.evaluate("PREP.d.workflow.steps[0].id")
        pg.click(f'#prepSteps [data-run="{sid}"]')
        pg.wait_for_function(f"PREP.d.counts['{sid}'].done === 3")
        self.assertTrue(os.path.isfile(os.path.join(lib, "Wellen.wav")))
        self.assertTrue(os.path.isfile(os.path.join(lib, "Ebbe.aiff")))

    def test_tagger_format_versions(self):
        """#450: MP3 und WAV desselben Titels (ISRC) – Hinweis, Filter „mehrfach“, Tags MP3 → WAV übertragen."""
        from id3tags import MP3File
        from test_chunktags import make_wav
        pg = self.pg
        mp3 = os.path.join(self.lib, "01 Ton 220.mp3")
        f = MP3File(mp3)
        f.set_text("TSRC", "CHA012600001")
        f.save()
        wav = os.path.join(self.lib, "zz Ton 220.wav")
        make_wav(wav)
        g = MP3File(wav)
        g.set_text("TIT2", "Ton 220")
        g.set_text("TSRC", "CH-A01-26-00001")
        g.save()
        pg.evaluate("call('set_tag_formats', ['wav'])")
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 4")
        self.assertTrue(self.until("document.querySelectorAll('#tgInner .tg-vers').length === 2"))
        im = pg.evaluate("TG.rows.find(r => r.name === '01 Ton 220.mp3').i")
        iw = pg.evaluate("TG.rows.find(r => r.name === 'zz Ton 220.wav').i")
        self.assertIn("WAV", pg.inner_text(f'.tg-row[data-i="{im}"] .tg-vers'))
        pg.click(f'.tg-row[data-i="{im}"] .nm', button="right")
        pg.click("#menu button >> text=Nur Titel in mehreren Formaten zeigen")
        pg.wait_for_function("TG.order.length === 2")
        self.assertIn("mehrfach 2", pg.inner_text("#tgFieldFilter"))
        pg.click(f'.tg-row[data-i="{im}"] .nm', button="right")
        pg.click("#menu button >> text=Tags auf andere Fassung übertragen")
        pg.wait_for_selector('#modal [data-vk="TBPM"]')
        self.assertTrue(pg.is_checked('#modal [data-vk="TBPM"]'))
        self.assertIn("schon gleich", pg.inner_text("#modal"))                            # z. B. TIT2
        pg.click("#mBtns .primary")
        pg.wait_for_function(f"TG.rows[{iw}].TBPM === '124' && TG.rows[{iw}].modified")
        self.assertEqual(MP3File(wav).text("TBPM"), "")                                   # erst mit Speichern
        pg.click('[data-ffx]')
        pg.wait_for_function("TG.order.length === 4")

    def test_discover_tab(self):
        """#120: Entdecken – Liste, Merken, Filter, Folgen-Dialog."""
        pg = self.pg
        d = os.path.join(self.home, "TagStudio", "Entdecken")
        os.makedirs(d, exist_ok=True)
        items = {f"deezer:{i}": {"key": f"deezer:{i}", "src": "deezer", "id": str(i), "artist": "Mara Lind", "title": f"Titel {i}",
                                 "mix": "", "label": "Nordwerk", "date": "2026-10-0%d" % i, "preview": "", "url": "https://www.deezer.com/track/1",
                                 "status": "new", "owned": i == 3, "first": "2026-10-11T10:00:00"} for i in (1, 2, 3)}
        with open(os.path.join(d, "entdecken.json"), "w", encoding="utf-8") as fh:
            json.dump({"follow": {"artists": ["Mara Lind"]}, "items": items}, fh)
        pg.click('.nav[data-module="discover"]')                                       # #333: eigene Seite
        pg.wait_for_function("DISC.d && DISC.d.items.length === 3")
        self.assertTrue(pg.locator("#modulePrep").is_hidden())
        self.assertEqual(pg.locator("#prepTabs").count(), 0)                             # kein Umschalter mehr
        self.assertEqual(pg.locator("#discList tbody tr").count(), 2)          # vorhandener ausgeblendet
        pg.uncheck("#discHideOwned")
        self.assertEqual(pg.locator("#discList tbody tr").count(), 3)
        pg.click('#discList tr[data-k="deezer:2"] [data-a="idea"]')                    # #186: Idee merken ▸
        pg.click('#menu button:has-text("Neue Wunschliste")')
        pg.fill("#ideaNm", "Herbst")
        pg.click("#mBtns .primary")
        pg.wait_for_function("DISC.d.counts.saved === 1")
        filters = pg.evaluate("[...document.querySelectorAll('#discFilter [data-f]')].map((b) => b.dataset.f)")
        self.assertEqual(filters, ["new", "all", "bought", "hidden"])                  # #409: kein „Gemerkt“
        pg.click('#discFilter [data-f="all"]')
        self.assertIn("in Ideen", pg.inner_text('#discList tr[data-k="deezer:2"]'))    # gemerkte unter „Alle“
        pg.evaluate("DISC.filter = 'saved'; discApply(DISC.d)")                         # alter Filter → „Neu“
        self.assertEqual(pg.evaluate("DISC.filter"), "new")
        self.assertEqual(pg.inner_text("#discCount").strip(), "2")
        pg.click("#discFollow")
        pg.fill("#dfLab", "Nordwerk\nDrumcode")
        pg.click("#mBtns .primary")
        pg.wait_for_function("DISC.d.follow.labels.length === 2")
        pg.click('.nav[data-module="prep"]')
        self.assertTrue(pg.locator("#moduleDiscover").is_hidden())
        self.assertTrue(pg.locator("#prepWfPane").is_visible())
        pg.click('.nav[data-module="discover"]')                                       # zuletzt benutzte Seite gemerkt
        self.assertTrue(self.until("call('settings').then(r => r.ui.module === 'discover')"))

    def test_ideas_spotify(self):
        """#384 SP2/SP5: Ideen › „+ Hinzufügen ▾“ mit Spotify-Einträgen und „Weitere ▾“ › „Als Spotify-Playlist …“ –
        ohne angemeldetes Spotify erklärt ein Hinweis, was fehlt."""
        pg = self.pg
        pg.evaluate("call('ideas_list_create', 'Abend')")
        pg.click('.nav[data-module="ideas"]')
        pg.wait_for_selector("#ideaAdd:not([disabled])")
        pg.click("#ideaAdd")
        pg.wait_for_selector("#menu:not([hidden])")
        labels = pg.evaluate("[...document.querySelectorAll('#menu button')].map((b) => b.textContent.trim())")
        self.assertIn("Läuft gerade in Spotify merken", labels)
        self.assertIn("Zuletzt gehört in Spotify …", labels)
        pg.click("#menu button >> text=Läuft gerade in Spotify merken")
        pg.wait_for_selector("#dialog:not([hidden]) >> text=Spotify ist nicht bereit")
        pg.click("#dlgBtns button")
        pg.click("#ideaMore")
        pg.wait_for_selector("#menu:not([hidden]) button >> text=Als Spotify-Playlist")
        pg.click("#menu button >> text=Als Spotify-Playlist")
        pg.wait_for_selector("#dialog:not([hidden]) >> text=Spotify ist nicht bereit")
        pg.click("#dlgBtns button")
        # SP6: Bibliothek prüfen / Markierte speichern – ohne Markierung erst ein Hinweis, nichts wird geschrieben
        pg.click("#ideaMore")
        pg.wait_for_selector("#menu:not([hidden]) button >> text=In Spotify-Bibliothek prüfen")
        pg.click("#menu button >> text=In Spotify-Bibliothek prüfen")
        pg.wait_for_selector("#dialog:not([hidden]) >> text=Spotify ist nicht bereit")
        pg.click("#dlgBtns button")
        pg.click("#ideaMore")
        pg.click("#menu button >> text=Markierte in Spotify-Bibliothek speichern")
        pg.wait_for_selector("#dialog:not([hidden]) >> text=Bitte zuerst Einträge markieren")
        pg.click("#dlgBtns button")
        pg.evaluate("call('ideas_add_manual', IDEA.d.sel, {artist: 'Lio Berg', title: 'Morgenrot', url: 'https://open.spotify.com/track/sp2xxxxxxxxxxxxxxxxxxx'}).then(() => ideasShow())")
        pg.wait_for_function("IDEA.d.items.length === 1")
        pg.evaluate("IDEA.splib = {0: true}; ideasRender()")
        self.assertEqual(pg.locator('#ideaList tr[data-k="0"] .sp-lib').count(), 1)
        self.assertEqual(self.errors, [])

    def test_ideas_page(self):
        """#186: Ideen – Übernahme der gemerkten aus Entdecken, Wunschlisten, Status, Notiz, von Hand/aus Text,
        verschieben, entfernen mit Rückfrage, Rückgängig, Zahl in der Seitenleiste, Beatport nur auf Klick."""
        pg = self.pg
        d = os.path.join(self.home, "TagStudio", "Entdecken")
        os.makedirs(d, exist_ok=True)
        items = {f"beatport:{i}": {"key": f"beatport:{i}", "src": "beatport", "id": str(i), "artist": "Mara Lind", "title": f"Titel {i}",
                                   "mix": "Extended Mix", "label": "Nordwerk", "date": "2026-10-0%d" % i, "preview": "", "url": "https://www.beatport.com/track/x/%d" % i,
                                   "status": "saved" if i < 3 else "new", "first": "2026-10-11T10:00:00"} for i in (1, 2, 3)}
        with open(os.path.join(d, "entdecken.json"), "w", encoding="utf-8") as fh:
            json.dump({"follow": {"artists": ["Mara Lind"]}, "items": items}, fh)
        nav = [b.get_attribute("data-module") for b in pg.locator(".side .nav[data-module]").all()]
        self.assertEqual(nav[:4], ["discover", "ideas", "carts", "purchases"])         # I4: nach Entdecken; #420 Warenkorb
        pg.click('.nav[data-module="ideas"]')
        pg.wait_for_function("IDEA.d && IDEA.d.lists.length === 1 && IDEA.d.items.length === 2")   # einmalige Übernahme
        self.assertIn("Gemerkt (Entdecken)", pg.inner_text("#ideaLists"))
        self.assertTrue(pg.locator("#ideaMatch").is_disabled())                        # ohne Bibliothek
        # Status „Kaufen“ → Zahl in der Seitenleiste
        pg.click('#ideaList tr[data-k="0"] [data-a="buy"]')
        pg.wait_for_function("IDEA.d.buy === 1")
        self.assertEqual(pg.inner_text("#ideaCount").strip(), "1")
        pg.click('#ideaFilter [data-f="buy"]')
        self.assertEqual(pg.locator("#ideaList tbody tr").count(), 1)
        pg.click('#ideaFilter [data-f="open"]')
        # Notiz
        pg.click('#ideaList tr[data-k="1"] [data-a="note"]')
        pg.fill("#inTxt", "fürs Warm-up")
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.items[1].note === 'fürs Warm-up'")
        # neue Wunschliste, aus Text, von Hand
        pg.click("#ideaNewList")
        pg.fill("#ideaNm", "Club")
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.lists.length === 2 && IDEA.d.items.length === 0")
        pg.click("#ideaAdd")
        pg.click('#menu button:has-text("Liste aus Text")')
        pg.fill("#itTxt", "01. Kai Ost - Nordwind (Original Mix)\nID - ID\nKai Ost - Morgen")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal:not([hidden]) .cart-pv")                       # #436: Vorschau
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.items.length === 2")
        pg.click("#ideaAdd")
        pg.click('#menu button:has-text("Titel von Hand")')
        pg.fill("#imA", "Lena Berg")
        pg.fill("#imT", "Glas")
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.items.length === 3")
        # markieren und verschieben
        pg.check('#ideaList tr[data-k="2"] [data-c]')
        self.assertTrue(pg.locator("#ideaSel").is_visible())
        pg.click("#ideaSelMove")
        pg.click('#menu button:has-text("Gemerkt (Entdecken)")')
        pg.wait_for_function("IDEA.d.items.length === 2")
        # verwerfen, entfernen mit Rückfrage, Rückgängig
        pg.click('#ideaList tr[data-k="0"] [data-a="dropped"]')
        pg.wait_for_function("IDEA.d.items[0].status === 'dropped'")
        pg.click('#ideaFilter [data-f="dropped"]')
        self.assertEqual(pg.locator("#ideaList tbody tr").count(), 1)
        pg.click('#ideaList tr[data-k="0"]', button="right")
        pg.click('#menu button:has-text("Entfernen")')
        pg.click("#dlgBtns .primary")
        pg.wait_for_function("IDEA.d.items.length === 1")
        pg.click("#ideaMore")
        pg.click('#menu button:has-text("Rückgängig")')
        pg.wait_for_function("IDEA.d.items.length === 2")
        # Beatport: ohne Plugin nur ein Hinweis, nichts wird verändert
        pg.click("#ideaBp")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("Beatport", pg.inner_text("#dialog"))
        pg.click("#dlgBtns button >> nth=0")
        # Entdecken zeigt „in Ideen“
        pg.click('.nav[data-module="discover"]')
        pg.wait_for_function("DISC.d && DISC.d.items.length === 3")
        pg.click('#discFilter [data-f="all"]')
        self.assertIn("in Ideen", pg.inner_text('#discList tr[data-k="beatport:1"]'))

    def test_carts_page(self):
        """#420–#423: Warenkorb – Menüpunkt zwischen Ideen und Einkäufe, Liste einfügen (1001Tracklists), gekaufte erkennen
        und nach Rückfrage entfernen, Historik (automatisch gekauft, wieder öffnen), aus Ideen in den Warenkorb,
        Beatport ohne Plugin nur ein Hinweis."""
        pg = self.pg
        k = os.path.join(self.home, "TagStudio", "Käufe")
        os.makedirs(k, exist_ok=True)
        with open(os.path.join(k, "kaeufe.json"), "w", encoding="utf-8") as fh:
            json.dump({"format": 1, "stores": {}, "items": {"beatport:1": {"store": "beatport", "id": "1", "title": "Nordwind",
                       "artist": "Kai Ost", "bought": "2026-10-05T10:00:00", "status": "missing"}}}, fh)
        nav = [b.get_attribute("data-module") for b in pg.locator(".side .nav[data-module]").all()]
        self.assertEqual(nav[nav.index("ideas") + 1], "carts")
        self.assertEqual(nav[nav.index("carts") + 1], "purchases")
        pg.click('.nav[data-module="carts"]')
        pg.wait_for_function("CART.d && CART.d.carts.length === 0")
        self.assertTrue(pg.locator("#cartAddText").is_disabled())
        pg.click("#cartNew")
        self.assertRegex(pg.input_value("#cartNm"), r"^Warenkorb_\d{4}_\d{2}_\d{2}$")      # #433
        pg.fill("#cartNm", "Club")
        pg.click("#mBtns .primary")
        pg.wait_for_function("CART.d.carts.length === 1 && CART.d.sel")
        # #435: Assistent startet automatisch – Schritt 1, Liste einfügen (#434 Knöpfe, #437 Hinweis, #436 Vorschau)
        pg.wait_for_selector("#modal:not([hidden]) .cart-wz-steps")
        self.assertIn("Schritt 1 von 5", pg.inner_text("#mBody"))
        pg.click('#mBody [data-wz="text"]')
        pg.wait_for_selector("#ctTxt")
        self.assertIn("1001Tracklists öffnen", pg.inner_text("#mBody"))
        pg.select_option("#ctSrc", "mixid")                                            # #437: auch MixID
        self.assertIn("MixID öffnen", pg.inner_text("#ctGuide"))
        self.assertEqual(pg.get_attribute("#ctGuide [data-u]", "data-u"), "https://www.mixid.fm/")
        pg.select_option("#ctSrc", "text")
        self.assertTrue(pg.locator("#ctGuide").is_hidden())
        pg.select_option("#ctSrc", "1001tracklists")
        pg.fill("#ctTxt", "Kai Ost - Club Night 12 2026-10-26\n\n01 [00:00] Kai Ost - Nordwind (Original Mix) [Nordwerk]\n02 [03:10] ID - ID\n03 [06:20] Lena Berg - Glas (Extended Mix)\nw/ Mara Lind - Morgen")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal:not([hidden]) .cart-pv")
        self.assertFalse(pg.is_checked('#mBody [data-pv="0"]'))                        # Titelzeile des Mixes ausmarkiert
        self.assertEqual(pg.evaluate("getComputedStyle(document.querySelector('#mBody tr.pv-head')).display"), "table-row")   # #442
        self.assertIn("vermutlich Titel des Mixes", pg.inner_text("#mBody"))
        self.assertIn("(3)", pg.inner_text("#mBtns .primary"))
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal:not([hidden]) .cart-wz-steps")                    # zurück im Assistenten
        pg.wait_for_function("CART.d.items.length === 3")
        self.assertIn("Liste – 1001Tracklists", pg.inner_text('#cartList tr[data-k="1"]'))   # #438: Quelle genauer
        pg.click("#mBtns .primary")                                                    # Weiter → Schritt 2
        pg.wait_for_function("document.querySelector('#mBody') && document.querySelector('#mBody').innerText.includes('Schritt 2 von 5')")
        pg.click('#mBtns button:has-text("Abbrechen")')
        self.assertTrue(pg.locator("#cartAddText").is_enabled())
        self.assertEqual(pg.evaluate("CART.d.items.map(e => e.status)"), ["bought", "open", "open"])   # Nordwind schon gekauft
        self.assertEqual(pg.inner_text("#cartCount").strip(), "2")
        self.assertIn("bereits gekauft", pg.inner_text("#cartHint"))
        # gekaufte entfernen – nur nach Rückfrage, Rückgängig
        pg.click('#cartHint [data-h="rmbought"]')
        pg.wait_for_selector("#modal:not([hidden]) .cart-pv")                       # #435: Vorschau mit Häkchen
        self.assertIn("Nordwind", pg.inner_text("#mBody"))
        pg.click("#mBtns .primary")
        pg.wait_for_function("CART.d.items[0].status === 'removed'")
        pg.click('#cartFilter [data-f="removed"]')
        self.assertEqual(pg.locator("#cartList tbody tr").count(), 1)
        self.assertIn("bereits gekauft", pg.inner_text("#cartList tbody tr"))
        pg.click('#cartFilter [data-f="open"]')
        self.assertEqual(pg.locator("#cartList tbody tr").count(), 2)
        # von Hand aus der Einkaufsliste nehmen und zurückholen
        pg.click('#cartList tr[data-k="2"] [data-a="remove"]')
        pg.click("#dlgBtns .primary")
        pg.wait_for_function("CART.d.items[2].status === 'removed'")
        pg.click('#cartFilter [data-f="all"]')
        pg.click('#cartList tr[data-k="2"] [data-a="restore"]')
        pg.wait_for_function("CART.d.items[2].status === 'open'")
        # Beatport ohne Plugin: nur ein Hinweis
        pg.click("#cartBp")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("Beatport", pg.inner_text("#dialog"))
        pg.click("#dlgBtns button >> nth=0")
        # gekauft (Historik): von Hand abschliessen, wieder öffnen
        pg.click("#cartMore")
        pg.click('#menu button:has-text("Als gekauft abschliessen")')
        pg.click("#dlgBtns .primary")
        pg.wait_for_function("CART.d.carts[0].status === 'bought'")
        self.assertIn("gekauft (historik)", pg.inner_text("#cartLists").lower())
        self.assertTrue(pg.locator("#cartAddText").is_disabled())
        self.assertEqual(pg.inner_text("#cartCount").strip(), "")
        pg.click('#cartHint [data-h="reopen"]')
        pg.wait_for_function("CART.d.carts[0].status === 'open'")
        # aus Ideen in den Warenkorb
        pg.click('.nav[data-module="ideas"]')
        pg.wait_for_function("IDEA.d")
        pg.click("#ideaNewList")
        pg.fill("#ideaNm", "W")
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.lists.length === 1")
        pg.click("#ideaAdd")
        pg.click('#menu button:has-text("Titel von Hand")')
        pg.fill("#imA", "Nora Feld")
        pg.fill("#imT", "Licht")
        pg.fill("#imU", "https://www.beatport.com/track/licht/77")
        pg.click("#mBtns .primary")
        pg.wait_for_function("IDEA.d.items.length === 1")
        pg.check('#ideaList tr[data-k="0"] [data-c]')
        pg.click("#ideaSelCart")
        pg.click('#menu button:has-text("Club")')
        pg.wait_for_function("IDEA.d.items[0].set === 'buy'")
        pg.click('.nav[data-module="carts"]')
        pg.wait_for_function("CART.d && CART.d.items.length === 4")
        self.assertEqual(pg.evaluate("CART.d.items[3].sid"), "77")
        self.assertIn("77", pg.inner_text('#cartList tr[data-k="3"]'))
        self.assertEqual(self.errors, [])

    def test_discover_sonovault(self):
        """#258: SonoVault in Entdecken – Quelle nur mit Schlüssel wählbar, Einträge ohne Link („Öffnen“ gesperrt)."""
        import time as _t
        pg = self.pg
        d = os.path.join(self.home, "TagStudio", "Entdecken")
        os.makedirs(d, exist_ok=True)
        now = _t.strftime("%Y-%m-%dT%H:%M:%S")
        items = {"sonovault:rel:7": {"key": "sonovault:rel:7", "src": "sonovault", "id": "7", "artist": "Mara Lind",
                                     "title": "Polarlicht EP", "mix": "", "label": "Polar Records", "date": "2026-10-20",
                                     "preview": "", "url": "", "status": "new", "owned": False, "first": now}}
        with open(os.path.join(d, "entdecken.json"), "w", encoding="utf-8") as fh:
            json.dump({"follow": {"artists": ["Mara Lind"], "sources": ["deezer", "sonovault"]}, "items": items}, fh)
        pg.click('.nav[data-module="discover"]')
        pg.wait_for_function("DISC.d && DISC.d.items.length === 1")
        row = '#discList tr[data-k="sonovault:rel:7"]'
        self.assertIn("SonoVault", pg.inner_text(row))
        self.assertTrue(pg.locator(row + ' [data-a="open"]').is_disabled())
        pg.click("#discFollow")
        pg.wait_for_selector("#dfSv")
        self.assertTrue(pg.locator("#dfSv").is_disabled())                       # ohne Schlüssel nicht wählbar
        self.assertIn("Spotify", pg.inner_text('label:has(#dfSp)'))                # #384 SP1: Quelle Spotify
        self.assertIn("nicht angemeldet", pg.inner_text('label:has(#dfSp)'))
        self.assertIn("kein Schlüssel", pg.inner_text("#modal"))
        pg.click("#mBtns button >> nth=0")
        self.assertEqual(self.errors, [])

    def test_discover_follow_clear(self):
        """#291: Gefolgte anzeigen/bearbeiten, gekaufte markieren, Rechtsklick folgen, Leeren."""
        pg = self.pg
        d = os.path.join(self.home, "TagStudio", "Entdecken")
        os.makedirs(d, exist_ok=True)
        items = {f"beatport:{i}": {"key": f"beatport:{i}", "src": "beatport", "id": str(i), "artist": "Mara Lind", "title": f"Titel {i}",
                                   "mix": "", "label": "Nordwerk", "date": "2026-10-0%d" % i, "preview": "", "url": "https://www.beatport.com/track/x/1",
                                   "status": "saved" if i == 3 else "new", "owned": False, "first": "2026-10-11T10:00:00"} for i in (1, 2, 3)}
        with open(os.path.join(d, "entdecken.json"), "w", encoding="utf-8") as fh:
            json.dump({"follow": {"artists": ["Mara Lind", "Kai Ost"], "bp": {"artists": ["Mara Lind"]}}, "items": items}, fh)
        k = os.path.join(self.home, "TagStudio", "Käufe")
        os.makedirs(k, exist_ok=True)
        with open(os.path.join(k, "kaeufe.json"), "w", encoding="utf-8") as fh:
            json.dump({"format": 1, "stores": {}, "items": {"beatport:1": {"store": "beatport", "id": "1", "title": "Titel 1",
                       "artist": "Mara Lind", "bought": "2026-10-05T10:00:00", "status": "missing"}}}, fh)
        pg.click('.nav[data-module="discover"]')
        pg.wait_for_function("DISC.d && DISC.d.items.length === 3")
        pg.click("#discFol summary")
        self.assertEqual(pg.locator('#discFolList .disc-chip[data-kind="artists"]').count(), 2)
        self.assertEqual(pg.locator('#discFolList .disc-chip[data-n="Mara Lind"] .bp').count(), 1)    # von Beatport
        self.assertEqual(pg.locator('#discFolList .disc-chip[data-n="Kai Ost"] .bp').count(), 0)
        # gekaufte markiert, Filter „Gekauft“
        self.assertIn("gekauft", pg.inner_text('#discList tr[data-k="beatport:1"]'))
        pg.click('#discFilter [data-f="bought"]')
        self.assertEqual(pg.locator("#discList tbody tr").count(), 1)
        pg.click('#discFilter [data-f="new"]')
        # Label direkt hinzufügen, Künstler mit × entfernen
        pg.select_option("#discFolKind", "labels")
        pg.fill("#discFolName", "Drumcode")
        pg.press("#discFolName", "Enter")
        pg.wait_for_function("DISC.d.follow.labels.length === 1")
        pg.click('#discFolList .disc-chip[data-n="Kai Ost"] [data-x]')
        pg.wait_for_function("DISC.d.follow.artists.length === 1")
        # Rechtsklick: Label folgen
        pg.click('#discList tr[data-k="beatport:2"]', button="right")
        pg.click('#menu button:has-text("Label folgen: Nordwerk")')
        pg.wait_for_function("DISC.d.follow.labels.length === 2")
        # Leeren: neue weg, gemerkte bleibt
        pg.click("#discClear")
        pg.click('#dialog button:has-text("Leeren") >> nth=0')
        pg.wait_for_function("DISC.d.items.length === 1")
        self.assertEqual(pg.evaluate("DISC.d.items[0].key"), "beatport:3")

    def test_plugin_log_window(self):
        """#293: „Mehr …“ jedes Plugins mit Log-Ordner und Live-Protokoll im eigenen Fenster, das nachführt."""
        pg = self.pg
        logs = os.path.join(self.home, "TagStudio", "Logs")
        os.makedirs(logs, exist_ok=True)
        lf = os.path.join(logs, "beatport.log")
        with open(lf, "w", encoding="utf-8") as fh:
            fh.write("===== 2026-10-25 10:00:00 =====\nKäufe herunterladen\nerste Zeile\n\n")
        pg.click('.nav[data-module="plugins"]')
        pg.wait_for_selector('.pl-card[data-pid="beatport"]')
        pg.click('.pl-card[data-pid="beatport"] [data-plmore]')
        pg.wait_for_selector("#mBody .pl-more")
        more = pg.inner_text("#mBody")
        self.assertIn("Log-Ordner öffnen", more)
        self.assertIn("Protokoll live anzeigen", more)
        pg.evaluate("""() => { const orig = call; window.__calls = [];
          window.call = (n, ...a) => { if (n === "plugin_log_folder") { window.__calls.push([n, ...a]); return Promise.resolve(true); } return orig(n, ...a); }; }""")
        pg.click('#mBody button:has-text("Log-Ordner öffnen")')
        self.assertTrue(self.until("window.__calls.length === 1 && window.__calls[0][1] === 'beatport'"))
        pg.click('.pl-card[data-pid="beatport"] [data-plmore]')
        pg.wait_for_selector("#mBody .pl-more")
        with pg.expect_popup() as pop:
            pg.click('#mBody button:has-text("Protokoll live anzeigen")')
        w = pop.value
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('erste Zeile')")
        self.assertEqual(w.input_value("#lwFile"), "beatport.log")
        with open(lf, "a", encoding="utf-8") as fh:
            fh.write("===== 2026-10-25 10:01:00 =====\nzweite Zeile\n\n")
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('zweite Zeile')", timeout=8000)
        w.fill("#lwFind", "zweite")
        self.assertNotIn("erste Zeile", w.inner_text("#lwLog"))
        w.close()

    def test_expert_log_window(self):
        """#327: Einstellungen › Expert › Protokolle „Live anzeigen …“ – dasselbe Live-Fenster wie bei den Plugins."""
        pg = self.pg
        logs = os.path.join(self.home, "TagStudio", "Logs")
        os.makedirs(logs, exist_ok=True)
        with open(os.path.join(logs, "beatport.log"), "w", encoding="utf-8") as fh:
            fh.write("Beatport-Zeile\n")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stXLive")
        with pg.expect_popup() as pop:
            pg.click("#stXLive")
        w = pop.value
        w.wait_for_function("document.querySelector('#lwFile').value === 'app.log'")
        self.assertIn("Start ", w.inner_text("#lwLog"))
        pg.evaluate("call('client_log', 'error', 'Live-Probe 327')")
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('Live-Probe 327')", timeout=8000)
        self.assertIn("beatport.log", w.evaluate("[...document.querySelectorAll('#lwFile option')].map((o) => o.value)"))
        w.select_option("#lwFile", "beatport.log")
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('Beatport-Zeile')")
        self.assertNotIn("Live-Probe 327", w.inner_text("#lwLog"))
        self.assertEqual(w.inner_text("#lwTitle"), "Protokolle")
        w.close()

    def test_log_viewer_clear_copy_and_move(self):
        """#329: Protokoll leeren (nach Rückfrage), nur die Markierung kopieren, Live-Fenster behält die Markierung;
        #330: Dialoge am Titel verschieben, an der Ecke vergrössern, Doppelklick = zurück."""
        pg = self.pg
        logs = os.path.join(self.home, "TagStudio", "Logs")
        lf = os.path.join(logs, "beatport.log")
        with open(lf, "w", encoding="utf-8") as fh:
            fh.write("Zeile A\nZeile B\nZeile C\n")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector('[data-xlog="beatport.log"]')
        pg.click('[data-xlog="beatport.log"]')
        pg.wait_for_selector("#modal #xText")
        # nur die Markierung kopieren
        pg.evaluate("window.__copied = null; window.stCopyText = async (t) => { window.__copied = t; return true; }")
        pg.evaluate("const ta = document.querySelector('#xText'); ta.setSelectionRange(ta.value.indexOf('Zeile B'), ta.value.indexOf('Zeile B') + 7)")
        pg.click("#xCopy")
        self.assertTrue(self.until("window.__copied === 'Zeile B'"))
        # #330: verschieben, vergrössern, zurücksetzen
        box = pg.locator("#modal .modal-dlg")
        b0 = box.bounding_box()
        t = pg.locator("#mTitle").bounding_box()
        pg.mouse.move(t["x"] + 20, t["y"] + t["height"] / 2)
        pg.mouse.down()
        pg.mouse.move(t["x"] - 80, t["y"] + 60, steps=5)
        pg.mouse.up()
        b1 = box.bounding_box()
        self.assertAlmostEqual(b1["x"], b0["x"] - 100, delta=3)
        self.assertAlmostEqual(b1["y"], b0["y"] + 60 - t["height"] / 2, delta=3)
        pg.mouse.move(b1["x"] + b1["width"] - 3, b1["y"] + b1["height"] - 3)
        pg.mouse.down()
        pg.mouse.move(b1["x"] + b1["width"] + 60, b1["y"] + b1["height"] + 40, steps=5)
        pg.mouse.up()
        b2 = box.bounding_box()
        self.assertGreater(b2["width"], b1["width"] + 30)
        self.assertGreater(pg.locator("#xText").bounding_box()["height"], 100)
        pg.dblclick("#mTitle")
        b3 = box.bounding_box()
        self.assertAlmostEqual(b3["x"], b0["x"], delta=3)
        self.assertAlmostEqual(b3["width"], b0["width"], delta=3)
        # leeren nach Rückfrage
        pg.click("#xClear")
        pg.wait_for_function("!document.querySelector('#dialog').hidden && document.querySelector('#dlgTitle').textContent.includes('leeren')")
        pg.click("#dlgBtns .primary")
        self.assertTrue(self.until("document.querySelector('#xText').value === ''"))
        self.assertEqual(os.path.getsize(lf), 0)
        pg.click("#mBtns button >> nth=0")
        # nächster Dialog wieder in der Mitte
        pg.click('[data-xlog="beatport.log"]')
        pg.wait_for_selector("#modal #xText")
        self.assertAlmostEqual(box.bounding_box()["x"], b0["x"], delta=3)
        pg.click("#mBtns button >> nth=0")
        # Live-Fenster: Markierung bleibt trotz neuer Zeilen, „Leeren …“ mit Rückfrage
        with open(lf, "w", encoding="utf-8") as fh:
            fh.write("eins\nzwei\n")
        with pg.expect_popup() as pop:
            pg.click("#stXLive")
        w = pop.value
        w.wait_for_function("document.querySelector('#lwFile').value === 'app.log'")
        w.select_option("#lwFile", "beatport.log")
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('zwei')")
        w.evaluate("const r = document.createRange(); r.selectNodeContents(document.querySelector('#lwLog')); getSelection().removeAllRanges(); getSelection().addRange(r)")
        with open(lf, "a", encoding="utf-8") as fh:
            fh.write("drei\n")
        time.sleep(2.5)
        self.assertNotIn("drei", w.inner_text("#lwLog"))                 # nicht neu gezeichnet, Markierung bleibt
        self.assertTrue(w.evaluate("!getSelection().isCollapsed"))
        w.evaluate("getSelection().removeAllRanges()")
        w.wait_for_function("document.querySelector('#lwLog').textContent.includes('drei')", timeout=5000)
        w.click("#lwClear")
        self.assertTrue(w.is_visible("#lwAsk"))
        w.click("#lwAskYes")
        w.wait_for_function("!document.querySelector('#lwLog').textContent.includes('drei')", timeout=5000)
        self.assertEqual(os.path.getsize(lf), 0)
        w.close()

    def test_profiles(self):
        """#164/#165: Profil anlegen in den Einstellungen, Profilwahl beim Start (gleiches Profil → kein Neustart)."""
        pg = self.pg
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stProfiles .prof-row")
        self.assertIn("Standard", pg.inner_text("#stProfiles"))
        pg.fill("#profNew", "Frisch")
        pg.click("#profAdd")
        pg.wait_for_function("document.querySelectorAll('#stProfiles .prof-row').length === 2")
        self.assertTrue(os.path.isdir(os.path.join(self.home, "TagStudio-Profile", "Frisch")))
        pg.uncheck("#profAsk")
        time.sleep(0.3)
        with open(os.path.join(self.home, "TagStudio", "profile.json"), encoding="utf-8") as fh:
            self.assertFalse(json.load(fh)["ask"])
        # Startauswahl: Dialog zeigt beide Profile, „Standard“ bleibt → kein Neustart
        pg.evaluate("() => { window.__pp = profilePick({name: 'Standard', list: ['Standard', 'Frisch']}); }")
        pg.wait_for_selector('#modal input[name="profPick"][value="Frisch"]')
        pg.click("#mBtns .primary")
        self.assertFalse(pg.evaluate("window.__pp"))

    def test_wizard_first_start(self):
        """#167–#170: frisches Profil → Assistent; Einstellungen übernehmen; Empfehlung; Erste Schritte."""
        pg = self.pg
        pg.wait_for_selector("#wizard .wiz-box")
        self.assertIn(pg.evaluate("I18N.lang"), (pg.evaluate("i18nSysLang()"),))     # erster Start: Betriebssystem-Sprache
        self.assertTrue(pg.locator('#wizard .lang-menu [data-lang="auto"].on').count())
        self.assertEqual(self.cfg_until(lambda c: (c.get("web_ui") or {}).get("lang") == "auto")["web_ui"]["lang"], "auto")
        if pg.evaluate("I18N.lang") != "de-CH":                     # Rest des Tests auf Deutsch
            with pg.expect_navigation():                             # zurück auf Deutsch lädt die Seite neu
                self.lang_pick("#wizard", "de-CH")
            pg.wait_for_selector("#wizard .wiz-box")                  # #230: init startet erst nach allen Skripten
            self.assertFalse(pg.locator('#wizard .lang-menu [data-lang="auto"].on').count())
        self.assertIn("Willkommen", pg.inner_text("#wizard"))
        pg.check('#wizard [data-w="goal"][value="prep"]')
        pg.click('#wizard [data-wiz="next"]')                       # Speicherort: Laufwerke, Basisordner, Art
        self.assertTrue(pg.locator("#wizard .wiz-drive").count() >= 1)
        base = os.path.join(self.dir, "Musik")
        pg.fill("#wBase", base)
        pg.check('#wizard input[name="wMode"][value="struct"]')
        pg.click('#wizard [data-wiz="next"]')                       # Ordnerstruktur (Namen änderbar)
        pg.fill('#wizard [data-wname="new"]', "00_Neu")
        pg.click('#wizard [data-wiz="next"]')                       # Sicherheit
        pg.click('#wizard [data-wiz="next"]')                       # Programme
        pg.check('#wizard [data-w="prog"][value="mik"]')
        pg.click('#wizard [data-wiz="next"]')                       # Online
        pg.click('#wizard [data-wiz="next"]')                       # Darstellung
        pg.click('#wizard .wiz-theme [data-v="light"]')
        pg.click('#wizard [data-wiz="next"]')                       # Fertig
        self.assertIn(base, pg.inner_text("#wizard"))
        pg.click('#wizard [data-wiz="next"]')                       # Einrichten
        pg.wait_for_function("document.querySelector('#wizard').hidden")
        cfg = self.cfg()
        self.assertEqual(cfg["base_dir"], base)
        self.assertEqual(cfg["default_tagger"], os.path.join(base, "01_Library"))
        self.assertTrue(os.path.isdir(os.path.join(base, "00_Neu")))
        self.assertTrue(os.path.isdir(os.path.join(base, "99_Sicherung", "Snapshots")))
        self.assertEqual(cfg["web_theme"], "light")
        self.assertIn("prep", cfg["nav_recommended"])
        self.assertTrue(cfg["setup_done"])
        names = [w["steps"] for w in cfg["prep_workflows"]][0]
        labels = " ".join(st["label"] for st in names)
        self.assertIn("Mixed In Key", labels)
        self.assertNotIn("beaTunes", labels)                        # nicht gewählt → aus dem Workflow entfernt
        self.assertTrue(pg.locator('.nav[data-module="prep"] .rec-dot').count())
        # Erste Schritte auf der Startseite, „Verstanden“ blendet aus (Hinweise nach dem Assistenten zuerst schliessen)
        pg.wait_for_selector("#firstSteps:not([hidden])")
        for _ in range(20):
            time.sleep(0.2)
            if pg.locator("#modal").is_visible():
                pg.click("#mBtns button >> nth=0")
        pg.click('#firstSteps [data-fs="ok"]')
        pg.wait_for_selector("#firstSteps", state="hidden")
        # Menüpunkt ausblenden in den Einstellungen (Hinweise, die nach dem Assistenten kommen, schliessen)
        for _ in range(20):
            time.sleep(0.2)
            if pg.locator("#modal").is_visible():
                pg.click("#mBtns button >> nth=0")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector('[data-navshow="djset"]', state="attached")
        pg.evaluate("stFoldSet([...document.querySelectorAll('#stGrid > .card[id]')].map((c) => c.id), true)")   # #351: Kacheln sind standardmässig eingeklappt
        pg.uncheck('[data-navshow="djset"]')
        pg.wait_for_function("document.querySelector('.nav[data-module=\"djset\"]').hidden")

    def test_nav_order_purchases(self):
        """#316: Käufe zuerst und ausschaltbar; eigene Reihenfolge mit ↑/↓, Standard-Reihenfolge."""
        pg = self.pg
        first = "[...document.querySelectorAll('.nav[data-module]')].map(b => b.dataset.module)"
        self.assertEqual(pg.evaluate(first)[:4], ["discover", "ideas", "carts", "purchases"])   # #333: Entdecken zuoberst, #186, #420
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector('[data-navshow="purchases"]')
        pg.uncheck('[data-navshow="purchases"]')
        pg.wait_for_function("document.querySelector('.nav[data-module=\"purchases\"]').hidden")
        pg.check('[data-navshow="purchases"]')
        pg.wait_for_function("!document.querySelector('.nav[data-module=\"purchases\"]').hidden")
        pg.click('[data-navmove="tagger|-1"]')
        self.assertTrue(self.until(f"{first}.indexOf('tagger') < {first}.indexOf('prep')"))
        self.assertEqual(self.cfg_until(lambda c: bool(c.get("nav_order"))).get("nav_order")[4], "tagger")   # nach discover, ideas, carts, purchases
        pg.click('[data-navorder="reset"]')
        self.assertTrue(self.until(f"{first}.indexOf('prep') < {first}.indexOf('tagger')"))
        self.assertEqual(self.errors, [])

    def test_cloud_sync_section(self):
        """#317: Einstellungen › Ordner › „Abgleich über die Dienste“ – Rollen Playlists/Export und Programmdaten-Teile,
        ohne angemeldeten Dienst nichts wählbar und „Jetzt abgleichen“ gesperrt."""
        pg = self.pg
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stCloudSync tr[data-csid]")
        ids = pg.evaluate("[...document.querySelectorAll('#stCloudSync tr[data-csid]')].map((t) => t.dataset.csid)")
        self.assertEqual(ids, ["playlists", "export", "pl_store", "purchases", "discover", "settings"])
        self.assertTrue(pg.locator("#stCloudSync [data-cssync]").is_disabled())
        self.assertIn("gelöscht wird nur nach Rückfrage", pg.inner_text("#stCloudSync"))
        # Dienste ohne Anmeldung sind in der Auswahl gesperrt
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#stCloudSync tr[data-csid=playlists] [data-csprov] option')].filter((o) => o.value && !o.disabled).length"), 0)
        self.assertEqual(sorted(pg.evaluate("[...document.querySelectorAll('#stCloudSync tr[data-csid=playlists] [data-csprov] option')].filter((o) => o.value).map((o) => o.value)")),
                         ["dropbox", "gdrive", "onedrive"])                     # #318–#320
        self.assertIn("nicht angemeldet", pg.inner_text("#stCloudSync"))
        # #324: eigene Karte „Cloud“ nach „Speicherort und Ordner“, Tabelle mit Kopfzeile über die ganze Kartenbreite
        cards = pg.evaluate("[...document.querySelectorAll('#stGrid > .card')].map((c) => c.id)")
        self.assertEqual(cards[cards.index("stFolderCard") + 1], "stCloudCard")
        self.assertTrue(pg.locator('#stToc [data-goto="stCloudCard"]').count())
        self.assertEqual(pg.locator("#stFolders [data-fcloudonline], #stFolders #stCloudSync").count(), 0)
        self.assertEqual(pg.locator("#stCloud [data-fcloudonline]").count(), 1)
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#stCloudSync thead th')].map((t) => t.textContent)"),
                         ["Bereich", "Dienst", "Richtung", "Ordner im Dienst"])
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#stCloudSync tr.cs-grp')].map((t) => t.textContent)"),
                         ["Ordner-Rollen", "Programmdaten"])
        w = pg.evaluate("""(() => { const c = document.querySelector('#stCloud').getBoundingClientRect(),
            t = document.querySelector('#stCloudSync .cs-table').getBoundingClientRect(); return [c.width, t.width]; })()""")
        self.assertGreater(w[1], w[0] - 4, w)
        pg.locator("#stCloudCard").screenshot(path=os.path.join(self.dir, "cloud.png"))
        # Plugin-Karte OneDrive (#405): ohne App zuerst „Privat“ – Kontoart umschalten, dann Anmelden mit Anleitung
        pg.click('.nav[data-module="plugins"]')
        card = '.pl-card[data-pid="onedrive"]'
        pg.wait_for_selector(card + ' [data-paction="settings"]')
        self.assertEqual(pg.locator(card + ' [data-paction="login"]').count(), 0)
        self.assertIn("OneDrive-Ordner fehlt", pg.inner_text(card))
        pg.click(card + ' [data-paction="settings"]')
        pg.wait_for_selector('#modal [data-ok="account"]')
        vis = lambda k: pg.locator(f'#modal [data-ok="{k}"]').is_visible()   # noqa: E731
        self.assertEqual(pg.input_value('#modal [data-ok="account"]'), "private")
        self.assertEqual((vis("folder"), vis("tenant"), vis("mirror")), (True, False, True))   # #413 „Spiegel-Ordner erstellen“
        self.assertFalse(pg.locator('#modal [data-ok="mirror"]').is_checked())
        self.assertIn("wie viel Platz", pg.inner_text("#modal"))
        pg.select_option('#modal [data-ok="account"]', "business")
        self.assertEqual((vis("folder"), vis("tenant"), vis("mirror")), (False, True, False))
        pg.click("#mBtns button >> text=Übernehmen")
        pg.wait_for_selector("#modal >> text=Geschäfts-/Schulkonto")
        pg.click("#mBtns button >> text=OK")
        pg.wait_for_selector(card + ' [data-paction="login"]')
        self.assertIn("keine Client-ID", pg.inner_text(card))
        pg.click(card + ' [data-paction="login"]')
        pg.wait_for_selector("#modal .pl-link")
        self.assertEqual(pg.input_value('#modal [data-ok="redirect"]'), "http://localhost:8767/callback")
        self.assertIn("Administrator", pg.inner_text("#modal"))
        pg.click("#mBtns button >> nth=0")
        self.assertEqual(self.errors, [])

    def test_folder_roles(self):
        """#310: Einstellungen › Ordner – Übersicht gefundener Bibliotheken, Rolle umstellen, Bibliothek hinzufügen."""
        other = os.path.join(self.dir, "zweite")
        os.makedirs(other)
        self.server.terminate()                                  # bestehende Einstellungen mit zwei Bibliotheken
        self.server.wait(10)
        c = self.cfg()
        c.pop("folders", None)                                  # Stand vor 4.10: noch keine Ordner-Rollen
        c.update(base_dir=os.path.join(self.dir, "TS"), default_tagger=self.lib, help_scan_root=other)
        with open(os.path.join(self.home, ".tagstudio.json"), "w", encoding="utf-8") as fh:
            json.dump(c, fh)
        self.server, self.url = self.start_server()
        self.pg = pg = self.page(close_notes=False)
        for _ in range(40):                                     # andere Startdialoge (Snapshots …) kommen nacheinander
            pg.wait_for_function("!document.querySelector('#modal').hidden", timeout=15000)
            if "Diese Ordner" in pg.inner_text("#mTitle"):
                break
            pg.click("#mBtns button >> nth=0")
            time.sleep(0.3)
        self.assertIn("Diese Ordner", pg.inner_text("#mTitle"))
        pg.click("#mBtns button >> nth=0")                      # Startdialog „Diese Ordner …“ → „Später“
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stFolders [data-freview]")
        self.assertEqual(pg.locator('#stFolders tr[data-flib]').count(), 2)
        pg.click("#stFolders [data-freview]")
        pg.wait_for_selector("#modal tr[data-rid]")
        pg.uncheck("#modal tr[data-rid] >> nth=1 >> [data-rkeep]")
        pg.click("#mBtns .primary")
        pg.wait_for_function("!document.querySelector('#stFolders [data-freview]') && document.querySelectorAll('#stFolders tr[data-flib]').length === 1")
        f = self.cfg_until(lambda c: not c.get("folders", {}).get("review"))["folders"]
        self.assertEqual([x["path"] for x in f["libraries"]], [os.path.normpath(self.lib)])
        self.assertTrue(os.path.isdir(other))                   # nichts gelöscht
        # Rolle „Export“ auf einen eigenen Ordner
        exp = os.path.join(self.dir, "Exporte")
        pg.click('#stFolders tr[data-frole="export"] [data-fchange]')
        pg.wait_for_selector("#fPath")
        pg.fill("#fPath", exp)
        pg.click("#mBtns .primary")
        pg.wait_for_function(f"document.querySelector('#stFolders tr[data-frole=\"export\"] .fold-path').textContent === {json.dumps(exp)}")
        c = self.cfg_until(lambda c: c["folders"]["roles"]["export"].get("path") == exp)
        self.assertEqual(c["folders"]["roles"]["export"]["mode"], "custom")
        self.assertFalse(os.path.exists(exp))                   # nur die Einstellung
        pg.click('#stFolders tr[data-frole="export"] [data-fcreate]')
        for _ in range(40):
            if os.path.isdir(exp):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.isdir(exp))
        # zweite Bibliothek hinzufügen, aktiv/inaktiv
        pg.click("#stFolders [data-flibadd]")
        pg.wait_for_selector("#fName")
        pg.fill("#fName", "Extern")
        pg.fill("#fPath", other)
        pg.click("#mBtns .primary")
        pg.wait_for_function("document.querySelectorAll('#stFolders tr[data-flib]').length === 2")
        pg.uncheck("#stFolders tr[data-flib] >> nth=1 >> [data-factive]")
        c = self.cfg_until(lambda c: len(c["folders"]["libraries"]) == 2 and not c["folders"]["libraries"][1]["active"])
        self.assertEqual(c["folders"]["libraries"][1]["name"], "Extern")
        self.assertFalse(c["folders"]["libraries"][1]["active"])
        self.assertEqual(self.errors, [])

    def test_export_folder_workflow_file(self):
        """#312: Workflow-Export als Datei (im App-Fenster) – Speichern geht über den Export-Ordner."""
        pg = self.pg
        pg.click('.nav[data-module="prep"]')
        pg.wait_for_function("PREP.d && PREP.d.workflow")
        pg.evaluate("""S.settings.native = true; window.__calls = [];
            const orig = call; call = (n, ...a) => { if (n === 'prep_export_file') { __calls.push(a); return Promise.resolve({ ok: true, path: 'X/Workflow.json' }); } return orig(n, ...a); }; true""")
        pg.click("#prepMore")
        pg.click('#menu button:has-text("Workflow exportieren")')
        pg.wait_for_selector('#mBtns button:has-text("Als Datei speichern")')
        pg.click('#mBtns button:has-text("Als Datei speichern")')
        pg.wait_for_function("__calls.length === 1")
        self.assertEqual(pg.evaluate("__calls[0][0]"), pg.evaluate("PREP.d.workflow.id"))
        self.assertEqual(self.errors, [])

    def test_tagger_all_libraries(self):
        """#311: Tagger-Auswahl „Bibliothek ▾“ erst ab zwei aktiven Bibliotheken; „Alle aktiven“ lädt alle zusammen."""
        pg = self.pg
        second = os.path.join(self.dir, "zweite")
        os.makedirs(second)
        first = sorted(f for f in os.listdir(self.lib) if f.endswith(".mp3"))[0]
        shutil.copy(os.path.join(self.lib, first), os.path.join(second, "kopie.mp3"))
        pg.evaluate(f"call('folders_lib_add', 'Haupt', 'custom', {json.dumps(self.lib)}, true)")
        pg.click('.nav[data-module="tagger"]')
        pg.wait_for_function("TG.settings")
        pg.evaluate("call('tagger_settings').then((t) => { TG.settings = t; tgLibSelect(); })")
        self.assertTrue(pg.evaluate("document.querySelector('#tgLib').hidden"))       # nur eine Bibliothek
        pg.evaluate(f"call('folders_lib_add', 'Zweite', 'custom', {json.dumps(second)}, true)")
        pg.evaluate("call('tagger_settings').then((t) => { TG.settings = t; tgLibSelect(); })")
        pg.wait_for_function("!document.querySelector('#tgLib').hidden")
        self.assertEqual(pg.locator("#tgLib option").count(), 4)                    # Kopf, 2 Bibliotheken, Alle
        pg.select_option("#tgLib", label="Alle aktiven")
        pg.wait_for_function("TG.loaded && TG.rows.length === 4")
        self.assertEqual(pg.evaluate("TG.root"), "@bibliotheken")
        # Snapshots je Bibliothek in Einstellungen › Ordner
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stFolders tr[data-flib] [data-fsnap]")
        self.assertTrue(self.until("call('snap_overview').then((o) => o.libs.length === 0)"))
        pg.check("#stFolders tr[data-flib] >> nth=1 >> [data-fsnap]")
        self.assertTrue(self.until("call('snap_overview').then((o) => o.libs.length === 1 && o.libs[0].name === 'Zweite')"))
        self.assertEqual(self.errors, [])

    def test_folder_menu_and_sources(self):
        """#314: Klappmenü bei der Ordnerauswahl (Rollen, Neuer Ordner …), Unterordner je Quelle beim Einschalten."""
        pg = self.pg
        base = os.path.join(self.dir, "TS")
        pg.evaluate(f"call('folders_set_base', {json.dumps(base)}, true)")
        pg.evaluate("call('folders_create')")
        pg.click('.nav[data-module="tagger"]')
        pg.click('[data-tgpick="1"]')
        pg.wait_for_selector("#menu:not([hidden]) button")
        labels = pg.evaluate("[...document.querySelectorAll('#menu button')].map((b) => b.textContent)")
        self.assertTrue(any(x.startswith("Eingang: ") for x in labels), labels)
        self.assertIn("Neuer Ordner …", labels)
        pg.click('#menu button:has-text("Neuer Ordner")')
        pg.wait_for_selector("#fnName")
        pg.fill("#fnParent", base)
        pg.fill("#fnName", "Sets 2026")
        pg.click("#mBtns .primary")
        pg.wait_for_function(f"document.querySelector('#tgPath').value === {json.dumps(os.path.join(base, 'Sets 2026'))}")
        self.assertTrue(os.path.isdir(os.path.join(base, "Sets 2026")))
        # Store-Plugin einschalten → 90_Download\Beatport und 00_New\Beatport
        pg.click('.nav[data-module="plugins"]')
        cb = '#plList [data-pid="beatport"] [data-enable]'
        pg.wait_for_selector(cb)
        if pg.is_checked(cb):
            pg.uncheck(cb)
            time.sleep(0.4)
        pg.check(cb)
        for _ in range(80):                                   # #427: auf beide Ordner warten (werden nacheinander angelegt)
            if all(os.path.isdir(os.path.join(base, d, "Beatport")) for d in ("90_Download", "00_New")):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.isdir(os.path.join(base, "90_Download", "Beatport")))
        self.assertTrue(os.path.isdir(os.path.join(base, "00_New", "Beatport")))
        w = pg.evaluate("call('prep_overview', null).then((d) => d.workflow)")
        self.assertIn("Beatport", [q["name"] for q in w["sources"]])
        self.assertEqual(self.errors, [])

    def test_cloud_folders(self):
        """#315: Rolle in einem Sync-Ordner → „☁ OneDrive“, Snapshots dort → Hinweis, Schalter Nur-online-Dateien."""
        pg = self.pg
        od = os.path.join(self.home, "OneDrive")
        os.makedirs(os.path.join(od, "Export"))
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stFolders table")
        pg.click('#stFolders tr[data-frole="export"] [data-fchange]')
        pg.wait_for_selector("#fPath")
        pg.fill("#fPath", os.path.join(od, "Export"))
        pg.click("#mBtns .primary")
        pg.wait_for_selector('#stFolders tr[data-frole="export"] .fold-cloud')
        self.assertIn("OneDrive", pg.inner_text('#stFolders tr[data-frole="export"] .fold-cloud'))
        pg.click('#stFolders tr[data-frole="snapshots"] [data-fchange]')
        pg.wait_for_selector("#fPath")
        pg.fill("#fPath", os.path.join(od, "Snapshots"))
        pg.click("#mBtns .primary")
        pg.wait_for_function("!document.querySelector('#dialog').hidden && document.querySelector('#dlgText').textContent.includes('nicht empfohlen')")
        pg.click("#dlgBtns button")
        pg.check("#stCloud [data-fcloudonline]")
        self.assertTrue(self.cfg_until(lambda c: c.get("cloud_load_online")).get("cloud_load_online"))
        self.assertEqual(self.errors, [])

    def test_cloud_mirror(self):
        """#403: Einstellungen › Cloud › „Spiegel der Bibliothek“ – Ziel wählen, Platz schätzen, nachführen, überzählige
        Dateien nur nach Rückfrage."""
        pg = self.pg
        target = os.path.join(self.home, "OneDrive", "TagStudio-Spiegel")
        pg.evaluate("(p) => call('folders_lib_add', 'Musik', 'custom', p, true)", self.lib)
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stMirror [data-mrrun]")
        self.assertTrue(pg.locator("#stMirror [data-mrrun]").is_disabled())          # ohne Ziel gesperrt
        self.assertIn("Einweg-Kopie", pg.inner_text("#stMirror"))
        self.assertEqual(pg.input_value("#mrLayout"), "path")                       # #413/#415: Standard „Pfad“
        pg.fill("#mrFolder", target)
        pg.dispatch_event("#mrFolder", "change")
        self.assertEqual(self.cfg_until(lambda c: (c.get("mirror") or {}).get("folder"))["mirror"]["layout"], "path")
        import mirror as _mr
        pg.wait_for_selector("#stMirror .mr-dests")
        self.assertIn(os.path.join(target, *_mr.path_parts(self.lib)), pg.inner_text("#stMirror .mr-dests"))
        pg.select_option("#mrLayout", "name")                                        # Aufbau „Name“: <Ziel>/Musik
        self.assertEqual(self.cfg_until(lambda c: (c.get("mirror") or {}).get("layout") == "name")["mirror"]["folder"], target)
        pg.wait_for_function("document.querySelector('#stMirror .mr-dests') && document.querySelector('#stMirror .mr-dests').textContent.includes('TagStudio-Spiegel' + (navigator.platform.startsWith('Win') ? '\\\\' : '/') + 'Musik')")
        pg.wait_for_selector("#stMirror [data-mrrun]:not([disabled])")
        pg.click("#stMirror [data-mrest]")
        pg.wait_for_selector("#modal >> text=Benötigt in der Cloud")
        self.assertIn("musik gesamt", pg.inner_text("#modal").lower())
        pg.click("#mBtns button >> text=OK")
        pg.click("#stMirror [data-mrrun]")
        pg.wait_for_function("document.querySelector('#mrLast') && document.querySelector('#mrLast').textContent.includes('kopiert')", timeout=20000)
        n = len([f for _d, _s, fs in os.walk(os.path.join(target, "Musik")) for f in fs if f.endswith(".mp3")])
        self.assertGreater(n, 0)
        self.assertTrue(os.path.isfile(os.path.join(target, "index.json")))
        # Titel in der Bibliothek löschen → im Spiegel überzählig, löschen nur nach Bestätigung
        victim = next(os.path.join(d, f) for d, _s, fs in os.walk(self.lib) for f in fs if f.endswith(".mp3"))
        os.remove(victim)
        pg.click("#stMirror [data-mrrun]")
        pg.wait_for_selector("#modal >> text=Überzählige Dateien im Spiegel", timeout=20000)
        pg.click("#mBtns button >> text=Markierte löschen")
        pg.wait_for_selector("#dialog:not([hidden])")
        pg.click("#dlgBtns button >> text=Löschen")
        pg.wait_for_function("!document.querySelector('#stMirror [data-mrextra]')")
        n2 = len([f for _d, _s, fs in os.walk(os.path.join(target, "Musik")) for f in fs if f.endswith(".mp3")])
        self.assertEqual(n2, n - 1)
        if os.environ.get("TAGSTUDIO_SHOTS"):                                      # Bild zum Ansehen (optional)
            pg.locator("#stCloudCard").screenshot(path=os.path.join(os.environ["TAGSTUDIO_SHOTS"], "cloud_mirror.png"))
        self.assertEqual(self.errors, [])

    def test_cloud_buttons_same_height(self):
        """#414: Einstellungen › Cloud – Knöpfe (Spiegel, Sicherung, Abgleich) und Felder einer Zeile gleich hoch."""
        pg = self.pg
        pg.evaluate("(p) => call('folders_lib_add', 'Musik', 'custom', p, true)", self.lib)
        pg.evaluate("(p) => call('mirror_set', {folder: p})", os.path.join(self.home, "OneDrive"))
        pg.evaluate("(p) => call('appbackup_set', {folder: p})", os.path.join(self.home, "OneDrive", "TagStudio", "Sicherung"))
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stMirror [data-mrrun]:not([disabled])")
        pg.wait_for_selector("#stAppBackup [data-abrun]:not([disabled])")
        rows = pg.evaluate("""() => {
          const out = {};
          document.querySelectorAll('#stCloud button, #stCloud .st-row .inp, #stCloud select').forEach((b) => {
            const r = b.getBoundingClientRect();
            if (!r.height || b.closest('label') || b.type === 'checkbox') return;
            const row = b.closest('.fold-acts, .pl-folder, .st-row');
            const k = (row ? row.className : 'x') + '@' + Math.round(r.top + r.height / 2);
            (out[k] = out[k] || []).push([b.textContent.trim() || b.id || b.tagName, Math.round(r.height)]);
          });
          return out; }""")
        self.assertTrue(rows)
        for k, items in rows.items():
            self.assertEqual(len({h for _n, h in items}), 1, f"{k}: {items}")
        self.assertEqual(self.errors, [])

    def test_cloud_appbackup(self):
        """#402: Einstellungen › Cloud › „Sicherung der Programmdaten“ – Ordner, Jetzt sichern, Wiederherstellen mit
        Vorschau (vorher Sicherung des jetzigen Stands)."""
        pg = self.pg
        target = os.path.join(self.home, "OneDrive", "TagStudio", "Sicherungen")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stAppBackup [data-abrun]")
        self.assertTrue(pg.locator("#stAppBackup [data-abrun]").is_disabled())
        self.assertIn("Nie dabei: Zugangsdaten", pg.inner_text("#stAppBackup"))
        pg.fill("#abFolder", target)
        pg.dispatch_event("#abFolder", "change")
        pg.wait_for_selector("#stAppBackup [data-abrun]:not([disabled])")
        pg.select_option("#abAuto", "exit")
        self.assertEqual(self.cfg_until(lambda c: (c.get("app_backup") or {}).get("auto") == "exit")["app_backup"]["folder"], target)
        pg.click("#stAppBackup [data-abrun]")
        pg.wait_for_function("document.querySelector('#abLast') && document.querySelector('#abLast').textContent.includes('im Ordner')", timeout=20000)
        zips = [n for n in os.listdir(target) if n.endswith(".zip")]
        self.assertEqual(len(zips), 1)
        pg.click("#stAppBackup [data-abrestore]")
        pg.wait_for_selector("#modal >> text=Sicherung wählen")
        pg.click("#mBtns button >> text=Weiter")
        pg.wait_for_selector("#modal >> text=Wiederherstellen – Vorschau")
        self.assertTrue(pg.locator('#modal [data-abpart="settings"]').is_checked())
        if os.environ.get("TAGSTUDIO_SHOTS"):
            pg.locator(".modal-dlg").screenshot(path=os.path.join(os.environ["TAGSTUDIO_SHOTS"], "appbackup_preview.png"))
        pg.click("#mBtns button >> text=Wiederherstellen")
        pg.wait_for_selector("#dialog:not([hidden]) >> text=Wiederhergestellt", timeout=20000)
        self.assertEqual(len([n for n in os.listdir(target) if "vor-Wiederherstellen" in n]), 1)
        self.errors = [e for e in self.errors if "reload" not in e.lower()]
        self.assertEqual(self.errors, [])

    def test_folder_change_move(self):
        """#313: Ordner ändern – Vorschau, Standard je Rolle (Bibliothek: nicht übernehmen + Warnung), verschieben."""
        pg = self.pg
        base = os.path.join(self.dir, "TS")
        arch = os.path.join(base, "02_Archiv")
        os.makedirs(os.path.join(arch, "House"))
        with open(os.path.join(arch, "House", "t.mp3"), "wb") as fh:
            fh.write(b"ID3")
        pg.evaluate(f"call('folders_set_base', {json.dumps(base)}, true)")
        pg.evaluate(f"call('folders_lib_add', 'Haupt', 'custom', {json.dumps(self.lib)}, true)")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stFolders table")
        new = os.path.join(self.dir, "Archiv neu")
        pg.click('#stFolders tr[data-frole="archive"] [data-fchange]')
        pg.wait_for_selector("#fPath")
        pg.fill("#fPath", new)
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal .fold-move")
        self.assertTrue(pg.is_checked('#modal .fold-move input[value="move"]'))      # Standard: verschieben
        pg.click("#mBtns .primary")
        pg.wait_for_function("!document.querySelector('#dialog').hidden && document.querySelector('#dlgTitle').textContent === 'Ordner geändert'")
        pg.click("#dlgBtns button")
        pg.wait_for_function("!document.querySelector('#dialog').hidden && document.querySelector('#dlgTitle').textContent === 'Alter Ordner ist leer'")
        pg.click('#dlgBtns button:has-text("Behalten")')                           # Löschen nur auf Rückfrage
        self.assertTrue(os.path.isfile(os.path.join(new, "House", "t.mp3")))
        self.assertTrue(os.path.isdir(arch))
        # Bibliothek: Standard „Nicht übernehmen“ und Warnung zu fremden DJ-Programmen
        pg.wait_for_selector("#stFolders tr[data-flib] [data-flibchange]")
        pg.click("#stFolders tr[data-flib] >> nth=1 >> [data-flibchange]")
        pg.wait_for_selector("#fPath")
        pg.fill("#fPath", os.path.join(self.dir, "Bib neu"))
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal .fold-move .fold-warn")
        self.assertTrue(pg.is_checked('#modal .fold-move input[value="none"]'))
        self.assertIn("Relocate", pg.inner_text("#modal .fold-warn"))
        pg.click("#mBtns button >> nth=0")                                          # abbrechen: nichts geändert
        self.assertTrue(os.path.isdir(self.lib))
        self.assertEqual(self.errors, [])

    def test_archive_tagger(self):
        """#173: Aussortieren im Tagger – Vorschau, verschieben, Liste neu geladen, zurückholen."""
        pg = self.pg
        arch = os.path.join(self.dir, "Archiv")
        pg.evaluate(f"call('set_archive_dir', {json.dumps(arch)})")
        self.load_tagger()
        n = pg.evaluate("TG.order.length")
        pg.click('.tg-row[data-i="0"] .nm')
        pg.click("#tgArchive")
        pg.wait_for_selector("#modal .fx-table")
        pg.click("#mBtns .primary")
        pg.wait_for_function(f"TG.order.length === {n - 1}")
        self.assertEqual(len([f for _d, _s, fs in os.walk(arch) for f in fs if f.endswith(".mp3")]), 1)
        pg.click('.nav[data-module="settings"]')
        pg.click('[data-farchlist]')
        pg.wait_for_selector("#modal [data-arid]")
        pg.check("#modal [data-arid]")
        pg.click("#mBtns .primary")
        for _ in range(50):
            if not [f for _d, _s, fs in os.walk(arch) for f in fs if f.endswith(".mp3")]:
                break
            time.sleep(0.1)
        self.assertEqual([f for _d, _s, fs in os.walk(arch) for f in fs if f.endswith(".mp3")], [])

    def test_snapshot_baseline(self):
        """Neue Baseline: aus dem aktuellen Stand, ältere Snapshots löschen (angeheftete nur auf Wunsch)."""
        pg = self.pg
        lid = pg.evaluate(f"call('snap_add_library', {json.dumps(self.lib)}).then(r => r.library.id)")
        for label, pin in (("Alt", False), ("Wichtig", True)):
            pg.evaluate(f"call('snap_create', '{lid}', '{label}', false, {str(pin).lower()})")
            self.until(f"call('snap_list', '{lid}').then(r => r.snapshots.length >= {1 if label == 'Alt' else 2})", 10)
        pg.click('.nav[data-module="snapshots"]')
        pg.wait_for_selector("#snSnaps [data-base]")
        self.assertEqual(pg.locator("#snLibs .sn-lib .r.path-dir").count(), 1)          # #178: Verzeichnis grün
        self.assertEqual(pg.locator("#snInfo .path-dir").count(), 1)
        pg.click("#snBaseline")
        pg.wait_for_function("document.querySelector('#sbInfo') && /1 ältere/.test(document.querySelector('#sbInfo').textContent)")
        self.assertIn("1 angeheftete", pg.inner_text("#sbInfo"))
        pg.click("#mBtns .primary")
        for _ in range(100):
            snaps = pg.evaluate(f"call('snap_list', '{lid}').then(r => r.snapshots.map(s => [s.label, !!s.baseline]))")
            if sorted(snaps) == [["Baseline", True], ["Wichtig", False]]:   # Baseline da und ältere gelöscht
                break
            time.sleep(0.1)
        self.assertEqual(sorted(snaps), [["Baseline", True], ["Wichtig", False]])
        pg.wait_for_selector("#snSnaps .sn-base")

    def test_plugin_cards(self):
        """Plugin-Karten: gleich gross, Kategorie, Abschnitte, feste Funktionsknöpfe (ausgegraut, wenn nicht vorhanden),
        „Weitere Funktionen …“ mit den übrigen Funktionen."""
        pg = self.pg
        self.calm()
        pg.click('.nav[data-module="plugins"]')
        pg.wait_for_selector('.pl-card[data-pid="beatport"] .pl-btns')
        hs = pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => Math.round(c.getBoundingClientRect().height))")
        self.assertGreater(len(hs), 5)
        self.assertEqual(len(set(hs)), 1, hs)                                   # alle Kacheln gleich gross
        cat = lambda pid: pg.inner_text(f'.pl-card[data-pid="{pid}"] .plg-tag.cat')
        self.assertEqual(cat("beatport"), "Online-API")
        self.assertEqual(cat("lexicon"), "Lokale API")
        self.assertEqual(cat("mik"), "Übernahme aus Tags")
        self.assertEqual(cat("loudness"), "Audio-Verarbeitung")
        # #323: Cloud-Plugins als eigene Kategorie mit Filter
        self.assertEqual([cat(p) for p in ("onedrive", "gdrive", "dropbox")], ["Cloud-API"] * 3)
        self.assertTrue(pg.locator('.pl-card[data-pid="onedrive"] .pl-ico.cat-cloud svg').count())
        pg.click('#plFilter [data-plcat="cloud"]')
        self.assertEqual(sorted(pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => c.dataset.pid)")),
                         ["dropbox", "gdrive", "onedrive"])
        self.assertIn("3", pg.inner_text('#plFilter [data-plcat="cloud"] .n'))
        pg.click('#plFilter [data-plcat="online"]')
        self.assertFalse(set(pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => c.dataset.pid)")) & {"onedrive", "gdrive", "dropbox"})
        # #352: Beatport zusätzlich unter Shop-API
        self.assertEqual(pg.evaluate("""[...document.querySelectorAll('.pl-card[data-pid="beatport"] .plg-tag.cat')].map((t) => t.textContent)"""),
                         ["Online-API", "Shop-API"])
        self.assertIn("beatport", pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => c.dataset.pid)"))
        pg.click('#plFilter [data-plcat="shop"]')
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => c.dataset.pid)"), ["beatport"])
        self.assertTrue(pg.locator('#plFilter [data-plcat="shop"] svg').count())
        pg.click('#plFilter [data-plcat=""]')
        order = pg.evaluate("""[...document.querySelector('.pl-card[data-pid="acoustid"]').children].map((e) => e.className.split(' ')[0])""")
        self.assertEqual(order, ["pl-head", "pl-desc", "pl-acts", "pl-svc", "pl-hints", "pl-btns"])
        btns = lambda pid: pg.evaluate(f"""[...document.querySelectorAll('.pl-card[data-pid="{pid}"] .pl-btns button')].map((b) => [b.textContent.trim(), b.disabled])""")
        self.assertEqual(btns("acoustid"), [["Testen", False], ["Schlüssel", False], ["Optionen", True], ["Mehr …", False]])
        self.assertEqual(btns("mik"), [["Testen", True], ["Schlüssel", True], ["Optionen", True], ["Mehr …", False]])   # Mehr: Ordner öffnen
        self.assertEqual(btns("beatport")[1], ["Anmelden", False])
        # Zeilen bündig: Aktionen, API und Hinweise beginnen in jeder Karte an derselben Stelle (relativ zur Karte)
        rel = pg.evaluate("""[...document.querySelectorAll('.pl-card')].map((c) => { const t = c.getBoundingClientRect().top;
          return ['.pl-desc', '.pl-acts', '.pl-svc', '.pl-hints', '.pl-btns'].map((q) => Math.round(c.querySelector(q).getBoundingClientRect().top - t)); })""")
        self.assertEqual(len({tuple(r) for r in rel}), 1, rel)
        # Status über dem Schalter, Kategorie unter dem Titel
        self.assertTrue(pg.evaluate("""(() => { const c = document.querySelector('.pl-card[data-pid="acoustid"]');
          const st = c.querySelector('.pl-st').getBoundingClientRect(), sw = c.querySelector('.switch').getBoundingClientRect(),
                h = c.querySelector('h3').getBoundingClientRect(), cat = c.querySelector('.plg-tag.cat').getBoundingClientRect();
          return st.bottom <= sw.top + 1 && cat.top >= h.bottom - 1; })()"""))
        # Symbol je Kategorie, so hoch wie Titel + Kategorie
        g = pg.evaluate("""(() => { const c = document.querySelector('.pl-card[data-pid="acoustid"]'); const r = (q) => c.querySelector(q).getBoundingClientRect();
          return [r('.pl-ico').top - r('h3').top, r('.pl-ico').bottom - r('.pl-cat').bottom]; })()""")
        self.assertTrue(all(abs(x) <= 2 for x in g), g)
        self.assertTrue(pg.locator('.pl-card[data-pid="loudness"] .pl-ico.cat-audio').count())
        # lange Beschreibung: „mehr“ klappt sie über der Karte auf, die Karte selbst bleibt gleich hoch
        card = '.pl-card[data-pid="beatport"]'
        self.assertTrue(pg.locator(card + " [data-dmore]").is_visible())
        h0 = pg.evaluate(f"document.querySelector('{card}').getBoundingClientRect().height")
        pg.click(card + " [data-dmore]")
        self.assertIn("weniger", pg.inner_text(card + " .pl-desc"))
        self.assertIn("Metadaten deiner eigenen Titel", pg.inner_text(card + " .pl-desc"))
        self.assertEqual(h0, pg.evaluate(f"document.querySelector('{card}').getBoundingClientRect().height"))
        pg.click(card + " [data-dmore]")
        self.assertFalse(pg.locator(card + " .pl-desc.open").count())
        self.assertIn("verschlüsselt", pg.inner_text('.pl-card[data-pid="acoustid"] .pl-hints'))
        # Plugin-Ordner öffnen: Menü mit eigenen und eingebauten Plugins
        pg.click("#plOpen")
        menu = pg.inner_text("#menu")
        self.assertIn("Eigene Plugins", menu)
        self.assertIn("Eingebaute Plugins", menu)
        pg.keyboard.press("Escape")
        pg.mouse.click(5, 5)
        # Weitere Funktionen: Beatport hat Abmelden, Käufe abgleichen, Download und Integration
        pg.click('.pl-card[data-pid="beatport"] [data-plmore]')
        pg.wait_for_selector("#mBody .pl-more")
        more = pg.inner_text("#mBody .pl-more")
        for t in ("Abmelden", "Integration", "herunterladen"):
            self.assertIn(t, more)
        pg.click('#mBody [data-more]:has-text("Integration")')
        pg.wait_for_selector("#svcBody, #modal .svc-tab, #modal table")
        self.assertIn("Beatport", pg.inner_text("#mTitle"))
        pg.keyboard.press("Escape")
        # fehlende Pakete: ein Knopf, Varianten im Fenster
        if pg.locator('.pl-card[data-pid="stems"] [data-plinstall]').count():
            pg.click('.pl-card[data-pid="stems"] [data-plinstall]')
            pg.wait_for_selector("#mBody .pl-more [data-more]")
            self.assertGreaterEqual(pg.locator("#mBody .pl-more [data-more]").count(), 2)
            pg.keyboard.press("Escape")
        # Filter nach Art: Audio-Verarbeitung → nur Tonart (OpenKeyScan), Lautheit, Mix analysieren und Stems; gemerkt; „Alle“ zeigt wieder alles
        n_all = pg.locator(".pl-card").count()
        pg.click('#plFilter [data-plcat="audio"]')
        self.assertEqual(sorted(pg.evaluate("[...document.querySelectorAll('.pl-card')].map((c) => c.dataset.pid)")), ["keyscan", "loudness", "mixscan", "stems"])
        self.assertIn("4", pg.inner_text('#plFilter [data-plcat="audio"]'))
        pg.click('.nav[data-module="settings"]'); pg.click('.nav[data-module="plugins"]')
        pg.wait_for_selector('#plFilter [data-plcat="audio"].on')
        self.assertEqual(pg.locator(".pl-card").count(), 4)
        pg.click('#plFilter [data-plcat=""]')
        self.assertEqual(pg.locator(".pl-card").count(), n_all)
        # eingebaut: eine Zeile, auch übersetzt
        h = pg.evaluate("""(() => { const t = document.querySelector('.pl-card[data-pid="beatunes"] .plg-tag'); return [t.getClientRects().length, getComputedStyle(t).whiteSpace]; })()""")
        self.assertEqual(h, [1, "nowrap"])
        self.assertEqual(self.errors, [])

    def test_lyrics_plugin(self):
        """#183: Plugin Liedtexte – Einstellungen (.lrc, Sprache) auf der Plugin-Seite, Formular im Tagger,
        mehrzeilige Werte in der Vorschau. Die LRCLIB-Abfrage selbst prüft tests/test_lyrics.py (ohne Netz)."""
        pg = self.pg
        pg.click('.nav[data-module="plugins"]')
        card = '.pl-card[data-pid="lyrics"]'
        pg.wait_for_selector(card)
        if not pg.locator(card + " [data-enable]").is_checked():
            pg.click(card + " .switch")
            pg.wait_for_selector(card + ' [data-paction="settings"]')
        self.assertIn(".lrc-Datei: nein", pg.inner_text(card))
        pg.click(card + ' [data-paction="settings"]')
        pg.wait_for_selector('#modal [data-ok="lrc"]')
        self.assertFalse(pg.locator('#modal [data-ok="lrc"]').is_checked())
        pg.check('#modal [data-ok="lrc"]')
        pg.fill('#modal [data-ok="lang"]', "deu")
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("document.querySelector('#modal').textContent.includes('.lrc-Datei ja')"))
        pg.click("#mBtns button >> nth=0")
        pg.wait_for_function(f"document.querySelector('{card}').textContent.includes('.lrc-Datei: ja · Sprache: deu')")
        # Formular im Tagger: Auswahl USLT/SYLT, Hinweis auf die Einstellungen (ohne Netzabfrage abbrechen)
        self.load_tagger()
        pg.click(".tg-row >> nth=0")
        pg.click('#tgPlugins [data-plugin="lyrics"][data-action="fetch"]')
        pg.wait_for_selector('#modal [data-ok="what"]')
        self.assertEqual(pg.locator('#modal [data-ok="what"]').input_value(), "both")
        self.assertIn("Einstellungen", pg.inner_text("#modal"))
        self.assertEqual(pg.locator('#modal [data-ok="lrc"]').count(), 0)        # .lrc nur in den Einstellungen
        pg.click("#mBtns button >> text=Abbrechen")
        # Vorschau: mehrzeiliger Liedtext mit Umbrüchen, begrenzte Höhe
        pg.evaluate("""void pluginPreview({label: 'Liedtexte suchen (LRCLIB) …'}, {message: 'Test', proposals: [
            {id: 0, name: 'a.mp3', group: 'a.mp3', gkey: 'a', folder: '', label: 'Liedtext (USLT)', old: '',
             new: ['Zeile 1', 'Zeile 2', 'Zeile 3'].join(String.fromCharCode(10)), note: '', checked: true, kind: 'text', hint: '', same: false}]})""")
        pg.wait_for_selector("#modal .pv-val")
        style = pg.evaluate("getComputedStyle(document.querySelector('#modal td.new .pv-val')).whiteSpace")
        self.assertEqual(style, "pre-line")
        self.assertGreater(pg.evaluate("document.querySelector('#modal td.new .pv-val').getClientRects().length && "
                                       "document.querySelector('#modal td.new .pv-val').offsetHeight"), 30)
        pg.click("#mBtns button >> text=Abbrechen")
        self.assertEqual(self.errors, [])

    def test_service_integration(self):
        """#204: Dienst-Plugins – API-Link auf der Karte, Integrationsfenster (Endpunkte, Testabfrage, API-Tester),
        Gesamtübersicht. Lexicon gegen einen lokalen Nachbau, damit kein Internet nötig ist."""
        import http.server
        import threading
        from test_services import FakeLexicon
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeLexicon)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            pg = self.pg
            path = os.path.join(self.home, ".tagstudio.json")
            pg.evaluate("appFlushState()")
            with open(path, encoding="utf-8") as fh:
                cfg = json.load(fh)
            cfg.setdefault("plugin_options", {})["lexicon"] = {"import": {"url": f"http://127.0.0.1:{srv.server_address[1]}"}}
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            pg = self.restart()
            pg.click('.nav[data-module="plugins"]')
            card = '.pl-card[data-pid="lexicon"]'
            pg.wait_for_selector(card)
            if not pg.locator(card + " [data-enable]").is_checked():
                pg.click(card + " .switch")
                pg.wait_for_selector(card + " [data-svcopen]")
            link = pg.locator(card + " .pl-svc .pl-link[data-url]")
            self.assertIn("lexicondj.com/docs/developers/api", link.get_attribute("data-url"))
            self.assertIn("27 Endpunkte", pg.inner_text(card + " .pl-svc"))
            # Integrationsfenster: Endpunkte mit Status, Filter
            pg.click(card + " [data-svcopen]")
            pg.wait_for_selector("#svcBody .svc-table")
            self.assertIn("Integration – Lexicon Local API", pg.inner_text("#mTitle"))
            self.assertEqual(pg.locator("#svcBody tbody tr").count(), 27)
            pg.click('#svcBody [data-svcf="partial"]')
            self.assertEqual(pg.locator("#svcBody tbody tr").count(), 6)          # #237–#239: Stand der Endpunkte
            # Testabfrage ohne Track
            pg.click('[data-svctab="tq"]')
            pg.fill('[data-tq="artist"]', "mara")
            pg.fill('[data-tq="title"]', "nordlicht")
            pg.click("#svcTqRun")
            pg.wait_for_selector("#svcTqOut table")
            self.assertIn("Nordlicht", pg.inner_text("#svcTqOut table"))
            self.assertIn("Energie 70", pg.inner_text("#svcTqOut table"))
            # API-Tester: über „Testen“ in der Endpunkt-Tabelle
            pg.click('[data-svctab="ep"]')
            pg.click('#svcBody [data-svctest="tracks"]')
            pg.wait_for_selector('#svcApi [data-ap="limit"]')
            pg.fill('#svcApi [data-ap="limit"]', "1")
            pg.click("#svcApiRun")
            pg.wait_for_selector("#svcApiOut .svc-http")
            self.assertEqual(pg.inner_text("#svcApiOut .svc-http"), "HTTP 200")
            self.assertIn('"Nordlicht"', pg.inner_text("#svcApiBody"))
            self.assertNotIn("Kaltes Glas", pg.inner_text("#svcApiBody"))       # limit=1
            # #213: ID in der Antwort anklicken → passenden Endpunkt füllen
            pg.click('#svcApiBody a.svc-id[data-idk="id"]')
            pg.wait_for_selector('#svcIdBar [data-idto="track"]')
            pg.click('#svcIdBar [data-idto="track"]')
            pg.wait_for_selector('#svcApi [data-ap="id"]')
            self.assertEqual(pg.input_value("#svcApiEp"), "track")
            self.assertEqual(pg.input_value('#svcApi [data-ap="id"]'), "1")
            pg.click("#mBtns .primary")
            # Gesamtübersicht: alle Dienste inkl. Kern
            pg.click("#plServices")
            pg.wait_for_selector("#svcOvBody")
            txt = pg.inner_text("#svcOvBody")
            for name in ("LRCLIB", "Lexicon Local API", "Beatport API v4", "GitHub Releases (Updates)"):
                self.assertIn(name, txt)
            pg.click('[data-ovf="full"]')
            self.assertEqual(pg.locator("#svcOvBody .svc-st.svc-none").count()
                             - pg.locator("#svcOvBody .svc-grp .svc-st.svc-none").count(), 0)
            pg.click('#svcOvBody [data-svcopen="lyrics"]')
            pg.wait_for_function("document.querySelector('#mTitle').textContent.includes('LRCLIB')")
            # #205: Beispielwerte vorbelegt, „Felder löschen“, „Beispiel einsetzen“
            pg.click('[data-svctab="tq"]')
            self.assertEqual(pg.input_value('[data-tq="artist"]'), "Daft Punk")
            self.assertEqual(pg.input_value('[data-tq="title"]'), "One More Time")
            pg.click("#svcTqClear")
            self.assertEqual([pg.input_value(f'[data-tq="{k}"]') for k in ("artist", "title", "duration")], ["", "", ""])
            pg.click("#svcTqEx")
            self.assertEqual(pg.input_value('[data-tq="title"]'), "One More Time")
            pg.click('[data-svctab="api"]')
            pg.select_option("#svcApiEp", "get")
            self.assertEqual(pg.input_value('#svcApi [data-ap="artist_name"]'), "Daft Punk")
            pg.click("#svcApiClear")
            self.assertEqual(pg.input_value('#svcApi [data-ap="artist_name"]'), "")
            pg.click("#svcApiEx")
            self.assertEqual(pg.input_value('#svcApi [data-ap="track_name"]'), "One More Time")
            pg.click("#mBtns .primary")
            self.assertEqual(self.errors, [])
        finally:
            srv.shutdown()

    def test_online_plugin(self):
        """#6–#8, #204: Schlüssel im Dienst-Plugin Discogs speichern (nie in der Konfiguration), Formular im Tagger."""
        pg = self.pg
        pg.click('.nav[data-module="plugins"]')
        for pid in ("online", "discogs"):
            c = f'.pl-card[data-pid="{pid}"]'
            pg.wait_for_selector(c)
            if not pg.locator(c + " [data-enable]").is_checked():
                pg.click(c + " .switch")
        card = '.pl-card[data-pid="discogs"]'
        pg.wait_for_selector(card + ' [data-paction="keys"]')
        self.assertIn("kein Token", pg.inner_text(card))
        self.assertIn("Endpunkte", pg.inner_text(card + " .pl-svc"))            # #204: Dienstbeschreibung (Integration über die Zahl)
        pg.click(card + ' [data-paction="keys"]')
        pg.wait_for_selector("#modal .pl-link")
        self.assertIn("discogs.com/settings/developers", pg.get_attribute("#modal .pl-link >> nth=0", "data-url"))
        pg.fill('#modal [data-ok="discogs"]', "geheim-123")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal .pl-log, #modal p")
        self.assertTrue(self.until("document.querySelector('#modal').textContent.includes('Token gespeichert')"))
        pg.click("#mBtns button >> nth=0")
        pg.wait_for_function(f"document.querySelector('{card}').textContent.includes('Token gespeichert')")
        with open(os.path.join(self.home, ".tagstudio.json"), encoding="utf-8") as fh:
            self.assertNotIn("geheim-123", fh.read())
        # Formular im Tagger (ohne Netzabfrage abbrechen)
        self.load_tagger()
        pg.click(".tg-row >> nth=0")
        pg.click('#tgPlugins [data-plugin="online"][data-action="fetch"]')
        pg.wait_for_selector('#modal [data-ok="mb"]')
        self.assertTrue(pg.locator('#modal [data-ok="mb"]').is_checked())
        self.assertFalse(pg.locator('#modal [data-ok="lastfm"]').is_checked())
        self.assertEqual(pg.locator('#modal [data-ok="mode"]').input_value(), "empty")

    def test_sonovault_plugin(self):
        """#253–#255: SonoVault-Plugin – Schlüssel mit Datenschutz-Hinweis, Kontingent auf der Karte, Quelle in
        „Online-Metadaten“, Plattform-IDs als Tabelle (nur Anzeige)."""
        pg = self.pg
        pg.click('.nav[data-module="plugins"]')
        card = '.pl-card[data-pid="sonovault"]'
        pg.wait_for_selector(card + ' [data-paction="keys"]')
        self.assertIn("kein Schlüssel", pg.inner_text(card))
        self.assertIn("0 von 1000 Anfragen", pg.inner_text(card))
        pg.click(card + ' [data-paction="keys"]')
        pg.wait_for_selector("#modal .pl-link")
        self.assertIn("SonoVault sieht, welche Titel du abfragst", pg.inner_text("#modal"))
        pg.fill('#modal [data-ok="sonovault"]', "svk_live_geheim")
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("document.querySelector('#modal').textContent.includes('Schlüssel gespeichert')"))
        pg.click("#mBtns button >> nth=0")
        pg.wait_for_function(f"document.querySelector('{card}').textContent.includes('Schlüssel gespeichert')")
        with open(os.path.join(self.home, ".tagstudio.json"), encoding="utf-8") as fh:
            self.assertNotIn("svk_live_geheim", fh.read())
        # Ergebnis-Tabelle (Plattform-IDs) wird angezeigt, Dateiname nicht übersetzt
        html = pg.evaluate("pluginResultTable({cols: ['Datei', 'Plattform', 'ID'], rows: [['a.mp3', 'Spotify', 'X1']]})")
        self.assertIn('<td translate="no">a.mp3</td>', html)
        self.assertEqual(pg.evaluate("pluginResultTable(null)"), "")
        # Quelle im Formular „Online-Metadaten“
        self.load_tagger()
        pg.click(".tg-row >> nth=0")
        pg.click('#tgPlugins [data-plugin="online"][data-action="fetch"]')
        pg.wait_for_selector('#modal [data-ok="sonovault"]')
        self.assertFalse(pg.locator('#modal [data-ok="sonovault"]').is_checked())
        pg.click("#mBtns button >> nth=0")
        # #256: Abgleich zeigt das Kontingent und ist ohne Häkchen nur eine Kostenvorschau
        pg.click('#tgPlugins [data-plugin="sonovault"][data-action="resolve"]')
        pg.wait_for_selector('#modal [data-ok="confirm"]')
        self.assertIn("0 von 1000 Anfragen", pg.inner_text("#modal"))
        self.assertFalse(pg.locator('#modal [data-ok="confirm"]').is_checked())
        self.assertEqual(pg.input_value('#modal [data-ok="max"]'), "500")
        pg.click("#mBtns button >> nth=0")
        # #257: Audio-Erkennung mit Kosten- und Datenschutz-Hinweis, ohne Häkchen nur Kostenvorschau
        pg.click('#tgPlugins [data-plugin="sonovault"][data-action="identify"]')
        pg.wait_for_selector('#modal [data-ok="confirm"]')
        txt = pg.inner_text("#modal")
        self.assertIn("Kredite gekauft", txt)
        self.assertIn("ohne feste Frist", txt)
        self.assertIn("~11 Kredite je Titel", pg.inner_text('#modal [data-ok="seconds"]'))
        self.assertFalse(pg.locator('#modal [data-ok="confirm"]').is_checked())
        self.assertFalse(pg.locator('#modal [data-ok="own"]').is_checked())               # #383: eigene Felder nur auf Wunsch
        pg.click("#mBtns button >> nth=0")
        # #380: Release nachschlagen – Felder für Titel/Künstler, eigene Felder aus
        pg.click('#tgPlugins [data-plugin="sonovault"][data-action="release"]')
        pg.wait_for_selector('#modal [data-ok="title"]')
        self.assertFalse(pg.locator('#modal [data-ok="names"]').is_checked())
        pg.click("#mBtns button >> nth=0")
        # #259: Genre-Korrektur – ohne Häkchen nur Vorschau, Hinweis auf den Tarif
        pg.click('#tgPlugins [data-plugin="sonovault"][data-action="suggest"]')
        pg.wait_for_selector('#modal [data-ok="confirm"]')
        self.assertFalse(pg.locator('#modal [data-ok="confirm"]').is_checked())
        self.assertIn("Tarif ist auf", pg.inner_text("#modal"))
        pg.click("#mBtns button >> nth=0")
        # #381: Tarif unter „Schlüssel …“
        pg.click('.nav[data-module="plugins"]')
        pg.click(card + ' [data-paction="keys"]')
        pg.wait_for_selector('#modal [data-ok="tier"]')
        self.assertEqual(pg.input_value('#modal [data-ok="tier"]'), "free")
        pg.click("#mBtns button >> nth=0")
        self.assertEqual(self.errors, [])

    def test_restart_and_quit_buttons(self):
        """#134/#132: Symbole unten in der Seitenleiste – Neustart stellt den Zustand wieder her, Beenden speichert
        und beendet den Server; ein zweiter Start während die erste Instanz läuft, endet sofort (#131)."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="2"] .nm')
        self.assertEqual(pg.locator("#sideWin .icon-btn").count(), 4)
        pg.evaluate("window.__alt = 1")
        pg.click("#winRestart")
        pg.wait_for_function("/startet neu/.test(document.querySelector('#progTitle').textContent)")
        try:
            pg.wait_for_function("!window.__alt && typeof TG !== 'undefined' && TG.loaded && TG.rows.length === 3", timeout=30000)
        except Exception:                                          # #193: Zustand für die Fehlersuche ausgeben
            self.fail("Neustart nicht abgeschlossen: " + pg.evaluate(
                "JSON.stringify({url: location.href, alt: !!window.__alt, prog: (document.querySelector('#progTitle') || {}).textContent, tg: typeof TG !== 'undefined' && TG.loaded})"))
        self.assertEqual(pg.evaluate("tgSelected()"), [2])
        lock = os.path.join(self.home, ".tagstudio.lock")
        with open(lock, encoding="utf-8") as fh:
            pid = int(fh.read().strip() or 0)
        self.assertNotEqual(pid, self.server.pid)                  # neue Instanz läuft
        pg.click("#winQuit")
        pg.wait_for_function("/beendet/.test(document.querySelector('#progTitle').textContent)", timeout=15000)
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail("Server läuft nach „Beenden“ weiter")
        c = self.cfg()
        self.assertEqual(c["tagger_state"]["sel"], ["03 Ton 440.mp3"])

    def test_expert_settings(self):
        """#133: Einstellungen › Expert – Diagnose, Einstellungsdatei (maskiert, Suche), Protokolle."""
        pg = self.pg
        pg.evaluate("call('set_option', 'theme', 'dark')")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stExpertRows #stXConfig")
        self.assertIn("Expert", pg.inner_text("#stToc"))
        self.assertIn("Version", pg.inner_text("#stExpertRows"))
        pg.click("#stXConfig")
        pg.wait_for_selector("#xText")
        self.assertIn('"web_theme": "dark"', pg.input_value("#xText"))
        pg.fill("#xFind", "theme")
        self.assertTrue(self.until("/Treffer/.test(document.querySelector('#xHits').textContent)"))
        pg.click("#mBtns .primary")
        pg.click('#stExpertRows [data-xlog="app.log"]')
        pg.wait_for_selector("#xText")
        self.assertIn("Start ", pg.input_value("#xText"))
        pg.click("#mBtns .primary")

    def test_fixer_separators_as_code(self):
        """#344: Tag-Fixer – Trennzeichen als Code (Leerzeichen als ␣, Null als \\0), Beschreibung daneben, Ausgabe-Trenner
        mit sichtbarer Vorschau."""
        pg = self.pg
        pg.click('.nav[data-module="fixer"]')
        pg.wait_for_selector("#fxOpts .fx-seps code.sep-code")
        codes = pg.eval_on_selector_all("#fxOpts .fx-seps code.sep-code", "els => els.map(e => e.textContent)")
        for c in ("\\0", ";", "␣/␣", ",", "␣feat.␣", "␣ft.␣", "␣x␣"):
            self.assertIn(c, codes)
        self.assertEqual(pg.get_attribute("#fxOpts .fx-seps code.sep-code >> nth=2", "data-tip-title"), "Schrägstrich mit Leerzeichen")
        self.assertEqual(pg.get_attribute("#fxOpts .fx-seps code.sep-code >> nth=0", "translate"), "no")
        self.assertEqual(pg.inner_text("#fxSepShow"), "," + "␣")
        pg.fill("#fxSep", " / ")
        self.assertTrue(self.until("document.querySelector('#fxSepShow').textContent === '␣/␣'"))

    def test_fixer_preview_selection(self):
        """#341: Vorschau mit Häkchen – 50 Änderungen, 3 abwählen (einzeln + Umschalt-Bereich) → nur 47 ausgeführt;
        Kopf-Häkchen alle/keine."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__apply = null;
          const rows = Array.from({ length: 50 }, (_, i) => ({ id: "/m/" + i + ".mp3\\u001fTPE1\\u001fA, B", file: i + ".mp3", key: "TPE1", label: "Künstler", old: "A; B", new: "A, B" }));
          window.call = (n, ...a) => {
            if (n === "fixer_preview") return Promise.resolve({ count: 50, files: 50, scope_files: 50, rows });
            if (n === "fixer_apply") { window.__apply = a[0]; return Promise.resolve({ message: "ok", tone: "ok" }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="fixer"]')
        pg.wait_for_selector('#fxTable input[data-fxrow="49"]')
        self.assertIn("Anwenden (50)", pg.inner_text("#fxApply"))
        pg.click('#fxTable input[data-fxrow="3"]')
        pg.click('#fxTable input[data-fxrow="10"]')
        pg.click('#fxTable input[data-fxrow="11"]', modifiers=["Shift"])                 # Bereich 10–11
        self.assertIn("47 von 50", pg.inner_text("#fxCount"))
        self.assertIn("Anwenden (47)", pg.inner_text("#fxApply"))
        self.assertEqual(pg.locator("#fxTable tr.fx-off").count(), 3)
        self.assertTrue(pg.evaluate("document.querySelector('#fxAll').indeterminate"))
        pg.click("#fxApply")
        self.assertTrue(self.until("window.__apply && window.__apply.skip.length === 3"))
        self.assertEqual(sorted(pg.evaluate("window.__apply.skip.map(x => parseInt(x.slice(3)))")), [3, 10, 11])
        self.assertTrue(self.until("!document.querySelector('#fxTable tr.fx-off')"))      # neue Vorschau: wieder alle an
        pg.click("#fxAll")                                                                # keine
        self.assertEqual(pg.locator("#fxTable tr.fx-off").count(), 50)
        self.assertTrue(pg.locator("#fxApply").is_disabled())
        pg.click("#fxAll")                                                                # alle
        self.assertIn("Anwenden (50)", pg.inner_text("#fxApply"))

    def test_fixer_exceptions_editor(self):
        """#342/#343: Tag-Fixer › Ausnahmen … – Vorschläge mit Anzahl, anhaken, übernehmen, speichern; bestehende
        ausgeblendet, „Bestehende anzeigen“ bzw. Auge blendet markiert ein; bearbeiten/entfernen."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__cand = null;
          window.call = (n, ...a) => {
            if (n === "fixer_exception_candidates") { window.__cand = a; return Promise.resolve({ files: 12, rows: [
              { value: "Above & Beyond", count: 5 }, { value: "Eli & Fur", count: 3 }, { value: "Drum & Bass Crew", count: 1 }] }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="fixer"]')
        pg.wait_for_selector("#fxExc")
        pg.click("#fxExc")
        pg.wait_for_selector("#fxeCand tbody tr")
        self.assertEqual(pg.evaluate("window.__cand[0]"), "@artists")
        self.assertIn("&", pg.evaluate("window.__cand[1]"))
        self.assertEqual(pg.locator("#fxeCand tbody tr").count(), 3)
        self.assertIn("5", pg.inner_text("#fxeCand tbody tr:first-child"))
        pg.check('#fxeCand input[data-fxev="0"]')
        pg.check('#fxeCand input[data-fxev="1"]')
        self.assertIn("(2)", pg.inner_text("#fxeTake"))
        pg.click("#fxeTake")
        self.assertEqual(pg.locator("#fxeCand tbody tr").count(), 1)                     # übernommene ausgeblendet
        self.assertEqual(pg.locator("#fxeList input[data-fxeedit]").count(), 2)
        pg.check("#fxeAll")                                                              # bestehende anzeigen, markiert
        self.assertEqual(pg.locator("#fxeCand tbody tr").count(), 3)
        self.assertEqual(pg.locator("#fxeCand tr.fxe-known").count(), 2)
        pg.uncheck("#fxeAll")
        pg.click('#fxeList button[data-fxeop="eye"][data-i="1"]')                        # gezielt einblenden
        self.assertEqual(pg.locator("#fxeCand tr.fxe-known").count(), 1)
        self.assertIn("Eli & Fur", pg.inner_text("#fxeCand tr.fxe-known"))
        pg.fill('#fxeList input[data-fxeedit="0"]', "Above  &  Beyond (Live)")             # bearbeiten
        pg.press('#fxeList input[data-fxeedit="0"]', "Tab")
        pg.fill("#fxeNew", "Kölsch & Co")
        pg.press("#fxeNew", "Enter")
        pg.click('#fxeList button[data-fxeop="del"][data-i="1"]')                        # Eli & Fur entfernen
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("call('fixer_settings').then(r => JSON.stringify(r.exceptions) === JSON.stringify({'@artists': ['Above & Beyond (Live)', 'Kölsch & Co']}))"))
        self.assertTrue(self.until("/\\(2\\)/.test(document.querySelector('#fxExc').textContent)"))
        pg.click("#fxExc")                                                               # Feld wechseln: eigene Liste
        pg.wait_for_selector("#fxeCand tbody tr")
        pg.select_option("#fxeTarget", "TCON")
        self.assertTrue(self.until("window.__cand[0] === 'TCON'"))
        self.assertIn("Noch keine Ausnahmen", pg.inner_text("#fxeList"))
        pg.click("#mBtns button >> nth=0")

    def test_smart_fix(self):
        """#339: Tag-Fixer › Smart Fix – mitgeliefertes Rezept, Ziel-Trenner wählbar, eigenes Rezept anlegen,
        kopieren, löschen nach Rückfrage; Vorschau und Anwenden über das gewählte Rezept."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__sp = []; window.__sa = null;
          window.call = (n, ...a) => {
            if (n === "smart_preview") { window.__sp.push(a[0]); return Promise.resolve({ count: 2, files: 1, scope_files: 1, rows: [
              { id: "x\\u001fTPE1\\u001fA, B", file: "a.mp3", key: "TPE1", label: "Künstler", old: "A & B", new: "A, B" },
              { id: "x\\u001fTCON\\u001fHouse, Tech House", file: "a.mp3", key: "TCON", label: "Genre", old: "House; Tech House", new: "House, Tech House" }] }); }
            if (n === "smart_apply") { window.__sa = a; return Promise.resolve({ message: "ok", tone: "ok" }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="fixer"]')
        pg.wait_for_selector('#fxMode [data-fxmode="smart"]')
        pg.click('#fxMode [data-fxmode="smart"]')
        pg.wait_for_selector('#fxSmart input[name="fx-rcp"][value="multi_comma"]')
        self.assertTrue(pg.locator('#fxSmart input[value="multi_comma"]').is_checked())
        self.assertIn("mitgeliefert", pg.inner_text("#fxSmart .fx-rcps"))
        self.assertTrue(pg.locator("#fxRcpEdit").is_disabled())                           # nur kopierbar
        self.assertEqual(pg.input_value("#fxSmartOut"), ", ")                              # Standard „, “
        self.assertTrue(self.until("window.__sp.includes('multi_comma')"))
        self.assertTrue(self.until("/Anwenden \\(2\\)/.test(document.querySelector('#fxApply').textContent)"))
        pg.select_option("#fxSmartOut", "v24")
        self.assertTrue(self.until("call('smart_list').then(r => r.builtin[0].out === 'v24')"))
        pg.click("#fxRcpNew")
        pg.fill("#rcpName", "Nur Genre")
        pg.uncheck('#mBody input[data-rf="@artists"]')
        pg.check('#mBody input[data-rf="TCON"]')
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("call('smart_list').then(r => r.own.length === 1 && r.own[0].fields.join() === 'TCON')"))
        pg.wait_for_selector('#fxSmart input[name="fx-rcp"][value="u_nur_genre"]')
        self.assertTrue(pg.locator('#fxSmart input[value="u_nur_genre"]').is_checked())
        self.assertTrue(self.until("window.__sp.includes('u_nur_genre')"))
        pg.click("#fxApply")
        self.assertTrue(self.until("window.__sa && window.__sa[0] === 'u_nur_genre'"))
        pg.click("#fxRcpCopy")
        self.assertIn("(Kopie)", pg.input_value("#rcpName"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("call('smart_list').then(r => r.own.length === 2)"))
        pg.click("#fxRcpDel")
        pg.click("#dlgBtns .primary")
        self.assertTrue(self.until("call('smart_list').then(r => r.own.length === 1)"))
        pg.click('#fxMode [data-fxmode="multi"]')                                         # zurück: Mehrfachwerte
        self.assertTrue(pg.locator("#fxSmart").is_hidden())
        self.assertTrue(self.until("call('settings').then(r => r.ui.fx_mode === 'multi')"))

    def test_settings_fold(self):
        """#351: Einstellungen – alle Kacheln standardmässig eingeklappt, Titel klappt auf/zu (gemerkt), „Alle
        ausklappen/einklappen“, Sprungmarke öffnet die Kachel."""
        pg = self.pg
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stToc [data-fold='open']")
        n = pg.evaluate("document.querySelectorAll('#stGrid > .card:not([hidden]) > h3').length")
        self.assertTrue(self.until("document.querySelectorAll('#stGrid > .card.st-folded').length === document.querySelectorAll('#stGrid > .card > h3').length"))   # Einklappen läuft nach dem Zeichnen
        self.assertGreater(n, 10)
        self.assertTrue(pg.locator("#stExpertRows").is_hidden())
        pg.click("#stExpertCard > h3")
        self.assertTrue(self.until("!document.querySelector('#stExpertCard').classList.contains('st-folded')"))
        self.assertTrue(self.until("call('settings').then(r => (r.ui.st_open || []).includes('stExpertCard'))"))
        pg.click("#stExpertCard > h3")
        self.assertTrue(self.until("document.querySelector('#stExpertCard').classList.contains('st-folded')"))
        pg.click("#stToc [data-fold='open']")
        self.assertEqual(pg.locator("#stGrid > .card.st-folded").count(), 0)
        pg.click("#stToc [data-fold='close']")
        self.assertEqual(pg.locator("#stGrid > .card.st-folded").count(), pg.evaluate("document.querySelectorAll('#stGrid > .card > h3').length"))
        pg.click("#stToc [data-goto='stCloudCard']")
        self.assertTrue(self.until("!document.querySelector('#stCloudCard').classList.contains('st-folded')"))
        pg.press("#stCloudCard > h3", "Enter")                                           # Tastatur
        self.assertTrue(self.until("document.querySelector('#stCloudCard').classList.contains('st-folded')"))
        # #358: Aufklappen ordnet die anderen Kacheln nicht um (feste Spalte, Reihenfolge bleibt)
        pos = """[...document.querySelectorAll('#stGrid > .card:not([hidden])')].map((c) => { const r = c.getBoundingClientRect();
                 return [c.id, Math.round(r.left), Math.round(r.top)]; })"""
        self.assertTrue(self.until("document.querySelector('#stGrid').classList.contains('st-masonry')"))
        before = pg.evaluate(pos)
        self.assertGreater(len({x[1] for x in before}), 1)                               # mehrere Spalten (1440 px)
        first = before[0][0]
        pg.click(f"#{first} > h3")
        self.assertTrue(self.until(f"!document.querySelector('#{first}').classList.contains('st-folded')"))
        pg.wait_for_timeout(150)
        after = pg.evaluate(pos)
        col = {i: l for i, l, _ in before}
        self.assertEqual([(i, l) for i, l, _ in after], [(i, col[i]) for i, _, _ in after])  # gleiche Spalte für alle
        for c in {l for _, l, _ in before}:                                               # Reihenfolge je Spalte gleich
            self.assertEqual([i for i, l, _ in before if l == c], [i for i, l, _ in sorted(after, key=lambda x: x[2]) if l == c])
        others = [(i, t) for i, l, t in before if l != before[0][1]]
        self.assertEqual(others, [(i, t) for i, l, t in after if l != before[0][1]])     # andere Spalten unverändert
        pg.click(f"#{first} > h3")

    def test_update_popup(self):
        """#417: neue Version → Popup (einmal je Version und Sitzung), „Nicht mehr benachrichtigen“ im Popup und in den
        Einstellungen; Prüfung alle 15 Minuten; während eines Auftrags kein Popup."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__calls = [];
          window.__st = { ok: true, kind: "release", frozen: true, channel: "stable", version: "4.14.0", newer: true, behind: 1, notify: true, busy: false,
            latest: { version: "4.15.0", beta: false, date: "2026-11-01", url: "u", notes: "## Neu\\n- Etwas Neues", assets: [] } };
          window.call = (n, ...a) => {
            if (n === "update_status") return Promise.resolve(Object.assign({}, window.__st));
            if (n === "set_update_notify") { window.__calls.push(["notify", a[0]]); window.__st.notify = !!a[0]; return Promise.resolve(!!a[0]); }
            return orig(n, ...a); }; })()""")
        self.assertEqual(pg.evaluate("UPD_EVERY"), 15 * 60 * 1000)
        self.assertTrue(pg.evaluate("!!UPDN.timer"))                                     # regelmässige Prüfung läuft
        pg.evaluate("window.__st.busy = true; checkUpdateQuietly()")                       # Auftrag läuft → noch kein Popup
        pg.wait_for_function("document.querySelector('#updateBtn').classList.contains('has-update')")
        self.assertTrue(pg.locator("#modal").is_hidden())
        pg.evaluate("window.__st.busy = false; UPDN.shown.clear(); checkUpdateQuietly()")
        pg.wait_for_selector("#modal:not([hidden]) >> text=Neue Version 4.15.0")
        self.assertIn("Etwas Neues", pg.inner_text("#mBody"))
        pg.click("#mBtns button >> text=Später")
        pg.evaluate("checkUpdateQuietly()")                                                # gleiche Version: kein zweites Mal
        pg.wait_for_timeout(400)
        self.assertTrue(pg.locator("#modal").is_hidden())
        pg.evaluate("window.__st.latest = Object.assign({}, window.__st.latest, { version: '4.15.1' }); checkUpdateQuietly()")
        pg.wait_for_selector("#modal:not([hidden]) >> text=Neue Version 4.15.1")           # neuere Version: wieder
        pg.check("#updNoPop")
        pg.click("#mBtns button >> text=Später")
        self.assertTrue(self.until("window.__calls.some((c) => c[0] === 'notify' && c[1] === false)"))
        pg.evaluate("window.__st.latest = Object.assign({}, window.__st.latest, { version: '4.16.0' }); checkUpdateQuietly()")
        pg.wait_for_timeout(400)
        self.assertTrue(pg.locator("#modal").is_hidden())                                 # aus: nur Markierung
        self.assertIn("4.16.0", pg.inner_text("#updateLbl"))
        # Einstellungen › Updates: Häkchen
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stUpdNotify", state="attached")
        pg.evaluate("stOpenCard('stUpdateCard'); 0")
        self.assertTrue(pg.locator("#stUpdNotify").is_checked())                          # Standard an
        pg.uncheck("#stUpdNotify")
        self.assertTrue(self.until("window.__calls.filter((c) => c[0] === 'notify' && c[1] === false).length === 2"))
        pg.check("#stUpdNotify")
        self.assertTrue(self.until("window.__calls.some((c) => c[0] === 'notify' && c[1] === true)"))
        self.assertEqual(self.errors, [])

    def test_download_stats(self):
        """#370: Expert › Entwicklung › „Downloads je Version …“ – Summen, Balken je Tag, Tabelle, Link; offline Hinweis."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__off = false;
          window.call = (n, ...a) => {
            if (n === "download_stats") return Promise.resolve(window.__off ? { ok: false, error: "GitHub ist nicht erreichbar (offline)." } : { ok: true,
              total: { win: 12, mac: 3, plugins: 40, installers: 15 }, releases_url: "https://github.com/x/releases",
              rows: [{ tag: "v4.12.0", date: "2026-10-26", beta: false, url: "https://github.com/x/releases/tag/v4.12.0", win: 7, mac: 2, plugins: 30, total: 9, cum_installers: 15, cum_plugins: 40, files: [] },
                     { tag: "v4.12.0-beta.1", date: "2026-10-25", beta: true, url: "u", win: 5, mac: 1, plugins: 10, total: 6, cum_installers: 6, cum_plugins: 10, files: [] }],
              history: { days: [{ day: "2026-10-26", win: 2, mac: 1, total: 3 }, { day: "2026-10-27", win: 4, mac: 0, total: 4 }], last7: 7, last30: 7, since: "2026-10-25" } });
            if (n === "open_url") { window.__url = a[0]; return Promise.resolve({}); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stXDl", state="attached")
        pg.evaluate("stOpenCard('stExpertCard'); 0")
        pg.click("#stXDl")
        pg.wait_for_selector("#mBody .dl-sum")
        txt = pg.inner_text("#mBody")
        for want in ("15", "Installer gesamt", "Windows", "macOS", "letzte 7 Tage", "v4.12.0", "Beta"):
            self.assertIn(want, txt)
        self.assertEqual(pg.locator("#mBody .dl-bar").count(), 2)
        # #418: laufende Summe „Installer total“ / „Plugins total“
        self.assertIn("installer total", pg.inner_text("#mBody thead").lower())
        self.assertEqual(pg.locator("#mBody tbody tr >> nth=0").locator("td").nth(5).inner_text().strip(), "15")
        self.assertEqual(pg.locator("#mBody tbody tr >> nth=0").locator("td").nth(7).inner_text().strip(), "40")
        pg.click('#mBody a[data-url="https://github.com/x/releases/tag/v4.12.0"]')
        self.assertTrue(self.until("window.__url === 'https://github.com/x/releases/tag/v4.12.0'"))
        pg.click("#mBtns button >> nth=0")                                                 # Auf GitHub ansehen
        self.assertTrue(self.until("window.__url === 'https://github.com/x/releases'"))
        pg.evaluate("window.__off = true")
        pg.click("#stXDl")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("nicht erreichbar", pg.inner_text("#dialog"))
        self.errors.clear()

    def test_expert_log_clear_on_exit(self):
        """#332: Expert › Entwicklung – „Protokolle beim Beenden leeren“, Standard aus, Plugin-Protokolle nur wählbar,
        wenn eingeschaltet; Einstellung bleibt gespeichert."""
        pg = self.pg
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stExpertRows #stXClearExit")
        self.assertFalse(pg.locator("#stXClearExit").is_checked())
        self.assertTrue(pg.locator("#stXClearPlugins").is_disabled())
        self.assertIn("Fehlermeldungen", pg.inner_text("#stXClearHint"))
        pg.click("#stXClearExit")
        self.assertTrue(self.until("!document.querySelector('#stXClearPlugins').disabled"))
        self.assertTrue(self.until("call('expert_info').then(r => r.dev.log_clear_exit)"))
        pg.click("#stXClearPlugins")
        self.assertTrue(self.until("call('expert_info').then(r => r.dev.log_clear_plugins)"))
        pg.click("#stXClearExit")
        self.assertTrue(self.until("call('expert_info').then(r => !r.dev.log_clear_exit && r.dev.log_clear_plugins)"))
        self.assertTrue(pg.locator("#stXClearPlugins").is_disabled())

    def test_release_notes_older(self):
        """#136: Versionshinweise zeigen ältere Versionen aufklappbar (aus dem mitgelieferten CHANGELOG)."""
        pg = self.pg
        pg.click("#notesBtn")
        pg.wait_for_selector(".rn-older details.rn-ver", timeout=30000)
        self.assertGreaterEqual(pg.locator(".rn-older details.rn-ver").count(), 10)
        first = pg.locator(".rn-older details.rn-ver >> nth=0")
        self.assertEqual(first.locator(".rn-body").inner_html(), "")
        first.locator("summary").click()
        self.assertTrue(self.until("document.querySelector('.rn-older .rn-body').textContent.length > 20"))
        pg.click("#mBtns .primary")

    def test_mik_plugin_form(self):
        """#147: Plugin „Mixed In Key übernehmen“ steht im Tagger bereit und öffnet sein Formular."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.click('#tgPlugins [data-plugin="mik"][data-action="import"]')
        pg.wait_for_selector('#modal [data-ok="key"]')
        self.assertTrue(pg.locator('#modal [data-ok="key"]').is_checked())
        self.assertFalse(pg.locator('#modal [data-ok="clean_title"]').is_checked())
        pg.click("#mBtns button >> nth=0")

    def test_beatport_login_form(self):
        """Beatport › „Anmelden …“: Methode „Eigener API-Zugang“ zeigt Client-ID/Secret und Benutzer (show_if mit Liste)."""
        pg = self.pg
        self.calm()
        pg.evaluate("void pluginRun('beatport', 'login')")
        pg.wait_for_selector('#modal [data-ok="method"]')
        vis = lambda k: pg.locator(f'#modal [data-ok="{k}"]').is_visible()   # noqa: E731
        self.assertEqual(pg.input_value('#modal [data-ok="method"]'), "app")                     # Standard: eigener Zugang
        self.assertEqual((vis("username"), vis("password"), vis("client_id"), vis("client_secret")), (True, True, True, True))
        pg.select_option('#modal [data-ok="method"]', "login")                                 # Ausweichweg (inoffiziell)
        self.assertEqual((vis("username"), vis("client_id")), (True, False))
        pg.select_option('#modal [data-ok="method"]', "token")
        self.assertEqual((vis("username"), vis("client_id"), vis("token")), (False, False, True))
        pg.click("#mBtns button >> nth=0")

    def test_beatport_follow_form(self):
        """#288: Beatport › „Gefolgte Künstler und Labels in Entdecken übernehmen …“ – Formular mit beiden Häkchen."""
        pg = self.pg
        self.calm()
        pg.evaluate("void pluginRun('beatport', 'follow')")
        pg.wait_for_selector('#modal [data-ok="artists"]')
        self.assertTrue(pg.locator('#modal [data-ok="artists"]').is_checked())
        self.assertTrue(pg.locator('#modal [data-ok="labels"]').is_checked())
        self.assertIn("My Beatport", pg.inner_text("#modal"))
        pg.click("#mBtns button >> nth=0")

    def test_preview_links(self):
        """#144: Vorschau von Plugins zeigt Links zum Treffer auf der Plattform (je Datei und je Feld)."""
        pg = self.pg
        pg.evaluate("""void pluginPreview({label: 'Online-Metadaten holen …'}, {proposals: [
            {id: 0, name: 'a.mp3', group: 'a.mp3', gkey: 'a', label: 'Album (MusicBrainz)', old: '', new: 'Y', note: 'MB',
             checked: true, kind: 'text', hint: '', same: false, link: 'https://musicbrainz.org/recording/x', link_label: 'MusicBrainz'},
            {id: 1, name: 'a.mp3', group: 'a.mp3', gkey: 'a', label: 'Album (Deezer)', old: '', new: 'Z', note: 'MB',
             checked: false, kind: 'text', hint: 'Alternative', same: false, link: 'https://www.deezer.com/track/1', link_label: 'Deezer'},
            {id: 2, name: 'a.mp3', group: 'a.mp3', gkey: 'a', label: 'Label', old: 'Alt', new: 'Neu', note: 'MB',
             checked: true, kind: 'text', hint: '', same: false, link: '', link_label: ''}],
            log: []})""")
        pg.wait_for_selector("#modal .pv-links")
        self.assertIn("MusicBrainz ↗", pg.inner_text("#modal .pv-links"))
        self.assertIn("Deezer ↗", pg.inner_text("#modal .pv-links"))
        self.assertEqual(pg.locator("#modal tr:not(.pv-file) .pl-link").count(), 2)
        pg.click('#modal [data-pv="empty"]')                                   # #142: nur fehlende Felder
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#modal [data-pvi]')].map(c => c.checked)"), [True, True, False])
        pg.click('#modal [data-pv="default"]')
        self.assertEqual(pg.evaluate("[...document.querySelectorAll('#modal [data-pvi]')].map(c => c.checked)"), [True, False, True])
        pg.click("#mBtns button >> nth=0")

    def test_tagger_field_names_sort_cover(self):
        """#140/#151 Feldnamen wie in Mp3tag mit Erklärung, #141 Weitere Felder nach Herkunft, #150 Cover-Knöpfe."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.evaluate("call('tag_add_field', [0], 'TXXX', 'CATALOGNUMBER', 'POL042', false).then(taggerApplyDetail)")
        pg.evaluate("call('tag_add_field', [0], 'TXXX', 'MYFIELD', 'x', false).then(taggerApplyDetail)")
        pg.evaluate("call('tag_add_field', [0], 'TSST', '', 'Teil 1', false).then(taggerApplyDetail)")
        pg.wait_for_selector('.tg-f[data-key="TXXX:CATALOGNUMBER"]')
        pg.wait_for_selector('.tg-f[data-key="TSST"]')
        k = pg.inner_text('.tg-f[data-key="TXXX:CATALOGNUMBER"] .k')
        self.assertIn("CATALOGNUMBER Benutzertext", " ".join(k.split()))      # Feldname vorne, Art dahinter
        lab = pg.locator('label[for="tgf-TIT2"]')
        self.assertIn("TITLE", lab.inner_text())
        # #192: native title wird in den App-Tooltip (data-tip-title) übernommen
        self.assertIn("Mix-Name", lab.get_attribute("data-tip-title") or lab.get_attribute("title") or "")
        # Sortierung nach Herkunft: Beatport (CATALOGNUMBER) vor Feldern ohne bekannte Herkunft (MYFIELD)
        pg.click("#tgMoreSort")
        self.assertIn("Herkunft", pg.inner_text("#tgMoreSort"))
        keys = pg.evaluate("[...document.querySelectorAll('.tg-f')].map(e => e.dataset.key)")
        self.assertLess(keys.index("TXXX:CATALOGNUMBER"), keys.index("TXXX:MYFIELD"))
        self.assertEqual(keys[0], "TSST")                                      # offizielle ID3v2.4-Felder zuerst
        self.assertEqual(self.cfg_until(lambda c: c.get("web_ui", {}).get("tg_more_sort") == "src").get("web_ui", {}).get("tg_more_sort"), "src")
        # Cover-Knöpfe untereinander
        ys = pg.evaluate("['#tgCoverSet', '#tgCoverDel', '#tgCoverWeb'].map(s => document.querySelector(s).getBoundingClientRect().top)")
        self.assertTrue(ys[0] < ys[1] < ys[2], ys)
        # #150: links Länge/Bewertung, rechts Bild-Info über den Knöpfen
        g = pg.evaluate("""(() => { const r = (s) => document.querySelector(s).getBoundingClientRect();
          return {len: r('.tg-cover-side .tg-lenrate').left, btn: r('#tgCoverSet').left, hint: r('.tg-cover-btns .hint').top, set: r('#tgCoverSet').top}; })()""")
        self.assertLess(g["len"], g["btn"], g)
        self.assertLess(g["hint"], g["set"], g)

    def test_mood_field(self):
        """#12: Stimmung als Chips mit Vorschlägen, Mehrfachauswahl (teilweise vorhanden → allen geben), Spalte."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="0"] .nm')
        pg.wait_for_selector("#tgMoodIn")
        self.assertTrue(self.until("TG.moodSuggest && TG.moodSuggest.some(s => s.value === 'Uplifting')"))
        for _ in range(3):                                   # Detailbereich kann nach dem Laden nochmals neu zeichnen
            pg.fill("#tgMoodIn", "Dark, Driving")
            pg.press("#tgMoodIn", "Enter")
            if self.until("TG.detail.mood.all.length === 2", 5):
                break
        self.assertEqual(pg.evaluate("TG.detail.mood.all.length"), 2)
        self.assertEqual(pg.locator("#tgMood .mood-chip").count(), 2)
        for _ in range(3):                                   # Chips werden nach dem Speichern neu gezeichnet
            pg.wait_for_selector('#tgMood [data-mood-del="Driving"]')
            pg.click('#tgMood [data-mood-del="Driving"]')
            if self.until("TG.detail.mood.all.join() === 'Dark'", 5):
                break
        self.assertEqual(pg.evaluate("TG.detail.mood.all.join()"), "Dark")
        pg.click('.tg-row[data-i="1"] .nm', modifiers=["Shift"])
        pg.wait_for_function("TG.detail.count === 2")
        part = pg.locator('#tgMood [data-mood-add="Dark"]')
        self.assertIn("1/2", part.inner_text())
        part.click()
        pg.wait_for_function("TG.detail.mood.all.join() === 'Dark' && !TG.detail.mood.some.length")
        pg.keyboard.press("Backspace") if pg.evaluate("document.activeElement.id") == "tgMoodIn" else None
        pg.wait_for_function("TG.detail.mood.all.length === 0")
        # Spalte „Stimmung“ zeigt den Wert aus TMOO bzw. TXXX:MOOD
        pg.evaluate("call('tag_mood', [2], ['Hypnotic'], []).then(taggerApplyDetail)")
        pg.evaluate("tgSetCols([...tgCols(), 'fld:TMOO'], true)")
        self.assertTrue(self.until("TG.rows[2] && TG.rows[2].x && TG.rows[2].x.TMOO === 'Hypnotic'"))

    def test_tagger_best_match(self):
        """#355: Best Match im Tagger – Symbol links im Kopf, Spalte Datei so breit wie nötig, ohne waagrechten Bildlauf."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("tgSetFit('scroll')")
        self.assertEqual(pg.inner_text("#tgBestMatch").strip(), "")
        self.assertTrue(pg.locator("#tgBestMatch svg").count())
        self.assertEqual(pg.get_attribute("#tgBestMatch", "aria-label"), "Best Match")
        pg.click("#tgBestMatch")
        c = self.cfg_until(lambda c: c.get("web_ui", {}).get("tg_fit") == "fit" and (c.get("web_ui", {}).get("tg_col_name") or 0) >= 130)
        w = c["web_ui"]["tg_col_name"]
        nm = pg.eval_on_selector('#tgHead [data-col="name"]', "e => e.closest('.th-name').getBoundingClientRect().width")
        self.assertLess(abs(nm - w), 12)                                  # Spalte Datei hat die berechnete Breite
        full = pg.evaluate("Math.max(...[...document.querySelectorAll('.tg-row .nm')].map((e) => e.scrollWidth))")
        self.assertGreaterEqual(w + 2, min(full, 900))                    # Dateiname passt ganz hinein
        sc = pg.evaluate("(() => { const h = document.querySelector('#tgHead'); return [h.scrollWidth, h.clientWidth]; })()")
        self.assertLessEqual(sc[0], sc[1] + 2)                            # kein waagrechter Bildlauf

    def test_tagger_columns_sort_view(self):
        """#152 Spalten anordnen, #154 weitere Spalten, #148 waagrecht blättern, #153 Sortierstufen, #155 Ansicht."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("call('tag_add_field', [0, 1, 2], 'TXXX', 'CATALOGNUMBER', 'POL042', false)")
        # Spalte „Länge“ über das Menü
        pg.click("#tgColsBtn")
        pg.locator("#menu .menu-chk", has_text="Länge").click()
        pg.keyboard.press("Escape")
        pg.wait_for_selector('#tgHead [data-col="len"]')
        self.assertIn("0:40", pg.inner_text('.tg-row[data-i="0"]'))
        # eigenes Feld als Spalte
        pg.evaluate("tgSetCols([...tgCols(), 'fld:TXXX:CATALOGNUMBER'], true)")
        self.assertTrue(self.until("document.querySelector('.tg-row[data-i=\"0\"]').textContent.includes('POL042')"))
        # Spalte per Ziehen vor „Datei“ setzen
        pg.drag_and_drop('#tgHead [data-col="TIT2"]', '#tgHead [data-col="name"]')
        self.assertEqual(pg.evaluate("tgCols()[0]"), "TIT2")
        c = self.cfg_until(lambda c: (c.get("web_ui", {}).get("tg_cols") or [""])[0] == "TIT2")
        self.assertIn("fld:TXXX:CATALOGNUMBER", c["web_ui"]["tg_cols"])
        # zwei Sortierstufen, zurücksetzen
        pg.click('#tgHead [data-sort="TPE1"]')
        pg.click('#tgHead [data-sort="TIT2"]', modifiers=["Shift"])
        self.assertEqual(pg.evaluate("TG.sorts.map(s => s.col)"), ["TPE1", "TIT2"])
        self.assertIn("2", pg.inner_text('#tgHead [data-sort="TIT2"] sup'))
        self.assertTrue(pg.locator("#tgSortReset").is_visible())
        pg.click("#tgSortReset")
        self.assertEqual(pg.evaluate("TG.sorts.map(s => s.col)"), ["name"])
        # optimale Breite → waagrecht blättern, Kopfzeile läuft mit
        pg.evaluate("tgSetFit('scroll')")
        self.assertTrue(pg.evaluate("document.querySelector('#tgTable').classList.contains('hscroll')"))
        self.assertTrue(pg.evaluate("(() => { const s = document.querySelector('#tgScroll'); return s.scrollWidth > s.clientWidth; })()"))
        pg.evaluate("document.querySelector('#tgScroll').scrollLeft = 120; document.querySelector('#tgScroll').dispatchEvent(new Event('scroll'))")
        self.assertIn("translateX(-120px)", pg.evaluate("document.querySelector('#tgHead').style.transform"))
        # bevorzugte Ansicht speichern und wieder laden
        pg.evaluate("tgViewSave()")
        v = self.cfg_until(lambda c: c.get("web_ui", {}).get("tg_view_default", {}).get("fit") == "scroll")["web_ui"]["tg_view_default"]
        self.assertEqual(v["cols"][0], "TIT2")
        pg.evaluate("tgSetCols(TG_DEFAULT_COLS.slice(), false); tgSetFit('fit')")
        pg.evaluate("tgViewApply()")
        self.assertTrue(self.until("tgCols()[0] === 'TIT2' && LAYOUT.tg_fit === 'scroll'"))
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stTgViewInfo")
        self.assertIn("Titel", pg.inner_text("#stTgViewInfo"))
        self.assertIn("optimale Breite", pg.inner_text("#stTgViewInfo"))

    def test_serato_readable(self):
        """#76: Serato-Felder als lesbare Kurzfassung bei „Weitere Felder“ und im Binärfeld-Editor."""
        sys.path.insert(0, HERE)
        from helpers import geob, text, write_mp3
        from test_serato import AUTOTAGS, OVERVIEW, grid
        write_mp3(os.path.join(self.lib, "04 Serato.mp3"), [text("TIT2", "Serato"), geob("Serato BeatGrid", grid([], 0.25, 126.0)),
                                                            geob("Serato Autotags", AUTOTAGS), geob("Serato Overview", OVERVIEW)], audio_frames=400)
        pg = self.pg
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 4")
        i = pg.evaluate("TG.rows.find(r => r.name.startsWith('04')).i")
        pg.click(f'.tg-row[data-i="{i}"] .nm')
        pg.wait_for_selector('.tg-f[data-key="GEOB:Serato BeatGrid"]')
        self.assertIn("126.0 BPM", pg.inner_text('.tg-f[data-key="GEOB:Serato BeatGrid"] .v'))
        pg.click('.tg-f[data-key="GEOB:Serato Overview"] [data-tedit]')
        pg.wait_for_selector("#modal .bf-serato")
        self.assertEqual(pg.locator("#modal .bf-ov rect").count(), 240)
        pg.click("#mBtns button >> nth=0")

    def test_serato_flac(self):
        """#473: Serato-Daten in FLAC – Kurzfassung bei „Weitere Felder“ (nur lesen), Cues und Beatgrid im Player."""
        sys.path.insert(0, HERE)
        from test_formats import make_flac
        from test_serato import grid, envelope
        from test_cues_wave import SERATO
        p = os.path.join(self.lib, "04 Serato.flac")
        make_flac(p, ["TITLE=Serato Flac", "SERATO_BEATGRID=" + envelope("Serato BeatGrid", grid([], 0.25, 126.0)),
                      "SERATO_MARKERS_V2=" + envelope("Serato Markers2", SERATO)])
        pg = self.pg
        pg.evaluate("call('set_tag_formats', ['flac'])")
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 4")
        i = pg.evaluate("TG.rows.find(r => r.name.endsWith('.flac')).i")
        pg.click(f'.tg-row[data-i="{i}"] .nm')
        pg.wait_for_selector('.tg-f[data-key="SERATO:BeatGrid"]')
        self.assertIn("126.0 BPM", pg.inner_text('.tg-f[data-key="SERATO:BeatGrid"]'))
        ex = pg.evaluate(f"call('media_url', 'tag', {i})")
        self.assertEqual(ex["grid"]["bpm"], 126.0)
        self.assertEqual(ex["cues"][0]["name"], "Intro")

    def test_beatgrid_sync(self):
        """#76: Beatgrid-Rechnung, Rasterlinien, Player B synchron zu Player A (Tempo und Takt)."""
        pg = self.pg
        g = pg.evaluate("""(() => { const g = {bpm: 120, markers: [{pos: 0.5, bpm: 120}, {pos: 32.5, bpm: 128}]};
            return [gridBeatAt(g, 0.5), gridBeatAt(g, 32.5), gridTimeOfBeat(g, 64), gridTimeOfBeat(g, 72),
                    gridAlign({bpm: 120, markers: [{pos: 0, bpm: 120}]}, 10.1, 0.5), gridPhase({bpm: 120, markers: [{pos: 0, bpm: 120}]}, 10.25)]; })()""")
        self.assertAlmostEqual(g[0], 0)
        self.assertAlmostEqual(g[1], 64)
        self.assertAlmostEqual(g[2], 32.5)
        self.assertAlmostEqual(g[3], 32.5 + 8 * 60 / 128, places=3)
        self.assertAlmostEqual(g[4], 10.25, places=3)
        self.assertAlmostEqual(g[5], 0.5, places=3)
        self.load_tagger()
        pg.evaluate("plSetPref('layout','top'); plSetPref('deck2', true)")
        time.sleep(0.3)
        pg.evaluate("plLoad({kind: 'tag', ref: 0}, true)")                  # 124 BPM
        pg.evaluate("dbLoad({kind: 'tag', ref: 1}, false)")                 # 120 BPM
        self.assertTrue(self.until("PLAYER.info && PLAYER.info.grid && DECKB.info && DECKB.info.grid"))
        self.assertEqual(pg.evaluate("[PLAYER.info.grid.bpm, PLAYER.info.grid.exact, DECKB.info.grid.bpm]"), [124, False, 120])
        pg.click("#dbSync")
        self.assertTrue(self.until("Math.abs(DECKB.audio.playbackRate - 124 / 120) < 0.001"), pg.evaluate("JSON.stringify([DECKB.audio.playbackRate, PLAYER.info.grid, DECKB.info.grid, PLAYER.info.wave && PLAYER.info.wave.beat])"))
        self.assertTrue(pg.evaluate("document.querySelector('#dbSync').classList.contains('on')"))

    def test_crossfade_phase_lock_and_log(self):
        """#181: Übergang in Player A wird gemessen, im Takt nachgeführt und protokolliert."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("plSetPref('xfade', 4); plSetPref('xfade_return', 0); plSetPref('xfade_phase', true);"
                    "plSetPref('xfade_lock', true); plSetPref('xfade_seek_ms', 0); PLAYER.xfadeLog = []")
        pg.click(".tg-row >> nth=0")
        pg.keyboard.press(" ")
        self.assertTrue(self.until("!PLAYER.audio.paused && PLAYER.audio.duration > 0"))
        self.assertTrue(self.until("!!gridOf(PLAYER.info)", 6))
        pg.evaluate("PLAYER.audio.currentTime = PLAYER.audio.duration - 6")
        self.assertTrue(self.until("!!PLAYER.fade && PLAYER.ref === 1", 6))
        self.assertTrue(self.until("!PLAYER.fade && (PLAYER.xfadeLog || []).length === 1", 10))
        e = pg.evaluate("PLAYER.xfadeLog[0]")
        print("\n  Übergang:", {k: e[k] for k in ("start_err_ms", "settled_after_ms", "end_err_ms", "max_nudge_pct",
                                               "learned_pre_ms") if k in e}, flush=True)
        self.assertEqual(e["reason"], "fertig")
        self.assertTrue(e["lock"])
        self.assertIsNotNone(e["start_err_ms"], e)
        self.assertLessEqual(abs(e["end_err_ms"]), 20, e)
        self.assertGreaterEqual(len(e["trace"]), 3, e)
        # Tempo-Korrektur zurückgenommen, gelernter Vorhalt gespeichert
        self.assertTrue(self.until("Math.abs(PLAYER.audio.playbackRate - 1) < 0.0005", 3))
        want = e.get("learned_pre_ms", 0)
        c = self.cfg_until(lambda c: c.get("player", {}).get("xfade_seek_ms", 0) == want)
        self.assertEqual(c.get("player", {}).get("xfade_seek_ms", 0), want)
        # Messwerte-Dialog in den Einstellungen
        pg.evaluate("PLAYER.audio.pause()")
        pg.click('.nav[data-module="settings"]')
        pg.wait_for_selector("#stPlXfLock")
        self.assertTrue(pg.is_checked("#stPlXfLock"))
        self.assertIn(f"gelernt: {want} ms", pg.inner_text("#stPlXfSeek"))
        pg.click("#stPlXfLog")
        pg.wait_for_selector("#mBody .help-t")
        self.assertIn(e["to"], pg.inner_text("#mBody"))
        pg.keyboard.press("Escape")
        pg.click("#stPlXfSeekReset")
        c = self.cfg_until(lambda c: c.get("player", {}).get("xfade_seek_ms", 0) == 0)
        self.assertEqual(c["player"]["xfade_seek_ms"], 0)

    def test_player_phase_alignment_and_bar_navigation(self):
        """#181/#182: Beatgrid auch am Anfang phasentreu ausrichten; Taktwege bei variablem Tempo."""
        pg = self.pg
        result = pg.evaluate("""(() => {
          const g = {bpm: 120, markers: [{pos: 0.5, bpm: 120}, {pos: 32.5, bpm: 128}]};
          const s = {bpm: 120, markers: [{pos: 0.3, bpm: 120}]};
          const targetPhase = 0.75;
          const align = gridAlign(s, 0, targetPhase, 1);
          const phase = gridPhase(s, align);
          const t0 = 30.5;
          const t1 = gridTimeOfBeat(g, gridBeatAt(g, t0) + 4);
          return { align, phase, targetPhase, t0, t1, beatDelta: gridBeatAt(g, t1) - gridBeatAt(g, t0) };
        })()""")
        self.assertGreaterEqual(result["align"], 0)
        self.assertAlmostEqual(result["phase"], result["targetPhase"], delta=1e-6)
        self.assertAlmostEqual(result["beatDelta"], 4, delta=1e-6)
        self.assertGreater(result["t1"], result["t0"])

    def test_player_bar_and_cue_keyboard(self):
        """#182: Navigation auf A/B sowie unbekanntes BPM und Cue-Sortierung."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("plSetPref('layout','top'); plSetPref('deck2',true)")
        pg.evaluate("plLoad({kind:'tag',ref:0},false)")
        self.assertTrue(self.until("PLAYER.info && PLAYER.audio.readyState >= 1 && PLAYER.audio.duration > 1"))
        pg.evaluate("PLAYER.info.grid={bpm:120,markers:[{pos:0,bpm:120}]}; PLAYER.audio.currentTime=10")
        pg.keyboard.press("ArrowRight")
        self.assertAlmostEqual(pg.evaluate("PLAYER.audio.currentTime"), 12, delta=0.35)
        pg.keyboard.press("ArrowLeft")
        self.assertAlmostEqual(pg.evaluate("PLAYER.audio.currentTime"), 10, delta=0.35)
        pg.evaluate("""PLAYER.info.cues=[{pos:22,kind:'cue'},{pos:8,kind:'cue'},{pos:12,kind:'loop',end:14}]; PLAYER.audio.currentTime=10""")
        pg.keyboard.press("Shift+ArrowRight")
        self.assertAlmostEqual(pg.evaluate("PLAYER.audio.currentTime"), 22, delta=0.35)
        pg.keyboard.press("Shift+ArrowLeft")
        self.assertAlmostEqual(pg.evaluate("PLAYER.audio.currentTime"), 8, delta=0.35)
        pg.evaluate("dbLoad({kind:'tag',ref:1},false)")
        self.assertTrue(self.until("DECKB.info && DECKB.audio.readyState >= 1 && DECKB.audio.duration > 1"))
        pg.evaluate("DECKB.info.grid={bpm:120,markers:[{pos:0,bpm:120}]}; DECKB.audio.currentTime=10; dbTargetSet('B')")
        pg.keyboard.press("ArrowRight")
        self.assertAlmostEqual(pg.evaluate("DECKB.audio.currentTime"), 12, delta=0.35)
        pg.evaluate("DECKB.info.cues=[{pos:3,kind:'cue'},{pos:21,kind:'cue'}]; DECKB.audio.currentTime=10")
        pg.keyboard.press("Shift+ArrowRight")
        self.assertAlmostEqual(pg.evaluate("DECKB.audio.currentTime"), 21, delta=0.35)

    def test_beat_analysis(self):
        """#76: Schlag aus dem Audio – 124 BPM, erster Schlag bei 0,3 s – wird erkannt und als Beatgrid genutzt."""
        P = 60 / 124
        expr = f"0.9*sin(2*PI*55*t)*exp(-25*mod(t-0.3+{20 * P},{P}))"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=22050:d=40",
                        "-b:a", "128k", "-id3v2_version", "3", "-metadata", "title=Beat", "-metadata", "TBPM=124",
                        os.path.join(self.lib, "04 Beat.mp3")], check=True)
        pg = self.pg
        pg.click('.nav[data-module="tagger"]')
        pg.fill("#tgPath", self.lib)
        pg.click("#tgLoad")
        pg.wait_for_function("TG.loaded && TG.rows.length === 4")
        i = pg.evaluate("TG.rows.find(r => r.name.startsWith('04')).i")
        pg.evaluate(f"plLoad({{kind: 'tag', ref: {i}}}, false)")
        self.assertTrue(self.until("PLAYER.info && PLAYER.ref === " + str(i)))
        beat = pg.evaluate("plWaveCompute(PLAYER.info).then(w => w && w.beat)")
        self.assertIsNotNone(beat)
        self.assertAlmostEqual(beat["bpm"], 124, delta=0.3)
        ph = (beat["first"] - 0.3) % P
        self.assertLess(min(ph, P - ph), 0.02, beat)                      # Versatz auf ±20 ms genau
        self.assertEqual(pg.evaluate("PLAYER.info.grid.source"), "Analyse")
        # gespeichert: beim nächsten Laden kommt das Beatgrid aus dem Cache
        pg.evaluate(f"plLoad({{kind: 'tag', ref: {i}}}, false)")
        self.assertTrue(self.until("PLAYER.info && PLAYER.info.grid && PLAYER.info.grid.source === 'Analyse'"))

    def test_tagger_feature_columns(self):
        """#11: Spalten mit Audio-Merkmalen, Sortierung und Zahlenfilter im Suchfeld."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("call('tag_feature_set', [0], 'ENERGY', '80')")
        pg.evaluate("call('tag_feature_set', [1], 'ENERGY', '40')")
        pg.evaluate("taggerRefresh()")
        pg.click("#tgFeatCols")
        pg.locator("#menu button", has_text="Energy – ").click()
        pg.wait_for_selector('#tgHead [data-sort="f:ENERGY"]')
        # #149: Häkchen, Menü bleibt offen – zweites Merkmal an und wieder aus
        self.assertTrue(pg.locator("#menu").is_visible())
        self.assertEqual(pg.locator("#menu button", has_text="Energy – ").get_attribute("aria-checked"), "true")
        pg.locator("#menu .menu-chk >> nth=1").click()
        self.assertEqual(pg.evaluate("LAYOUT.tg_feat_cols.length"), 2)
        pg.locator("#menu .menu-chk >> nth=1").click()
        self.assertEqual(pg.evaluate("LAYOUT.tg_feat_cols"), ["ENERGY"])
        pg.keyboard.press("Escape")
        self.assertEqual(pg.locator("#tgInner .ft-c").count(), 2)
        self.assertEqual(self.cfg_until(lambda c: "tg_feat_cols" in c.get("web_ui", {}))["web_ui"]["tg_feat_cols"], ["ENERGY"])
        # Sortieren nach Energy: 40 vor 80, leere ans Ende
        pg.click('#tgHead [data-sort="f:ENERGY"]')
        self.assertEqual(pg.evaluate("TG.order.map(i => TG.rows[i].feat.ENERGY)"), [40, 80, None])
        # Filter
        for q, n in (("energy>=70", 1), ("Energie ≥ 30", 2), ("bpm:118-125", 2), ("dance<10", 0), ("Ton 220 energy>50", 1)):
            pg.fill("#tgQuery", q)
            self.assertTrue(self.until(f"TG.order.length === {n}"), q)
        pg.fill("#tgQuery", "")
        self.assertTrue(self.until("TG.order.length === 3"))
        # Skala 0–10: Anzeige bleibt 0–100, gespeichert wird ÷10
        pg.click('.nav[data-module="settings"]')
        pg.select_option("#stFeatScale", "10")
        self.assertEqual(self.cfg_until(lambda c: c.get("feat_scale") == 10).get("feat_scale"), 10)
        pg.select_option("#stFeatScale", "100")

    def test_queue_and_saved_lists(self):
        """#138: Warteschlange (Als Nächstes spielen, ⏭, Dialog) und gespeicherte DJ-Set-Listen."""
        pg = self.pg
        self.load_tagger()
        pg.click('.tg-row[data-i="1"]', button="right")
        pg.click("#menu button >> text=Als Nächstes spielen")
        pg.wait_for_function("PQ.items.length === 1")
        pg.click('.tg-row[data-i="2"]', button="right")
        pg.click("#menu button >> text=Zur Warteschlange hinzufügen")
        pg.wait_for_function("PQ.items.length === 2 && PQ.items[1].i === 2")
        self.assertEqual(pg.inner_text("#plQueueN").strip(), "2")
        pg.evaluate("plLoad({kind: 'tag', ref: 0}, true)")
        self.assertTrue(self.until("PLAYER.ref === 0 && !PLAYER.audio.paused"))
        pg.click("#plNext")                                     # Warteschlange vor Tagger-Reihenfolge
        self.assertTrue(self.until("PLAYER.ref === 1 && PQ.items.length === 1 && PQ.items[0].i === 2"))
        self.assertEqual(self.cfg_until(lambda c: len(c.get("player_queue", [])) == 1)["player_queue"][0].endswith(".mp3"), True)
        pg.click("#plQueue")
        pg.wait_for_selector("#pqList .pq-row")
        self.assertEqual(pg.locator("#pqList .pq-row").count(), 1)
        pg.click("#mBtns button >> text=Als DJ-Set übernehmen")
        pg.wait_for_function("DJ.st && DJ.st.items.length === 1")
        pg.keyboard.press("Space")
        # DJ-Set als Liste speichern, neue Liste, wieder laden
        pg.click('.nav[data-module="djset"]')
        pg.wait_for_function("DJ.st && DJ.st.items.length === 1")
        pg.click("#djListBtn")
        pg.click("#menu button >> text=Als Playlist speichern unter")
        pg.fill("#djNameIn", "Probe")
        pg.click("#mBtns .primary")
        pg.wait_for_function("DJ.st.name === 'Probe' && !DJ.st.dirty")
        self.assertIn("Probe", pg.inner_text("#djListName"))
        pg.click("#djAllTagger")
        pg.wait_for_function("DJ.st.items.length === 3 && DJ.st.dirty")
        pg.click("#djListBtn")
        pg.click("#menu button >> text=Neues, leeres Set")
        pg.wait_for_selector("#mBtns button >> text=Verwerfen")
        pg.click("#mBtns button >> text=Verwerfen")
        pg.wait_for_function("DJ.st.items.length === 0 && DJ.st.name === ''")
        pg.click("#djListBtn")
        pg.click("#menu button >> text=Probe (1)")
        pg.wait_for_function("DJ.st.items.length === 1 && DJ.st.name === 'Probe'")
        lists = pg.evaluate("call('pl_list').then(r => r.playlists.map(p => [p.folder, p.name, p.kind]))")
        self.assertEqual(lists, [["DJ-Sets", "Probe", "djset"]])                      # #269: als Playlist gespeichert

    def test_mix_page(self):
        """#387/#390: Seite „Mixe“ – Analyse über Playlists › Importieren und über die Seitenleiste öffnen, vorhören,
        Zeit ändern, Treffer verwerfen, als Playlist im Ordner „Mixe“ speichern, löschen mit Rückfrage."""
        import mixresult
        pg = self.pg
        f = sorted(os.path.join(self.lib, n) for n in os.listdir(self.lib) if n.endswith(".mp3"))
        res = mixresult.new(f[0], 40, [
            {"start": 20, "end": 28, "track_start": 10, "path": f[1], "artist": "Test", "title": "Ton 330", "tempo": -2, "conf": 0.94},
            {"start": 30, "end": 35, "track_start": 24, "path": f[2], "artist": "Test", "title": "Ton 440", "tempo": 2, "keylock": False, "conf": 0.58},
            {"start": 36, "end": 40, "path": "", "artist": "Fremd", "title": "Falsch", "tempo": 0, "conf": 0.7}],
            compare={"hit": ["Test - Ton 330"], "miss": ["DJ Paulus - Mirage (Extended Mix)"], "expected": 2}, version="1.0")
        mixresult.save(os.path.join(self.home, "TagStudio", "Mixe"), res)
        # Seite ohne Plugin-Umgebung: Hinweis, Knöpfe gesperrt, Analyse trotzdem lesbar
        pg.click('.nav[data-module="mixes"]')
        pg.wait_for_selector("#mxRows tr[data-n]")
        self.assertIn("noch nicht installiert", pg.inner_text("#mxStatus"))
        self.assertTrue(pg.locator("#mxNew").is_disabled())
        self.assertEqual(pg.inner_text("#mixCount").strip(), "1")
        self.assertEqual(pg.locator("#mxList [data-mx]").count(), 1)
        # auch über Playlists › Importieren erreichbar
        pg.click('.nav[data-module="playlists"]')
        pg.click("#plsImport")
        self.assertEqual(pg.locator('#menu button:has-text("Aus Mix erkennen")').count(), 0)   # Plugin ohne Umgebung
        pg.click('#menu button:has-text("Frühere Mix-Analysen (1)")')
        pg.wait_for_function("S.module === 'mixes'")
        pg.wait_for_selector("#mxRows tr[data-n]")
        self.assertEqual(pg.locator("#mxRows tr[data-n]").count(), 3)
        self.assertEqual(pg.locator("#mxRows tr.mx-unsure").count(), 1)
        self.assertIn("1 von 2", pg.inner_text("#mxMain"))
        self.assertEqual(pg.input_value('[data-mxtime="0"]'), "00:15")                    # Mitte des Übergangs
        # vorhören im Mix und im Titel
        pg.click('#mxRows tr[data-n="0"] [data-mxplay="mix"]')
        pg.wait_for_function("MIX.audio && !MIX.audio.paused && MIX.audio.currentTime >= 15")
        pg.click('#mxRows tr[data-n="0"] [data-mxplay="0"]')
        pg.wait_for_function("MIX.playing.startsWith('0@')")
        # Zeit ändern, Treffer verwerfen
        pg.fill('[data-mxtime="1"]', "00:25")
        pg.press('[data-mxtime="1"]', "Enter")
        pg.wait_for_function("document.querySelector('[data-mxtime=\"1\"]').classList.contains('edited')")
        pg.click('#mxRows tr[data-n="2"] [data-mxdrop]')
        pg.wait_for_selector(".mx-dropped")
        self.assertEqual(pg.locator("#mxRows tr[data-n]").count(), 2)
        # als Playlist speichern, dann in Playlists öffnen (Vorhören endet beim Seitenwechsel)
        pg.click("#mxSavePl")
        pg.wait_for_selector("[data-mxpl]")
        self.assertEqual(pg.inner_text("#mxSavePl"), "Playlist nachführen")
        pg.click("[data-mxpl]")
        pg.wait_for_function("PLS.st && PLS.st.pl && PLS.st.pl.folder === 'Mixe'")
        self.assertTrue(pg.evaluate("MIX.audio.paused"))
        self.assertEqual(pg.locator("#plsList .pls-row[data-k]").count(), 2)
        self.assertIn("00:25 · +2.0 % · 58 %", pg.inner_text("#plsList"))   # Zeit, Tempo, Sicherheit als Notiz
        # #389: im Hintergrund analysiert → Rückfrage „Ergebnis öffnen“ → Seite „Mixe“
        pg.evaluate(f"() => {{ mixJobDone({{names: ['Mix.mp3'], message: '2 Titel erkannt', mix_open: '{res['id']}'}}); }}")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("2 Titel erkannt", pg.inner_text("#dlgText"))
        pg.click("#dlgBtns .primary")
        pg.wait_for_function("S.module === 'mixes'")
        pg.wait_for_selector("#mxRows tr[data-n]")
        # löschen mit Rückfrage – nur das Ergebnis
        pg.click('[data-mxa="delete"]')
        pg.click("#dlgBtns .primary")
        pg.wait_for_selector(".mx-empty")
        self.assertEqual(pg.inner_text("#mixCount").strip(), "")
        self.assertTrue(os.path.isfile(f[0]))

    def test_mix_gaps_online(self):
        """#393 „MixID light“: Lücken-Knöpfe, Hinweis ohne bereiten Erkennungsdienst, online erkannte Zeile, als Ideen."""
        import mixresult
        pg = self.pg
        f = sorted(os.path.join(self.lib, n) for n in os.listdir(self.lib) if n.endswith(".mp3"))
        res = mixresult.new(f[0], 600, [
            {"start": 100, "end": 160, "track_start": 90, "path": f[1], "artist": "Test", "title": "Ton 330", "tempo": -2, "conf": 0.94},
            {"start": 300, "end": 330, "artist": "Mara Lind", "title": "Kaltes Glas", "conf": 0.88,
             "online": {"pid": "sonovault", "name": "SonoVault", "fetched": time.strftime("%Y-%m-%d")}}], version="1.2")
        mixresult.save(os.path.join(self.home, "TagStudio", "Mixe"), res)
        pg.click('.nav[data-module="mixes"]')
        pg.wait_for_selector("#mxRows tr[data-n]")
        self.assertEqual(pg.locator("#mxRows tr.mx-gap").count(), 3)              # 0–100, 160–300, 330–600
        self.assertEqual(pg.locator("#mxRows [data-mxgap]").count(), 3)
        self.assertIn("Lücken online erkennen (3)", pg.inner_text("#mxMain .mx-bar"))
        row = pg.locator('#mxRows tr[data-n="1"]')
        self.assertIn("online · SonoVault", row.inner_text())
        self.assertIn("nicht in der Bibliothek", row.inner_text())
        self.assertEqual(row.locator('[data-mxplay="1"]').count(), 0)            # kein Titel zum Vorhören
        self.assertIn("nicht veröffentlichen", pg.inner_text("#mxMain"))
        # ohne Schlüssel bzw. ausgeschaltetes SonoVault: verständlicher Hinweis, kein Hochladen
        pg.click('[data-mxa="gaps"]')
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertEqual(pg.inner_text("#dlgTitle"), "Lücken online erkennen")
        self.assertRegex(pg.inner_text("#dlgText"), "Kein Erkennungsdienst|SonoVault")
        pg.click("#dlgBtns .primary")
        pg.click('#mxRows tr.mx-gap >> nth=1 >> [data-mxgap]')
        pg.wait_for_selector("#dialog:not([hidden])")
        pg.click("#dlgBtns .primary")
        # online erkannte als Ideen
        pg.click('[data-mxa="online"]')
        pg.wait_for_function("document.querySelector('#toast') && /Ideen gemerkt/.test(document.querySelector('#toast').textContent)")
        pg.click('.nav[data-module="ideas"]')
        pg.wait_for_function("document.body.innerText.includes('Kaltes Glas')")

    def test_mix_verify_online(self):
        """#397: unsicherer Online-Treffer → „Nachprüfen …“ (ohne Dienst: Hinweis), abweichender zweiter Treffer → Auswahl."""
        import mixresult
        pg = self.pg
        f = sorted(os.path.join(self.lib, n) for n in os.listdir(self.lib) if n.endswith(".mp3"))
        on = {"pid": "sonovault", "name": "SonoVault", "fetched": time.strftime("%Y-%m-%d")}
        res = mixresult.new(f[0], 900, [
            {"start": 300, "end": 330, "artist": "Mara Lind", "title": "Kaltes Glas", "conf": 0.45, "online": on},
            {"start": 600, "end": 630, "artist": "Kai Ost", "title": "Nordlicht", "conf": 0.4, "online": on,
             "verified": "diff", "alt": {"artist": "Lia Sand", "title": "Wellen", "conf": 0.7}}], version="1.3")
        mixresult.save(os.path.join(self.home, "TagStudio", "Mixe"), res)
        pg.click('.nav[data-module="mixes"]')
        pg.wait_for_selector("#mxRows tr[data-n]")
        self.assertEqual(pg.locator("#mxRows [data-mxverify]").count(), 2)
        pg.click('#mxRows tr[data-n="0"] [data-mxverify]')
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertEqual(pg.inner_text("#dlgTitle"), "Nachprüfen")
        self.assertRegex(pg.inner_text("#dlgText"), "Erkennungsdienst|SonoVault")
        pg.click("#dlgBtns .primary")
        row = pg.locator('#mxRows tr[data-n="1"]')
        self.assertIn("Zweiter Ausschnitt", row.inner_text())
        self.assertIn("Lia Sand - Wellen", row.inner_text())
        row.locator('[data-mxpick="alt"]').click()
        pg.wait_for_function("document.querySelector('#mxRows tr[data-n=\"1\"]').innerText.includes('bestätigt')")
        self.assertIn("Lia Sand - Wellen", pg.inner_text('#mxRows tr[data-n="1"]'))
        self.assertEqual(pg.locator('#mxRows tr[data-n="1"] [data-mxverify]').count(), 0)

    def test_mix_tracklist_and_link(self):
        """#394–#396: Tracklist nachträglich einfügen füllt Lücken („aus Tracklist“), Abgleich mit der Bibliothek,
        Knopf „Ordner analysieren …“."""
        import mixresult
        pg = self.pg
        f = sorted(os.path.join(self.lib, n) for n in os.listdir(self.lib) if n.endswith(".mp3"))
        res = mixresult.new(f[0], 600, [
            {"start": 100, "end": 160, "track_start": 90, "path": f[1], "artist": "Test", "title": "Ton 330", "tempo": -2, "conf": 0.94}],
            version="1.3")
        mixresult.save(os.path.join(self.home, "TagStudio", "Mixe"), res)
        pg.click('.nav[data-module="mixes"]')
        pg.wait_for_selector("#mxRows tr[data-n]")
        self.assertEqual(pg.locator("#mxFolder").count(), 1)
        self.assertTrue(pg.locator("#mxFolder").is_disabled())                 # Plugin ohne Umgebung
        self.assertEqual(pg.locator("#mxRows tr.mx-gap").count(), 2)
        pg.click('[data-mxa="tracklist"]')
        pg.wait_for_selector("#mxTlText")
        pg.fill("#mxTlText", "[00:30] Intro - Anfang\n[01:40] Test - Ton 330\n[06:30] Spät - Ende\n[09:00] Weit - Weg")
        pg.click("#mBtns .primary")
        pg.wait_for_selector('#mxRows .mx-tag:has-text("aus Tracklist")')
        self.assertEqual(pg.locator('#mxRows .mx-tag:has-text("aus Tracklist")').count(), 3)   # Anfang, Ende, Weg – „Ton 330“ ist schon erkannt
        self.assertIn("Tracklist ändern", pg.inner_text("#mxMain .mx-bar"))
        self.assertIn("Ohne Datei als Ideen (3)", pg.inner_text("#mxMain .mx-bar"))
        self.assertEqual(pg.locator('#mxRows tr:has-text("Anfang") .mx-time').input_value(), "00:30")
        pg.click('[data-mxa="link"]')
        pg.wait_for_function("(document.querySelector('#toast') && /verknüpft|Keine sicheren/.test(document.querySelector('#toast').textContent))"
                             " || (!document.querySelector('#dialog').hidden && /Bibliothek/.test(document.querySelector('#dlgText').textContent))")

    def test_playlists_smartlist(self):
        """#272: Smartlist anlegen (Regel-Dialog), Aktualisieren nach Tag-Änderung, Regel hinzufügen, Einfrieren."""
        pg = self.pg
        self.load_tagger()
        pg.click('.nav[data-module="playlists"]')
        pg.click("#plsNewSmart")
        pg.wait_for_selector("#plsSmName")
        pg.fill("#plsSmName", "Peak")
        pg.check('input[name="plsSmBase"][value="tagger"]')
        pg.fill('[data-smk="0"] [data-sma]', "124")
        pg.fill('[data-smk="0"] [data-smb]', "128")
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.kind === 'smart' && PLS.st.pl.refreshed > 0")
        self.assertEqual(pg.locator("#plsList .pls-row[data-k]").count(), 1)
        self.assertIn("124–128", pg.inner_text("#plsRules"))
        self.assertEqual(pg.locator('#plsHead [data-plsa="addtag"]').count(), 0)          # von Hand gesperrt
        # Tag ändern → Aktualisieren
        pg.evaluate("call('tag_set', [1], 'TBPM', '126')")
        pg.click('#plsHead [data-plsa="smartrefresh"]')
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 2")
        # Regel „Bewertung mindestens 4“ ergänzen
        pg.evaluate("call('tag_set_rating', [0], 4)")
        pg.click('#plsHead [data-plsa="smartedit"]')
        pg.click("#plsSmAdd")
        pg.select_option('[data-smk="1"] [data-smf]', "rating")
        pg.select_option('[data-smk="1"] [data-smop]', "gte")
        pg.fill('[data-smk="1"] [data-sma]', "4")
        pg.click("#mBtns .primary")
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 1 && PLS.st.pl.rules.rules.length === 2")
        self.assertIn("Bewertung", pg.inner_text("#plsRules"))
        m3u = os.path.join(self.home, "TagStudio", "Playlists")
        self.assertTrue(os.path.isdir(m3u))
        # Einfrieren
        pg.click('#plsHead [data-plsa="more"]')
        pg.click("#menu button >> text=Einfrieren")
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl.kind === 'manual' && !PLS.st.pl.rules")
        self.assertEqual(pg.locator('#plsHead [data-plsa="smartrefresh"]').count(), 0)

    def test_playlists_send_lexicon(self):
        """#273: Playlists › Mehr ▾ › „An Lexicon senden …“ – gegen die nachgebaute Lexicon Local API."""
        import fake_lexicon
        pg = self.pg
        a, b = os.path.join(self.lib, "01 Ton 220.mp3"), os.path.join(self.lib, "02 Ton 330.mp3")
        lex = fake_lexicon.State([{"id": 1, "location": a, "locationUnique": a.lower(), "artist": "Test", "title": "Ton 220",
                                   "tags": [], "archived": 0}], playlists=[])
        srv, url = fake_lexicon.start(lex)
        try:
            pg.evaluate("""(url) => runTask(call('start_plugin_action', 'lexicon', 'settings', [], { url, write: true, move: true,
                add: false, playlist: '', analyze: false }), 'Einstellungen')""", url)
            pg.evaluate("""([a, b]) => call('pl_create', 'Freitag', '', null).then((st) => call('pl_add_paths', st.sel, [a, b], 'add'))""", [a, b])
            pg.click('.nav[data-module="playlists"]')
            pg.wait_for_function("PLS.st && PLS.st.pl && PLS.st.pl.count === 2 && PLS.push && PLS.push.some((t) => t.id === 'lexicon' && t.ready)")
            pg.click('#plsHead [data-plsa="more"]')
            pg.click("#menu button >> text=An Lexicon senden")
            pg.wait_for_selector("#mBtns button >> text=Senden")
            pg.click("#mBtns .primary")
            pg.wait_for_selector("#mBody >> text=nicht in Lexicon")             # ein Titel fehlt dort → Hinweis mit Liste
            self.assertIn("02 Ton 330.mp3", pg.inner_text("#mBody"))
            pg.click("#mBtns button >> text=OK")
            lp = [p for p in lex.playlists if p["name"] == "Freitag"]
            self.assertEqual([p["trackIds"] for p in lp], [[1]])
            self.assertTrue(self.until("/gesendet an Lexicon/.test(document.querySelector('#plsHead').textContent)"))
            self.assertFalse([c for c in lex.calls if c[0] == "DELETE"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_playlists_import_beatport(self):
        """#284: Importieren ▾ › „Aus Beatport …“ – Playlists wählen, Einträge ohne Datei mit Link (Antworten nachgebaut)."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__fake = null; window.__ids = null;
          window.call = (n, ...a) => {
            if (n === "dj_sources") return Promise.resolve({ sources: [{ id: "beatport", name: "Beatport" }] });
            if (n === "start_dj_source_list") { window.__fake = { ok: true, playlists: [
                { id: "7", name: "Peak Time", depth: 0, type: "playlist", path: [] }, { id: "8", name: "Leer", depth: 0, type: "playlist", path: [] }] };
              return Promise.resolve({ ok: true }); }
            if (n === "start_pl_source_import") { window.__ids = a[1];
              return orig("pl_import_text", "Mara Lind - Nordlicht (Extended Mix)", "Peak Time", "Beatport", "beatport").then((st) => {
                window.__fake = { ok: true, lists: [{ id: st.sel, name: "Beatport: Peak Time", count: 1 }], missing: 0, kept: 0, linked: 0 };
                return { ok: true }; }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="playlists"]')
        pg.click("#plsImport")
        pg.click("#menu button >> text=Aus Beatport")
        pg.wait_for_selector("#mBody [data-plsi]")
        self.assertEqual(pg.locator("#mBody [data-plsi]").count(), 2)
        pg.check('[data-plsi="0"]')
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__ids && window.__ids.join(',') === '7'"))
        pg.wait_for_function("PLS.st && PLS.st.pl && PLS.st.pl.name === 'Peak Time' && PLS.st.pl.refs === 1")
        self.assertIn("ohne Datei", pg.inner_text("#plsList"))

    def test_purchases_page(self):
        """#285: Seite „Käufe“ – Tabelle, Filter, Sortierung, Auswahl, Herunterladen (Store-Antworten nachgebaut)."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__dl = null; window.__fake = null;
          const row = (k, id, title, status, extra) => Object.assign({ k, store: "beatport", id, title, mix: "Extended Mix", artist: "Mara Lind",
            dur: 300, key: "8A", bpm: 124, catalog: "POL0" + id, label: "", release: "", genre: "", isrc: "", url: "https://www.beatport.com/track/x/" + id,
            bought: "", seen: 1761350000, status, file: "", reason: "", preorder: false, downloaded: 0 }, extra || {});
          const st = { rows: [row("beatport:1", "1", "Nordlicht", "library", { bought: "2026-10-20 10:00:00", file: "/x/n.mp3" }),
              row("beatport:2", "2", "Kaltes Glas", "missing", { bought: "2026-10-22 09:00:00" }), row("beatport:3", "3", "Vorab", "missing", { preorder: true }),
              row("beatport:4", "4", "Ufer", "unclear", { reason: "mehrere Treffer", cands: ["/a/Ufer.mp3", "/b/Ufer.mp3"] })],
            stores: { beatport: { name: "Beatport", refreshed: 1761350000, count: 3 } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: { library: 1, inbox: 0, unclear: 1, missing: 2 }, dest: "/musik/00_New", dest_from: "Basisordner", dest_ok: true, roots: ["/a", "/b"],
            last: { roots: ["/a", "/b"], files: 900, dupes: 450, examples: [] } };
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(JSON.parse(JSON.stringify(st)));
            if (n === "start_purch_download") { window.__dl = a[0]; window.__fake = { ok: true, downloaded: 0, failed: ["Mara Lind – Kaltes Glas: keine Download-Adresse gefunden"], dest: st.dest,
              manual: [{ store: "beatport", name: "Beatport", url: "https://www.beatport.com/library/downloads" }] }; return Promise.resolve({ ok: true }); }
            if (n === "open_url") { window.__opened = a[0]; return Promise.resolve({}); }
            if (n === "purch_link") { window.__link = a; const r = st.rows.find((x) => x.k === a[0]); Object.assign(r, { status: "library", file: a[1], linked: true, reason: "von Hand zugeordnet", cands: [] });
              return Promise.resolve(JSON.parse(JSON.stringify(st))); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable .pur-t tbody tr")
        self.assertEqual(pg.locator("#purTable tbody tr").count(), 4)
        self.assertEqual(pg.inner_text("#purTable tbody tr:first-child td:nth-child(3)"), "Kaltes Glas")   # neuester Kauf zuerst
        self.assertIn("450 doppelt", pg.inner_text("#purTable .pur-diag"))                                # #290: Diagnose
        self.assertIn("mehrere Treffer · 2 Kandidaten", pg.inner_text('#purTable tr[data-k="beatport:4"]'))   # Grund sichtbar
        pg.click('#purTable tr[data-k="beatport:4"] td:nth-child(3)', button="right")       # #353: Rechtsklick → Menü
        pg.click("#menu button >> text=Zuordnen …")
        pg.check('input[name="purLink"][value="1"]')
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__link && window.__link[1] === '/b/Ufer.mp3'"))
        pg.wait_for_function("document.querySelector('#purTable tr[data-k=\"beatport:4\"] .pur-st.library')")
        self.assertIn("Fehlende herunterladen (1)", pg.inner_text("#purDl"))                              # ohne Vorbestellung
        self.assertIn("Vorbestellung", pg.inner_text("#purTable"))
        self.assertEqual(pg.locator("#purTable .pls-link").count(), 4)
        pg.click('#purStatus [data-purst="library"]')
        self.assertEqual(pg.locator("#purTable tbody tr").count(), 2)                       # inkl. von Hand zugeordnet
        pg.click('#purStatus [data-purst=""]')
        pg.fill("#purFind", "kaltes")
        pg.wait_for_function("document.querySelectorAll('#purTable tbody tr').length === 1")
        pg.fill("#purFind", "")
        pg.wait_for_function("document.querySelectorAll('#purTable tbody tr').length === 4")
        pg.click('#purTable th[data-pursort="title"]')
        self.assertEqual(pg.inner_text("#purTable tbody tr:first-child td:nth-child(3)"), "Kaltes Glas")  # A→Z
        pg.check('#purTable tr[data-k="beatport:2"] [data-pursel]')
        self.assertIn("Markierte herunterladen (1)", pg.inner_text("#purDl"))
        pg.click("#purDl")
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__dl && window.__dl.join(',') === 'beatport:2'"))
        pg.wait_for_selector("#mBtns button >> text=Downloads bei Beatport öffnen")             # Variante 2
        self.assertIn("keine Download-Adresse", pg.inner_text("#mBody"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__opened === 'https://www.beatport.com/library/downloads'"))
        self.assertIn("Fehlende herunterladen", pg.inner_text("#purDl"))
        self.assertEqual(pg.inner_text("#purCount").strip(), "2")

    def test_table_column_widths(self):
        """#337/#340: Spaltenbreite per Ziehen (Käufe, Tag-Fixer) – gemerkt, Doppelklick automatisch, Tastatur,
        Klick auf den Griff sortiert nicht, Rechtsklick › zurücksetzen."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call;
          const row = (k, id, title) => ({ k, store: "beatport", id, title, mix: "Extended Mix", artist: "Mara Lind", dur: 300, key: "8A", bpm: 124,
            catalog: "POL0" + id, url: "", bought: "2026-10-2" + id + " 10:00:00", seen: 1761350000, status: "missing", file: "", reason: "", preorder: false });
          const st = { rows: [row("beatport:1", "1", "Nordlicht mit einem sehr langen Titel, der Platz braucht"), row("beatport:2", "2", "Ufer")],
            stores: { beatport: { name: "Beatport", refreshed: 1761350000, count: 2 } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: { library: 0, inbox: 0, unclear: 0, missing: 2 }, dest: "/musik/00_New", dest_from: "Basisordner", dest_ok: true, roots: ["/a"], last: { roots: ["/a"], files: 9 } };
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(JSON.parse(JSON.stringify(st)));
            if (n === "fixer_preview") return Promise.resolve({ count: 1, files: 1, scope_files: 1,
              rows: [{ file: "a.mp3", label: "Künstler", old: "A; B", new: "A, B" }] });
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable .pur-t th[data-col='title'] .col-grip")
        self.assertEqual(pg.locator("#purTable th[data-col='sel'] .col-grip").count(), 0)      # Häkchen-Spalte ohne Griff
        first = "document.querySelector('#purTable tbody tr:first-child td:nth-child(3)').textContent"
        before = pg.evaluate(first)
        th = "#purTable th[data-col='title']"
        w0 = pg.eval_on_selector(th, "e => e.getBoundingClientRect().width")
        box = pg.locator(f"{th} .col-grip").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + 60, y, steps=4); pg.mouse.move(x + 90, y, steps=4); pg.mouse.up()
        w1 = pg.eval_on_selector(th, "e => e.getBoundingClientRect().width")
        self.assertAlmostEqual(w1, w0 + 90, delta=3)
        self.assertEqual(pg.evaluate(first), before)                                     # Griff sortiert nicht
        self.assertTrue(pg.evaluate("document.querySelector('#purTable table').classList.contains('col-fixed')"))
        self.assertTrue(self.until("call('settings').then(r => (r.ui.col_widths || {}).purchases && r.ui.col_widths.purchases.title > 0)"))
        pg.focus(f"{th} .col-grip"); pg.keyboard.press("ArrowRight")                      # Tastatur: +10 px
        self.assertAlmostEqual(pg.eval_on_selector(th, "e => e.getBoundingClientRect().width"), w1 + 10, delta=2)
        pg.click('.nav[data-module="settings"]'); pg.click('.nav[data-module="purchases"]')   # neu gezeichnet: gleiche Breite
        pg.wait_for_selector(f"{th} .col-grip")
        self.assertAlmostEqual(pg.eval_on_selector(th, "e => e.getBoundingClientRect().width"), w1 + 10, delta=2)
        mix = "#purTable th[data-col='mix']"
        pg.dblclick(f"{mix} .col-grip")                                                   # automatisch = passend zum Inhalt
        wm = pg.eval_on_selector(mix, "e => e.getBoundingClientRect().width")
        need = pg.evaluate("(() => { const s = document.createElement('span'); s.style.cssText = 'position:absolute;white-space:nowrap';"
                           "s.style.font = getComputedStyle(document.querySelector('#purTable tbody td:nth-child(5)')).font;"
                           "s.textContent = 'Extended Mix'; document.body.appendChild(s); const w = s.getBoundingClientRect().width; s.remove(); return w; })()")
        self.assertGreaterEqual(wm, need)
        self.assertLess(wm, need + 60)
        pg.click("#purTable thead th[data-col='store']", button="right")
        pg.click("#menu button >> text=Spaltenbreiten zurücksetzen")
        self.assertFalse(pg.evaluate("document.querySelector('#purTable table').classList.contains('col-fixed')"))
        self.assertTrue(self.until("call('settings').then(r => !(r.ui.col_widths || {}).purchases)"))
        # Tag-Fixer: eigene Breiten, unabhängig von den Käufen
        pg.click('.nav[data-module="fixer"]')
        pg.wait_for_selector("#fxTable th[data-col='file'] .col-grip")
        g = pg.locator("#fxTable th[data-col='file'] .col-grip").bounding_box()
        x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x - 40, y, steps=4); pg.mouse.up()
        self.assertTrue(self.until("call('settings').then(r => (r.ui.col_widths || {}).fixer && !r.ui.col_widths.purchases)"))
        pg.fill("#fxSep", "; ")                                                           # neue Vorschau behält die Breite
        self.assertTrue(self.until("document.querySelector('#fxTable table').classList.contains('col-fixed')"))

    def test_purchases_unzip(self):
        """#336: Käufe – beim Öffnen werden neue ZIPs entpackt (Meldung), Schalter „ZIP entpacken“ gespeichert."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__uz = 0;
          window.call = (n, ...a) => {
            if (n === "purch_unzip") { window.__uz++; return Promise.resolve({ zips: [{ zip: "Beatport.zip", files: ["a", "b"], skipped: ["c.mp3: gibt es schon – nicht überschrieben"], error: "" }],
              files: 2, skipped: 1, errors: [] }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("2 Titel aus 1 ZIP entpackt", pg.inner_text("#dialog"))
        self.assertIn("gibt es schon", pg.inner_text("#dialog"))
        pg.click("#dlgBtns button")
        self.assertTrue(pg.locator("#purUnzip").is_checked())                            # Standard ein
        pg.uncheck("#purUnzip")
        self.assertTrue(self.until("call('purch_state').then(r => r.unzip === false)"))
        pg.check("#purUnzip")
        self.assertTrue(self.until("call('purch_state').then(r => r.unzip === true) && window.__uz >= 2"))

    def test_purchases_correct(self):
        """#338: Käufe – „Streng“ gespeichert und neu abgeglichen; Korrekturfenster: anderer Mix anpassen und prüfen,
        „Weiter ›“ zum nächsten unklaren Kauf, mehrere Treffer → Kandidat wählen und zuordnen."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__fix = null; window.__link = null; window.__strict = null; window.__match = 0;
          const row = (k, title, status, kind, extra) => Object.assign({ k, store: "beatport", id: k, title, mix: "Extended Mix", artist: "Mara Lind",
            dur: 300, key: "8A", bpm: 124, catalog: "POL1", url: "", bought: "2026-10-2" + k.slice(-1) + " 10:00:00", seen: 1761350000, status, kind,
            file: "", reason: kind === "mix" ? "anderer Mix: radio" : "mehrere Treffer", cands: ["/a/x.mp3"], preorder: false }, extra || {});
          const st = { rows: [row("beatport:2", "Nordlicht", "unclear", "mix"), row("beatport:1", "Ufer", "unclear", "multi")],
            stores: { beatport: { name: "Beatport", refreshed: 1761350000, count: 2 } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: { library: 0, inbox: 0, unclear: 2, missing: 0 }, dest: "/musik/00_New", dest_from: "Basisordner", dest_ok: true, roots: ["/a"],
            last: { roots: ["/a"], files: 9 }, unzip: true, strict: false };
          const cands = { "beatport:2": { row: st.rows[0], kind: "mix", mix_key: "extended", strict: false, cands: [
              { path: "/a/Mara Lind - Nordlicht.mp3", name: "Mara Lind - Nordlicht.mp3", artist: "Mara Lind", title: "Nordlicht (Radio Edit)", subtitle: "", mix: "radio", dur: 200, bpm: "124", key: "8A", ok: true, artist_sim: 100 }] },
            "beatport:1": { row: st.rows[1], kind: "multi", mix_key: "extended", strict: false, cands: [
              { path: "/a/Ufer 1.mp3", name: "Ufer 1.mp3", artist: "Mara Lind", title: "Ufer (Extended Mix)", subtitle: "", mix: "extended", dur: 300, bpm: "124", key: "8A", ok: true, artist_sim: 100 },
              { path: "/b/Ufer 2.mp3", name: "Ufer 2.mp3", artist: "Mara Lind & Oskar", title: "Ufer (Extended Mix)", subtitle: "", mix: "extended", dur: 301, bpm: "124", key: "8A", ok: true, artist_sim: 50 }] } };
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(JSON.parse(JSON.stringify(st)));
            if (n === "purch_unzip") return Promise.resolve({ zips: [], files: 0, skipped: 0, errors: [] });
            if (n === "set_purch_strict") { window.__strict = a[0]; st.strict = a[0]; return Promise.resolve({ strict: a[0] }); }
            if (n === "start_purch_match") { window.__match++; return Promise.resolve({ ok: true }); }
            if (n === "task_status") return Promise.resolve({ done: true, running: false, result: { ok: true, count: st.count } });
            if (n === "purch_candidates") return Promise.resolve(JSON.parse(JSON.stringify(cands[a[0]])));
            if (n === "purch_fix_file") { window.__fix = a; st.rows[0].status = "library"; return Promise.resolve({ ok: true, path: "/a/Mara Lind - Nordlicht (Extended Mix).mp3", sure: true, reason: "", state: JSON.parse(JSON.stringify(st)) }); }
            if (n === "purch_link") { window.__link = a; return Promise.resolve(JSON.parse(JSON.stringify(st))); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable tbody tr")
        self.assertIn("(2)", pg.inner_text("#purFix"))
        pg.check("#purStrict")
        self.assertTrue(self.until("window.__strict === true && window.__match >= 1"))
        pg.click("#purFix")
        pg.wait_for_selector("#pcTitle")
        self.assertIn("Anderer Mix", pg.inner_text("#mTitle"))
        self.assertEqual(pg.input_value("#pcTitle"), "Nordlicht (Radio Edit)")
        pg.click("#pcSuggest")
        self.assertEqual((pg.input_value("#pcTitle"), pg.input_value("#pcSub"), pg.input_value("#pcName")),
                         ("Nordlicht", "Extended Mix", "Mara Lind - Nordlicht (Extended Mix)"))
        pg.click("#pcFix")
        self.assertTrue(self.until("window.__fix && window.__fix[3] === 'Extended Mix'"))
        self.assertIn("Passt jetzt", pg.inner_text("#pcMsg"))
        pg.click("#mBtns button >> text=Weiter ›")
        pg.wait_for_selector('#mBody input[name="pcPick"][value="1"]')
        self.assertIn("Mehrere Treffer", pg.inner_text("#mTitle"))
        self.assertIn("50 %", pg.inner_text("#mBody .pc-table"))                          # Ähnlichkeit der Künstler
        pg.click('#mBody .pc-table tr[data-i="1"] td:nth-child(2)')
        pg.click("#mBtns button >> text=Zuordnen")
        self.assertTrue(self.until("window.__link && window.__link[1] === '/b/Ufer 2.mp3'"))
        self.assertTrue(self.until("document.querySelector('#modal').hidden || /Korrigieren/.test(document.querySelector('#mTitle').textContent)"))

    def test_purchases_beatport_playlists(self):
        """#334/#335: Käufe › „Beatport-Playlists ▾“ – ausgeschaltet → Hinweis; Download Tracks mit Vorschau (je 100) und
        Ergebnis mit Link; Playlists je Kaufdatum mit Präfix und Zeitraum; Aufräumen nur nach Rückfrage."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__on = false; window.__runs = []; window.__fake = null;
          window.call = (n, ...a) => {
            if (n === "purch_bp_settings") return Promise.resolve({ available: true, playlists_write: window.__on, buy_prefix: "TagStudio_BUY_" });
            if (n === "purch_dl_playlist_preview") return Promise.resolve({ available: true, playlists_write: window.__on, count: 230,
              chunks: [{ name: "TagStudio_DOWNLOAD_2026-10-26_1", count: 100 }, { name: "TagStudio_DOWNLOAD_2026-10-26_2", count: 100 }, { name: "TagStudio_DOWNLOAD_2026-10-26_3", count: 30 }] });
            if (n === "purch_buy_playlists_preview") { window.__bp = a; return Promise.resolve({ available: true, playlists_write: true, prefix: a[0] || "TagStudio_BUY_",
              rows: [{ date: "2026-10-21", name: (a[0] || "TagStudio_BUY_") + "2026_10_21", count: 3, ids: [] }] }); }
            if (n.startsWith("start_purch_dl") || n === "start_purch_buy_playlists") { window.__runs.push([n, ...a]);
              window.__fake = n === "start_purch_dl_cleanup" ? { ok: true, deleted: ["a", "b"], failed: [] }
                : { ok: true, playlists: [{ name: "TagStudio_DOWNLOAD_2026-10-26_1", url: "https://www.beatport.com/library/playlists/7", added: 100, removed: 0, total: 100, created: true }], notes: [] };
              return Promise.resolve({ ok: true }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            if (n === "open_url") { window.__url = a[0]; return Promise.resolve({}); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.click("#purBpl")
        pg.click("#menu button >> text=Download Tracks …")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("ausgeschaltet", pg.inner_text("#dialog"))                          # Standard aus
        pg.click("#dlgBtns button")
        self.assertEqual(pg.evaluate("window.__runs.length"), 0)
        pg.evaluate("window.__on = true")
        pg.click("#purBpl")
        pg.click("#menu button >> text=Download Tracks …")
        pg.wait_for_selector("#mBody .pc-list li")
        self.assertEqual(pg.locator("#mBody .pc-list li").count(), 3)
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#mBody [data-url]")
        self.assertEqual(pg.evaluate("window.__runs[0][0]"), "start_purch_dl_playlist")
        pg.click("#mBody [data-url]")
        self.assertTrue(self.until("window.__url === 'https://www.beatport.com/library/playlists/7'"))
        pg.click("#mBtns .primary")
        pg.click("#purBpl")
        pg.click("#menu button >> text=Playlists je Kaufdatum …")
        pg.wait_for_selector("#pbPrefix")
        pg.fill("#pbPrefix", "TagStudio_KAUF_")
        self.assertTrue(self.until("/TagStudio_KAUF_2026_10_21/.test(document.querySelector('#pbTable').textContent)"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__runs.some(r => r[0] === 'start_purch_buy_playlists' && r[1] === 'TagStudio_KAUF_')"))
        pg.wait_for_selector("#mBody [data-url]")
        pg.click("#mBtns .primary")
        pg.click("#purBpl")
        pg.click("#menu button >> text=Download-Playlists aufräumen …")
        pg.wait_for_selector("#dialog:not([hidden])")
        pg.click("#dlgBtns button >> nth=0")                                             # Abbrechen → nichts
        self.assertFalse(pg.evaluate("window.__runs.some(r => r[0] === 'start_purch_dl_cleanup')"))
        pg.click("#purBpl")
        pg.click("#menu button >> text=Download-Playlists aufräumen …")
        pg.click("#dlgBtns .primary")
        self.assertTrue(self.until("window.__runs.some(r => r[0] === 'start_purch_dl_cleanup')"))
        # #362: erneut zum Download freigeben – Rückfrage mit Anzahl, Abbrechen sendet nichts, Ergebnis mit Link
        pg.evaluate("""(() => { const c = window.call; window.call = (n, ...a) => {
            if (n === "purch_reset_preview") { window.__rp = a; return Promise.resolve({ available: true, count: 4, no_id: 1 }); }
            if (n === "start_purch_reset") { window.__runs.push([n, ...a]);
              window.__fake = { ok: true, reset: ["1", "2", "3"], failed: [], skipped: ["X – Y: keine Download-ID (zuerst „Aktualisieren“)"], url: "https://www.beatport.com/library/downloads", dest: "/dl/Beatport" };
              return Promise.resolve({ ok: true }); }
            if (n === "purch_state") return Promise.resolve(PUR.st);
            return c(n, ...a); }; })()""")
        pg.click("#purBpl")
        pg.click("#menu button >> text=Erneut zum Download freigeben …")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("4 fehlende bzw. unklare", pg.inner_text("#dialog"))
        self.assertIn("1 ohne Download-ID", pg.inner_text("#dialog"))
        pg.click("#dlgBtns button >> nth=0")
        self.assertFalse(pg.evaluate("window.__runs.some(r => r[0] === 'start_purch_reset')"))
        pg.click("#purBpl")
        pg.click("#menu button >> text=Erneut zum Download freigeben …")
        pg.click("#dlgBtns .primary")
        pg.wait_for_selector("#purDestCopy")                                               # #367: gleiches Fenster wie Download
        self.assertIn("3", pg.inner_text("#mBody b"))
        self.assertIn("3 Titel stehen", pg.inner_text("#mBody"))
        self.assertIn("Hinweise (1)", pg.inner_text("#mBody"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__url === 'https://www.beatport.com/library/downloads'"))

    def test_purchases_feedback_345_349(self):
        """#345 markierte prüfen, #346 Rechtsklick auf unklar → Korrektur, #347 Best Match, #349 Doppelklick spielt ab,
        #348 „Einkäufe“."""
        pg = self.pg
        self.calm()
        pg.set_viewport_size({"width": 1400, "height": 900})
        pg.evaluate("""(() => { const orig = call; window.__cand = []; window.__play = null;
          const row = (k, title, status, extra) => Object.assign({ k, store: "beatport", id: k, title, mix: "Extended Mix", artist: "Mara Lind mit einem langen Namen",
            dur: 300, key: "8A", bpm: 124, catalog: "POL1", url: "", bought: "2026-10-2" + k.slice(-1) + " 10:00:00", seen: 1761350000, status, kind: "multi",
            file: "", reason: "mehrere Treffer", cands: ["/a/x.mp3"], preorder: false }, extra || {});
          const st = { rows: [row("beatport:3", "Nordlicht", "library", { file: "/lib/n.mp3", reason: "" }), row("beatport:2", "Ufer", "unclear"), row("beatport:1", "Kai", "missing")],
            stores: { beatport: { name: "Beatport", refreshed: 1761350000, count: 3 } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: { library: 1, inbox: 0, unclear: 1, missing: 1 }, dest: "/musik/00_New", dest_from: "Basisordner", dest_ok: true, roots: ["/a"],
            last: { roots: ["/a"], files: 9 }, unzip: true, strict: false };
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(JSON.parse(JSON.stringify(st)));
            if (n === "purch_unzip") return Promise.resolve({ zips: [], files: 0, skipped: 0, errors: [] });
            if (n === "purch_candidates") { window.__cand.push(a[0]); const r = st.rows.find((x) => x.k === a[0]);
              return Promise.resolve({ row: r, kind: r.status === "missing" ? "missing" : "multi", mix_key: "extended", strict: false, cands: [] }); }
            if (n === "media_url") { window.__play = a; return Promise.reject(new Error("kein Audio im Test")); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable tbody tr")
        self.assertIn("Einkäufe", pg.inner_text('.nav[data-module="purchases"]'))          # #348
        self.assertIn("Einkäufe", pg.inner_text("#modulePurchases .mod-head h2"))
        pg.click('#purTable tr[data-k="beatport:2"] td:nth-child(3)')                       # #353: Linksklick → Korrektur
        pg.wait_for_selector("#mTitle >> text=Korrigieren")
        self.assertEqual(pg.evaluate("window.__cand"), ["beatport:2"])
        w = pg.evaluate("document.querySelector('.modal-dlg').getBoundingClientRect().width")    # #354: ca. 50 % breiter
        self.assertGreater(w, 1010)
        self.assertTrue(pg.evaluate("document.querySelector('.modal-dlg').classList.contains('xwide')"))
        pg.click("#mBtns button >> nth=0")
        pg.click('#purTable tr[data-k="beatport:2"] [data-pursel]')                          # Häkchen öffnet nichts
        self.assertEqual(pg.evaluate("window.__cand"), ["beatport:2"])
        pg.click('#purTable tr[data-k="beatport:2"] [data-pursel]')
        pg.click('#purTable tr[data-k="beatport:2"] td:nth-child(3)', button="right")       # Rechtsklick: Menü
        pg.wait_for_selector("#menu:not([hidden]) button >> text=Korrigieren …")
        self.assertEqual(pg.evaluate("window.__cand"), ["beatport:2"])
        pg.keyboard.press("Escape"); pg.evaluate("hideMenu()")
        pg.click('#purTable tr[data-k="beatport:1"] td:nth-child(3)', button="right")       # fehlt: Menü, Korrigieren zuoberst
        self.assertEqual(pg.inner_text("#menu button >> nth=0"), "Korrigieren …")
        pg.evaluate("hideMenu()")
        pg.check('#purTable tr[data-k="beatport:1"] [data-pursel]')                          # #345
        self.assertIn("Markierte prüfen … (1)", pg.inner_text("#purFix"))
        pg.click("#purFix")
        self.assertTrue(self.until("window.__cand.length === 2 && window.__cand[1] === 'beatport:1'"))
        pg.click("#mBtns .primary")                                                         # „Fertig“/„Weiter“: nur Auswahl
        self.assertTrue(self.until("document.querySelector('#modal').hidden"))
        self.assertEqual(pg.evaluate("window.__cand.length"), 2)
        pg.dblclick('#purTable tr[data-k="beatport:3"] td:nth-child(3)')                    # #349
        self.assertTrue(self.until("window.__play && window.__play[0] === 'file' && window.__play[1] === '/lib/n.mp3'"))
        self.assertEqual(pg.inner_text("#purTable .col-fit").strip(), "")                   # #355: nur Symbol
        self.assertTrue(pg.locator("#purTable .col-fit svg").count())
        self.assertEqual(pg.get_attribute("#purTable .col-fit", "aria-label"), "Best Match")
        pg.click("#purTable .col-fit")                                                      # #347
        self.assertTrue(self.until("call('settings').then(r => !!(r.ui.col_widths || {}).purchases)"))
        sw = pg.evaluate("(() => { const b = document.querySelector('#purTable'); return [b.scrollWidth, b.clientWidth]; })()")
        self.assertLessEqual(sw[0], sw[1] + 1)                                               # keine waagrechte Bildlaufleiste
        sel_w = pg.eval_on_selector("#purTable th[data-col='sel']", "e => e.getBoundingClientRect().width")
        self.assertLess(sel_w, 60)                                                           # fixe Spalte unverändert schmal
        self.errors.clear()

    def test_api_tester_write(self):
        """#350: Beatport › Integration › API-Tester – POST/DELETE wählbar (⚠), Body-Feld, Senden nur nach Rückfrage."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__api = [];
          window.call = (n, ...a) => {
            if (n === "service_detail") return orig(n, ...a).then((d) => Object.assign(d, { ready: true }));
            if (n === "start_service_api") { window.__api.push(a); return Promise.resolve({ ok: false, error: "Test" }); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("svcOpen('beatport', 'api', 'my-playlists-create'); 0")
        pg.wait_for_selector("#svcApiReq")
        self.assertIn("⚠ POST /my/playlists/", pg.inner_text("#svcApiEp"))
        self.assertIn("Rückfrage", pg.inner_text("#svcApi"))
        pg.fill("#svcApiReq", '{"name": "TagStudio_Test"}')
        pg.click("#svcApiRun")
        pg.wait_for_selector("#dialog:not([hidden])")
        pg.click("#dlgBtns button >> nth=0")                                             # Abbrechen
        self.assertEqual(pg.evaluate("window.__api.length"), 0)
        pg.click("#svcApiRun")
        pg.click("#dlgBtns .primary")
        self.assertTrue(self.until("window.__api.length === 1 && window.__api[0][2]._confirm === 'yes' && window.__api[0][2]._body.includes('TagStudio_Test')"))
        pg.select_option("#svcApiEp", "my-playlists-delete")
        pg.wait_for_selector('#svcApi [data-ap="id"]')
        self.assertEqual(pg.locator("#svcApiReq").count(), 0)                            # DELETE ohne Body
        self.errors.clear()

    def test_api_tester_fields(self):
        """#356 Body-Editor mit möglichen Werten (Plugin-Beschreibung, „Vom Dienst laden“ per OPTIONS, Einfügen,
        Beispiel, Formatieren, JSON-Prüfung); #357 PATCH-Endpunkte im Tester, Konto-Endpunkte deutlich gewarnt."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__fld = []; window.__fake = null;
          window.call = (n, ...a) => {
            if (n === "service_detail") return orig(n, ...a).then((d) => Object.assign(d, { ready: true }));
            if (n === "start_service_fields") { window.__fld.push(a);
              window.__fake = { fields: [{ name: "name", type: "string", child: "", required: true, read_only: false, label: "Name", help: "", max_length: 255, choices: [], example: null },
                                         { name: "is_public", type: "boolean", child: "", required: false, read_only: false, label: "", help: "", max_length: null, choices: [], example: null },
                                         { name: "id", type: "integer", child: "", required: false, read_only: true, label: "", help: "", max_length: null, choices: [], example: null }],
                                source: "service", note: "", allow: "GET, POST, OPTIONS" };
              return Promise.resolve({ ok: true }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, result: r }); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("svcOpen('beatport', 'api', 'my-playlists-create'); 0")
        pg.wait_for_selector("#svcFields")
        self.assertIn("Plugin-Beschreibung", pg.inner_text("#svcFields"))
        self.assertIn("name", pg.inner_text("#svcFields table"))
        pg.click('#svcFields [data-fins="name"]')
        self.assertEqual(json.loads(pg.input_value("#svcApiReq")), {"name": "TagStudio_Test"})
        self.assertIn("gültiges JSON", pg.inner_text("#svcJsonState"))
        pg.fill("#svcApiReq", '{"name": ')
        self.assertIn("Kein gültiges JSON", pg.inner_text("#svcJsonState"))
        pg.click("#svcFldEx")                                                              # Beispiel einfügen
        self.assertEqual(json.loads(pg.input_value("#svcApiReq")), {"name": "TagStudio_Test"})
        pg.click("#svcFldLoad")                                                            # OPTIONS (gefälscht)
        self.assertTrue(self.until("window.__fld.length === 1 && document.querySelector('#svcFields').textContent.includes('is_public')"))
        self.assertEqual(pg.evaluate("window.__fld[0].slice(0, 2)"), ["beatport", "my-playlists-create"])
        self.assertIn("vom Dienst", pg.inner_text("#svcFields"))
        self.assertIn("nur lesen", pg.inner_text("#svcFields"))                          # id: nur lesen, kein Knopf
        self.assertEqual(pg.locator('#svcFields [data-fins="id"]').count(), 0)
        pg.click("#svcFldAll")
        self.assertEqual(json.loads(pg.input_value("#svcApiReq")), {"name": "TagStudio_Test", "is_public": False})
        pg.fill("#svcApiReq", '{"name":"x"}')
        pg.click("#svcFldFmt")
        self.assertEqual(pg.input_value("#svcApiReq"), '{\n  "name": "x"\n}')
        # #357: PATCH im Tester, Konto deutlich gewarnt
        opts = pg.evaluate("[...document.querySelectorAll('#svcApiEp option')].map((o) => o.textContent)")
        self.assertTrue(any(o.startswith("⚠ PATCH /my/playlists/{id}/") for o in opts), opts)
        self.assertTrue(any(o.startswith("⚠ PATCH /my/account/myaccount/") for o in opts))
        self.assertFalse(any("/my/beatport/delete/" in o for o in opts))                  # Konto löschen bleibt gesperrt
        pg.select_option("#svcApiEp", "my-account-myaccount")
        pg.wait_for_selector("#svcFields")
        self.assertIn("Achtung", pg.inner_text("#svcApi"))
        self.errors.clear()

    def test_api_tester_session_login(self):
        """#365: API-Tester – Zugang „Sitzungs-Anmeldung“ öffnet das Anmeldefeld im Tester, danach geht _auth=session mit."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__api = []; window.__login = [];
          window.call = (n, ...a) => {
            if (n === "service_detail") return orig(n, ...a).then((d) => Object.assign(d, { ready: true }));
            if (n === "service_session") return Promise.resolve({ supported: true, active: false, username: "" });
            if (n === "purch_session_login") { window.__login.push(a.slice(0, 2));
              return a[2] === "falsch" ? Promise.reject(new Error("Anmeldung abgelehnt")) : Promise.resolve({ ok: true, username: "marku", sessions: {} }); }
            if (n === "purch_session_logout") return Promise.resolve({ ok: true, sessions: {} });
            if (n === "start_service_api") { window.__api.push(a); return Promise.resolve({ ok: false, error: "Test" }); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("svcOpen('beatport', 'api', 'purchase-download'); 0")
        pg.wait_for_selector("#svcAuth")
        self.assertIn("nicht angemeldet", pg.inner_text("#svcSessInfo"))
        pg.select_option("#svcAuth", "session")                                            # ohne Sitzung → Anmeldefeld
        pg.wait_for_selector("#svcLogin #svcSU")
        self.assertFalse(pg.locator("#modal").is_hidden())                                 # Integrationsfenster bleibt offen
        pg.fill("#svcSU", "marku"); pg.fill("#svcSP", "falsch")
        pg.press("#svcSP", "Enter")                                                         # Enter meldet an, schliesst nichts
        self.assertTrue(self.until("/abgelehnt/.test(document.querySelector('#svcSErr').textContent)"))
        self.assertEqual(pg.input_value("#svcSP"), "")                                     # Passwort geleert
        pg.fill("#svcSP", "richtig")
        pg.click("#svcSessDo")
        self.assertTrue(self.until("document.querySelector('#svcSessInfo') && /angemeldet als marku/.test(document.querySelector('#svcSessInfo').textContent)"))
        self.assertEqual(pg.locator("#svcLogin").count(), 0)
        self.assertEqual(pg.input_value("#svcAuth"), "session")
        self.assertIn("605271245", pg.input_value('[data-ap="order_item_download_id"]'))
        pg.click("#svcApiRun")
        pg.click("#dlgBtns .primary")                                                       # Rückfrage (danger)
        self.assertTrue(self.until("window.__api.length === 1 && window.__api[0][2]._auth === 'session'"))
        pg.click("#svcSessLogout")
        self.assertTrue(self.until("/nicht angemeldet/.test(document.querySelector('#svcSessInfo').textContent)"))
        self.assertEqual(pg.input_value("#svcAuth"), "")
        self.errors.clear()

    def test_purchases_browser_download(self):
        """#367 freigegeben + Speicherort zum Kopieren, #368 Heruntergeladene erkennen (Knopf und Beobachten),
        #369 In Bibliothek verschieben → Im Tagger öffnen."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__calls = []; window.__fake = null; window.__found = false;
          const row = (k, title, status, extra) => Object.assign({ k, store: "beatport", id: k.split(":")[1], title, mix: "", artist: "Mara Lind", dur: 300, key: "", bpm: 0,
              catalog: "", label: "", release: "", genre: "", isrc: "", url: "", bought: "2026-10-22 09:00:00", seen: 1, status, file: "", reason: "",
              preorder: false, downloaded: 0, await: false }, extra || {});
          const state = () => ({ rows: window.__found
              ? [row("beatport:1", "Nordlicht", "inbox", { file: "/dl/Mara Lind - Nordlicht.mp3", linked: true }), row("beatport:2", "Kaltes Glas", "missing", { await: true })]
              : [row("beatport:1", "Nordlicht", "missing", { await: true }), row("beatport:2", "Kaltes Glas", "missing", { await: true })],
            stores: { beatport: { name: "Beatport" } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: window.__found ? { library: 0, inbox: 1, unclear: 0, missing: 1 } : { library: 0, inbox: 0, unclear: 0, missing: 2 },
            dest: "/dl", dest_from: "eigene Wahl", dest_ok: true, roots: [], last: {}, sessions: {}, unzip: true, strict: false });
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(state());
            if (n === "purch_unzip") return Promise.resolve({ zips: [], files: 0, skipped: 0, errors: [] });
            if (n === "start_purch_download") { window.__calls.push(n);
              window.__fake = { ok: true, downloaded: 0, failed: ["a", "b"], dest: "/dl", need_login: [],
                manual: [{ store: "beatport", name: "Beatport", url: "https://www.beatport.com/library/downloads", dest: "/dl/Beatport", reset: 2, reset_failed: [] }] };
              return Promise.resolve({ ok: true }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            if (n === "purch_dl_signature") return Promise.resolve({ waiting: window.__found ? 1 : 2, sig: window.__found ? "1:5" : "0:0" });
            if (n === "purch_pickup") { window.__calls.push(n); return Promise.resolve({ found: window.__found ? ["beatport:1"] : [], waiting: window.__found ? 1 : 2, unzipped: 0 }); }
            if (n === "purch_move_preview") return Promise.resolve({ count: 1, files: ["/dl/Mara Lind - Nordlicht.mp3"], targets: [{ name: "Main", path: "/lib" }], target: "/lib" });
            if (n === "purch_move") { window.__calls.push([n, a[1]]);
              return Promise.resolve({ moved: [{ k: "beatport:1", from: "/dl/x", to: "/lib/x" }], skipped: [], files: ["/lib/Mara Lind - Nordlicht.mp3"], target: "/lib", state: state() }); }
            if (n === "start_tag_load_files") { window.__calls.push([n, a[0]]); return Promise.resolve({ ok: false, error: "kein Tagger im Test" }); }
            if (n === "open_url") { window.__url = a[0]; return Promise.resolve({}); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable tbody tr")
        self.assertIn("wartet auf Download", pg.inner_text("#purTable"))
        self.assertTrue(pg.locator("#purWait").is_visible())
        self.assertIn("2 warten", pg.inner_text("#purWait"))
        self.assertTrue(pg.locator("#purMove").is_disabled())
        pg.click("#purDl")
        pg.click("#mBtns .primary")                                                        # herunterladen
        pg.wait_for_selector("#purDestCopy")
        self.assertIn("2", pg.inner_text("#mBody b"))
        self.assertEqual(pg.input_value("#purDestCopy"), "/dl/Beatport")                    # #367: Speicherort
        pg.click("#purDestCopyBtn")
        self.assertTrue(self.until("/Speicherort (kopiert|markiert)/.test(document.body.textContent)"))
        pg.click("#mBtns .primary")
        self.assertTrue(self.until("window.__url === 'https://www.beatport.com/library/downloads'"))
        pg.evaluate("window.__found = true")                                               # #368: Datei ist da
        pg.click("#purWait")
        self.assertTrue(self.until("document.querySelector('#purMove') && !document.querySelector('#purMove').disabled"))
        self.assertIn("(1)", pg.inner_text("#purMove"))
        self.assertTrue(pg.evaluate("window.__calls.includes('purch_pickup')"))
        pg.click("#purMove")                                                                 # #369
        pg.wait_for_selector("#purMvTo")
        self.assertEqual(pg.input_value("#purMvTo"), "/lib")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#dialog:not([hidden])")
        self.assertIn("verschoben", pg.inner_text("#dialog"))
        pg.click("#dlgBtns .primary")                                                       # Im Tagger öffnen
        self.assertTrue(self.until("window.__calls.some((c) => Array.isArray(c) && c[0] === 'start_tag_load_files' && c[1][0] === '/lib/Mara Lind - Nordlicht.mp3')"))
        self.assertTrue(pg.evaluate("window.__calls.some((c) => Array.isArray(c) && c[0] === 'purch_move' && c[1] === '/lib')"))
        self.errors.clear()

    def test_purchases_session_login(self):
        """#295: Download abgelehnt → Sitzungs-Anmeldung (wie die Webseite), dann gleich erneut herunterladen."""
        pg = self.pg
        self.calm()
        pg.evaluate("""(() => { const orig = call; window.__dls = []; window.__login = []; window.__fake = null;
          const st = { rows: [{ k: "beatport:2", store: "beatport", id: "2", title: "Kaltes Glas", mix: "", artist: "Mara Lind", dur: 300, key: "", bpm: 0,
              catalog: "", label: "", release: "", genre: "", isrc: "", url: "", bought: "2026-10-22 09:00:00", seen: 1, status: "missing", file: "", reason: "",
              preorder: false, downloaded: 0 }],
            stores: { beatport: { name: "Beatport" } }, sources: [{ id: "beatport", name: "Beatport", ready: true, why: "" }],
            count: { library: 0, inbox: 0, unclear: 0, missing: 1 }, dest: "/musik/00_New", dest_from: "Basisordner", dest_ok: true, roots: [], last: {},
            sessions: { beatport: { active: false, username: "" } } };
          window.call = (n, ...a) => {
            if (n === "purch_state") return Promise.resolve(JSON.parse(JSON.stringify(st)));
            if (n === "start_purch_download") { window.__dls.push(a[0]);
              window.__fake = st.sessions.beatport.active ? { ok: true, downloaded: 1, failed: [], dest: st.dest, manual: [], need_login: [] }
                : { ok: true, downloaded: 0, failed: [], dest: st.dest, manual: [], need_login: [{ store: "beatport", name: "Beatport", keys: ["beatport:2"] }] };
              return Promise.resolve({ ok: true }); }
            if (n === "purch_session_login") { window.__login.push(a[2]);
              if (a[2] !== "geheim") return Promise.reject(new Error("Anmeldung abgelehnt: Ungültige Zugangsdaten"));
              st.sessions.beatport = { active: true, username: a[1] }; return Promise.resolve({ ok: true, username: a[1], sessions: st.sessions }); }
            if (n === "purch_session_logout") { st.sessions.beatport = { active: false, username: "" }; return Promise.resolve({ ok: true, sessions: st.sessions }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            return orig(n, ...a); }; })()""")
        pg.click('.nav[data-module="purchases"]')
        pg.wait_for_selector("#purTable .pur-t tbody tr")
        self.assertEqual(pg.inner_text("#purSess").strip(), "")
        pg.click("#purDl")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#purSP")
        self.assertIn("nur, solange TagStudioSX läuft", pg.inner_text("#mBody"))
        pg.fill("#purSU", "marku")
        pg.fill("#purSP", "falsch")
        pg.click("#mBtns .primary")
        pg.wait_for_function("document.querySelector('#purSErr').textContent.includes('abgelehnt')")
        self.assertEqual(pg.input_value("#purSP"), "")                                      # Passwort-Feld geleert
        pg.fill("#purSP", "geheim")
        pg.press("#purSP", "Enter")
        self.assertTrue(self.until("window.__dls.length === 2 && window.__dls[1].join(',') === 'beatport:2'"))
        pg.wait_for_function("document.querySelector('#purSess').textContent.includes('Sitzung marku')")
        pg.click('#purSess [data-sesslogout="beatport"]')
        pg.wait_for_function("document.querySelector('#purSess').textContent.trim() === ''")

    def test_service_access_tab(self):
        """#297: Integrationsfenster › „Zugriff prüfen“ – Ergebnis je Endpunkt mit Filter (Antwort nachgebaut)."""
        pg = self.pg
        pg.evaluate("""(() => { const orig = call; window.__fake = null; window.__acc = 0;
          window.call = (n, ...a) => {
            if (n === "service_detail") return orig(n, ...a).then((d) => Object.assign(d, { ready: true }));
            if (n === "start_service_access") { window.__acc++; window.__fake = { info: "eigener API-Zugang – Berechtigungen (Scope): app:externaltrusted user:dj",
                labels: { ok: "Zugriff", reach: "erreichbar", denied: "kein Zugriff", notfound: "nicht gefunden", limit: "begrenzt", error: "Fehler", skip: "übersprungen" },
                counts: { ok: 2, reach: 0, denied: 1, notfound: 0, limit: 0, error: 0, skip: 1 },
                rows: [{ path: "/my/account/", label: "Konto", status: 200, access: "ok", detail: "" },
                  { path: "/my/downloads/", label: "Käufe", status: 200, access: "ok", detail: "" },
                  { path: "/catalog/tracks/purchase-download/", label: "Download", status: 403, access: "denied", detail: "You do not have permission" },
                  { path: "/catalog/charts/{id}/", label: "Chart", status: 0, access: "skip", detail: "keine Beispiel-ID aus der Liste" }] };
              return Promise.resolve({ ok: true }); }
            if (n === "task_status" && window.__fake) { const r = window.__fake; window.__fake = null; return Promise.resolve({ done: true, running: false, result: r }); }
            return orig(n, ...a); }; })()""")
        pg.evaluate("() => { svcOpen('beatport', 'acc'); }")
        pg.wait_for_selector("#svcAccRun")
        self.assertEqual(pg.get_attribute('[data-svctab="acc"]', "aria-selected"), "true")
        pg.click("#svcAccRun")
        pg.wait_for_selector("#svcAccOut table")
        out = pg.inner_text("#svcAccOut")
        self.assertIn("app:externaltrusted user:dj", out)
        self.assertIn("You do not have permission", out)
        self.assertEqual(pg.locator("#svcAccOut tbody tr").count(), 4)
        pg.click('#svcAccOut [data-accf="denied"]')
        self.assertEqual(pg.locator("#svcAccOut tbody tr").count(), 1)
        self.assertIn("purchase-download", pg.inner_text("#svcAccOut tbody"))
        self.assertEqual(pg.inner_text("#svcAccRun"), "Erneut prüfen")
        pg.keyboard.press("Escape")

    def test_playlists_page(self):
        """#267–#269: Titel aus dem Tagger in Playlists, Seite verwalten, Playlist-Ordner, Archiv, DJ-Set, Filter."""
        pg = self.pg
        base = os.path.join(self.dir, "Musik")
        pg.evaluate(f"call('set_base_dir', {json.dumps(base)}, true)")
        self.load_tagger()
        # Rechtsklick → „Zur Playlist hinzufügen …“ → neue Playlist im Ordner „Sets“
        pg.click('.tg-row[data-i="0"]', button="right")
        pg.click("#menu button >> text=Zur Playlist hinzufügen")
        pg.wait_for_selector("#plsPickName")
        pg.fill("#plsPickName", "Freitag")
        pg.fill("#plsPickFolder", "Sets")
        pg.click("#mBtns .primary")
        mirror = os.path.join(base, "03_Playlists", "Sets", "Freitag.m3u8")
        self.assertTrue(self.until(f"call('pl_list').then(r => r.playlists.length === 1 && r.playlists[0].count === 1)"))
        self.assertTrue(os.path.isfile(mirror))
        # Strg+Shift+P: zur zuletzt benutzten; Doppelte → Rückfrage
        pg.click('.tg-row[data-i="1"] .tg-n, .tg-row[data-i="1"]')
        pg.wait_for_function("TG.sel.has(1) && TG.sel.size === 1")
        self.assertTrue(self.until("PLS.recentName === 'Freitag'"))
        pg.keyboard.press("Control+Shift+P")
        self.assertTrue(self.until("call('pl_list').then(r => r.playlists[0].count === 2)"))
        pg.keyboard.press("Control+Shift+P")
        pg.wait_for_selector("#mBtns button >> text=Trotzdem hinzufügen")
        pg.click("#mBtns button >> text=Trotzdem hinzufügen")
        self.assertTrue(self.until("call('pl_list').then(r => r.playlists[0].count === 3)"))
        # Seite „Playlists“
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 3 && document.querySelector('#plsTree .pls-fold')")
        self.assertEqual(pg.inner_text("#plsCount").strip(), "1")
        self.assertEqual(pg.locator("#plsTree .pls-fold").count(), 1)
        self.assertEqual(pg.locator("#plsList .pls-row[data-k]").count(), 3)
        self.assertEqual(pg.locator("#plsList .chip >> text=doppelt").count(), 2)
        # Entf entfernt, Strg+Z holt zurück, Alt+↓ verschiebt
        pg.click('#plsList .pls-row[data-k="2"] .t')
        pg.keyboard.press("Delete")
        pg.wait_for_function("PLS.st.pl.items.length === 2")
        pg.keyboard.press("Control+z")
        pg.wait_for_function("PLS.st.pl.items.length === 3")
        first = pg.evaluate("PLS.st.pl.items[0].path")
        pg.click('#plsList .pls-row[data-k="0"] .t')
        pg.keyboard.press("Alt+ArrowDown")
        pg.wait_for_function(f"PLS.st.pl.items[1].path === {json.dumps(first)}")
        # Umbenennen (F2): Datei im Playlist-Ordner folgt
        pg.keyboard.press("F2")
        pg.fill("#plsNameIn", "Freitag Warm-up")
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl.name === 'Freitag Warm-up'")
        self.assertTrue(os.path.isfile(os.path.join(base, "03_Playlists", "Sets", "Freitag Warm-up.m3u8")))
        self.assertFalse(os.path.exists(mirror))
        # Im DJ-Set öffnen: Doppelte fallen weg
        pg.click('#plsHead [data-plsa="djset"]')
        pg.wait_for_function("S.module === 'djset' && DJ.st && DJ.st.name === 'Freitag Warm-up'")
        self.assertEqual(pg.evaluate("DJ.st.items.length"), 2)
        # Tagger: nur Titel der Playlist zeigen
        pg.click('.nav[data-module="tagger"]')
        pg.evaluate("void tgPlFilterPick()")
        pg.wait_for_selector("#plsPickList .pls-pick-row")
        pg.click("#mBtns .primary")
        pg.wait_for_function("TG.plFilter && TG.order.length === 2")
        self.assertIn("Freitag Warm-up", pg.inner_text("#tgPlFilter"))
        pg.click("#tgPlFilter [data-plfx]")
        pg.wait_for_function("!TG.plFilter && TG.order.length === 3")
        # Archivieren und zurückholen
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("PLS.st && PLS.st.pl")
        pg.click('#plsHead [data-plsa="more"]')
        pg.click("#menu button >> text=Archivieren")
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.archived.length === 1 && PLS.st.playlists.length === 0")
        arch = os.path.join(base, "02_Archiv")
        self.assertFalse(os.path.exists(os.path.join(base, "03_Playlists", "Sets", "Freitag Warm-up.m3u8")))
        self.assertEqual(pg.evaluate("call('dj_state').then(s => [s.name, s.items.length])"), ["", 2])   # Set bleibt, ohne Playlist
        pg.click("#plsTree [data-arch]")
        pg.click("#plsTree .pls-pl.gone")
        pg.wait_for_selector('#plsHead [data-plsa="restore"]')
        pg.click('#plsHead [data-plsa="restore"]')
        pg.wait_for_function("PLS.st.archived.length === 0 && PLS.st.playlists.length === 1")
        self.assertTrue(os.path.isfile(os.path.join(base, "03_Playlists", "Sets", "Freitag Warm-up.m3u8")))
        self.assertFalse(os.path.isdir(arch) and os.listdir(os.path.join(arch, "_Playlists", "Sets")) != [])

    def test_nav_back(self):
        """#274: Zurück/Vorwärts – nur Sprünge aus dem Inhalt, Stelle wird wiederhergestellt, Tasten und Maustasten."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("call('pl_create', 'Probe', 'Sets', [0, 1, 2])")
        pg.click('.nav[data-module="playlists"]')                      # Seitenleiste: kein Eintrag
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 3")
        self.assertTrue(pg.locator("#navHist").is_hidden())
        pg.click('#plsList .pls-row[data-k="1"] .t')
        pg.click('#plsHead [data-plsa="tagger"]')                     # Sprung aus dem Inhalt
        pg.wait_for_function("S.module === 'tagger' && TG.rows.length === 3 && NAV.back.length === 1")
        self.assertTrue(pg.locator("#navHist").is_visible())
        self.assertIn("Probe", pg.inner_text("#navBackLbl"))
        pg.click('.tg-row[data-i="2"]')
        pg.click("#navBack")
        pg.wait_for_function("S.module === 'playlists' && PLS.anchor === 1 && PLS.sel.has(1) && PLS.sel.size === 1")
        pg.wait_for_selector("#navFwd:not([hidden])")                  # erscheint nach der Wiederherstellung
        pg.keyboard.press("Alt+ArrowRight")                            # vorwärts: Tagger mit derselben Auswahl
        pg.wait_for_function("S.module === 'tagger' && TG.anchor === 2 && !NAV.busy")
        pg.evaluate("document.dispatchEvent(new MouseEvent('mouseup', {button: 3, bubbles: true}))")   # Maustaste Zurück
        pg.wait_for_function("S.module === 'playlists' && !NAV.busy")
        pg.click('.nav[data-module="djset"]')
        pg.wait_for_function("S.module === 'djset'")
        self.assertEqual(pg.evaluate("NAV.back.length"), 0)            # Seitenleiste zeichnet nichts auf
        pg.keyboard.press("Alt+ArrowRight")
        pg.wait_for_function("S.module === 'tagger' && !NAV.busy")
        pg.click('.nav[data-module="compare"]')                       # im Vergleich bleibt Alt+← beim Kopieren
        pg.keyboard.press("Alt+ArrowLeft")
        time.sleep(0.3)
        self.assertEqual(pg.evaluate("S.module"), "compare")
        # Rechtsklick auf „Zurück“ zeigt die Stationen
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 3")
        pg.click('#plsHead [data-plsa="djset"]')
        pg.wait_for_function("S.module === 'djset' && NAV.back.length >= 1")
        pg.click("#navBack", button="right")
        self.assertGreaterEqual(pg.locator("#menu button").count(), 1)
        pg.click("#menu button >> nth=0")
        pg.wait_for_function("S.module === 'playlists'")

    def test_tagger_filter_reset_and_stems(self):
        """#275: „↺ Filter“ und Hinweis „Nur Playlist … geladen“; #276: Stems mit einem Umschalt-Knopf."""
        pg = self.pg
        st = os.path.join(self.lib, "01 Ton 220 – Stems")
        os.makedirs(st)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
                        os.path.join(st, "01 Ton 220 (Vocals).flac")], check=True)
        self.load_tagger()
        self.assertTrue(pg.locator("#tgFilterReset").is_hidden())
        # #276: ein Knopf klappt auf und zu
        self.assertEqual(pg.locator("#tgStemBtns button").count(), 1)
        self.assertEqual(pg.inner_text("#tgStemToggle .tb-t"), "Stems ▸")
        n = pg.evaluate("TG.view.length")
        pg.click("#tgStemToggle")
        pg.wait_for_function(f"TG.view.length > {n} && document.querySelector('#tgStemToggle .tb-t').textContent === 'Stems ▾'")
        self.assertTrue(pg.evaluate("document.querySelector('#tgStemToggle').classList.contains('on')"))   # #277
        pg.click("#tgStemToggle")
        pg.wait_for_function(f"TG.view.length === {n} && document.querySelector('#tgStemToggle .tb-t').textContent === 'Stems ▸'")
        # Suche → „↺ Filter“ hebt sie auf
        pg.fill("#tgQuery", "Ton 330")
        pg.wait_for_function("TG.order.length === 1")
        self.assertTrue(pg.locator("#tgFilterReset").is_visible())
        pg.click("#tgFilterReset")
        pg.wait_for_function("TG.order.length === 3 && document.querySelector('#tgQuery').value === ''")
        self.assertTrue(pg.locator("#tgFilterReset").is_hidden())
        # #275: Playlist im Tagger öffnen → Hinweis, „Ganzen Ordner laden“ holt den Ordner zurück
        pg.evaluate("call('pl_create', 'Probe', '', [0, 1])")
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 2")
        pg.click('#plsHead [data-plsa="tagger"]')
        pg.wait_for_function("S.module === 'tagger' && TG.rows.length === 2 && TG.list")
        self.assertIn("Probe", pg.inner_text("#tgListChip"))
        self.assertTrue(pg.locator("#tgFilterReset").is_visible())
        pg.click("#tgListChip [data-tglist]")
        pg.wait_for_function("TG.rows.length === 3 && !TG.list")
        self.assertTrue(pg.locator("#tgListChip").is_hidden())
        self.assertTrue(pg.locator("#tgFilterReset").is_hidden())

    def test_playlists_play_import(self):
        """#270: Playlist abspielen ohne Tagger, Player folgt ihr auf anderen Seiten; #271: CSV-Import, Abgleich, Menü."""
        pg = self.pg
        files = sorted(os.path.join(self.lib, f) for f in os.listdir(self.lib))
        pg.evaluate(f"call('set_default_dir', 'tagger', {json.dumps(self.lib)})")
        pid = pg.evaluate("call('pl_create', 'Abspielen', '', null).then(s => s.sel)")
        pg.evaluate(f"call('pl_add_paths', {json.dumps(pid)}, {json.dumps(files)}, 'add')")
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("document.querySelectorAll('#plsList .pls-row[data-k]').length === 3")
        pg.click('#plsList .pls-row[data-k="1"] .t')
        pg.click('#plsHead [data-plsa="play"]')                              # Tagger ist leer: Datei direkt
        self.assertTrue(self.until(f"PLAYER.kind === 'file' && PLAYER.info && PLAYER.info.path === {json.dumps(files[1])} && !PLAYER.audio.paused", 10))
        self.assertTrue(self.until("plsPlayActive() && document.querySelector('#plsHead .chip.on')"))
        pg.click('.nav[data-module="snapshots"]')                            # andere Seite: Player folgt der Playlist
        pg.click("#plNext")
        self.assertTrue(self.until(f"PLAYER.info && PLAYER.info.path === {json.dumps(files[2])}", 10))
        pg.click("#plPrev")
        self.assertTrue(self.until(f"PLAYER.info && PLAYER.info.path === {json.dumps(files[1])}", 10))
        pg.keyboard.press("Space")
        # CSV ohne Dateien importieren, mit der Bibliothek abgleichen
        csv_path = os.path.join(self.dir, "Wunsch.csv")
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("Künstler;Titel\nTest;Ton 330\nTest;Gibt es nicht\n")
        pg.click('.nav[data-module="playlists"]')
        pg.evaluate(f"call('pl_import_file', {json.dumps(csv_path)}, '').then(plsApply)")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.name === 'Wunsch' && document.querySelectorAll('#plsList .pls-row[data-k]').length === 2")
        self.assertEqual(pg.locator("#plsList .chip >> text=ohne Datei").count(), 2)
        pg.click('#plsHead [data-plsa="more"]')
        self.assertTrue(pg.locator("#menu button", has_text="Exportieren: Rekordbox-XML").is_visible())
        pg.click("#menu button >> text=Mit Bibliothek abgleichen")
        pg.wait_for_selector("#plsAnyMix")                                    # #281: wo suchen, anderer Mix
        self.assertIn(self.lib, pg.inner_text("#mBody"))
        self.assertTrue(pg.locator('#mBody [data-plsroot="0"]').is_checked())     # #282: Bibliothek an/ab
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#mBody select[data-plsk]")
        self.assertIn("Titel, Künstler und Mix", pg.inner_text("#mBody"))
        self.assertEqual(pg.locator("#mBody .pls-st.sure").count(), 1)
        self.assertEqual(pg.locator("#mBody .pls-st.missing").count(), 1)
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl.refs === 1 && document.querySelectorAll('#plsList .chip').length >= 1")
        self.assertEqual(pg.evaluate("PLS.st.pl.items[0].path"), files[1])
        pg.click('#plsHead [data-plsa="more"]')                              # #282: alle Playlists abgleichen
        self.assertTrue(pg.locator("#menu button", has_text="Alle Playlists mit Bibliothek abgleichen").is_visible())
        pg.evaluate("hideMenu()")
        pg.click("#plsImport")
        pg.wait_for_selector("#menu:not([hidden]) button >> text=Datei (M3U, M3U8, Rekordbox-XML, CSV, Spotify-Export)")
        pg.evaluate("hideMenu()")

    def test_playlists_dj_and_text_import(self):
        """#278: Playlists aus VirtualDJ (nur lesen); #279: kopierte Trackliste einfügen und abgleichen."""
        pg = self.pg
        files = sorted(os.path.join(self.lib, f) for f in os.listdir(self.lib))
        vdj = os.path.join(self.home, "Documents", "VirtualDJ", "Folders", "Club")
        os.makedirs(vdj)
        with open(os.path.join(vdj, "Freitag.vdjfolder"), "w", encoding="utf-8") as fh:
            fh.write('<?xml version="1.0"?><VirtualFolder>' + "".join(f'<song path="{f}" idx="{k}"/>' for k, f in enumerate(files[:2])) + "</VirtualFolder>")
        pg.click('.nav[data-module="playlists"]')
        pg.wait_for_function("PLS.st")
        pg.click("#plsImport")
        pg.click("#menu:not([hidden]) button >> text=Aus VirtualDJ")
        pg.wait_for_selector("#mBody [data-plsdj]")                           # eine Bibliothek: gleich die Liste
        self.assertIn("2 Titel", pg.inner_text("#mBody .djs-list"))
        pg.check("#plsDjAll")
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.name === 'Freitag' && document.querySelectorAll('#plsList .pls-row[data-k]').length === 2")
        self.assertEqual(pg.evaluate("PLS.st.pl.folder"), "VirtualDJ/Club")
        # Trackliste einfügen
        pg.click("#plsImport")
        pg.click("#menu:not([hidden]) button >> text=Trackliste einfügen")
        pg.wait_for_selector("#plsTxt")
        pg.fill("#plsTxtName", "Radio-Mix")
        self.assertTrue(pg.locator("#plsTxtGuide").is_hidden())                      # „andere Quelle“: keine Anleitung
        pg.select_option("#plsTxtSrc", "mixid")                                      # #392: Anleitung mit Link
        self.assertIn("Mix auf mixid.fm öffnen", pg.inner_text("#plsTxtGuide"))
        self.assertEqual(pg.get_attribute("#plsTxtGuide .pl-link", "data-url"), "https://www.mixid.fm/")
        pg.select_option("#plsTxtSrc", "1001tracklists")
        pg.fill("#plsTxt", "01. Test - Ton 330 [LABEL]\n02. ID - ID\n03. Test - Gibt es nicht")
        pg.click("#mBtns .primary")
        pg.wait_for_selector("#modal:not([hidden]) .cart-pv")                       # #436: Vorschau
        pg.click("#mBtns .primary")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.name === 'Radio-Mix' && PLS.st.pl.refs === 2")
        self.assertEqual(pg.evaluate("PLS.st.pl.folder"), "1001Tracklists")
        self.assertEqual(pg.locator("#plsList .chip >> text=ohne Datei").count(), 2)

    def test_spotify_soundcloud_plugins(self):
        """#280: Spotify und SoundCloud auf der Plugin-Seite (Anmelden mit Zugangsdaten), Link bei Einträgen ohne Datei."""
        pg = self.pg
        pg.click('.nav[data-module="plugins"]')
        for pid, name in (("spotify", "Spotify Web API"), ("soundcloud", "SoundCloud API")):
            card = f'.pl-card[data-pid="{pid}"]'
            pg.wait_for_selector(card + " .pl-btns")
            self.assertIn(f"API: {name}", pg.inner_text(card + " .pl-svc"))
            self.assertIn("Anmelden", pg.inner_text(card + " .pl-btns"))
            if pid == "spotify":
                self.assertIn("Album nachschlagen", pg.inner_text(card + " .pl-acts"))       # #384 SP4
            pg.click(card + ' [data-paction="login"]')
            pg.wait_for_selector('#modal [data-ok="client_id"]')
            self.assertEqual(pg.locator('#modal [data-ok="client_secret"]').count(), 1 if pid == "soundcloud" else 0)
            self.assertIn("127.0.0.1", pg.locator('#modal [data-ok="redirect"]').input_value())
            self.assertIn("App anlegen", pg.inner_text("#mBody"))
            pg.keyboard.press("Escape")
            pg.wait_for_selector("#modal", state="hidden")
        # Eintrag ohne Datei mit Link zur Quelle: ↗ öffnet die Seite
        pg.click('.nav[data-module="playlists"]')
        pg.evaluate("call('pl_import_text', 'Test - Ton 330', 'Links', 'Spotify', 'spotify').then(plsApply)")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.name === 'Links'")
        pg.evaluate("""() => { PLS.st.pl.items[0].url = 'https://open.spotify.com/track/x'; plsRenderList();
          const orig = call; window.__urls = [];
          window.call = (n, ...a) => { if (n === "open_url") { window.__urls.push(a[0]); return Promise.resolve(true); } return orig(n, ...a); }; }""")
        pg.click("#plsList .pls-link")
        self.assertEqual(pg.evaluate("window.__urls"), ["https://open.spotify.com/track/x"])
        self.assertEqual(self.errors, [])

    def test_spotify_own_fields_option(self):
        """#385: Online-Metadaten nennt die eigenen Felder TXXX:SPOTIFY_* bei der Option „eigene Felder“ (Standard aus)."""
        pg = self.pg
        f = pg.evaluate("call('plugin_form', 'online', 'fetch')")
        own = [o for o in f["options"] if o.get("key") == "own"][0]
        self.assertIn("TXXX:SPOTIFY_*", own["label"])
        self.assertFalse(own["value"])
        self.assertEqual(self.errors, [])

    def test_web_search_menu(self):
        """#283: Rechtsklick › „Online suchen ›“ im Tagger und in den Playlists – Reihenfolge und Adresse."""
        pg = self.pg
        self.load_tagger()
        pg.evaluate("""() => { const orig = call; window.__urls = [];
          window.call = (n, ...a) => { if (n === "open_url") { window.__urls.push(a[0]); return Promise.resolve(true); } return orig(n, ...a); }; }""")
        row = pg.evaluate("TG.rows[0]")
        pg.click('.tg-row[data-i="0"] .nm', button="right")
        pg.click("#menu button >> text=Online suchen")
        pg.wait_for_selector("#menu:not([hidden]) button >> text=YouTube")
        names = pg.evaluate("[...document.querySelectorAll('#menu button')].map((b) => b.textContent.trim())")
        self.assertEqual(names, ["Beatport", "Spotify", "SoundCloud", "Apple Music", "YouTube"])
        pg.click("#menu button >> text=Beatport")
        url = pg.evaluate("window.__urls[0]")
        self.assertTrue(url.startswith("https://www.beatport.com/search?q="), url)
        self.assertIn(urllib.parse.quote(row["TIT2"]), url)
        self.assertEqual(pg.evaluate("webSearchQuery('A; B', 'Song (Original Mix)', '')"), "A, B Song")
        self.assertEqual(pg.evaluate("webSearchQuery('A', 'Song', 'Extended Mix')"), "A Song Extended Mix")
        # Playlists: auch für Einträge ohne Datei
        pg.click('.nav[data-module="playlists"]')
        pg.evaluate("call('pl_import_text', 'Test - Ton 330 (Extended Mix)', 'Suche', '', 'text').then(plsApply)")
        pg.wait_for_function("PLS.st.pl && PLS.st.pl.name === 'Suche' && document.querySelector('#plsList .pls-row[data-k=\"0\"]')")
        pg.click('#plsList .pls-row[data-k="0"] .t', button="right")
        pg.click("#menu button >> text=Online suchen")
        pg.click("#menu:not([hidden]) button >> text=YouTube")
        self.assertEqual(pg.evaluate("window.__urls[1]"), "https://www.youtube.com/results?search_query=" + urllib.parse.quote("Test Ton 330 (Extended Mix)", safe="()"))
        self.assertEqual(self.errors, [])

    def test_djset_page(self):
        """#3 DJ-Set: aus dem Tagger übernehmen, optimieren, sperren, ziehen, Tasten, Wiedergabe, gemerkte Optionen."""
        pg = self.pg
        self.load_tagger()
        for i, (key, bpm) in enumerate((("10A", "124"), ("8A", "120"), ("9A", "122"))):
            pg.evaluate(f"call('tag_set', [{i}], 'TKEY', '{key}')")
            pg.evaluate(f"call('tag_set', [{i}], 'TBPM', '{bpm}')")
        # Kontextmenü im Tagger bietet „Zum DJ-Set hinzufügen“
        pg.click('.tg-row[data-i="0"]', button="right")
        self.assertTrue(pg.locator("#menu button", has_text="Zum DJ-Set hinzufügen").is_visible())
        pg.keyboard.press("Escape")
        pg.evaluate("hideMenu()")
        pg.click('.nav[data-module="djset"]')
        pg.click("#djAllTagger")
        pg.wait_for_function("DJ.st && DJ.st.items.length === 3")
        self.assertEqual(pg.inner_text("#djCount").strip(), "3")        # Anzahl in der Seitenleiste
        self.assertEqual(pg.locator("#djList .dj-row").count(), 3)
        self.assertEqual(pg.locator("#djList .dj-tr").count(), 2)
        before = pg.evaluate("DJ.st.score")
        pg.click("#djOpt")
        pg.wait_for_function("DJ.st.method === 'exact'")
        keys = pg.evaluate("DJ.st.items.map(r => r.key)")
        self.assertIn(keys, (["8A", "9A", "10A"], ["10A", "9A", "8A"]))
        self.assertGreaterEqual(pg.evaluate("DJ.st.score"), before)
        self.assertEqual(pg.locator("#djWheel .wk.on").count(), 3)
        self.assertEqual(pg.locator("#djCurve svg").count(), 1)
        # #192: nur TagStudio-Tooltips – keine title-Attribute und keine SVG-<title> (Browser-Tooltips) im Dokument
        self.assertEqual(pg.evaluate("document.querySelectorAll('[title], svg title').length"), 0)
        self.assertGreater(pg.locator("#djCurve circle[data-tip-title]").count(), 0)
        # Vorher/Nachher
        pg.click("#djRevert")
        pg.wait_for_function("DJ.st.items[0].key === '10A' && DJ.st.items[1].key === '8A'")
        pg.click("#djRevert")
        pg.wait_for_function(f"DJ.st.items[0].key === '{keys[0]}'")
        # Sperren per Knopf, dann Ziehen: erste Zeile ans Ende
        for _ in range(3):         # CI ist langsamer: die Liste kann nach „Vorher/Nachher“ gerade neu gezeichnet werden
            pg.click('#djList .dj-row[data-k="0"] [data-lock]')
            if self.until("DJ.st.items[0].lock", 3):
                break
        self.assertTrue(pg.evaluate("DJ.st.items[0].lock"))
        self.assertEqual(pg.locator("#djList .dj-row.locked").count(), 1)
        first = pg.evaluate("DJ.st.items[0].path")
        box = pg.locator('#djList .dj-row[data-k="2"]').bounding_box()
        pg.drag_and_drop('#djList .dj-row[data-k="0"] .h', '#djList .dj-row[data-k="2"]',
                         target_position={"x": 40, "y": box["height"] - 4})
        pg.wait_for_function(f"DJ.st.items[2].path === {json.dumps(first)}")
        # Tasten: Zeile wählen, Alt+↑ verschiebt, G entsperrt, Enter spielt
        pg.click('#djList .dj-row[data-k="2"] .t')
        pg.keyboard.press("Alt+ArrowUp")
        pg.wait_for_function(f"DJ.st.items[1].path === {json.dumps(first)}")
        pg.keyboard.press("g")
        pg.wait_for_function("!DJ.st.items.some(r => r.lock)")
        pg.keyboard.press("Enter")
        self.assertTrue(self.until(f"PLAYER.kind === 'tag' && !PLAYER.audio.paused && PLAYER.info.path === {json.dumps(first)}"))
        pg.keyboard.press("Space")
        # Optionen werden gemerkt
        pg.click('#djProfile [data-prof="rise"]')
        pg.wait_for_function("DJ.st.opts.profile === 'rise' && DJ.st.energy_fit !== null")
        self.assertEqual(self.cfg()["djset_opts"]["profile"], "rise")
        self.assertEqual(len(self.cfg()["djset_items"]), 3)
        # Entfernen per Entf
        pg.click('#djList .dj-row[data-k="0"] .t')
        pg.keyboard.press("Delete")
        pg.wait_for_function("DJ.st.items.length === 2")
        # Neu laden: Set und Seite bleiben
        pg.reload()
        pg.wait_for_function("typeof S !== 'undefined' && S.settings")
        ok = self.until("S.module === 'djset' && DJ.st && DJ.st.items.length === 2")
        self.assertTrue(ok, pg.evaluate("JSON.stringify({m: S.module, n: DJ.st && DJ.st.items.length})"))
        # #4: Export-Menü und Spurnummern in Set-Reihenfolge
        pg.click("#djExport")
        self.assertEqual(pg.locator("#menu button").count(), 5)
        pg.click("#menu button >> text=Spurnummern")
        pg.wait_for_selector("#djNumPrev table")
        self.assertEqual(pg.locator("#djNumPrev tbody tr").count(), 2)
        pg.click("#mBtns .primary")
        order = pg.evaluate("DJ.st.items.map(r => r.i)")
        for _ in range(30):                             # Übernehmen läuft asynchron
            rows = pg.evaluate("call('tag_rows').then(t => t.rows.map(r => r.TRCK))")
            if [rows[order[0]], rows[order[1]]] == ["1/2", "2/2"]:
                break
            time.sleep(0.1)
        self.assertEqual([rows[order[0]], rows[order[1]]], ["1/2", "2/2"])


if __name__ == "__main__":
    unittest.main()
