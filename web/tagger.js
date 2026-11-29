/* TagStudioSX – Tagger: Dateien eines Ordners auflisten, einzeln oder gemeinsam bearbeiten,
   Tags aus Dateinamen, Umbenennen, Spurnummern, Cover. Nutzt Funktionen aus app.js / modules.js. */
"use strict";

const TG = { settings: null, loaded: false, rows: [], order: [], sel: new Set(), anchor: null,
  sort: { col: "name", dir: 1 }, sorts: [{ col: "name", dir: 1 }], detail: null, editing: false, dblDown: -1e9, dblRow: null,
  view: [], open: new Set(), flat: false };     // view: angezeigte Zeilen inkl. aufgeklappter Stems (#31)
// #148/#152/#154: Spalten der Dateiliste – Reihenfolge und Auswahl in LAYOUT.tg_cols, Zusatzfelder als „fld:SCHLÜSSEL“
const TG_DEFAULT_COLS = ["name", "TIT2", "TPE1", "TALB", "TRCK", "TDRC", "TCON", "TBPM", "camelot"];
const TG_COLDEF = {
  name: { l: "Datei", fit: "var(--tg-name,minmax(130px,1.5fr))", px: 260 },
  TIT2: { l: "Titel", fit: "minmax(80px,1fr)", px: 200 }, TPE1: { l: "Künstler", fit: "minmax(80px,1fr)", px: 180 },
  TALB: { l: "Album", fit: "minmax(80px,1fr)", px: 180 }, TRCK: { l: "Spur", fit: "52px", px: 56 },
  TDRC: { l: "Jahr", fit: "48px", px: 56 }, TCON: { l: "Genre", fit: "minmax(64px,.8fr)", px: 140 },
  TBPM: { l: "BPM", fit: "50px", px: 56, num: true }, camelot: { l: "Tonart", fit: "64px", px: 68 },
  TPE2: { l: "Album-Künstler", fit: "minmax(80px,1fr)", px: 180 }, TPOS: { l: "Disk", fit: "44px", px: 52 },
  TCOM: { l: "Komponist", fit: "minmax(80px,1fr)", px: 160 }, "COMM:": { l: "Kommentar", fit: "minmax(80px,1fr)", px: 220 },
  len: { l: "Länge", fit: "56px", px: 60, num: true }, kbps: { l: "kbit/s", fit: "56px", px: 60, num: true },
  rating: { l: "Bewertung", fit: "86px", px: 90 }, ver: { l: "ID3", fit: "44px", px: 48 },
  grid: { l: "Beatgrid", fit: "92px", px: 100 },                                            // #191
  fmt: { l: "Format", fit: "84px", px: 110 },                                               // #262
};
const TG_BASE_EXTRA = ["TPE2", "TPOS", "TCOM", "COMM:", "len", "kbps", "rating", "ver", "fmt", "grid"];
function tgCols() {
  const c = (LAYOUT.tg_cols || []).filter((id) => TG_COLDEF[id] || id.startsWith("fld:"));
  return c.length ? c : TG_DEFAULT_COLS;
}
function tgColDef(id) {
  if (TG_COLDEF[id]) return TG_COLDEF[id];
  const key = id.slice(4), ex = ((TG.settings && TG.settings.extra_cols) || []).find(([k]) => k === key);
  return { l: ex ? ex[1] : key.replace(/^TXXX:/, ""), fit: "minmax(80px,1fr)", px: 160, key };
}
/** #184/#185: ISO-Zeitstempel kurz anzeigen (16.10.2026 01:55); Sortierung bleibt über den ISO-Text korrekt */
function tsTime(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(String(iso || ""));
  return m ? `${m[3]}.${m[2]}.${m[1]}${m[4] ? ` ${m[4]}:${m[5]}` : ""}` : String(iso || "");
}
const tgMmss = (s) => (s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "");
const TG_ROW = 40;

// ---------------------------------------------------------------------- Anzeigen / Laden
/** Einstellungen holen und Oberfläche vorbereiten – einmal, auch wenn mehrere Stellen gleichzeitig fragen. */
function tgInitOnce() {
  if (!TG.initP) TG.initP = (async () => {
    TG.settings = await call("tagger_settings");
    $("#histTg").innerHTML = TG.settings.hist.map((h) => `<option value="${esc(h)}"></option>`).join("");
    $("#tgPath").value = TG.settings.default || TG.settings.hist[0] || "";      // #84: Standardordner
    tgLibSelect();
    if (typeof homeSync === "function") homeSync();
    $("#tgRec").checked = !!TG.settings.recursive;
    const td = TG.settings.defaults || {};                                    // #86: Vorgaben beim Start
    tgSetSorts(tgDefaultSorts(td));
    if (td.src_filter) TG.srcSel = new Set([td.src_filter]);           // #198: Vorgabe = eine Herkunft
    renderTgHead();
    renderTgEditor();
  })();
  return TG.initP;
}

/** #127: beim App-Start (egal welche Seite) den Tagger laden – zuletzt geladener Ordner samt Zustand,
    Standardordner oder nichts (Einstellungen › Tagger). */
function taggerAutoStart() {
  if (!TG.autoP) { TG.autoStarted = true; TG.autoP = tgAutoStartRun(); }
  return TG.autoP;                              // gemeinsames Versprechen – Fortsetzen (#126) wartet darauf
}
async function tgAutoStartRun() {
  await tgInitOnce();
  if (TG.loaded) return;
  const start = TG.settings.start, st = TG.settings.state || {};
  // Seite neu geladen, Sitzung läuft noch (Browser-Modus): vorhandene Liste übernehmen statt neu einlesen
  const cur = await call("tag_rows");
  if (cur.rows && cur.rows.length) {
    TG.restore = st.root && cur.root === st.root ? st : null;
    await tgAdopt(cur, cur.root, !!st.recursive);
    return;
  }
  if (start === "last" && st.root) {
    if (!st.exists) { status(`Zuletzt geladener Tagger-Ordner nicht gefunden: ${st.root}`, "warn"); return; }
    $("#tgPath").value = st.root; $("#tgRec").checked = !!st.recursive;
    TG.restore = st;
    await tgLoadBackground();
  } else if (start === "default" && $("#tgPath").value) {
    await tgLoadBackground();
  }
}

/** #137: Ordner beim Start ohne Fortschrittsfenster einlesen – die App ist sofort bedienbar, Fortschritt in der
    Liste und in der Fusszeile. Andere Vorgänge warten (BG in app.js); „Einlesen“ von Hand bricht es ab. */
async function tgLoadBackground() {
  const path = $("#tgPath").value.trim(), rec = $("#tgRec").checked;
  if (typeof homeSync === "function") homeSync();
  await tgPreviewShow(path);                                   // #326: letzte Liste sofort, Einlesen im Hintergrund
  if (typeof startMark === "function") startMark("Tagger-Einlesen beginnt");
  const r = await callNow("start_tag_load", path, rec);
  if (!r.ok) { tgPreviewClear(); drawTgList(); status(r.error, "warn"); return; }
  let done;
  BG.kind = "tagload";
  BG.p = new Promise((res) => { done = res; });
  TG.bg = { text: "Tagger-Ordner wird eingelesen …" };
  drawTgList();
  let res = null;
  try {
    for (;;) {
      const t = await callNow("task_status");
      const txt = t.total ? `Tagger-Ordner wird eingelesen … ${fmtN(t.i)} von ${fmtN(t.total)}` : (t.text || "Tagger-Ordner wird eingelesen …");
      if (TG.bg) { TG.bg.text = txt; const el = $("#tgBgText"); if (el) el.textContent = txt; }
      status(txt);
      if (t.done) {
        if (t.error) status("Einlesen fehlgeschlagen: " + t.error, "warn"); else res = t.result;
        break;
      }
      await new Promise((ok) => setTimeout(ok, 150));
    }
  } finally {
    TG.bg = null;
    BG.p = null; BG.kind = "";
    done();
  }
  if (!res) { tgPreviewClear(); drawTgList(); return; }
  if (res.cancelled) { tgPreviewClear(); status("Einlesen abgebrochen.", "warn"); drawTgList(); return; }
  await tgAfterLoad(res, path, rec);
  if (typeof startMark === "function") startMark(`Tagger-Liste angezeigt (${TG.rows.length} Titel)`);
}

// ---------------------------------------------------------------------- #326: letzte Liste sofort zeigen
/** Beim Start die zuletzt angezeigten Zeilen zeigen (nur ansehen), bis das Einlesen fertig ist */
async function tgPreviewShow(path) {
  if (TG.loaded || !path) return;
  let p;
  try { p = await callNow("tag_rows_preview", path); } catch (e) { return; }
  if (TG.loaded || !p || !p.rows || !p.rows.length) return;
  TG.preview = { rows: p.rows };
  TG.rows = p.rows; TG.flat = !!p.stems_flat; TG.open = new Set();
  TG.sel = new Set([0]); TG.anchor = 0;
  const sc = $("#tgScroll");
  sc.inert = true; sc.classList.add("tg-preview");
  $("#tgPrevNote").hidden = false;
  if (TG.restore) tgStateApply(TG.restore); else { tgApplyOrder(); drawTgList(); }
  if (typeof startMark === "function") startMark(`Tagger-Liste aus dem Zwischenspeicher angezeigt (${p.rows.length} Titel)`);
  // Details des markierten Titels (meist der im Player) gleich aus der Datei – nur ansehen, bis die Liste da ist
  const one = TG.sel.size === 1 ? TG.rows[[...TG.sel][0]] : null;
  if (one && p.root) {
    $("#tgEdit").inert = true; $("#tgEdit").classList.add("tg-preview");
    try {
      const d = await callNow("tag_detail_file", p.root, one.rel);
      if (TG.preview && d && d.count === 1) { TG.detail = d; if (d.meta) { S.meta = d.meta; renderMeta(); } renderTgEditor(); }
    } catch (e) { /* egal – Details kommen mit der Liste */ }
  }
}
/** Vorschau beenden – liefert die Zeilen der Vorschau (für den Vergleich mit der eingelesenen Liste) */
function tgPreviewClear() {
  const prev = TG.preview;
  if (!prev) return null;
  TG.preview = null;
  const sc = $("#tgScroll");
  sc.inert = false; sc.classList.remove("tg-preview");
  $("#tgEdit").inert = false; $("#tgEdit").classList.remove("tg-preview");
  $("#tgPrevNote").hidden = true;
  if (!TG.loaded) { TG.rows = []; TG.sel = new Set(); TG.view = []; }
  return prev.rows;
}
/** Unterschiede Vorschau → eingelesene Liste: „x neu, y entfernt, z geändert“ (leer, wenn alles gleich) */
function tgPreviewDiff(before, after) {
  const proj = (r) => JSON.stringify({ ...r, i: 0, parent: undefined, stems: r.stems ? r.stems.map((s) => s.name) : undefined });
  const a = new Map(before.map((r) => [r.rel, proj(r)])), b = new Map(after.map((r) => [r.rel, proj(r)]));
  let neu = 0, weg = 0, anders = 0;
  for (const [k, v] of b) { if (!a.has(k)) neu++; else if (a.get(k) !== v) anders++; }
  for (const k of a.keys()) if (!b.has(k)) weg++;
  return neu || weg || anders ? `Liste aktualisiert: ${fmtN(neu)} neu, ${fmtN(weg)} entfernt, ${fmtN(anders)} geändert.` : "";
}

async function taggerShow() {
  await tgInitOnce();
  if (!TG.autoStarted) await taggerAutoStart();
  if (!TG.loaded) drawTgList();
  else await taggerRefresh();
  $("#tgTable").focus();
}

// ---------------------------------------------------------------------- Zustand merken (#127)
let tgStateTimer = 0;
function tgStateSave() {
  if (!TG.loaded || TG.restore) return;
  if (tgStateTimer) return;              // läuft schon – nicht verschieben (die Liste wird beim Abspielen laufend neu gezeichnet)
  tgStateTimer = setTimeout(() => {
    tgStateTimer = 0;
    const rel = (i) => (TG.rows[i] ? TG.rows[i].rel : null);
    call("tag_state_save", {
      root: TG.root || "", recursive: !!TG.recursive,
      sel: [...TG.sel].map(rel).filter(Boolean), anchor: rel(TG.anchor) || "",
      sort: TG.sort, sorts: TG.sorts, query: $("#tgQuery").value || "", open: [...TG.open].map(rel).filter(Boolean),
      scroll: Math.round($("#tgScroll").scrollTop),
    }).catch(() => {});
  }, 700);
}

/** Ausstehendes Speichern sofort ausführen (beim Schliessen der App) */
function tgStateFlush() {
  if (!tgStateTimer) return;
  clearTimeout(tgStateTimer); tgStateTimer = 0;
  const rel = (i) => (TG.rows[i] ? TG.rows[i].rel : null);
  return call("tag_state_save", {
    root: TG.root || "", recursive: !!TG.recursive,
    sel: [...TG.sel].map(rel).filter(Boolean), anchor: rel(TG.anchor) || "",
    sort: TG.sort, sorts: TG.sorts, query: $("#tgQuery").value || "", open: [...TG.open].map(rel).filter(Boolean),
    scroll: Math.round($("#tgScroll").scrollTop),
  }).catch(() => {});
}

/** Gemerkten Zustand auf die frisch geladene Liste anwenden (Pfade → Indizes) */
function tgStateApply(st) {
  const idx = new Map(TG.rows.map((r) => [r.rel, r.i]));
  if (st.sorts && st.sorts.length) tgSetSorts(st.sorts);
  else if (st.sort && st.sort.col) tgSetSorts([st.sort]);
  $("#tgQuery").value = st.query || "";
  TG.open = new Set((st.open || []).map((p) => idx.get(p)).filter((i) => i !== undefined));
  const sel = (st.sel || []).map((p) => idx.get(p)).filter((i) => i !== undefined);
  if (sel.length) TG.sel = new Set(sel);
  const a = idx.get(st.anchor);
  TG.anchor = a !== undefined ? a : sel.length ? sel[0] : TG.anchor;
  renderTgHead();
  tgApplyOrder();
  requestAnimationFrame(() => { $("#tgScroll").scrollTop = st.scroll || 0; drawTgList(); });
}

async function taggerLoad() {
  if (BG.p && BG.kind === "tagload") {        // #137: Einlesen beim Start läuft noch → abbrechen, neu einlesen
    TG.restore = null;
    await callNow("cancel_task").catch(() => {});
    await BG.p.catch(() => {});
  }
  if (!(await confirmDiscard())) return;
  const path = $("#tgPath").value.trim();
  if (typeof homeSync === "function") homeSync();
  const res = await runTask(call("start_tag_load", path, $("#tgRec").checked), "Dateien einlesen");
  if (!res) return;
  if (res.cancelled) { status("Einlesen abgebrochen.", "warn"); return; }
  await tgAfterLoad(res, path, $("#tgRec").checked);
}

/** #311: Auswahl „Bibliothek ▾“ – nur mit mehr als einer aktiven Bibliothek; „Alle aktiven“ lädt alle zusammen (O2) */
function tgLibSelect() {
  const sel = $("#tgLib"); if (!sel) return;
  const libs = (TG.settings.libraries || []).filter((l) => l.active);
  sel.hidden = libs.length < 2;
  sel.innerHTML = `<option value="">Bibliothek ▾</option>${libs.map((l) => `<option value="${esc(l.path)}" translate="no">${esc(l.name)}${l.main ? " ★" : ""}</option>`).join("")}<option value="${esc(TG.settings.all_libs)}">Alle aktiven</option>`;
}

async function tgAfterLoad(res, path, rec) {
  // #275: nur die Titel einer Playlist geladen? (merken, welcher Ordner vorher da war)
  const prev = TG.loaded && !TG.list ? { prev: TG.root, prevRec: TG.recursive } : (TG.list ? { prev: TG.list.prev, prevRec: TG.list.prevRec } : {});
  TG.list = res.label && !path ? { label: res.label, n: res.files, ...prev } : null;
  TG.settings = await call("tagger_settings");
  tgLibSelect();
  $("#histTg").innerHTML = TG.settings.hist.map((h) => `<option value="${esc(h)}"></option>`).join("");
  if (typeof plForget === "function") plForget("tag");     // Indizes gelten nur für die vorige Liste
  await tgAdopt(await call("tag_rows"), path, rec);
  if (S.pairs.length) await refreshAll();  // gemeinsames Register: Vergleich frisch halten
  status(`${fmtN(res.files)} Datei(en) im Tagger${res.stems ? ` · ${fmtN(res.stems)} mit Stems (▸ aufklappen)` : ""}.`, res.files ? "ok" : "warn");
  if (TG.prevDiff) { status(TG.prevDiff, "ok"); TG.prevDiff = ""; }        // #326: Änderungen gegenüber der letzten Liste
  if (typeof verifyWatch === "function") verifyWatch(res, `${fmtN(res.files)} Datei(en) im Tagger`);
  if (res.skipped && res.skipped.length) status(`Übersprungen: ${res.skipped.join(", ")}`, "warn");     // #311
  if (res.cloud && res.cloud.online) status(`${fmtN(res.cloud.online)} Titel liegen nur in der Cloud (${res.cloud.provider}) und wurden nicht eingelesen – herunterladen lassen oder in Einstellungen › Cloud einschalten.`, "warn");   // #315
  if (res.cloud && res.cloud.conflicts.length) await info(`${fmtN(res.cloud.conflicts.length)} Konfliktkopie(n) von ${res.cloud.provider}`, `Der Sync-Client hat diese Dateien als Konflikt doppelt angelegt – bitte prüfen, welche gilt:\n\n${res.cloud.conflicts.slice(0, 30).join("\n")}`);
  if (res.errors.length) await info(`${res.errors.length} Datei(en) nicht lesbar`, res.errors.slice(0, 30).join("\n"));
  if (typeof snDetect === "function" && path !== TG.settings.all_libs) snDetect(path);       // #60: mitgegebenen Snapshot-Speicher anbieten
}

/** Geladene Liste übernehmen (nach Einlesen oder beim Neuladen der Seite) und gemerkten Zustand anwenden (#127) */
async function tgAdopt(tr, path, recursive) {
  const before = tgPreviewClear();                                          // #326
  TG.prevDiff = before ? tgPreviewDiff(before, tr.rows) : "";
  TG.loaded = true;
  TG.rows = tr.rows; TG.flat = !!tr.stems_flat; TG.open = new Set();
  TG.root = tr.root || path; TG.recursive = !!recursive;
  if (tr.root) $("#tgPath").value = tr.root;
  TG.sel = new Set(TG.rows.length ? [0] : []);
  TG.anchor = TG.rows.length ? 0 : null;
  const restore = TG.restore;
  if (restore) tgStateApply(restore); else tgApplyOrder();
  TG.restore = null;
  tgStateSave();
  await tgLoadDetail();
  if (typeof djAfterTaggerLoad === "function") djAfterTaggerLoad();     // DJ-Set: Titel sind jetzt geladen
  if (typeof pqAfterTaggerLoad === "function") pqAfterTaggerLoad();
  if (TG.fieldFilter) { const ff = TG.fieldFilter; tgSetFieldFilter(ff.key, ff.mode, ff.label); }   // #158: Indizes neu
  if (TG.plFilter) tgSetPlFilter(TG.plFilter.id);                          // #268: Indizes neu
  tgVersLoad();                                                            // #450
  if (typeof plsAfterTaggerLoad === "function") plsAfterTaggerLoad();
  TG.moodSuggest = null;                                                    // #12: Vorschläge neu sammeln     // #138 Warteschlange
}

/** Nach Änderungen anderswo (Vergleich, Undo, Speichern …) */
async function taggerRefresh() {
  if (!TG.loaded) return;
  const tr = await call("tag_rows");
  TG.rows = tr.rows; TG.flat = !!tr.stems_flat;
  TG.sel = new Set([...TG.sel].filter((i) => i < TG.rows.length));
  tgApplyOrder();
  await tgLoadDetail();
  tgVersLoad();                                                            // #450: Künstler/Titel können sich geändert haben
}

async function tgLoadDetail() {
  // schnelles Blättern: nur die Antwort zur letzten Markierung anzeigen (ältere können später eintreffen)
  const seq = TG.detSeq = (TG.detSeq || 0) + 1;
  const d = await call("tag_detail", tgSelected());
  if (seq !== TG.detSeq) return;
  taggerApplyDetail(d);
}

function tgSelected() { return TG.order.filter((i) => TG.sel.has(i)); }  // in Anzeige-Reihenfolge

/** Antwort der Tagger-Befehle anwenden */
function taggerApplyDetail(d) {
  if (!d) return;
  if (d.ask) return d;
  for (const r of d.rows || []) TG.rows[r.i] = r;
  TG.detail = d;
  if (d.meta) { S.meta = d.meta; renderMeta(); }
  drawTgList();
  if (!TG.editing) renderTgEditor();
  if (d.message) status(d.message, "info");
  if (d.errors && d.errors.length) info("Fehler", d.errors.join("\n"));
  return d;
}

// ---------------------------------------------------------------------- Liste
function trackNum(v) { const m = String(v || "").match(/^\s*(\d+)/); return m ? +m[1] : Infinity; }

function tgApplyOrder() {
  const q = ($("#tgQuery").value || "").trim().toLowerCase();
  let idx = TG.rows.filter((r) => r.parent === undefined).map((r) => r.i);   // Stems hängen unter dem Original
  const bpmNum = (v) => { const n = parseFloat(String(v || "").replace(",", ".")); return isFinite(n) ? n : Infinity; };
  const { text, nums } = tgParseQuery(q);                                    // #11: Zahlenfilter wie energy>=70
  const ff = TG.fieldFilter;                                                 // #158: Feld vorhanden / fehlt
  if (ff) idx = idx.filter((i) => ff.has.has(i) === (ff.mode === "has"));
  const pf = TG.plFilter;                                                    // #268: nur Titel einer Playlist
  if (pf) idx = idx.filter((i) => pf.has.has(i));
  if (text) idx = idx.filter((i) => { const r = TG.rows[i]; return [r.rel, r.TIT2, r.TPE1, r.TALB, r.TCON, r.TPE2].some((v) => (v || "").toLowerCase().includes(text)); });
  const ct = Object.entries(TG.colQ || {}).map(([k, v]) => [k, tgColTest(k, v)]).filter(([, f]) => f);   // #202
  if (ct.length) idx = idx.filter((i) => { const r = TG.rows[i]; return ct.every(([k, f]) => f(tgCellValue(r, k))); });
  if (nums.length) idx = idx.filter((i) => { const r = TG.rows[i];
    return nums.every((f) => { const v = f.field === "bpm" ? bpmNum(r.TBPM) : r.feat ? r.feat[f.field] : null;
      return v !== null && v !== undefined && v !== Infinity && f.test(v); }); });
  const key = (r, col) => (col === "name" ? r.rel : col === "camelot" ? keySortValue(r.camelot) : col === "TRCK" ? (r.TPOS ? trackNum(r.TPOS) : 0) * 10000 + trackNum(r.TRCK)
    : col === "TBPM" ? bpmNum(r.TBPM) : col.startsWith("f:") ? (r.feat && r.feat[col.slice(2)] !== null && r.feat[col.slice(2)] !== undefined ? r.feat[col.slice(2)] : Infinity)
    : col === "len" ? (r.len || Infinity) : col === "kbps" ? (r.kbps || Infinity) : col === "rating" ? (r.rating ? -r.rating : Infinity)
    : col === "ver" ? (r.version || Infinity) : col === "grid" ? (typeof tgGridOrder === "function" ? tgGridOrder(r) : Infinity) : tgIsDateCol(col) ? (tgTs(r.x && r.x[col.slice(4)]) ?? "") : col.startsWith("fld:") ? ((r.x && r.x[col.slice(4)]) || "") : (r[col] || ""));
  const cmp1 = (a, b, { col, dir }) => {                   // #153: bis zu drei Sortierstufen
    const x = key(TG.rows[a], col), y = key(TG.rows[b], col);
    const ex = x === "" || x === Infinity || x === 999, ey = y === "" || y === Infinity || y === 999;
    if (ex !== ey) return ex ? 1 : -1;                     // leere Werte immer ans Ende, auch absteigend
    if (ex) return 0;
    const c = typeof x === "number" ? x - y : String(x).localeCompare(String(y), "de", { numeric: true, sensitivity: "base" });
    return c * (col === "rating" ? 1 : dir) * (col === "rating" ? dir : 1);
  };
  idx.sort((a, b) => { for (const s of TG.sorts) { const c = cmp1(a, b, s); if (c) return c; } return a - b; });
  const view = [];
  for (const i of idx) {
    view.push({ i });
    const st = TG.rows[i].stems;
    if (st && TG.open.has(i)) st.forEach((x) => view.push(x.i !== null && x.i !== undefined ? { i: x.i, child: i } : { stem: x, child: i }));
  }
  TG.view = view;
  TG.order = view.filter((v) => v.i !== undefined).map((v) => v.i);
  const total = TG.rows.filter((r) => r.parent === undefined).length, nStem = TG.rows.filter((r) => r.stems).length;
  $("#tgCount").textContent = TG.rows.length ? (idx.length === total ? `${fmtN(idx.length)} Dateien` : `${fmtN(idx.length)} von ${fmtN(total)}`) + (TG.sel.size > 1 ? ` · ${TG.sel.size} markiert` : "") : "";
  $("#tgStemBtns").hidden = !nStem;
  const anyOpen = TG.rows.some((r) => r.stems && TG.open.has(r.i));             // #276: ein Umschalt-Knopf
  const sb = $("#tgStemToggle");
  $(".tb-t", sb).textContent = anyOpen ? "Stems ▾" : "Stems ▸";
  sb.title = anyOpen ? "Alle Stems zuklappen" : "Alle Stems aufklappen";
  sb.setAttribute("aria-pressed", String(anyOpen));
  sb.classList.toggle("on", anyOpen);                                         // #277: blau wie „Cover“
  tgFilterResetSync();
  $("#tgInner").style.height = view.length * TG_ROW + "px";
  drawTgList();
  tgStateSave();                                                      // #127
}

// ---------------------------------------------------------------------- Audio-Merkmale als Spalten und Filter (#11)
function tgFeatCols() {
  const list = (TG.settings && TG.settings.features) || [];
  const want = new Set(LAYOUT.tg_feat_cols || []);
  return list.filter(([n]) => want.has(n));
}

const TG_FEAT_ALIAS = { energie: "ENERGY", tanz: "DANCEABILITY", dance: "DANCEABILITY", froh: "HAPPINESS", happy: "HAPPINESS",
  stimmung: "VALENCE", valenz: "VALENCE", akustik: "ACOUSTICNESS", acoustic: "ACOUSTICNESS", instrument: "INSTRUMENTALNESS",
  live: "LIVENESS", sprache: "SPEECHINESS", speech: "SPEECHINESS", hell: "BRIGHTNESS", bright: "BRIGHTNESS",
  aggress: "AGGRESSIVENESS", tempo: "bpm" };

/** Suchtext in Text und Zahlenfilter zerlegen: „energy>=70 bpm:120-128 house“ → {text: "house", nums: [...]} */
// ---------------------------------------------------------------------- #158 Filter nach Feld (aus der Hilfe)
async function tgSetFieldFilter(key, mode = "has", label = "") {
  if (!key) { TG.fieldFilter = null; tgFieldFilterChip(); tgApplyOrder(); return; }
  const r = await call("tag_field_filter", key);
  TG.fieldFilter = { key, mode, label: label || r.label || key, has: new Set(r.has), n: r.has.length };
  tgFieldFilterChip();
  tgApplyOrder();
}

// ---------------------------------------------------------------------- #275 Filter zurücksetzen, Playlist geladen
function tgFilterActive() {
  return !!(($("#tgQuery").value || "").trim() || tgColFilterActive() || TG.fieldFilter || TG.plFilter);
}

function tgFilterResetSync() {
  const b = $("#tgFilterReset"); if (b) b.hidden = !(tgFilterActive() || TG.list);
  const el = $("#tgListChip"); if (!el) return;
  el.hidden = !TG.list;
  el.innerHTML = TG.list ? `<span class="chip" title="Im Tagger sind nur die Titel dieser Playlist geladen – kein Filter">Nur Playlist geladen: <b translate="no">${esc(TG.list.label)}</b> <span>(${fmtN(TG.list.n)} Titel)</span></span>
    <button class="ghost sm" data-tglist title="${esc(TG.list.prev ? `Wieder laden: ${TG.list.prev}` : "Gemeinsamen Ordner der Titel laden")}">Ganzen Ordner laden</button>` : "";
}

/** Den Ordner wieder laden, der vor „Playlist im Tagger öffnen“ geladen war */
async function tgLoadFolderAgain() {
  const l = TG.list; if (!l) return;
  $("#tgPath").value = l.prev || TG.root || "";
  $("#tgRec").checked = l.prev ? !!l.prevRec : $("#tgRec").checked;
  await taggerLoad();
}

async function tgResetFilters() {
  $("#tgQuery").value = "";
  TG.colQ = {};
  TG.fieldFilter = null; tgFieldFilterChip();
  TG.plFilter = null; tgPlFilterChip();
  renderTgHead();
  tgApplyOrder();
  if (TG.list) await tgLoadFolderAgain();
  else toast("Filter aufgehoben.");
}

// ---------------------------------------------------------------------- #268 Playlists im Tagger
async function tgSetPlFilter(id) {
  if (!id) { TG.plFilter = null; tgPlFilterChip(); tgApplyOrder(); return; }
  let r;
  try { r = await call("pl_tag_indices", id); } catch (e) { TG.plFilter = null; tgPlFilterChip(); tgApplyOrder(); return; }
  TG.plFilter = { id, name: r.name, has: new Set(r.indices), n: r.indices.length, count: r.count };
  tgPlFilterChip();
  tgApplyOrder();
}

function tgPlFilterChip() {
  const el = $("#tgPlFilter"), f = TG.plFilter;
  if (!el) return;
  el.hidden = !f;
  el.innerHTML = f ? `<span class="chip" title="Nur Titel aus dieser Playlist (${fmtN(f.n)} von ${fmtN(f.count)} geladen)">Playlist <b translate="no">${esc(f.name)}</b> · ${fmtN(f.n)}</span>
    <button class="x" data-plfx title="Playlist-Filter aufheben" aria-label="Playlist-Filter aufheben">✕</button>` : "";
}

async function tgPlFilterPick() {
  const p = await plsPick({ title: "Nur Titel aus einer Playlist zeigen", ok: "Filtern", allowNew: false });
  if (p && p.id) tgSetPlFilter(p.id);
}

async function tgPlOpenPick() {
  const p = await plsPick({ title: "Playlist im Tagger öffnen", ok: "Öffnen", allowNew: false });
  if (p && p.id) plsOpenTagger(p.id);
}

function tgPlaylistMenu(btn, idx) {
  const r = btn.getBoundingClientRect();
  showMenu(r.left, r.bottom + 6, [
    ...(typeof plsMenuItems === "function" ? plsMenuItems(idx) : []), "-",
    { label: "Playlist im Tagger öffnen …", run: tgPlOpenPick },
    { label: "Nur Titel aus einer Playlist zeigen …", run: tgPlFilterPick },
    ...(TG.plFilter ? [{ label: "Playlist-Filter aufheben", run: () => tgSetPlFilter(null) }] : []),
    { label: "Playlists verwalten", run: () => setModule("playlists") },
  ]);
}

function tgFieldFilterChip() {
  const el = $("#tgFieldFilter"), f = TG.fieldFilter;
  if (!el) return;
  el.hidden = !f;
  if (!f) { el.innerHTML = ""; return; }
  const total = TG.rows.filter((r) => r.parent === undefined).length;
  if (f.key === "@versions") {                                             // #450
    el.innerHTML = `<span class="chip" title="Gleicher Titel auch in einem anderen Format (ISRC bzw. Künstler, Titel und Länge)">Formate <b>${esc(f.label)}</b></span>
    <span class="seg sm"><button data-ffm="has" class="${f.mode === "has" ? "on" : ""}" title="Titel, die es auch in einem anderen Format gibt">mehrfach ${fmtN(f.n)}</button><button data-ffm="miss" class="${f.mode === "miss" ? "on" : ""}" title="Titel nur in einem Format">einfach ${fmtN(Math.max(0, total - f.n))}</button></span>
    <button class="x" data-ffx title="Filter aufheben" aria-label="Filter aufheben">✕</button>`;
    return;
  }
  el.innerHTML = `<span class="chip" title="${esc(f.key)}">Feld <b>${esc(f.label)}</b></span>
    <span class="seg sm"><button data-ffm="has" class="${f.mode === "has" ? "on" : ""}" title="Titel mit diesem Feld">vorhanden ${fmtN(f.n)}</button><button data-ffm="miss" class="${f.mode === "miss" ? "on" : ""}" title="Titel ohne dieses Feld – zum Vervollständigen">fehlt ${fmtN(Math.max(0, total - f.n))}</button></span>
    <button class="x" data-ffx title="Feld-Filter aufheben" aria-label="Feld-Filter aufheben">✕</button>`;
}

function tgParseQuery(q) {
  const names = ((TG.settings && TG.settings.features) || []).map(([n]) => n);
  const field = (w) => {
    w = w.toLowerCase();
    if (w === "bpm") return "bpm";
    const a = Object.keys(TG_FEAT_ALIAS).find((k) => w.startsWith(k) || (w.length >= 3 && k.startsWith(w)));
    if (a) return TG_FEAT_ALIAS[a];
    return names.find((n) => w.length >= 3 && n.toLowerCase().startsWith(w)) || null;
  };
  const norm = String(q || "").replace(/≥/g, ">=").replace(/≤/g, "<=").replace(/([a-zäöü])\s*(>=|<=|>|<|=|:)\s*(?=\d)/gi, "$1$2");
  const text = [], nums = [];
  for (const tok of norm.split(/\s+/).filter(Boolean)) {
    const m = tok.match(/^([a-zäöü]+)(>=|<=|>|<|=|:)(\d+(?:[.,]\d+)?)(?:-(\d+(?:[.,]\d+)?))?$/i);
    const f = m && field(m[1]);
    if (!f) { text.push(tok); continue; }
    const a = parseFloat(m[3].replace(",", ".")), b = m[4] !== undefined ? parseFloat(m[4].replace(",", ".")) : null;
    const op = m[2];
    const test = b !== null ? (v) => v >= Math.min(a, b) && v <= Math.max(a, b)
      : op === ">=" ? (v) => v >= a : op === "<=" ? (v) => v <= a : op === ">" ? (v) => v > a : op === "<" ? (v) => v < a
      : f === "bpm" ? (v) => Math.abs(v - a) < 0.5 : (v) => v === a;
    nums.push({ field: f, test });
  }
  return { text: text.join(" ").toLowerCase(), nums };
}

function tgFeatMenu(btn) {
  const list = (TG.settings && TG.settings.features) || [];
  const on = new Set(LAYOUT.tg_feat_cols || []);
  const toggle = (n) => {
    const s = new Set(LAYOUT.tg_feat_cols || []);
    s.has(n) ? s.delete(n) : s.add(n);
    LAYOUT.tg_feat_cols = list.map(([x]) => x).filter((x) => s.has(x));
    saveUi("tg_feat_cols"); renderTgHead(); drawTgList();
  };
  const r = btn.getBoundingClientRect();
  showMenu(r.left, r.bottom + 6, [
    ...list.map(([n, label, desc]) => ({ label: `${label} – ${desc}`, check: on.has(n), run: () => toggle(n) })),   // #149
    "-",
    { label: "Alle Merkmal-Spalten ausblenden", run: () => { LAYOUT.tg_feat_cols = []; saveUi("tg_feat_cols"); renderTgHead(); drawTgList(); } },
    { label: "Filter-Beispiel einsetzen: energy>=70", run: () => { $("#tgQuery").value = "energy>=70"; tgApplyOrder(); $("#tgQuery").focus(); } },
  ]);
}

function renderTgHead() {
  $("#tgTable").classList.toggle("covers", !!LAYOUT.tg_cover_col);       // #73
  const cb = $("#tgCoverCol"); if (cb) cb.classList.toggle("on", !!LAYOUT.tg_cover_col);
  const fcols = tgFeatCols(), cols = tgCols();
  let scroll = LAYOUT.tg_fit === "scroll";
  const fb = $("#tgFeatCols"); if (fb) { fb.classList.toggle("on", fcols.length > 0); $(".tb-t", fb).textContent = fcols.length ? `Merkmale (${fcols.length}) ▾` : "Merkmale ▾"; }
  // #148: „fit“ = an Fenster anpassen, „scroll“ = optimale Breite mit horizontalem Bildlauf
  const w = (id) => { const d = tgColDef(id); return scroll ? (id === "name" ? "var(--tg-name-px,260px)" : `${d.px}px`) : d.fit; };
  const tbl = $("#tgTable");
  const setGrid = () => {
    tbl.style.setProperty("--tg-grid", ["22px", ...cols.map(w), ...fcols.map(() => (scroll ? "60px" : "52px"))].join(" "));
    tbl.classList.toggle("hscroll", scroll);
  };
  setGrid();
  tbl.classList.toggle("feat", fcols.length > 0);
  const multi = TG.sorts.length > 1;
  const mark = (k) => { const n = TG.sorts.findIndex((s) => s.col === k); if (n < 0) return ""; return (TG.sorts[n].dir > 0 ? " ▴" : " ▾") + (multi ? `<sup>${n + 1}</sup>` : ""); };
  const on = (k) => (TG.sorts.some((s) => s.col === k) ? "on" : "");
  const tip = "Klick: sortieren · Shift+Klick: weitere Sortierstufe (bis 3) · Ziehen: Spalte verschieben";
  $("#tgHead").innerHTML = `<span class="tg-h0"><button class="tg-bm" id="tgBestMatch" type="button" title="${esc(COLFIT_TIP)}" aria-label="Best Match">${COLFIT_ICON}</button></span>` + cols.map((k) => {
    const d = tgColDef(k);
    const b = `<button data-sort="${esc(k)}" data-col="${esc(k)}" draggable="true" class="${on(k)}${d.num ? " num" : ""}" title="${esc(d.l + (d.key ? ` (${d.key})` : "") + "\n" + tip)}">${esc(d.l)}${mark(k)}</button>`;
    return k === "name" ? `<span class="th-name">${b}<span class="col-grip" id="tgNameGrip" role="separator" aria-orientation="vertical" aria-label="Breite der Spalte Datei" tabindex="0" title="Ziehen: Breite ändern · Doppelklick: automatisch"></span></span>` : b;
  }).join("") + fcols.map(([n, label, desc]) => { const k = "f:" + n;
    return `<button data-sort="${k}" class="ft-h ${on(k)}" title="${esc(label)} – ${esc(desc)} (0–100)">${esc(label.slice(0, 7))}${mark(k)}</button>`; }).join("");
  $("#tgSortReset").hidden = tgSortsEqual(TG.sorts, tgDefaultSorts());
  tgColFilterRender(cols, fcols);                                  // #202
  // #331: „An Fenster anpassen“, aber die Spalten passen nicht (z. B. alle Merkmale) → automatisch optimale Breite
  const head = $("#tgHead");
  TG.autoScroll = false;
  if (!scroll && head.clientWidth > 0 && head.scrollWidth > head.clientWidth + 2) {
    scroll = true; TG.autoScroll = true; setGrid();
  }
  tgHeadScrollSync();
  $("#tgBestMatch").onclick = (e) => { e.stopPropagation(); tgBestMatch(); };   // #355
  const grip = $("#tgNameGrip");     // #41: Breite der Datei-Spalte
  if (!grip) return;
  const setW = (w) => { LAYOUT.tg_col_name = w ? clamp(Math.round(w), 110, 900) : 0; applyLayout(); };
  draggable(grip, {
    onStart: () => ({ w: grip.parentElement.getBoundingClientRect().width }),
    onMove: (dx, st) => setW(st.w + dx),
    onEnd: () => saveUi("tg_col_name"),
    onDouble: () => { setW(0); saveUi("tg_col_name"); },
    onKey: (d) => { setW((LAYOUT.tg_col_name || grip.parentElement.getBoundingClientRect().width) + d); saveUi("tg_col_name"); },
  });
}

function drawTgList() {
  if (typeof TGG !== "undefined" && !TGG.scan) { clearTimeout(TGG.t); TGG.t = setTimeout(tgGridMaybeScan, 400); }   // #191
  const sc = $("#tgScroll"), inner = $("#tgInner");
  if (!TG.loaded && TG.bg && !TG.preview) { inner.innerHTML = `<div class="tg-empty tg-bg"><span class="spin"></span> <span id="tgBgText">${esc(TG.bg.text)}</span><div class="muted sm">Du kannst schon weiterarbeiten – „Einlesen“ bricht ab und lädt neu.</div></div>`; inner.style.height = ""; return; }
  if (!TG.loaded && !TG.preview) { inner.innerHTML = '<div class="tg-empty">Oben einen Ordner oder eine MP3-Datei wählen und auf <b>Einlesen</b> klicken.</div>'; inner.style.height = ""; return; }
  if (!TG.view.length) { inner.innerHTML = `<div class="tg-empty">${TG.rows.length ? "Keine Datei passt zum Filter." : "Keine MP3-Dateien gefunden."}</div>`; return; }
  const first = Math.max(0, Math.floor(sc.scrollTop / TG_ROW) - 6);
  const last = Math.min(TG.view.length, Math.ceil((sc.scrollTop + sc.clientHeight) / TG_ROW) + 6);
  let h = "";
  const sel1 = TG.sel.size === 1 ? TG.rows[[...TG.sel][0]] : null;
  const fit = new Set(sel1 && sel1.camelot ? keyCompat(sel1.camelot) : []);
  const mb = (b) => (b < 1048576 ? `${Math.round(b / 1024)} KB` : `${(b / 1048576).toFixed(1).replace(".", ",")} MB`);
  const fcols = tgFeatCols(), cols = tgCols();
  for (let k = first; k < last; k++) {
    const v = TG.view[k];
    if (v.stem) {         // FLAC/WAV-Spur: nur anhören / zeigen
      const x = v.stem;
      h += `<div class="tg-row stem-x child" style="top:${k * TG_ROW}px" data-stem="${esc(x.path)}" title="${esc(x.path)}">
        <span></span><span class="fn"><span class="tw-ind">└</span><span class="nm" translate="no"><b>${esc(x.name)}</b></span><span class="sx">${esc(x.ext)} · ${mb(x.size)}</span></span>
        <span class="stem-acts"><button class="ghost sm" data-splay="1" title="Spur anhören">▶ Anhören</button><button class="ghost sm" data-sreveal="1">${IS_MAC ? "Im Finder" : "Im Explorer"}</button></span></div>`;
      continue;
    }
    const r = TG.rows[v.i];
    const tw = r.stems ? `<button class="tw" data-tw="${r.i}" aria-expanded="${TG.open.has(r.i)}" title="Stems ${TG.open.has(r.i) ? "zuklappen" : "aufklappen"}">${TG.open.has(r.i) ? "▾" : "▸"}</button>` : "";
    const name = v.child !== undefined ? `<span class="tw-ind">└</span><span class="nm" translate="no"><b>${esc(r.stem || r.name)}</b></span><span class="sx">MP3</span>`
      : `${tw}<span class="nm" translate="no">${esc(r.rel)}</span>${r.stems ? `<span class="stem-b" title="${esc(r.stems.map((x) => x.name + " (" + x.ext + ")").join(", "))}">${r.stems.length} Stems</span>` : ""}`;
    h += `<div class="tg-row${TG.sel.has(r.i) ? " sel" : ""}${v.child !== undefined ? " child" : ""}" style="top:${k * TG_ROW}px" data-i="${r.i}" title="${esc(r.rel)}" draggable="true">
      <span>${r.modified ? '<span class="m" title="ungespeichert"></span>' : ""}</span>
      ${cols.map((c) => tgCell(r, c, v, name, fit)).join("")}${fcols.map(([n]) => { const v = r.feat ? r.feat[n] : null;
        return v === null || v === undefined ? "<span></span>" : `<span class="ft-c"><i style="width:${v}%"></i>${v}</span>`; }).join("")}</div>`;
  }
  inner.innerHTML = h;
  if (LAYOUT.tg_cover_col && !TG.scrolling) tgThumbsLoad();
}

/** Eine Zelle der Dateiliste (#152/#154) */
function tgCell(r, c, v, name, fit) {
  switch (c) {
    case "name": return `<span class="fn">${LAYOUT.tg_cover_col && v.child === undefined ? `<span class="tg-thumb${r.ch ? "" : " none"}"${r.ch ? ` data-ch="${r.ch}"` : ""}>${r.ch && !TG.scrolling && TG_THUMBS.get(r.ch) ? `<img src="${esc(TG_THUMBS.get(r.ch))}" alt="" decoding="async">` : ""}</span>` : ""}${name}${tgVersChip(r)}${rateMini(r.rating, r.like)}</span>`;
    case "TBPM": return `<span class="num">${esc(r.TBPM)}</span>`;
    case "camelot": return `<span title="${esc(r.TKEY)}">${r.camelot ? keyBadge(r.camelot, fit.size && !TG.sel.has(r.i) ? (fit.has(r.camelot) ? "fit" : "") : "") : `<span class="mx" translate="no">${esc(r.TKEY)}</span>`}</span>`;
    case "len": return `<span class="num">${tgMmss(r.len)}</span>`;
    case "kbps": return `<span class="num">${r.kbps || ""}</span>`;
    case "rating": return `<span>${r.rating ? "★".repeat(r.rating) : ""}${r.like ? " ♥" : ""}</span>`;
    case "ver": return `<span>${r.version ? "v2." + r.version : ""}</span>`;
    case "fmt": return `<span>${esc(r.fmt || "")}</span>`;                                   // #262
    case "grid": return typeof tgGridCell === "function" ? tgGridCell(r) : "";               // #191
    default: {
      const val = c.startsWith("fld:") ? (r.x && r.x[c.slice(4)]) || "" : r[c] || "";
      if (/^fld:TXXX:TAGSTUDIO_(ADDED|EDITED)$/.test(c)) return `<span class="num" title="${esc(val)}">${esc(tsTime(val))}</span>`;   // #184/#185
      return `<span title="${esc(val)}" translate="no">${esc(val)}</span>`;
    }
  }
}

// ---------------------------------------------------------------------- Spalten, Sortierung, Ansicht (#148, #152–#155)
function tgSetSorts(list) {
  const s = (list || []).filter((x) => x && x.col).slice(0, 3).map((x) => ({ col: x.col, dir: x.dir === -1 ? -1 : 1 }));
  TG.sorts = s.length ? s : [{ col: "name", dir: 1 }];
  TG.sort = TG.sorts[0];                             // Kompatibilität: erste Stufe
}
/** Standard-Sortierung: eigene (#153) → Vorgabe beim Start (#86) → Datei aufsteigend */
function tgDefaultSorts(td) {
  if ((LAYOUT.tg_sort_default || []).length) return LAYOUT.tg_sort_default;
  td = td || (TG.settings && TG.settings.defaults) || {};
  return td.sort_col ? [{ col: td.sort_col, dir: td.sort_dir === -1 ? -1 : 1 }] : [{ col: "name", dir: 1 }];
}
const tgSortsEqual = (a, b) => JSON.stringify((a || []).map((x) => [x.col, x.dir])) === JSON.stringify((b || []).map((x) => [x.col, x.dir]));
function tgSortReset() { tgSetSorts(tgDefaultSorts()); renderTgHead(); tgApplyOrder(); toast("Sortierung zurückgesetzt."); }
/** Kopfzeile beim waagrechten Bildlauf mitführen (#148) */
function tgHeadScrollSync() {
  const sc = $("#tgScroll"), hs = LAYOUT.tg_fit === "scroll" || TG.autoScroll, t = hs && sc.scrollLeft ? `translateX(${-sc.scrollLeft}px)` : "";
  for (const h of [$("#tgHead"), $("#tgHeadF")]) if (h) h.style.transform = t;
  // #331: erste Spalte steht – Kopf und Filterfeld laufen mit, bis sie links anstossen, dann bleiben sie (wie die Zeilen)
  const hd = $("#tgHead"), c2 = hd.children[1], x0 = !c2 ? 0 : c2.offsetParent === hd ? c2.offsetLeft : c2.offsetLeft - hd.offsetLeft;
  $("#tgTable").style.setProperty("--tg-hx", `${hs ? Math.max(0, sc.scrollLeft - x0) : 0}px`);
}

// ---------------------------------------------------------------------- #202 Filter je Spalte
TG.colQ = TG.colQ || {};
/** Zahlenspalten: Vergleich (>120, <=5, =8) und Bereich (120-128) möglich */
const TG_NUM_COLS = new Set(["TBPM", "len", "kbps", "rating", "TRCK", "ver"]);
function tgColNum(col) { return TG_NUM_COLS.has(col) || col.startsWith("f:"); }
/** Wert einer Zelle als Text bzw. Zahl – so, wie er in der Liste steht */
function tgCellValue(r, col) {
  if (col === "name") return r.rel || "";
  if (col === "camelot") return [r.camelot, r.TKEY].filter(Boolean).join(" ");
  if (col === "len") return r.len || null;
  if (col === "kbps") return r.kbps || null;
  if (col === "rating") return r.rating || 0;
  if (col === "ver") return r.version || null;
  if (col === "grid") return typeof tgGridText === "function" ? tgGridText(r) : r.grid || "";   // #191: Filter nach Bezeichnung
  if (col === "TRCK") { const n = parseInt(r.TRCK, 10); return isFinite(n) ? n : null; }
  if (col === "TBPM") { const n = parseFloat(String(r.TBPM || "").replace(",", ".")); return isFinite(n) ? n : null; }
  if (col.startsWith("f:")) { const v = r.feat && r.feat[col.slice(2)]; return v === undefined ? null : v; }
  if (col.startsWith("fld:")) return (r.x && r.x[col.slice(4)]) || "";
  return r[col] || "";
}
/** #214: Datumsspalten (TagStudioSX-Zeitstempel) */
const TG_DATE_COL = /^fld:TXXX:TAGSTUDIO_(ADDED|EDITED)$/;
const tgIsDateCol = (col) => TG_DATE_COL.test(col);
function tgTs(v) { const t = Date.parse(String(v || "").trim()); return isFinite(t) ? t : null; }
/** Zeitraum-Filter: <30d / 30d (jünger), >30d (älter), Einheiten h d w m y; heute, gestern; 2026, 2026-10, 2026-10-16;
    Bereich 2026-09-01..2026-10-16; „leer“ bzw. „-“ = ohne Wert, „*“ = mit Wert */
function tgDateTest(q) {
  const s = q.toLowerCase().replace(/\s+/g, "");
  if (s === "leer" || s === "-" || s === "ohne") return (v) => tgTs(v) === null;
  if (s === "*" || s === "mit") return (v) => tgTs(v) !== null;
  const day0 = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x.getTime(); };
  if (s === "heute") { const a = day0(Date.now()); return (v) => { const t = tgTs(v); return t !== null && t >= a; }; }
  if (s === "gestern") { const b = day0(Date.now()), a = b - 864e5; return (v) => { const t = tgTs(v); return t !== null && t >= a && t < b; }; }
  let m = /^(<|>)?(\d+)(h|d|t|w|m|y|j)$/.exec(s);
  if (m) {
    const ms = { h: 36e5, d: 864e5, t: 864e5, w: 6048e5, m: 30 * 864e5, y: 365 * 864e5, j: 365 * 864e5 }[m[3]] * +m[2];
    const lim = Date.now() - ms, older = m[1] === ">";
    return (v) => { const t = tgTs(v); return t !== null && (older ? t < lim : t >= lim); };
  }
  const span = (p) => {                                      // „2026“, „2026-10“, „2026-10-16“ → [Anfang, Ende)
    const k = /^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$/.exec(p);
    if (!k) return null;
    const y = +k[1], mo = k[2] ? +k[2] - 1 : 0, d = k[3] ? +k[3] : 1;
    const a = new Date(y, mo, d).getTime();
    const b = k[3] ? new Date(y, mo, d + 1).getTime() : k[2] ? new Date(y, mo + 1, 1).getTime() : new Date(y + 1, 0, 1).getTime();
    return [a, b];
  };
  m = /^(.+?)(?:\.\.|–)(.+)$/.exec(s);
  if (m) {
    const a = span(m[1]), b = span(m[2]);
    if (a && b) return (v) => { const t = tgTs(v); return t !== null && t >= a[0] && t < b[1]; };
  }
  const one = span(s);
  if (one) return (v) => { const t = tgTs(v); return t !== null && t >= one[0] && t < one[1]; };
  return null;
}
/** Prüffunktion für einen Filtertext; null = kein Filter */
function tgColTest(col, q) {
  q = String(q || "").trim();
  if (!q) return null;
  if (tgIsDateCol(col)) { const f = tgDateTest(q); if (f) return f; }
  if (col === "grid") return (x) => x === q;                          // #191: genau dieser Zustand
  if (tgColNum(col)) {
    const num = (s) => parseFloat(String(s).replace(",", "."));
    let m = /^(<=|>=|<|>|=)\s*(-?\d+(?:[.,]\d+)?)$/.exec(q);
    if (m) {
      const v = num(m[2]), op = m[1];
      return (x) => x !== null && x !== "" && (op === "<" ? x < v : op === "<=" ? x <= v : op === ">" ? x > v : op === ">=" ? x >= v : x === v);
    }
    m = /^(-?\d+(?:[.,]\d+)?)\s*[-–]\s*(-?\d+(?:[.,]\d+)?)$/.exec(q);
    if (m) { const a = num(m[1]), b = num(m[2]); return (x) => x !== null && x !== "" && x >= Math.min(a, b) && x <= Math.max(a, b); }
    if (col === "len" && /^\d+:\d{2}$/.test(q)) return (x) => x !== null && tgMmss(x) === q;
  }
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);       // alle Wörter, Reihenfolge egal
  return (x) => { const s = String(col === "len" ? tgMmss(x) : x ?? "").toLowerCase(); return words.every((w) => s.includes(w)); };
}
function tgColFilterActive() { return Object.values(TG.colQ).some((v) => String(v || "").trim()); }
function tgColFilterRender(cols, fcols) {
  const box = $("#tgHeadF"), btn = $("#tgColFilterBtn");
  if (!box) return;
  const on = LAYOUT.tg_colfilter !== false || tgColFilterActive();
  box.hidden = !on;
  if (btn) { btn.classList.toggle("on", on); btn.setAttribute("aria-pressed", String(on)); }       // #277: wie „Cover“
  if (!on) return;
  const keep = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.cf : null;
  const ph = (k) => (tgIsDateCol(k) ? "z. B. <30d, 2026-10" : tgColNum(k) ? (k === "TBPM" ? "z. B. 120-128" : k === "len" ? "z. B. >300" : "z. B. >=4") : "filtern …");
  const tip = (k) => (tgIsDateCol(k) ? ' title="<30d = letzte 30 Tage, >1y = älter als ein Jahr (h, d, w, m, y), heute, gestern, 2026-10, 2026-09-01..2026-10-16, leer = ohne Datum"' : "");
  const gridSel = () => {                                             // #191: Zustände direkt zur Auswahl
    const cnt = {}; TG.rows.forEach((r) => { const t = tgGridText(r); cnt[t] = (cnt[t] || 0) + 1; });
    const opts = [...TGG_ORDER.map((c) => TGG_INFO[c][0]), "nicht geprüft"].filter((l) => cnt[l] || TG.colQ.grid === l);
    return `<select data-cf="grid" aria-label="Beatgrid filtern" class="${TG.colQ.grid ? "on" : ""}" title="Nach Beatgrid-Status filtern">
      <option value="">alle</option>${opts.map((l) => `<option value="${esc(l)}" ${TG.colQ.grid === l ? "selected" : ""}>${esc(l)} (${fmtN(cnt[l] || 0)})</option>`).join("")}</select>`;
  };
  const inp = (k, label) => `<input type="search" data-cf="${esc(k)}" value="${esc(TG.colQ[k] || "")}" placeholder="${esc(ph(k))}"
      aria-label="${esc(label)} filtern" spellcheck="false" autocomplete="off" class="${TG.colQ[k] ? "on" : ""}"${tip(k)}>`;
  box.innerHTML = `<button class="tf-x" id="tgColFilterClear" title="Alle Spaltenfilter leeren" aria-label="Alle Spaltenfilter leeren" ${tgColFilterActive() ? "" : "disabled"}>×</button>`
    + cols.map((k) => (k === "cover" ? "<span></span>" : k === "grid" && typeof tgGridText === "function" ? gridSel() : inp(k, tgColDef(k).l))).join("")
    + fcols.map(([n, label]) => inp("f:" + n, label)).join("");
  if (keep) { const el = box.querySelector(`[data-cf="${CSS.escape(keep)}"]`); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }
}
function tgColFilterInit() {
  const box = $("#tgHeadF");
  let t = 0;
  box.addEventListener("input", (e) => {
    const k = e.target.dataset.cf; if (!k) return;
    TG.colQ[k] = e.target.value;
    e.target.classList.toggle("on", !!e.target.value.trim());
    clearTimeout(t); t = setTimeout(() => {
      tgApplyOrder();
      $("#tgColFilterClear").disabled = !tgColFilterActive();
    }, 150);
  });
  box.addEventListener("keydown", (e) => {
    if (!e.target.dataset.cf) return;
    if (e.key === "Escape" && e.target.value) { e.preventDefault(); e.target.value = ""; e.target.dispatchEvent(new Event("input", { bubbles: true })); }
    else if (e.key === "Enter" || e.key === "ArrowDown") { e.preventDefault(); $("#tgTable").focus(); }
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();          // Tasten der Liste (Leertaste, 0–5, F …) nicht auslösen
  });
  box.addEventListener("click", (e) => {
    if (e.target.closest("#tgColFilterClear")) { TG.colQ = {}; renderTgHead(); tgApplyOrder(); }
  });
  $("#tgReport").addEventListener("click", () => fbOpen("bug", "Tagger"));        // #187
  $("#tgColFilterBtn").addEventListener("click", () => {
    if (tgColFilterActive() && LAYOUT.tg_colfilter !== false) { TG.colQ = {}; tgApplyOrder(); }   // ausblenden = leeren
    LAYOUT.tg_colfilter = !(LAYOUT.tg_colfilter !== false); saveUi("tg_colfilter"); renderTgHead();
    if (LAYOUT.tg_colfilter) { const f = $("#tgHeadF input"); if (f) f.focus(); }
  });
}
async function tgSetCols(cols, reload) {
  LAYOUT.tg_cols = cols;
  await call("set_ui", "tg_cols", cols).catch(() => {});
  renderTgHead();
  if (reload && TG.loaded) {                         // neue Feld-Spalte: Werte mit den Zeilen holen
    const tr = await call("tag_rows");
    TG.rows = tr.rows;
    tgApplyOrder();
  } else drawTgList();
}
function tgColsMenu(btn) {
  const cols = tgCols(), on = new Set(cols);
  const extra = ((TG.settings && TG.settings.extra_cols) || []).map(([k]) => "fld:" + k);
  const own = cols.filter((c) => c.startsWith("fld:") && !extra.includes(c));
  const all = [...TG_DEFAULT_COLS, ...TG_BASE_EXTRA, ...extra, ...own];
  const toggle = (id) => {
    const cur = tgCols().slice();
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id];
    if (!next.length) { toast("Mindestens eine Spalte bleibt sichtbar."); return; }
    tgSetCols(next, id.startsWith("fld:") && !cur.includes(id));
  };
  const r = btn.getBoundingClientRect();
  showMenu(r.left, r.bottom + 6, [
    ...all.map((id) => ({ label: tgColDef(id).l + (id.startsWith("fld:") ? ` (${tgColDef(id).key})` : ""), check: on.has(id), run: () => toggle(id) })),
    "-",
    { label: "Feld als Spalte hinzufügen …", run: tgColAddField },
    { label: TG.autoScroll ? "An Fenster anpassen (zu viele Spalten – automatisch optimale Breite)" : "An Fenster anpassen", check: LAYOUT.tg_fit !== "scroll", run: () => tgSetFit("fit") },
    { label: "Optimale Breite (waagrecht blättern)", check: LAYOUT.tg_fit === "scroll", run: () => tgSetFit("scroll") },
    "-",
    { label: "Aktuelle Sortierung als Standard", run: () => { LAYOUT.tg_sort_default = TG.sorts.slice(); call("set_ui", "tg_sort_default", LAYOUT.tg_sort_default); renderTgHead(); toast("Standard-Sortierung gespeichert."); } },
    { label: "Ansicht als bevorzugt speichern", run: tgViewSave },
    ...(LAYOUT.tg_view_default && LAYOUT.tg_view_default.cols ? [{ label: "Bevorzugte Ansicht laden", run: tgViewApply }] : []),
    { label: "Standard-Spalten wiederherstellen", run: () => tgSetCols(TG_DEFAULT_COLS.slice(), false) },
  ]);
}
/** #355: Best Match im Tagger – an das Fenster anpassen, Spalte „Datei“ so breit wie nötig (höchstens, was neben den
    Mindestbreiten der übrigen Spalten Platz hat); die übrigen teilen sich den Rest. */
function tgBestMatch() {
  const head = $("#tgHead"), cols = tgCols(), fcols = tgFeatCols();
  if (!cols.includes("name") || !head.clientWidth) return;
  const nm = $(".tg-row .nm"), cs = getComputedStyle(nm || head);
  const cv = tgBestMatch.cv || (tgBestMatch.cv = document.createElement("canvas")), g = cv.getContext("2d");
  g.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  let need = 0;
  TG.view.slice(0, 3000).forEach((v) => { const r = v.stem ? null : TG.rows[v.i]; if (r) need = Math.max(need, g.measureText(r.rel || r.name || "").width + (r.stems ? 90 : 0)); });
  need = Math.ceil(need) + 30;                                         // Innenabstand, Aufklapp-Pfeil
  const minOf = (spec) => { const m = /^(?:minmax\()?(\d+)px/.exec(spec || ""); return m ? +m[1] : 80; };
  const others = cols.filter((k) => k !== "name").reduce((n, k) => n + minOf(tgColDef(k).fit), 0) + fcols.length * 52;
  const gaps = (cols.length + fcols.length) * 10 + 24 + 22;
  const room = head.clientWidth - others - gaps;
  LAYOUT.tg_col_name = clamp(Math.round(Math.min(need, room)), 130, 900);
  saveUi("tg_col_name");
  LAYOUT.tg_fit = "fit"; call("set_ui", "tg_fit", "fit").catch(() => {});
  applyLayout(); renderTgHead(); drawTgList();
  toast("Spalten an die Breite angepasst.");
}
function tgSetFit(mode) {
  LAYOUT.tg_fit = mode; call("set_ui", "tg_fit", mode).catch(() => {});
  hideMenu(); renderTgHead(); drawTgList();
}
async function tgColAddField() {
  const key = await modal({
    title: "Feld als Spalte",
    html: `<div class="frm"><label for="tcKey">Feld</label><input id="tcKey" class="inp" placeholder="z. B. TXXX:LABEL, TPUB, TSRC" spellcheck="false"></div>
      <div class="hint">Benutzertext als „TXXX:NAME“, sonst die ID3-Kennung (z. B. TPUB = Label, TSRC = ISRC). Der Feldname steht bei „Weitere Felder“ hinten.</div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Hinzufügen", value: true, primary: true }],
    collect: (b) => { const v = $("#tcKey", b).value.trim(); if (!/^[A-Z0-9]{4}(:.{1,60})?$/i.test(v)) { toast("Bitte eine Feldkennung wie TXXX:LABEL eingeben."); return false; } return v.replace(/^([a-z0-9]{4})/i, (m) => m.toUpperCase()); },
  });
  if (!key) return;
  const id = "fld:" + key;
  if (!tgCols().includes(id)) tgSetCols([...tgCols(), id], true);
}
function tgViewNow() { return { cols: tgCols().slice(), fit: LAYOUT.tg_fit || "fit", sorts: TG.sorts.slice(), feat: (LAYOUT.tg_feat_cols || []).slice() }; }
async function tgViewSave() {
  LAYOUT.tg_view_default = tgViewNow();
  await call("set_ui", "tg_view_default", LAYOUT.tg_view_default).catch(() => {});
  toast("Bevorzugte Ansicht gespeichert (Spalten, Breite, Sortierung, Merkmale).");
}
async function tgViewApply() {
  const v = LAYOUT.tg_view_default || {};
  if (!v.cols) { toast("Noch keine bevorzugte Ansicht gespeichert."); return; }
  LAYOUT.tg_fit = v.fit || "fit"; call("set_ui", "tg_fit", LAYOUT.tg_fit).catch(() => {});
  LAYOUT.tg_feat_cols = v.feat || []; call("set_ui", "tg_feat_cols", LAYOUT.tg_feat_cols).catch(() => {});
  tgSetSorts(v.sorts);
  await tgSetCols(v.cols, v.cols.some((c) => c.startsWith("fld:")));
  tgApplyOrder();
  toast("Bevorzugte Ansicht geladen.");
}
/** Spalten per Ziehen in der Kopfzeile umordnen (#152) */
function tgHeadDragInit() {
  const head = $("#tgHead");
  let drag = null;
  head.addEventListener("dragstart", (e) => {
    const b = e.target.closest("[data-col]"); if (!b) return;
    drag = b.dataset.col;
    e.dataTransfer.setData("text/plain", drag);
    e.dataTransfer.effectAllowed = "move";
  });
  head.addEventListener("dragover", (e) => {
    if (!drag) return;
    const b = e.target.closest("[data-col]"); if (!b) return;
    e.preventDefault();
    $$("#tgHead .drop-before").forEach((x) => x.classList.remove("drop-before"));
    if (b.dataset.col !== drag) b.classList.add("drop-before");
  });
  head.addEventListener("drop", (e) => {
    const b = e.target.closest("[data-col]");
    $$("#tgHead .drop-before").forEach((x) => x.classList.remove("drop-before"));
    if (!drag || !b || b.dataset.col === drag) { drag = null; return; }
    e.preventDefault();
    const cols = tgCols().filter((c) => c !== drag);
    cols.splice(cols.indexOf(b.dataset.col), 0, drag);
    drag = null;
    tgSetCols(cols, false);
  });
  head.addEventListener("dragend", () => { drag = null; $$("#tgHead .drop-before").forEach((x) => x.classList.remove("drop-before")); });
}

// ---------------------------------------------------------------------- Cover-Spalte (#73)
const TG_THUMBS = new Map();     // Hash → Bild (gleiche Cover eines Albums nur einmal)
const TG_THUMB_WAIT = new Set();
async function tgThumbsLoad() {
  const need = [...new Set($$("#tgInner .tg-thumb[data-ch]").map((e) => e.dataset.ch))].filter((h) => !TG_THUMBS.has(h) && !TG_THUMB_WAIT.has(h));
  for (const h of need) {
    TG_THUMB_WAIT.add(h);
    try {
      const r = await call("tag_cover_thumb", h);
      if (r.retry) { TG_THUMB_WAIT.delete(h); continue; }          // #326: Titel noch nicht eingelesen – später nochmals
      TG_THUMBS.set(h, r.ok ? r.src : "");
      if (r.ok && r.store) tgThumbShrink(h, r.src, 96).then((s) => { if (s) TG_THUMBS.set(h, s); });   // #326: einmal verkleinern und ablegen
    } catch (e) { TG_THUMBS.set(h, ""); }
    TG_THUMB_WAIT.delete(h);
    const src = TG_THUMBS.get(h);
    $$(`#tgInner .tg-thumb[data-ch="${h}"]`).forEach((el) => { el.innerHTML = src ? `<img src="${esc(src)}" alt="">` : ""; });
  }
}
/** #326: Cover im Browser verkleinern und unter dem Listen-Hash ablegen – nächstes Mal kommt es sofort, auch in der
    Sofort-Liste beim Start. Braucht kein Bildwerkzeug auf dem Rechner. size 96: Liste (PNG), 440: Vergrösserung (JPEG).
    → Promise mit der data:-Adresse (bzw. "" bei Fehler) */
function tgThumbShrink(h, src, size) {
  return new Promise((done) => {
    const img = new Image();
    img.onload = () => {
      try {
        const k = Math.min(1, size / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
        const cv = document.createElement("canvas");
        cv.width = Math.max(1, Math.round(img.naturalWidth * k)); cv.height = Math.max(1, Math.round(img.naturalHeight * k));
        const g = cv.getContext("2d");
        g.imageSmoothingQuality = "high";
        g.drawImage(img, 0, 0, cv.width, cv.height);
        const out = size > 96 ? cv.toDataURL("image/jpeg", 0.9) : cv.toDataURL("image/png");
        callNow("tag_cover_thumb_store", h, out.split(",")[1], size).catch(() => {});
        done(out);
      } catch (e) { done(""); }
    };
    img.onerror = () => done("");
    img.src = src;
  });
}
const TG_BIG = new Map(), TG_BIG_WAIT = new Map();   // #326: grosse Vorschau beim Darüberfahren (scharf, darf länger laden)
function tgCoverBig(h) {
  if (TG_BIG.has(h)) return Promise.resolve(TG_BIG.get(h));
  if (!TG_BIG_WAIT.has(h)) TG_BIG_WAIT.set(h, (async () => {
    let r;
    try { r = await call("tag_cover_thumb", h, 440); } catch (e) { r = { ok: false }; }
    const src = !r.ok ? "" : r.store ? (await tgThumbShrink(h, r.src, 440)) || r.src : r.src;
    if (src) TG_BIG.set(h, src);
    TG_BIG_WAIT.delete(h);
    return src;
  })());
  return TG_BIG_WAIT.get(h);
}
function tgCoverPop(e) {
  const th = e.target.closest && e.target.closest(".tg-thumb[data-ch]"), pop = $("#tgThumbPop");
  if (!th || e.type === "mouseout") { if (pop) { pop.hidden = true; pop.dataset.h = ""; } return; }
  const h = th.dataset.ch, src = TG_BIG.get(h) || TG_THUMBS.get(h); if (!src) return;
  const r = th.getBoundingClientRect();
  pop.dataset.h = h;
  pop.innerHTML = `<img src="${esc(src)}" alt="">`;
  if (!TG_BIG.has(h)) tgCoverBig(h).then((big) => { if (big && pop.dataset.h === h && !pop.hidden) pop.innerHTML = `<img src="${esc(big)}" alt="">`; });
  pop.hidden = false;
  pop.style.left = (r.right + 8) + "px";
  pop.style.top = Math.max(8, Math.min(innerHeight - 228, r.top - 90)) + "px";
}

/** Stems eines Originals auf-/zuklappen (open: true/false/undefined = umschalten) */
function tgToggleStems(i, open) {
  const want = open === undefined ? !TG.open.has(i) : open;
  if (want) TG.open.add(i); else {
    TG.open.delete(i);
    (TG.rows[i].stems || []).forEach((x) => { if (x.i !== null && x.i !== undefined) TG.sel.delete(x.i); });
    if (!TG.sel.size) TG.sel.add(i);
  }
  tgApplyOrder();
}

function tgScrollTo(i) {
  const k = TG.view.findIndex((v) => v.i === i), sc = $("#tgScroll");
  if (k < 0) return;
  const top = k * TG_ROW;
  if (top < sc.scrollTop) sc.scrollTop = top;
  else if (top + TG_ROW > sc.scrollTop + sc.clientHeight) sc.scrollTop = top + TG_ROW - sc.clientHeight;
}

async function tgSelect(i, e = {}) {
  if (e.ctrlKey || e.metaKey) { TG.sel.has(i) ? TG.sel.delete(i) : TG.sel.add(i); TG.anchor = i; }
  else if (e.shiftKey && TG.anchor !== null) {
    const a = TG.order.indexOf(TG.anchor), z = TG.order.indexOf(i);
    TG.sel = new Set(TG.order.slice(Math.min(a, z), Math.max(a, z) + 1));
  } else { TG.sel = new Set([i]); TG.anchor = i; }
  tgApplyOrder();
  await tgLoadDetail();
  if (typeof playerFollow === "function") playerFollow(e && e.type === "click" ? (e.shiftKey || e.ctrlKey || e.metaKey ? "multi" : "click") : "key");
}

/** #97: Bewertung/Like für alle markierten Dateien (Sterne neben dem Cover, Tasten 0–5/F). */
async function tgMark(stars, like) {
  const idx = tgSelected();
  if (!idx.length) return;
  const r = TG.detail && TG.detail.rating;
  if (stars !== null && stars !== undefined && r && !r.mixed && r.value === stars) stars = 0;   // gleicher Stern: löschen
  if (like === "toggle") like = !(r && r.like);
  const d = await call("tag_set_rating", idx, stars ?? null, like ?? null);
  taggerApplyDetail(d);
  if (PLAYER.info && PLAYER.kind === "tag" && idx.includes(PLAYER.ref)) {
    const row = TG.rows[PLAYER.ref];
    if (row) { PLAYER.info.rating = row.rating; PLAYER.info.like = row.like; plRender(); }
  }
  if (d.message) toast(d.message);
}

// ---------------------------------------------------------------------- #12 Stimmung (Mood)
/** Zeile im Formular: Stimmungen als Chips (× entfernt), teilweise vorhandene gestrichelt (Klick: allen geben). */
function tgMoodRow(d) {
  const m = d.mood || { all: [], some: [] };
  if (!TG.moodSuggest) tgMoodSuggestLoad();
  const chips = m.all.map((v) => `<span class="mood-chip">${esc(v)}<button class="x" data-mood-del="${esc(v)}" title="„${esc(v)}“ entfernen" aria-label="${esc(v)} entfernen">×</button></span>`).join("")
    + m.some.map(([v, n]) => `<button class="mood-chip part" data-mood-add="${esc(v)}" title="nur in ${n} von ${d.count} Dateien – Klick: allen geben">${esc(v)} <span class="muted">${n}/${d.count}</span></button>`).join("");
  const sug = (TG.moodSuggest || []).map((s) => `<option value="${esc(s.value)}">${s.count ? `${s.count}×` : ""}</option>`).join("");
  return `<label for="tgMoodIn" title="Stimmung (mehrere möglich). ID3v2.4: TMOO · ID3v2.3: TXXX:MOOD · Mp3tag: MOOD">Stimmung <span class="fname">MOOD</span></label>
    <div class="mood-box" id="tgMood">${chips}<input id="tgMoodIn" list="tgMoodList" placeholder="${m.all.length || m.some.length ? "+" : "z. B. Dark, Driving"}" spellcheck="false" autocomplete="off" aria-label="Stimmung hinzufügen (Enter)"><datalist id="tgMoodList">${sug}</datalist></div>`;
}

async function tgMoodSuggestLoad() {
  if (TG.moodLoading) return;
  TG.moodLoading = true;
  try { TG.moodSuggest = await call("tag_mood_suggest"); } catch (e) { TG.moodSuggest = []; }
  finally { TG.moodLoading = false; }
  const dl = $("#tgMoodList");
  if (dl) dl.innerHTML = TG.moodSuggest.map((s) => `<option value="${esc(s.value)}">${s.count ? `${s.count}×` : ""}</option>`).join("");
}

async function tgMoodEdit(add, remove) {
  const d = await call("tag_mood", tgSelected(), add, remove);
  TG.moodSuggest = null;                      // neue Werte erscheinen in den Vorschlägen
  taggerApplyDetail(d);
  if (d.message) status(d.message, "info");
  setTimeout(() => $("#tgMoodIn")?.focus(), 0);
}

/** Länge neben dem Cover (#34): ein Titel bzw. Gesamtlänge der markierten Titel. */
function tgLength(d) {
  const L = d.length;
  if (!L || !L.total) return "";
  const t = Math.round(L.total), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const txt = h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  return `<span class="tg-len" title="${L.count > 1 ? "Gesamtlänge der markierten Titel" : "Länge"}"><svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2"/><path d="M10 2h4"/></svg>${L.count > 1 ? `${txt} <span class="muted">gesamt · ${L.count} Titel</span>` : txt}</span>`;
}

// ---------------------------------------------------------------------- Bearbeiten
function renderTgEditor() {
  const box = $("#tgEdit"), d = TG.detail;
  if (!TG.loaded || !d || !d.count) {
    box.innerHTML = `<div class="tg-empty">${TG.loaded ? "Links eine oder mehrere Dateien markieren (Klick, Shift, Strg/Cmd)." : "Noch keine Dateien geladen."}</div>`;
    return;
  }
  const one = d.count === 1;
  const head = one
    ? `<div><h3>${esc(d.file.name)}</h3><div class="tags">${d.file.info.split(/\s{2,}/).filter(Boolean).slice(1).map((p) => `<span>${esc(p)}</span>`).join("")}</div></div>`
    : `<div><h3>${d.count} Dateien gewählt</h3><div class="hint">Felder mit „verschieden“ bleiben unverändert, solange du nichts einträgst.</div></div>`;
  const c = d.cover;
  const coverImg = c.state === "same" && c.src ? `<img src="${esc(c.src)}" alt="">` : c.state === "mixed" ? '<span class="hint">verschieden</span>' : ICON.note;
  const form = TG.settings.fields.map(([k, label0, _ph, fname, fhelp]) => {
    const v = d.common[k];
    // #151: Feldname (wie in Mp3tag) am Ende, Erklärung beim Darüberfahren
    const lab = `<label for="tgf-${k}" title="${esc([fhelp, `ID3: ${k.replace(/:$/, "")}${fname ? ` · Mp3tag: ${fname}` : ""}`].filter(Boolean).join("\n"))}">${esc(label0)}${fname ? ` <span class="fname">${esc(fname)}</span>` : ""}</label>`;
    const inp = `<input id="tgf-${k}" data-key="${k}" value="${esc(v.value)}" ${v.mixed ? 'placeholder="‹verschieden›"' : ""} spellcheck="false">`;
    if (k === "TKEY") return `${lab}<div class="key-inp">${inp}<button class="key-btn${KW.open ? " on" : ""}" id="tgKeyBtn" title="Camelot-Rad öffnen" aria-label="Camelot-Rad öffnen">${v.camelot ? keyBadge(v.camelot) : '<svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><path d="M12 3v4.5M12 16.5V21M3 12h4.5M16.5 12H21"/></svg>'}</button></div>`;
    const u = !v.mixed && firstUrl(v.value);
    if (u) return `${lab}<div class="url-inp">${inp}<a class="url-btn" data-url="${esc(u)}" title="${esc(u)} öffnen" aria-label="Link öffnen"><svg class="i" viewBox="0 0 24 24"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg></a></div>`;
    return `${lab}${inp}`;
  }).join("");
  const PEN = '<svg class="i" viewBox="0 0 24 24" style="width:15px;height:15px"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>';
  const DEL = '<svg class="i" viewBox="0 0 24 24" style="width:15px;height:15px"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>';
  // #198/#199: Herkunft je Feld; „-“ = ohne bekannte Herkunft (gleicher Schlüssel beim Zählen und Filtern)
  const srcOf = (f) => f.src || "-";
  const srcs = {};
  (one ? d.fields : []).forEach((f) => { const k = srcOf(f); srcs[k] = (srcs[k] || 0) + 1; });
  const sel = TG.srcSel || (TG.srcSel = new Set());
  sel.forEach((k) => { if (!(k in srcs)) srcs[k] = 0; });             // gewählt bleibt wählbar (auch bei 0)
  TG.srcCounts = srcs;
  const shownFields = one ? tgMoreSorted(d.fields.filter((f) => !sel.size || sel.has(srcOf(f)))) : [];
  const one1 = sel.size === 1 ? [...sel][0] : "";
  const srcSel = Object.keys(srcs).length ? `<button type="button" id="tgSrcF" class="inp src-pick${sel.size ? " on" : ""}" aria-haspopup="menu"
      aria-label="${esc(srcPickLabel(sel))}" title="Weitere Felder nach Herkunft filtern – mehrere möglich">${srcPickInner(sel)}</button>
      ${one1 && one1 !== "-" && srcInfo(one1)?.kind !== "id3" ? `<button class="ghost sm" id="tgSrcDel" data-src="${esc(one1)}">Alle entfernen …</button>` : ""}` : "";
  const more = one && d.fields.length ? `<div class="tg-more-tools"><h4>Weitere Felder <span class="muted sm" style="font-weight:400">${shownFields.length === d.fields.length ? d.fields.length : `${shownFields.length} von ${d.fields.length}`}</span></h4>${srcSel}
      <button class="ghost sm" id="tgMoreSort" title="Weitere Felder sortieren: nach Feld oder nach Herkunft (TagStudioSX zuerst, dann alphabetisch)">${LAYOUT.tg_more_sort === "src" ? "Sortiert: Herkunft" : "Sortiert: Feld"}</button></div>
    <div class="tg-more">
      <div class="tg-more-head"><span class="k">Feld<span class="col-grip" id="tgMoreGrip" role="separator" aria-orientation="vertical" aria-label="Breite der Feldnamen" tabindex="0" title="Ziehen: Breite ändern · Doppelklick: Standardbreite"></span></span><span>Wert</span><span></span></div>
      ${shownFields.map((f) => {
        const full = f.edit || f.text, ml = f.multiline;
        const shown = ml ? full : (f.text.length > 160 ? f.text.slice(0, 160) + " …" : f.text);
        const nm = tgFieldNames(f);
        return `<div class="tg-f" data-key="${esc(f.key)}"><span class="k" title="${esc([f.label, f.key, f.help].filter(Boolean).join("\n"))}">${srcBadge(f.ver)}${f.src ? `<span class="src-click" data-srcf="${esc(f.src)}" title="Klick: nur Felder dieser Herkunft zeigen (erneut: alle)">${srcBadge(f.src)}</span>` : ""}${f.mod ? '<span class="m" style="display:inline-block;width:7px;height:7px;border-radius:99px;background:var(--acc);margin-right:6px"></span>' : ""}${esc(nm.main)}${nm.sub ? ` <span class="fname">${esc(nm.sub)}</span>` : ""}</span>
      <span class="v${f.editable ? "" : " noedit"}${ml ? " ml" : ""}" title="${f.editable ? "Doppelklick: bearbeiten" : ""}">${f.xml ? `<button class="xml-badge${f.xml === "view" ? " view" : ""}" data-txml="1">XML</button>` : ""}${COLOR_KEY_RE.test(f.key) ? colorSwatch(full) : ""}${linkify(shown)}</span>
      <span class="b">${f.editable || f.xml || f.blob ? `<button class="x" data-tedit="1" title="${f.blob ? "Binärfeld ansehen/bearbeiten" : "Im Editor bearbeiten"}" aria-label="${esc(f.label)} bearbeiten">${PEN}</button>` : ""}<button class="x del" data-tdel="1" title="Feld entfernen" aria-label="${esc(f.label)} entfernen">${DEL}</button></span></div>`;
      }).join("")}</div>` : "";
  const act = document.activeElement && box.contains(document.activeElement) ? document.activeElement.id : null;
  box.innerHTML = `${head}
    <div class="tg-cover"><button class="cover" id="tgCoverBig" title="${esc(c.desc || (c.state === "mixed" ? "unterschiedliche Cover" : "kein Cover"))}">${coverImg}</button>
      <div class="tg-cover-side">
        <div class="tg-lenrate">${tgLength(d)}${d.rating ? rateHtml(d.rating.value, d.rating.like, { cls: "tg-rate", keys: true }) : ""}</div>
        <div class="tg-cover-btns"><span class="hint" title="${esc(c.desc || "")}"><b>Cover</b> · ${esc(c.desc || (c.state === "mixed" ? "unterschiedlich" : "keines"))}</span><div class="col">
        <button class="ghost sm" id="tgCoverSet" title="Cover aus einer Bilddatei setzen">Wählen …</button>
        <button class="ghost sm" id="tgCoverDel" title="Cover entfernen" ${c.state === "none" ? "disabled" : ""}>Entfernen</button>
        <button class="ghost sm" id="tgCoverWeb" title="Cover im Internet suchen: Bildersuche im Browser mit Künstler, Titel bzw. Album – gefundenes Bild speichern und mit „Wählen …“ setzen">Im Web suchen ↗</button></div></div></div></div>
    <div class="tg-form">${form}${tgMoodRow(d)}
      <label for="tgVer">ID3-Version</label><select id="tgVer" class="inp" style="height:36px"><option value="3">ID3v2.3 (verbreitet)</option><option value="4">ID3v2.4 (Mehrfachwerte)</option>${d.version ? "" : '<option value="" selected>verschieden</option>'}</select>
    </div>
    ${typeof featSection === "function" ? featSection(d) : ""}
    <div class="tg-tools">
      <button class="ghost" id="tgFromName">Tags aus Dateiname …</button>
      <button class="ghost" id="tgRename">Dateien umbenennen …</button>
      <button class="ghost" id="tgNumber" ${d.count > 1 ? "" : "disabled"}>Spurnummern …</button>
      <button class="ghost" id="tgAddField">Feld hinzufügen …</button>
      <button class="ghost" id="tgFixer">Tag-Fixer …</button>
      <button class="ghost" id="tgCase">Gross-/Kleinschreibung …</button>
      <button class="ghost" id="tgReplace">Suchen &amp; Ersetzen …</button>
      <button class="ghost" id="tgRecipe" title="Aktionslisten wie in Mp3tag (#111)">Tag-Rezepte …</button>
      <button class="ghost" id="tgFolderCover">Cover aus Ordner …</button>
      <button class="ghost" id="tgAdded" title="„In Bibliothek aufgenommen“ für Titel ohne Wert nachtragen (#184)">Aufnahmedatum nachtragen …</button>
      <button class="ghost" id="tgExport">Liste exportieren …</button>
      <button class="ghost" id="tgOrigin">Felder nach Herkunft …</button>
      <button class="ghost" id="tgPlaylist" aria-haspopup="menu" title="Markierte Titel in eine Playlist legen, eine Playlist öffnen oder als Filter nutzen (#268)">Playlist ▾</button>
      <button class="ghost" id="tgArchive" title="Markierte Titel in den Archiv-Ordner verschieben (#173)">Aussortieren …</button>
      ${tgSelected().some((i) => TG.rows[i] && (TG.rows[i].stems || TG.rows[i].parent !== undefined)) ? '<button class="ghost" id="tgStemTags" title="Tags der Originale auf ihre MP3-Stems übertragen">Stems: Tags vom Original …</button>' : ""}
      ${one ? '<button class="ghost" id="tgReveal">' + (IS_MAC ? "Im Finder zeigen" : "Im Explorer zeigen") + "</button>" : ""}
    </div>
    <div class="tg-plugins" id="tgPlugins"></div>${more}`;
  if (d.version) $("#tgVer").value = String(d.version);
  if (act && $("#" + act)) { const el = $("#" + act); el.focus(); if (el.setSelectionRange && el.value && /^(text|search)$/.test(el.type)) el.setSelectionRange(el.value.length, el.value.length); }
  keyWheelSync();
  tgRenderPlugins();
  const grip = $("#tgMoreGrip");
  if (grip) {
    const setK = (w) => { LAYOUT.tg_more_k = clamp(Math.round(w), 70, Math.max(120, box.clientWidth - 160)); document.documentElement.style.setProperty("--tg-more-k", LAYOUT.tg_more_k + "px"); };
    draggable(grip, {
      onStart: () => ({ w: LAYOUT.tg_more_k }),
      onMove: (dx, st) => setK(st.w + dx),
      onEnd: () => saveUi("tg_more_k"),
      onDouble: () => { setK(130); saveUi("tg_more_k"); },
      onKey: (dd) => { setK(LAYOUT.tg_more_k + dd); saveUi("tg_more_k"); },
    });
  }
}

/** #150: Bildersuche im Browser – Künstler + Album (sonst Titel) + „cover“ */
function tgCoverWeb() {
  const c = (TG.detail && TG.detail.common) || {};
  const val = (k) => (c[k] && !c[k].mixed ? String(c[k].value || "").replace(/[¦]/g, " ").trim() : "");
  const q = [val("TPE1"), val("TALB") || val("TIT2"), "cover"].filter(Boolean).join(" ");
  if (q === "cover") { toast("Für die Suche fehlen Künstler und Titel bzw. Album."); return; }
  call("open_url", "https://www.google.com/search?tbm=isch&q=" + encodeURIComponent(q));
}

/** #140: Anzeige „Weitere Felder“ – bei Benutzerfeldern der Feldname vorne (CATALOGNUMBER · Benutzertext),
    sonst der deutsche Name mit dem Feldnamen wie in Mp3tag dahinter (Untertitel · SUBTITLE). */
function tgFieldNames(f) {
  const name = f.name || "", lab = f.label || f.key;
  if (name && lab.includes(`(${name})`)) return { main: name, sub: lab.replace(` (${name})`, "") };
  if (name && name.toLowerCase() !== lab.toLowerCase()) return { main: lab, sub: name };
  return { main: lab, sub: "" };
}
/** #141: optional nach Herkunft sortieren – TagStudioSX (eigene Plugins) zuerst, dann alphabetisch, ohne Herkunft zuletzt */
function tgMoreSorted(fields) {
  if (LAYOUT.tg_more_sort !== "src") return fields;
  // #141: offizielle ID3v2.4-Felder, dann TagStudio/Plugins, dann Herkünfte alphabetisch, ohne Herkunft zuletzt
  const rank = (f) => {
    if (f.official) return [0, ""];
    if (!f.src) return [3, ""];
    const o = srcInfo(f.src);
    if (f.src === "tagstudio" || (o && o.kind === "plugin")) return [1, ""];
    if (f.src === "unknown") return [3, ""];
    return [2, ((o && o.name) || f.src).toLowerCase()];
  };
  return fields.map((f, k) => ({ f, k, r: rank(f), n: tgFieldNames(f).main.toLowerCase() }))
    .sort((a, b) => a.r[0] - b.r[0] || a.r[1].localeCompare(b.r[1]) || a.n.localeCompare(b.n) || a.k - b.k)
    .map((x) => x.f);
}

async function tgRenderPlugins() {
  if (!$("#tgPlugins") || typeof pluginActions !== "function") return;
  const acts = await pluginActions("tagger");
  const box = $("#tgPlugins");
  if (!box) return;
  box.innerHTML = acts.length
    ? `<h4>Plugins</h4><div class="tg-tools">${acts.map((a) => `<button class="ghost" data-plugin="${esc(a.plugin)}" data-action="${esc(a.id)}" title="${esc(a.description || a.plugin_name)}">${esc(a.label)}</button>`).join("")}</div>`
    : "";
}

async function tgCommit(input) {
  const key = input.dataset.key, v = TG.detail.common[key];
  const val = input.value;
  if (val === v.value || (v.mixed && val === "")) return;
  taggerApplyDetail(await call("tag_set", tgSelected(), key, val));
}

// ---------------------------------------------------------------------- Werkzeuge
const PH = ["%track%", "%artist%", "%title%", "%album%", "%albumartist%", "%year%", "%disc%", "%genre%", "%composer%", "%dummy%"];

async function tgPatternDialog(kind) {
  const idx = tgSelected();
  const isRename = kind === "rename";
  const pat = (TG.settings.patterns || {})[isRename ? "rename" : "from"] || "%track% - %artist% - %title%";
  let last = null, timer = null;
  const preview = async (b) => {
    const p = $("#patIn", b).value;
    const r = await call(isRename ? "tag_rename" : "tag_from_filename", idx, p, false);
    last = r;
    const rows = isRename
      ? r.rows.map((x) => `<tr><td class="old">${esc(x.old)}</td><td class="${x.problem ? "st-missing" : x.new === x.old ? "old" : "new"}">${esc(x.new)}${x.problem ? `<br><small>${esc(x.problem)}</small>` : ""}</td></tr>`)
      : r.rows.map((x) => `<tr><td class="${x.match ? "" : "st-missing"}">${esc(x.name)}</td><td>${x.match ? (x.changes.length ? x.changes.map(([l, o, n]) => `${esc(l)}: <span class="old">${esc(o) || "–"}</span> → <span class="new">${esc(n)}</span>`).join("<br>") : '<span class="old">keine Änderung</span>') : '<span class="st-missing">Muster passt nicht</span>'}</td></tr>`);
    $("#patPrev", b).innerHTML = `<table><thead><tr><th>${isRename ? "Bisher" : "Datei"}</th><th>${isRename ? "Neu" : "Änderungen"}</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
    $("#patSum", b).textContent = isRename ? `${r.ok} Datei(en) werden umbenannt${r.problems ? `, ${r.problems} mit Problem (bleiben unverändert)` : ""}.`
      : `${r.matched} von ${r.rows.length} passen · ${r.changes} Feldänderung(en).`;
  };
  const res = await modal({
    title: isRename ? `Dateien umbenennen (${idx.length})` : `Tags aus Dateiname (${idx.length})`,
    wide: true,
    html: `<div class="frm"><label for="patIn">Muster</label><input id="patIn" value="${esc(pat)}" spellcheck="false" style="font-family:var(--mono)"></div>
      <div class="chips-ph">${PH.filter((p) => isRename ? p !== "%dummy%" : true).map((p) => `<button data-ph="${p}">${p}</button>`).join("")}</div>
      <div class="hint">${isRename ? "Ungültige Zeichen (\\ / : * ? \" < > |) werden durch _ ersetzt, Spurnummern zweistellig. Die Endung bleibt. Umbenennen geschieht sofort (nicht über „Speichern“)." : "Der Dateiname ohne Endung wird nach dem Muster zerlegt. %dummy% überspringt einen Teil. Änderungen werden erst mit „Speichern“ geschrieben."}</div>
      <div class="fx-table" id="patPrev" style="max-height:46vh"></div><div class="muted sm" id="patSum"></div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: isRename ? "Umbenennen" : "Übernehmen", value: true, primary: true }],
    onMount: (b) => {
      const inp = $("#patIn", b);
      inp.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => preview(b), 200); });
      b.querySelector(".chips-ph").addEventListener("click", (e) => {
        const p = e.target.dataset.ph; if (!p) return;
        const a = inp.selectionStart ?? inp.value.length;
        inp.setRangeText(p, a, inp.selectionEnd ?? a, "end"); inp.focus(); inp.dispatchEvent(new Event("input"));
      });
      preview(b);
    },
    collect: (b) => $("#patIn", b).value,
  });
  if (res === null) return;
  const d = await call(isRename ? "tag_rename" : "tag_from_filename", idx, res, true);
  TG.settings = await call("tagger_settings");
  if (isRename) { TG.rows = (await call("tag_rows")).rows; tgApplyOrder(); if (S.pairs.length) await refreshAll(); }
  taggerApplyDetail(d);
}

async function tgNumberDialog() {
  const idx = tgSelected();
  const prev = async (b) => {
    const r = await call("tag_number", idx, $("#numTot", b).checked, false);
    $("#numPrev", b).innerHTML = r.rows.length ? `<table><thead><tr><th>Datei</th><th>Bisher</th><th>Neu</th></tr></thead><tbody>${r.rows.map((x) => `<tr><td>${esc(x.name)}</td><td class="old">${esc(x.old) || "–"}</td><td class="new">${esc(x.new)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">Alle Spurnummern stimmen bereits.</div>';
  };
  const res = await modal({
    title: `Spurnummern vergeben (${idx.length} Dateien)`, wide: true,
    html: `<div class="hint">Nummeriert in der Reihenfolge der Liste (nach einer Spalte sortieren, um die Reihenfolge festzulegen).</div>
      <label class="check"><input type="checkbox" id="numTot" checked> Mit Gesamtzahl (z. B. 3/12)</label>
      <div class="fx-table" id="numPrev" style="max-height:50vh"></div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Übernehmen", value: true, primary: true }],
    onMount: (b) => { $("#numTot", b).addEventListener("change", () => prev(b)); prev(b); },
    collect: (b) => ({ tot: $("#numTot", b).checked }),
  });
  if (res) taggerApplyDetail(await call("tag_number", idx, res.tot, true));
}

async function tgAddField() {
  const r = await addFieldForm(null);
  if (!r) return;
  const idx = tgSelected();
  let d = await call("tag_add_field", idx, r.fid, r.desc, r.value, false);
  if (d.ask) {
    const go = await dialog({ title: "Feld existiert schon", text: `„${d.ask.label}“ ist in ${d.ask.count} Datei(en) schon vorhanden. Ersetzen?`,
      buttons: [{ label: "Abbrechen", value: null }, { label: "Ersetzen", value: true, primary: true }] });
    if (!go) return;
    d = await call("tag_add_field", idx, r.fid, r.desc, r.value, true);
  }
  if (d.error) { toast(d.error); return; }
  taggerApplyDetail(d);
}

function tgEditMore(row) {
  const key = row.dataset.key, f = TG.detail.fields.find((x) => x.key === key);
  if (!f) return;
  const i = tgSelected()[0];
  if (f.xml) return openXml(null, key, { tag: i });
  if (f.blob) return tgBlobEditor(key);
  if (!f.editable) { toast(key.startsWith("APIC") ? "Bilder über Cover › „Wählen …“ ändern." : "Dieses Feld kann nicht als Text bearbeitet werden."); return; }
  if (f.multiline || mvDetect(f.edit, key) || isJsonDoc(f.edit) || (COLOR_KEY_RE.test(key) && colorInfo(f.edit))) return tgFieldEditor(key);    // mehrzeilig oder Mehrfachwerte → Editor
  const v = row.querySelector(".v");
  const inp = document.createElement("input");
  inp.value = f.edit;
  v.innerHTML = ""; v.appendChild(inp); inp.focus(); inp.select();
  TG.editing = true;
  let done = false;
  const finish = async (commit) => {
    if (done) return; done = true; TG.editing = false;
    if (commit && inp.value !== f.edit) taggerApplyDetail(await call("tag_set", [i], key, inp.value));
    else renderTgEditor();
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } if (e.key === "Escape") { e.preventDefault(); finish(false); } e.stopPropagation(); });
  inp.addEventListener("blur", () => finish(true));
}

/** URLs in einem Text als anklickbare Links (wie im Vergleich). */
const TG_URL_RE = /(?:https?:\/\/|www\.)[^\s|¦<>"]+/gi;
function linkify(text) {
  let out = "", last = 0;
  for (const m of text.matchAll(TG_URL_RE)) {
    const u = m[0].replace(/[.,;)]+$/, "");
    out += esc(text.slice(last, m.index)) + `<a data-url="${esc(/^www\./i.test(u) ? "https://" + u : u)}" title="${esc(u)} öffnen">${esc(u)}</a>`;
    last = m.index + u.length;
  }
  return out + esc(text.slice(last));
}
function firstUrl(text) {
  const m = (text || "").match(TG_URL_RE);
  if (!m) return null;
  const u = m[0].replace(/[.,;)]+$/, "");
  return /^www\./i.test(u) ? "https://" + u : u;
}

// Mehrfachwerte: NULL-Zeichen (ID3v2.4, im Editor als ¦), Semikolon oder Komma
const MV_SEPS = [["nul", "NULL-Zeichen (ID3v2.4-Mehrfachwert)", " ¦ "], [";", "Semikolon ;", "; "], [",", "Komma ,", ", "]];
function mvDetect(text, key) {
  // mehrzeilige Texte, URL-Felder und Texte mit Links nicht automatisch zerlegen (Umschalten auf „Einzelwerte“ geht immer)
  if (!text || /\n/.test(text) || /^W/.test(key) || firstUrl(text)) return text && text.includes("¦") ? "nul" : null;
  if (text.includes("¦")) return "nul";
  if (text.includes(";")) return ";";
  if (text.includes(",")) return ",";
  return null;
}
function mvSplit(text, sep) {
  const re = sep === "nul" ? /\s*¦\s*/ : sep === ";" ? /\s*;\s*/ : /\s*,\s*/;
  return text.split(re).map((x) => x.trim()).filter((x, i, a) => x || a.length === 1);
}
function mvJoin(items, sep) {
  return items.map((x) => x.trim()).filter(Boolean).join(MV_SEPS.find((x) => x[0] === sep)[2]);
}

/** Editor für ein Feld aus „Weitere Felder“: Text oder Einzelwerte, Blättern zum vorigen/nächsten Feld. */
async function tgFieldEditor(key) {
  const i = tgSelected()[0];
  let f = TG.detail.fields.find((x) => x.key === key);
  if (!f) return;
  if (f.xml) return openXml(null, key, { tag: i });
  if (!f.editable) { toast("Dieses Feld kann nicht als Text bearbeitet werden."); return; }
  const st = { mode: "text", sep: "nul", items: [] };
  const list = () => TG.detail.fields.filter((x) => x.editable && !x.xml);
  const value = (b) => (st.mode === "list" ? mvJoin(st.items, st.sep) : st.mode === "tree" && st.tree ? st.tree.text() : $("#feVal", b).value);

  const renderList = (b, focus) => {
    const box = $("#feList", b);
    box.innerHTML = st.items.map((v, k) => `<div class="fe-item" data-k="${k}"><span class="fe-n">${k + 1}</span>
        <input value="${esc(v)}" data-fe="${k}" spellcheck="false" aria-label="Wert ${k + 1}">
        <button class="x" data-up="${k}" title="Nach oben" ${k ? "" : "disabled"}>↑</button>
        <button class="x" data-down="${k}" title="Nach unten" ${k < st.items.length - 1 ? "" : "disabled"}>↓</button>
        <button class="x del" data-rm="${k}" title="Wert entfernen">✕</button></div>`).join("");
    if (focus !== undefined) box.querySelector(`[data-fe="${focus}"]`)?.focus();
    upd(b);
  };
  const setMode = (b, mode, force) => {
    if (mode === st.mode && !force) return;
    const cur = value(b);                       // aktuellen Stand aus der bisherigen Ansicht holen
    if (st.mode === "tree" && st.tree && !st.tree.valid() && !force) { toast("Erst die rot markierten Zahlen korrigieren."); return; }
    $("#feVal", b).value = cur;
    st.mode = mode;
    if (mode === "list") st.items = mvSplit(cur, st.sep);
    if (mode === "tree") st.tree = jsonTreeEditor($("#feTree", b), cur, () => upd(b), { expert: jsonExpert() });
    $(".jexp", b).hidden = mode !== "tree";
    b.querySelectorAll("[data-fmode]").forEach((x) => x.classList.toggle("on", x.dataset.fmode === mode));
    $("#feTextBox", b).hidden = mode !== "text";
    $("#feListBox", b).hidden = mode !== "list";
    $("#feTreeBox", b).hidden = mode !== "tree";
    $("#feSepWrap", b).hidden = mode === "tree";
    if (mode === "list") renderList(b, 0);
    else { if (mode === "text") $("#feVal", b).focus(); upd(b); }
  };
  const fill = (b) => {
    const l = list(), k = l.findIndex((x) => x.key === f.key);
    $("#feLabel", b).textContent = f.label;
    $("#feKey", b).textContent = f.key;
    const ta = $("#feVal", b);
    ta.value = f.edit;
    ta.rows = Math.min(18, Math.max(f.multiline ? 8 : 3, f.edit.split("\n").length + 1));
    $("#fePrev", b).disabled = k <= 0;
    $("#feNext", b).disabled = k < 0 || k >= l.length - 1;
    $("#fePos", b).textContent = k >= 0 ? `${k + 1} von ${l.length}` : "";
    const json = isJsonDoc(f.edit);
    const sep = json ? null : mvDetect(f.edit, f.key);
    st.sep = sep || "nul";
    $("#feSep", b).value = st.sep;
    $('[data-fmode="tree"]', b).hidden = !json;
    st.mode = "text"; st.tree = null;
    setMode(b, json ? "tree" : sep ? "list" : "text", true);
    upd(b);
  };
  const syncFeColor = (b) => {
    const c = COLOR_KEY_RE.test(f.key) && st.mode === "text" ? colorInfo($("#feVal", b).value) : null;
    $("#feColor", b).hidden = !c;
    if (c) { $("#feColorPick", b).value = c.hex; $("#feColorTxt", b).textContent = `Farbe ${c.hex.toUpperCase()} – Schreibweise bleibt (${c.raw})`; }
  };
  const upd = (b) => {
    syncFeColor(b);
    const v = value(b);
    const n = st.mode === "list" ? st.items.filter((x) => x.trim()).length : 0;
    $("#feInfo", b).textContent = st.mode === "tree"
      ? `JSON · nur Werte bearbeitbar${st.tree && !st.tree.valid() ? " · ungültige Zahl" : ""}${v !== f.edit ? " · geändert" : ""}`
      : st.mode === "list"
      ? `${n} Wert(e)${v !== f.edit ? " · geändert" : ""}`
      : `${v.length} Zeichen · ${v ? v.split("\n").length : 0} Zeile(n)${v !== f.edit ? " · geändert" : ""}`;
  };
  // Wert übernehmen, ohne den Dialog zu schliessen (beim Blättern)
  const save = async (b) => {
    const v = value(b);
    if (v !== f.edit) taggerApplyDetail(await call("tag_set", [i], f.key, v));
  };
  const go = async (b, dir) => {
    await save(b);
    const l = list(), k = l.findIndex((x) => x.key === f.key);
    const nx = l[k + dir] || l[k];
    if (!nx) return;
    f = nx;
    fill(b);
  };
  const res = await modal({
    title: "Feld bearbeiten", wide: true,
    html: `<div class="fe-head"><div><b id="feLabel"></b> <code id="feKey" class="muted sm"></code></div>
        <div class="fe-nav"><button class="ghost sm" id="fePrev" title="Voriges Feld (Alt+↑)">‹</button><span class="muted sm" id="fePos"></span><button class="ghost sm" id="feNext" title="Nächstes Feld (Alt+↓)">›</button></div></div>
      <div class="fe-modes"><div class="seg"><button data-fmode="tree" hidden>Baum</button><button data-fmode="text">Text</button><button data-fmode="list">Einzelwerte</button></div>
        ${EXPERT_HTML}<label class="muted sm" id="feSepWrap">Trennung <select id="feSep" class="inp sm">${MV_SEPS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label></div>
      <div id="feTreeBox" hidden><div id="feTree" class="xml-tree fe-tree"></div></div>
      <div id="feTextBox"><div class="fe-color" id="feColor" hidden><input type="color" id="feColorPick" title="Farbe wählen"><span class="muted sm" id="feColorTxt"></span></div>
        <textarea id="feVal" class="fe-val" spellcheck="false"></textarea></div>
      <div id="feListBox" hidden><div id="feList" class="fe-list" data-keep-enter></div><button class="ghost sm" id="feAdd">+ Wert hinzufügen</button></div>
      <div class="fe-foot"><span class="hint">Leer = Feld entfernen. NULL-getrennte Mehrfachwerte gibt es nur in ID3v2.4 (beim Speichern als v2.3 werden sie mit „ / “ verbunden). <kbd>Strg</kbd>/<kbd>⌘</kbd>+<kbd>Enter</kbd> übernimmt.</span><span class="muted sm" id="feInfo"></span></div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Feld entfernen", value: "del" }, { label: "Übernehmen", value: true, primary: true }],
    onMount: (b) => {
      const ta = $("#feVal", b);
      ta.addEventListener("input", () => upd(b));
      $("#feColorPick", b).addEventListener("input", (e) => {
        const c = colorInfo(ta.value);
        if (c) { ta.value = colorFormat(c, e.target.value); upd(b); }
      });
      const ecb = $(".jexp-cb", b);
      ecb.checked = jsonExpert();
      ecb.addEventListener("change", () => {
        if (st.tree && !st.tree.setExpert(ecb.checked)) { ecb.checked = !ecb.checked; toast("Erst die rot markierten Zahlen korrigieren."); return; }
        jsonExpert(ecb.checked);
      });
      b.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); e.stopPropagation(); $("#mBtns .primary").click(); return; }
        if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) { e.preventDefault(); go(b, e.key === "ArrowUp" ? -1 : 1); return; }
        const inp = e.target.closest("[data-fe]");
        if (inp && e.key === "Enter") {            // Enter in einem Wert: neuer Wert darunter (statt Dialog schliessen)
          e.preventDefault(); e.stopPropagation();
          const k = +inp.dataset.fe;
          st.items.splice(k + 1, 0, "");
          renderList(b, k + 1);
        }
        if (inp && e.key === "Backspace" && !inp.value && st.items.length > 1) {
          e.preventDefault(); const k = +inp.dataset.fe; st.items.splice(k, 1); renderList(b, Math.max(0, k - 1));
        }
      }, true);
      b.addEventListener("input", (e) => { const inp = e.target.closest("[data-fe]"); if (inp) { st.items[+inp.dataset.fe] = inp.value; upd(b); } });
      b.addEventListener("click", (e) => {
        const t = e.target.closest("button"); if (!t) return;
        if (t.dataset.fmode) setMode(b, t.dataset.fmode);
        else if (t.id === "feAdd") { st.items.push(""); renderList(b, st.items.length - 1); }
        else if (t.dataset.rm !== undefined) { st.items.splice(+t.dataset.rm, 1); if (!st.items.length) st.items.push(""); renderList(b); }
        else if (t.dataset.up !== undefined) { const k = +t.dataset.up; [st.items[k - 1], st.items[k]] = [st.items[k], st.items[k - 1]]; renderList(b, k - 1); }
        else if (t.dataset.down !== undefined) { const k = +t.dataset.down; [st.items[k + 1], st.items[k]] = [st.items[k], st.items[k + 1]]; renderList(b, k + 1); }
      });
      $("#feSep", b).addEventListener("change", (e) => {
        if (st.mode === "text") { const items = mvSplit(ta.value, st.sep); st.sep = e.target.value; ta.value = mvJoin(items, st.sep); }
        else st.sep = e.target.value;
        upd(b);
      });
      $("#fePrev", b).onclick = () => go(b, -1);
      $("#feNext", b).onclick = () => go(b, 1);
      fill(b);
    },
    collect: (b, v) => ({ action: v, key: f.key, value: value(b), before: f.edit }),
  });
  if (!res) return;
  if (res.action === "del") taggerApplyDetail(await call("tag_remove", [i], [res.key]));
  else if (res.value !== res.before) taggerApplyDetail(await call("tag_set", [i], res.key, res.value));
}

/** Expertenmodus für den JSON-Baum (pro Browser gemerkt). */
function jsonExpert(v) {
  try { if (v !== undefined) localStorage.setItem("ts_json_expert", v ? "1" : ""); return !!localStorage.getItem("ts_json_expert"); }
  catch (e) { if (v !== undefined) jsonExpert._v = !!v; return !!jsonExpert._v; }
}
const EXPERT_HTML = `<label class="check jexp" title="Expertenmodus: Einträge hinzufügen, duplizieren und entfernen (z. B. neue Cue-Punkte)"><input type="checkbox" class="jexp-cb"> Expertenmodus</label>`;

/** Binärfeld-Editor (GEOB/PRIV) im Tagger. */
function tgBlobEditor(key) { return blobEditor({ tag: tgSelected()[0] }, key); }

/** Binärfeld-Editor (GEOB/PRIV): Kopf (MIME, Dateiname) und – wenn lesbar – Inhalt als Text; sonst Hex-Ansicht.
    src: {tag: Index} für den Tagger oder {side: "L"|"R"} für den Vergleich (#13). */
async function blobEditor(src, key) {
  const i = src.tag ?? null, side = src.side || null;
  const r = i !== null ? await call("tag_blob", i, key) : await call("cmp_blob", side, key);
  if (!r.ok) { toast(r.error); return; }
  const geob = r.fid === "GEOB";
  const head = geob
    ? `<label>Beschreibung</label><div class="ro">${esc(r.desc) || '<span class="muted">(leer)</span>'}</div>
       <label for="bfMime">MIME-Typ</label><input id="bfMime" value="${esc(r.mime)}" spellcheck="false">
       <label for="bfName">Dateiname</label><input id="bfName" value="${esc(r.filename)}" spellcheck="false">`
    : `<label>Besitzer</label><div class="ro">${esc(r.owner) || '<span class="muted">(leer)</span>'}</div>`;
  const json = r.editable && r.inner === "json" && isJsonDoc(r.text);
  const body = r.editable
    ? `${json ? `<div class="fe-modes"><div class="seg"><button data-bmode="tree" class="on">Baum</button><button data-bmode="text">Text</button></div>
        <span class="bf-tools">${EXPERT_HTML}<button class="ghost sm" id="bfOpenAll">Alle aufklappen</button><button class="ghost sm" id="bfCloseAll">Alle zuklappen</button></span></div>
        <div id="bfTree" class="xml-tree fe-tree"></div>` : ""}
      <textarea id="bfText" class="fe-val bf-text" spellcheck="false" rows="14" ${json ? "hidden" : ""}>${esc(r.text)}</textarea>`
    : `<pre class="bf-hex">${esc(r.hex)}</pre>`;
  const tools = [
    r.kind === "xml" ? '<button class="ghost sm" id="bfXml">Im XML-Editor öffnen</button>' : "",
    r.editable && r.inner === "json" ? `<button class="ghost sm" id="bfJson" ${json ? "hidden" : ""}>JSON formatieren</button>` : "",
  ].join("");
  const sr = r.serato;          // #76: Serato-Daten lesbar
  const srHtml = sr ? `<div class="bf-serato"><h4>Serato ${esc(sr.name)} <span class="muted sm">(lesbar, nur Ansicht)</span></h4>
      ${sr.error ? `<div class="hint st-missing">${esc(sr.error)}</div>` : `<div class="muted sm">${esc(sr.summary)}</div>`}
      ${sr.bars ? `<svg class="bf-ov" viewBox="0 0 ${sr.bars.length} 40" preserveAspectRatio="none" aria-label="Wellenform-Übersicht">${sr.bars.map((h, k) => `<rect x="${k}" y="${(20 - h * 20).toFixed(2)}" width="1" height="${(h * 40).toFixed(2)}"/>`).join("")}</svg>` : ""}
      ${(sr.rows || []).length ? `<table class="bf-srt"><tbody>${sr.rows.map(([a, v]) => `<tr><td>${esc(a)}</td><td>${/^#[0-9A-F]{6}/.test(v) ? `<span class="sw" style="background:${esc(v.slice(0, 7))}"></span>` : ""}${esc(v)}</td></tr>`).join("")}</tbody></table>` : ""}</div>` : "";
  const res = await modal({
    title: `${r.label} – ${r.file}${side ? (side === "L" ? " (links)" : " (rechts)") : ""}`, wide: true,
    html: `<div class="frm bf-head">${head}</div>${srHtml}
      <div class="bf-info"><span class="chip">${esc(r.fid)}</span><span>${esc(r.kind_label)}${r.codec ? " · " + esc(r.codec) : ""} · ${fmtN(r.size)} Bytes</span>
        <span class="bf-tools">${tools}</span></div>
      ${r.note ? `<div class="hint">${esc(r.note)}</div>` : ""}
      ${body}
      <div class="hint">${r.editable
        ? (r.kind === "base64" ? "Bearbeitet wird der entschlüsselte Text; beim Übernehmen wird er wieder Base64-kodiert." : "Beim Übernehmen wird nur dieser Inhalt ersetzt, alle übrigen Bytes bleiben erhalten.")
        : "Unbekanntes Binärformat – nur ansehen. MIME-Typ und Dateiname lassen sich trotzdem ändern."}
        Programme, die das Feld geschrieben haben (z. B. Serato, Mixed In Key), erwarten ihr eigenes Format – Änderungen auf eigene Gefahr.</div>`,
    buttons: r.readonly ? [{ label: "Schliessen", value: null, primary: true }] : [{ label: "Abbrechen", value: null }, { label: "Feld entfernen", value: "del" }, { label: "Übernehmen", value: true, primary: true }],
    onMount: (b) => {
      const bs = { mode: json ? "tree" : "text", tree: null };
      const text = () => (bs.mode === "tree" && bs.tree ? bs.tree.text() : $("#bfText", b).value);
      b._bfText = text; b._bfState = bs;
      if (json) bs.tree = jsonTreeEditor($("#bfTree", b), r.text, () => {}, { expert: jsonExpert() });
      const ecb = $(".jexp-cb", b);
      if (ecb) {
        ecb.checked = jsonExpert();
        ecb.addEventListener("change", () => { if (bs.tree && !bs.tree.setExpert(ecb.checked)) { ecb.checked = !ecb.checked; toast("Erst die rot markierten Zahlen korrigieren."); return; } jsonExpert(ecb.checked); });
      }
      b.querySelectorAll("[data-bmode]").forEach((btn) => btn.addEventListener("click", () => {
        const m = btn.dataset.bmode;
        if (m === bs.mode) return;
        if (bs.mode === "tree" && !bs.tree.valid()) { toast("Erst die rot markierten Zahlen korrigieren."); return; }
        const cur = text();
        bs.mode = m;
        $("#bfText", b).value = cur;
        if (m === "tree") bs.tree = jsonTreeEditor($("#bfTree", b), cur, () => {}, { expert: jsonExpert() });
        b.querySelectorAll("[data-bmode]").forEach((x) => x.classList.toggle("on", x.dataset.bmode === m));
        $("#bfTree", b).hidden = m !== "tree";
        $("#bfText", b).hidden = m !== "text";
        $("#bfJson", b).hidden = m !== "text";
        $("#bfOpenAll", b).hidden = $("#bfCloseAll", b).hidden = m !== "tree";
        $(".jexp", b).hidden = m !== "tree";
      }));
      $("#bfOpenAll", b)?.addEventListener("click", () => bs.tree && bs.tree.expandAll(true));
      $("#bfCloseAll", b)?.addEventListener("click", () => bs.tree && bs.tree.expandAll(false));
      $("#bfXml", b)?.addEventListener("click", () => { $("#mBtns .ghost").click(); setTimeout(() => (i !== null ? openXml(null, key, { tag: i }) : openXml(side, key)), 50); });
      $("#bfJson", b)?.addEventListener("click", async () => {
        const p = await call("blob_pretty", $("#bfText", b).value, "json");
        if (p.ok) $("#bfText", b).value = p.text; else toast(p.error);
      });
    },
    collect: (b, v) => {
      if (v === true && b._bfState.mode === "tree" && b._bfState.tree && !b._bfState.tree.valid()) { toast("Erst die rot markierten Zahlen korrigieren."); return false; }
      return { action: v, text: r.editable ? b._bfText() : null,
      mime: geob ? $("#bfMime", b).value : null, filename: geob ? $("#bfName", b).value : null };
    },
  });
  if (!res) return;
  if (res.action === "del") {
    if (i !== null) taggerApplyDetail(await call("tag_remove", [i], [key]));
    else applyState(await call("remove", side, [key]));
    return;
  }
  try {
    if (i !== null) taggerApplyDetail(await call("tag_blob_set", i, key, res.text, res.mime, res.filename));
    else applyState(await call("cmp_blob_set", side, key, res.text, res.mime, res.filename));
  } catch (e) { await info("Nicht übernommen", String(e.message || e)); }
}

// ---------------------------------------------------------------------- Werkzeuge mit Vorschau
/** Felder-Auswahl: „Alle Textfelder“ oder einzelne Standardfelder */
function fieldsPicker(defaults, allDefault = false) {
  return `<label class="check"><input type="checkbox" class="fp-all" ${allDefault ? "checked" : ""}> Alle Textfelder (auch Benutzertexte, Kommentare …)</label>
    <div class="checklist fp-list">${TG.settings.fields.map(([k, l]) => `<label><input type="checkbox" data-fk="${k}" ${defaults.includes(k) ? "checked" : ""}> ${esc(l)}</label>`).join("")}</div>`;
}
function pickedFields(b) {
  if ($(".fp-all", b).checked) return null;
  return $$("input[data-fk]:checked", b).map((c) => c.dataset.fk);
}
function bindFieldsPicker(b) {
  const sync = () => { const all = $(".fp-all", b).checked; $$("input[data-fk]", b).forEach((c) => (c.disabled = all)); $(".fp-list", b).style.opacity = all ? 0.45 : 1; };
  $(".fp-all", b).addEventListener("change", sync);
  sync();
}

/** Vorschau-Dialog: preview(body) liefert {rows, count, error}; Spalten [Titel, Feld]; apply(body) führt aus. */
async function toolDialog({ title, form, columns, preview, apply, applyLabel = "Übernehmen", onMount }) {
  let timer = null, last = null, open = true, body = null;
  const again = () => { clearTimeout(timer); timer = setTimeout(() => run(body), 220); };
  const run = async (b) => {
    if (!open || !$("#tdPrev", b)) return;
    const r = await preview(b);
    if (!open || !$("#tdPrev", b)) return;
    last = r;
    const err = r.error ? `<div class="empty st-missing">${esc(r.error)}</div>` : "";
    $("#tdPrev", b).innerHTML = err || (r.rows.length
      ? `<table><thead><tr>${columns.map(([t]) => `<th>${esc(t)}</th>`).join("")}</tr></thead><tbody>${r.rows.map((x) => `<tr>${columns.map(([, f, cls]) => `<td class="${typeof cls === "function" ? cls(x) : cls || ""}">${esc(x[f])}</td>`).join("")}</tr>`).join("")}</tbody></table>`
      : '<div class="empty">Keine Änderungen.</div>');
    $("#tdSum", b).textContent = r.error ? "" : r.summary || `${fmtN(r.count)} Änderung(en)${r.files !== undefined ? ` in ${fmtN(r.files)} Datei(en)` : ""}.`;
    const btn = $("#mBtns .primary");
    if (btn) { btn.disabled = !!r.error || !r.count; btn.textContent = r.count ? `${applyLabel} (${fmtN(r.count)})` : applyLabel; }
  };
  const res = await modal({
    title, wide: true,
    html: `${form}<div class="fx-table" id="tdPrev" style="max-height:42vh"></div><div class="muted sm" id="tdSum"></div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: applyLabel, value: true, primary: true }],
    onMount: (b) => {
      body = b;
      if (onMount) onMount(b);
      b.addEventListener("input", again);
      b.addEventListener("change", again);
      run(b);
    },
    collect: (b) => (last && last.count && !last.error ? b : false),
  });
  open = false; clearTimeout(timer);
  body.removeEventListener("input", again);
  body.removeEventListener("change", again);
  if (res) taggerApplyDetail(await apply(res));
}

const CHG_COLS = [["Datei", "name"], ["Feld", "label"], ["Vorher", "old", "old"], ["Nachher", "new", "new"]];

async function tgCaseDialog() {
  const idx = tgSelected();
  TG.caseModes = TG.caseModes || (await call("tag_case_modes"));
  await toolDialog({
    title: `Gross-/Kleinschreibung (${idx.length} Datei(en))`,
    form: `<div class="radios" style="flex-wrap:wrap">${TG.caseModes.map(([k, l], n) => `<label><input type="radio" name="cm" value="${k}" ${n === 0 ? "checked" : ""}> ${esc(l)}</label>`).join("")}</div>
      <div class="quick"><label class="check"><input type="checkbox" id="cmKeep" checked> Abkürzungen in GROSSBUCHSTABEN behalten (DJ, AC/DC, II)</label>
      <label class="check"><input type="checkbox" id="cmSmall"> Kleine Wörter klein (and, of, the, feat., und, von …)</label></div>
      ${fieldsPicker(["TIT2", "TPE1", "TALB", "TPE2"])}`,
    columns: CHG_COLS,
    onMount: bindFieldsPicker,
    preview: (b) => call("tag_case", idx, pickedFields(b), b.querySelector('input[name="cm"]:checked').value, $("#cmKeep", b).checked, $("#cmSmall", b).checked, false),
    apply: (b) => call("tag_case", idx, pickedFields(b), b.querySelector('input[name="cm"]:checked').value, $("#cmKeep", b).checked, $("#cmSmall", b).checked, true),
  });
}

async function tgReplaceDialog() {
  const idx = tgSelected();
  const args = (b, apply) => [idx, pickedFields(b), $("#rpFind", b).value, $("#rpRepl", b).value, $("#rpCase", b).checked, $("#rpRegex", b).checked, $("#rpWord", b).checked, apply];
  await toolDialog({
    title: `Suchen & Ersetzen (${idx.length} Datei(en))`,
    form: `<div class="frm"><label for="rpFind">Suchen</label><input id="rpFind" autofocus spellcheck="false">
      <label for="rpRepl">Ersetzen durch</label><input id="rpRepl" spellcheck="false" placeholder="leer = entfernen"></div>
      <div class="quick"><label class="check"><input type="checkbox" id="rpCase"> Gross-/Kleinschreibung beachten</label>
      <label class="check"><input type="checkbox" id="rpWord"> Nur ganze Wörter</label>
      <label class="check"><input type="checkbox" id="rpRegex"> Regulärer Ausdruck (\\1 im Ersatz)</label></div>
      ${fieldsPicker(["TIT2", "TPE1", "TALB", "TPE2", "TCON", "TCOM"], true)}`,
    columns: CHG_COLS,
    applyLabel: "Ersetzen",
    onMount: bindFieldsPicker,
    preview: (b) => (b.querySelector("#rpFind").value ? call("tag_replace", ...args(b, false)) : Promise.resolve({ rows: [], count: 0, summary: "Suchbegriff eingeben." })),
    apply: (b) => call("tag_replace", ...args(b, true)),
  });
}

async function tgFolderCoverDialog() {
  const idx = tgSelected();
  await toolDialog({
    title: `Cover aus Bild im Ordner (${idx.length} Datei(en))`,
    form: `<div class="hint">Gesucht wird pro Ordner nach cover / folder / front / album (.jpg, .png, .gif), sonst wird das grösste Bild genommen.</div>
      <label class="check"><input type="checkbox" id="fcMissing" checked> Nur Dateien ohne Cover</label>`,
    columns: [["Datei", "name"], ["Bild", "image"], ["Aktion", "reason", (x) => (x.action === "set" ? "new" : "old")]],
    preview: async (b) => { const r = await call("tag_folder_cover", idx, $("#fcMissing", b).checked, false); r.summary = `${fmtN(r.count)} von ${fmtN(r.rows.length)} Datei(en) bekommen ein Cover.`; return r; },
    apply: (b) => call("tag_folder_cover", idx, $("#fcMissing", b).checked, true),
  });
}

/** #184: „In Bibliothek aufgenommen“ nachtragen – Vorschlag aus dem frühesten Snapshot, sonst Datum von Hand.
    Nie aus dem Dateidatum. Vorhandene Werte nur auf ausdrücklichen Wunsch. */
async function tgAddedDialog() {
  const idx = tgSelected();
  const today = new Date().toISOString().slice(0, 10);
  const val = (b) => ({ mode: b.querySelector('input[name="ad-m"]:checked').value, date: $("#adDate", b).value, over: $("#adOver", b).checked });
  await toolDialog({
    title: `In Bibliothek aufgenommen nachtragen (${idx.length} Datei(en))`,
    form: `<div class="hint">Gespeichert in <code>TXXX:TAGSTUDIO_ADDED</code>. Das Dateidatum wird bewusst nicht verwendet – es ändert
      sich beim Kopieren und Bearbeiten.</div>
      <div class="frm"><label>Quelle</label><div class="radios">
        <label><input type="radio" name="ad-m" value="snapshot" checked> Frühester Snapshot mit diesem Titel, sonst das Datum unten</label>
        <label><input type="radio" name="ad-m" value="date"> Für alle das Datum unten</label></div>
      <label for="adDate">Datum</label><div><input type="date" id="adDate" class="inp" value="${today}"></div>
      <span></span><label class="check"><input type="checkbox" id="adOver"> Vorhandene Werte überschreiben</label></div>`,
    columns: [["Datei", "name"], ["Bisher", "old", "old"], ["Neu", "new", "new"], ["Quelle", "source"]],
    preview: async (b) => {
      const v = val(b);
      try {
        const r = await call("tag_added", idx, v.mode, v.date, v.over, false);
        r.summary = `${fmtN(r.count)} Titel bekommen ein Aufnahmedatum${r.skipped ? ` · ${fmtN(r.skipped)} haben schon eins` : ""}.`;
        return r;
      } catch (e) { return { error: String(e.message || e), rows: [], count: 0 }; }
    },
    apply: (b) => { const v = val(b); return call("tag_added", idx, v.mode, v.date, v.over, true); },
  });
}

// ====================================================================== #451 Umwandeln MP3 ↔ WAV/AIFF
async function tgConvertDialog(idx) {
  if (!idx.length) { toast("Bitte zuerst Titel markieren."); return; }
  let pv;
  try { pv = await call("convert_preview", idx); } catch (e) { toast(String(e.message || e)); return; }
  if (pv.kinds.length === 1 && pv.kinds[0] === pv.target) pv = await call("convert_preview", idx, pv.kinds[0] === "mp3" ? "wav" : "mp3");
  const opt = (v, l, cur) => `<option value="${v}"${String(v) === String(cur) ? " selected" : ""}>${esc(l)}</option>`;
  const html = `<div class="frm">
      <label for="cvTarget">Ziel-Format</label><select id="cvTarget" class="inp">${opt("wav", "WAV (unkomprimiert)", pv.target)}${opt("aiff", "AIFF (unkomprimiert)", pv.target)}${opt("flac", "FLAC (verlustfrei)", pv.target)}${opt("alac", "M4A – ALAC (verlustfrei)", pv.target)}${opt("mp3", "MP3", pv.target)}${opt("m4a", "M4A – AAC", pv.target)}</select>
      <label for="cvRate" class="cv-mp3">Bitrate</label><select id="cvRate" class="inp cv-mp3">${pv.bitrates.map((b) => opt(b, b + " kbit/s" + (b === 320 ? " (Standard)" : ""), pv.bitrate)).join("")}</select>
      <label for="cvDest">Ablage</label><select id="cvDest" class="inp">${opt("export", "Export-Ordner" + (pv.export ? "" : " (nicht festgelegt – Benutzerordner)"), pv.dest)}${opt("beside", "neben dem Original", pv.dest)}</select>
    </div>
    <div class="hint" id="cvHint"></div>
    <div id="cvRows" class="fx-table" style="max-height:40vh;margin-top:8px"></div>`;
  const paint = async (b) => {
    const t = $("#cvTarget", b).value, d = $("#cvDest", b).value, r = +$("#cvRate", b).value;
    b.querySelectorAll(".cv-mp3").forEach((el) => (el.hidden = t !== "mp3" && t !== "m4a"));
    try { pv = await call("convert_preview", idx, t, d, r); } catch (e) { $("#cvRows", b).textContent = String(e.message || e); return; }
    const notes = [];
    if (!pv.ffmpeg) notes.push("<b>FFmpeg fehlt</b> – das Stems-Plugin installieren (bringt FFmpeg mit) oder FFmpeg in den Suchpfad legen.");
    if (pv.aac_copy) notes.push("AAC-Dateien (.aac) werden ohne Neukodierung in M4A umgepackt – kein Qualitätsverlust, die Bitrate gilt dafür nicht.");
    if (t === "mp3" || t === "m4a") notes.push("MP3 und M4A (AAC) sind verlustbehaftet.");
    else if (pv.lossy_src) notes.push("Aus MP3, AAC oder OGG wird die Qualität durch Umwandeln nicht besser – die Datei wird nur grösser.");
    if (pv.rows.some((x) => x.lost && x.lost.length)) notes.push("Manche Felder gibt es im Ziel-Format nicht – sie werden nicht übernommen (Spalte rechts).");
    notes.push("Das Original bleibt unverändert; die Tags (Cover, Bewertung, eigene Felder) werden übernommen. Bestehende Dateien werden nie überschrieben.");
    if (pv.serato) notes.push("<b>Serato:</b> Cues und Beatgrid werden übernommen, können sich bei MP3 aber um wenige Millisekunden verschieben (Encoder-Versatz) – in Serato prüfen.");
    $("#cvHint", b).innerHTML = notes.join("<br>");
    $("#cvRows", b).innerHTML = `<table><thead><tr><th>Datei</th><th>Neu</th><th></th></tr></thead><tbody>${pv.rows.map((x) =>
      `<tr class="${x.problem ? "gone" : ""}"><td title="${esc(x.src)}">${esc(x.src.split(/[\\/]/).pop())}</td><td class="sm" title="${esc(x.dst)}">${esc(x.dst)}</td><td class="sm">${esc(x.problem || (x.lost && x.lost.length ? "geht verloren: " + x.lost.join(", ") : ""))}</td></tr>`).join("")}</tbody></table>`;
    const go = $("#mBtns .primary");
    if (go) { go.disabled = !pv.ok || !pv.ffmpeg; go.textContent = `${fmtN(pv.ok)} Titel umwandeln`; }
  };
  const res = await modal({ title: `Umwandeln (${idx.length})`, wide: true, html,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Umwandeln", value: true, primary: true }],
    onMount: (b) => { b.addEventListener("change", () => paint(b)); paint(b); },
    collect: (b) => ({ target: $("#cvTarget", b).value, dest: $("#cvDest", b).value, rate: +$("#cvRate", b).value }) });
  if (!res) return;
  const r = await runTask(call("start_convert", idx, res.target, res.dest, res.rate), "Umwandeln");
  if (!r) return;
  status(r.message, r.errors && r.errors.length ? "warn" : "info");
  if (r.errors && r.errors.length) await info("Hinweise", r.errors.join("\n"));
  else if (r.folder) toast(`Gespeichert in ${r.folder}`);
}

async function tgExportDialog() {
  const idx = tgSelected();
  const res = await modal({
    title: "Liste exportieren",
    html: `<div class="frm"><label>Dateien</label><div class="radios"><label><input type="radio" name="ex-s" value="sel" ${idx.length > 1 ? "checked" : ""}> Markierte (${idx.length})</label><label><input type="radio" name="ex-s" value="all" ${idx.length > 1 ? "" : "checked"}> Alle (${fmtN(TG.rows.length)})</label></div>
      <label>Format</label><div class="radios"><label><input type="radio" name="ex-f" value="xlsx" checked> Excel (.xlsx)</label><label><input type="radio" name="ex-f" value="csv"> CSV (Semikolon, für Excel)</label></div></div>
      <div class="hint">Spalten: Datei, Ordner, alle Standardfelder, Dauer, Bitrate, ID3-Version, Cover ja/nein, Grösse.</div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Speichern unter …", value: true, primary: true }],
    collect: (b) => ({ sel: b.querySelector('input[name="ex-s"]:checked').value === "sel", fmt: b.querySelector('input[name="ex-f"]:checked').value }),
  });
  if (!res) return;
  const r = await call("tag_export", res.sel ? idx : [], res.fmt);
  if (r.ok) status(`${fmtN(r.count)} Datei(en) exportiert: ${r.path}`, "ok");
  else if (!r.cancelled) toast(r.error || "Export fehlgeschlagen.");
  else if (!S.settings.native) toast("Im Browser-Modus ist kein Speichern-Dialog verfügbar – bitte das App-Fenster verwenden.");
}

async function tgStemTagsDialog() {
  const idx = tgSelected();
  const pv = await call("tag_stem_tags", idx, false);
  if (!pv.stems) return toast("Keine MP3-Stems zu den markierten Titeln (FLAC/WAV haben keine ID3-Tags).");
  const ok = await dialog({
    title: "Tags vom Original übernehmen",
    text: `Alle Felder (ausser DJ-Analysen wie Serato-/Traktor-Daten) von ${pv.originals} Original(en) auf ${pv.stems} MP3-Stem(s) übertragen; der Titel bekommt die Spur in Klammern, z. B. „Titel (Vocals)“. Rückgängig ist möglich.`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Übertragen", value: true, primary: true }],
  });
  if (!ok) return;
  const d = await call("tag_stem_tags", idx, true);
  taggerApplyDetail(d);
}

/** Nach einem fertigen Stems-Auftrag: neue Spuren ohne neues Einlesen anhängen und aufklappen. */
async function jobFinishedHook(j) {
  if (j.plugin !== "stems" || !TG.loaded) return;
  const r = await call("tag_attach_stems");
  TG.rows = r.rows;
  r.new.forEach((i) => TG.open.add(i));
  tgApplyOrder();
  if (r.new.length) status(`${r.new.length} Titel mit neuen Stems – unter dem Original aufgeklappt.`, "ok");
}

/** Alle Felder einer Herkunft (z. B. Serato, iTunes) aus den markierten Dateien entfernen – mit Vorschau. */
async function tgOriginDialog(preset = "") {
  const idx = tgSelected();
  if (!idx.length) return toast("Erst Dateien markieren.");
  const cat = S.settings.origins || {};
  const ids = Object.keys(cat).filter((k) => cat[k].kind !== "id3").sort((a, b) => cat[a].name.localeCompare(cat[b].name));
  const res = await modal({
    title: "Felder nach Herkunft entfernen", wide: true,
    html: `<div class="frm"><label for="orSrc">Herkunft</label><select id="orSrc" class="inp">${ids.map((k) => `<option value="${esc(k)}"${k === preset ? " selected" : ""}>${esc(cat[k].name)}</option>`).join("")}</select></div>
      <div class="hint" id="orDesc" style="margin:6px 0 10px"></div><div id="orPrev"></div>`,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Entfernen", value: true, primary: true }],
    onMount: (b) => {
      const upd = async () => {
        const sid = $("#orSrc", b).value;
        $("#orDesc", b).textContent = cat[sid] ? cat[sid].desc + " – " + idx.length + " markierte Datei(en)." : "";
        const p = await call("tag_origin_remove", idx, sid, false);
        $("#orPrev", b).innerHTML = p.count
          ? `<div class="fx-table pl-prev"><table><thead><tr><th>Feld</th><th>Schlüssel</th><th style="text-align:right">Dateien</th></tr></thead><tbody>${p.keys.map(([k, l, n]) => `<tr><td>${esc(l)}</td><td><code>${esc(k)}</code></td><td style="text-align:right">${n}</td></tr>`).join("")}</tbody></table></div><div class="muted sm" style="margin-top:6px">${p.count} Feld(er) in ${p.files} Datei(en) – Rückgängig ist möglich, gespeichert wird erst mit „Speichern“.</div>`
          : '<div class="muted">Keine Felder dieser Herkunft in den markierten Dateien.</div>';
        b.dataset.count = p.count;
      };
      $("#orSrc", b).addEventListener("change", upd); upd();
    },
    collect: (b) => (+b.dataset.count ? $("#orSrc", b).value : (toast("Nichts zu entfernen."), false)),
  });
  if (!res) return;
  const d = await call("tag_origin_remove", idx, res, true);
  taggerApplyDetail(d);
  if (typeof taggerRefresh === "function") await taggerRefresh();
  status(d.message, "ok");
}

// ---------------------------------------------------------------------- Ereignisse
(function bindTagger() {
  $("#tgLoad").addEventListener("click", taggerLoad);
  $("#tgLib").addEventListener("change", (e) => {                                 // #311
    const v = e.target.value; e.target.value = ""; if (!v) return;
    $("#tgPath").value = v;
    if (v === TG.settings.all_libs) $("#tgRec").checked = true;
    taggerLoad();
  });
  $("#tgPath").addEventListener("keydown", (e) => { if (e.key === "Enter") taggerLoad(); });
  $$("[data-tgpick]").forEach((b) => b.addEventListener("click", async () => {
    const p = b.dataset.tgpick === "1" ? await pickFolder(b, $("#tgPath").value.trim())      // #314: Klappmenü
      : await call("pick_path", "T", false, $("#tgPath").value.trim());
    if (p) { $("#tgPath").value = p; taggerLoad(); } else if (!S.settings.native) toast("Pfad bitte direkt ins Feld eintippen oder einfügen.");
  }));
  let qt = null;
  $("#tgQuery").addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(tgApplyOrder, 150); });
  $("#tgPlFilter").addEventListener("click", (e) => { if (e.target.closest("[data-plfx]")) tgSetPlFilter(null); });   // #268
  $("#tgFieldFilter").addEventListener("click", (e) => {                        // #158
    const m = e.target.closest("[data-ffm]");
    if (m && TG.fieldFilter) { TG.fieldFilter.mode = m.dataset.ffm; tgFieldFilterChip(); tgApplyOrder(); return; }
    if (e.target.closest("[data-ffx]")) tgSetFieldFilter(null);
  });
  $("#tgHead").addEventListener("click", (e) => {
    const b = e.target.closest("[data-sort]"); if (!b) return;
    const col = b.dataset.sort, n = TG.sorts.findIndex((s) => s.col === col);
    if (e.shiftKey) {                                  // #153: weitere Sortierstufe (bis 3)
      if (n >= 0) TG.sorts[n] = { col, dir: -TG.sorts[n].dir };
      else if (TG.sorts.length < 3) TG.sorts.push({ col, dir: 1 });
      else toast("Höchstens drei Sortierstufen – „Sortierung zurücksetzen“ beginnt neu.");
      tgSetSorts(TG.sorts);
    } else tgSetSorts([{ col, dir: n === 0 && TG.sorts.length === 1 ? -TG.sorts[0].dir : 1 }]);
    renderTgHead(); tgApplyOrder();
  });
  tgHeadDragInit();
  tgColFilterInit();                                                     // #202
  $("#tgColsBtn").addEventListener("click", (e) => { e.stopPropagation(); tgColsMenu(e.currentTarget); });
  $("#tgSortReset").addEventListener("click", tgSortReset);
  // #331: Breite der Liste ändert sich (Fenster, Trenner) → „angepasst“ oder automatisch optimale Breite neu prüfen
  if (typeof ResizeObserver === "function") {
    let rt = 0, lastW = 0;
    new ResizeObserver((en) => {
      const wNow = Math.round(en[0].contentRect.width);
      if (wNow === lastW || LAYOUT.tg_fit === "scroll") { lastW = wNow; return; }
      lastW = wNow;
      clearTimeout(rt); rt = setTimeout(() => { renderTgHead(); drawTgList(); }, 120);
    }).observe($("#tgTable"));
  }
  $("#tgScroll").addEventListener("scroll", () => {
    // #326: während des Blätterns keine Cover zeichnen (ruckelt sonst) – kurz nach dem Anhalten kommen sie
    TG.scrolling = true;
    clearTimeout(TG.scrollT);
    TG.scrollT = setTimeout(() => { TG.scrolling = false; drawTgList(); }, 140);
    requestAnimationFrame(drawTgList); tgHeadScrollSync(); tgStateSave();
  });
  // Kopf und Filterzeile um die Breite der senkrechten Bildlaufleiste der Liste einrücken – sonst laufen die
  // flexiblen Spalten auseinander (Windows: Bildlaufleiste nimmt Platz ein)
  const sbw = () => { const sc = $("#tgScroll"); $("#tgTable").style.setProperty("--tg-sbw", `${Math.max(0, sc.offsetWidth - sc.clientWidth)}px`); };
  if (window.ResizeObserver) {
    const ro = new ResizeObserver(sbw); ro.observe($("#tgScroll")); ro.observe($("#tgInner"));
    new ResizeObserver(sbw).observe($("#tgScroll"), { box: "border-box" });   // auch wenn nur Rand/Bildlaufleiste wechselt
  }
  sbw();
  $("#tgInner").addEventListener("click", (e) => {
    const tw = e.target.closest("[data-tw]");
    if (tw) { e.stopPropagation(); tgToggleStems(+tw.dataset.tw); return; }
    const sx = e.target.closest(".stem-x");
    if (sx) {
      if (e.target.closest("[data-splay]")) plLoad({ kind: "stem", ref: sx.dataset.stem });
      else if (e.target.closest("[data-sreveal]")) call("reveal", sx.dataset.stem);
      return;
    }
    const r = e.target.closest(".tg-row");
    if (!r) return;
    if (performance.now() - TG.dblDown < 700 && TG.dblRow === +r.dataset.i) return;   // #196: schon beim Drücken erledigt
    tgSelect(+r.dataset.i, e).catch((err) => toast(String(err && err.message || err)));
  });
  // #92/#196: Doppelklick schon beim zweiten DRÜCKEN erkennen. Kommen die Titel-Details des ersten Klicks zwischen
  // Drücken und Loslassen an, wird die Liste neu gezeichnet – der Browser verwirft dann den zweiten „click“
  // (bei schnellem Doppelklick fast immer). mousedown kommt dagegen sicher an.
  $("#tgInner").addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest("button, [data-tw], .stem-x, input, select, textarea")) return;
    const r = e.target.closest(".tg-row");
    if (!r || !isDoubleClick(e, "tgdown:" + r.dataset.i)) return;      // #139: e.detail oder eigene Zeitmessung
    const i = +r.dataset.i;
    TG.dblDown = performance.now(); TG.dblRow = i;
    // Auswahl ist sofort gesetzt – nicht auf die Titel-Details warten (langsam oder fehlerhaft → kein Abspielen)
    const done = TG.sel.size === 1 && TG.sel.has(i) ? Promise.resolve() : tgSelect(i, { type: "click" });
    if (typeof plPlayRow === "function") plPlayRow();
    done.catch((err) => toast(String(err && err.message || err)));
  });
  $("#tgCoverCol").addEventListener("click", () => { LAYOUT.tg_cover_col = !LAYOUT.tg_cover_col; saveUi("tg_cover_col"); renderTgHead(); drawTgList(); });
  $("#tgFeatCols").addEventListener("click", (e) => { e.stopPropagation(); tgFeatMenu(e.currentTarget); });
  $("#tgInner").addEventListener("mouseover", tgCoverPop);
  $("#tgInner").addEventListener("mouseout", tgCoverPop);
  $("#tgStemToggle").addEventListener("click", () => {                         // #276
    if (TG.rows.some((r) => r.stems && TG.open.has(r.i))) [...TG.open].forEach((i) => tgToggleStems(i, false));
    else { TG.rows.forEach((r) => { if (r.stems) TG.open.add(r.i); }); tgApplyOrder(); }
  });
  $("#tgFilterReset").addEventListener("click", tgResetFilters);              // #275
  $("#tgListChip").addEventListener("click", (e) => { if (e.target.closest("[data-tglist]")) tgLoadFolderAgain(); });
  $("#tgTable").addEventListener("keydown", (e) => {
    if (!TG.order.length) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") { e.preventDefault(); e.stopPropagation(); TG.sel = new Set(TG.order); tgApplyOrder(); tgLoadDetail(); return; }
    if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !e.shiftKey && TG.anchor !== null) {   // Stems auf-/zuklappen
      const r = TG.rows[TG.anchor], p = r && (r.stems ? r.i : r.parent);
      if (p !== undefined && TG.rows[p].stems) {
        e.preventDefault();
        if (e.key === "ArrowLeft" && r.parent !== undefined) { tgSelect(p, {}); tgToggleStems(p, false); tgScrollTo(p); }
        else tgToggleStems(p, e.key === "ArrowRight");
      }
      return;
    }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const k = Math.max(0, Math.min(TG.order.length - 1, TG.order.indexOf(TG.anchor) + (e.key === "ArrowDown" ? 1 : -1)));
    const i = TG.order[k];
    tgSelect(i, { shiftKey: e.shiftKey });
    if (!e.shiftKey) TG.anchor = i;
    tgScrollTo(i);
  });
  const ed = $("#tgEdit");
  ed.addEventListener("keydown", (e) => {
    if (e.target.id === "tgMoodIn") {                                          // #12
      const v = e.target.value.trim();
      if ((e.key === "Enter" || e.key === ",") && v) { e.preventDefault(); tgMoodEdit(v.split(/\s*[,;]\s*/).filter(Boolean), []); }
      else if (e.key === "Backspace" && !v && TG.detail.mood && TG.detail.mood.all.length) { e.preventDefault(); tgMoodEdit([], [TG.detail.mood.all.at(-1)]); }
      else if (e.key === "Escape") e.target.value = "";
      return;
    }
    const inp = e.target.closest(".tg-form input[data-key]");
    if (!inp) return;
    if (e.key === "Enter") { e.preventDefault(); tgCommit(inp); }
    if (e.key === "Escape") { e.preventDefault(); const v = TG.detail.common[inp.dataset.key]; inp.value = v.value; }
  });
  ed.addEventListener("focusout", (e) => { const inp = e.target.closest(".tg-form input[data-key]"); if (inp) tgCommit(inp); });
  ed.addEventListener("change", async (e) => {
    if (e.target.id === "tgVer" && e.target.value) taggerApplyDetail(await call("tag_version", tgSelected(), +e.target.value));

  });
  ed.addEventListener("click", async (e) => {
    const md = e.target.closest("[data-mood-del]"), ma = e.target.closest("[data-mood-add]");   // #12
    if (md) { tgMoodEdit([], [md.dataset.moodDel]); return; }
    if (ma) { tgMoodEdit([ma.dataset.moodAdd], []); return; }
    if (e.target.id === "tgMood") { $("#tgMoodIn").focus(); return; }
    const rb = e.target.closest(".tg-rate button");
    if (rb) { if (rb.dataset.star) tgMark(+rb.dataset.star, null); else tgMark(null, "toggle"); return; }
    const a = e.target.closest("a[data-url]");
    if (a) { e.preventDefault(); call("open_url", a.dataset.url); return; }
    const id = e.target.closest("button")?.id;
    const idx = tgSelected();
    if (id === "tgCoverSet") { const d = await call("tag_cover_file", idx, ""); if (d) taggerApplyDetail(d); else if (!S.settings.native) toast("Im Browser-Modus ist kein Dateidialog verfügbar – bitte das App-Fenster verwenden."); }
    else if (id === "tgCoverDel") taggerApplyDetail(await call("tag_cover", idx, null, true));
    else if (id === "tgCoverBig") {
      const c = TG.detail.cover;
      if (c.state === "same" && c.src) { $("#coverImg").src = c.src; $("#coverCap").textContent = c.desc; $("#coverView").hidden = false; }
    }
    else if (id === "tgFromName") tgPatternDialog("from");
    else if (id === "tgRename") tgPatternDialog("rename");
    else if (id === "tgNumber") tgNumberDialog();
    else if (id === "tgAddField") tgAddField();
    else if (id === "tgFixer") setModule("fixer", { scope: "tag_sel" });
    else if (id === "tgReveal") call("reveal", TG.detail.file.path);
    else if (id === "tgCase") tgCaseDialog();
    else if (id === "tgReplace") tgReplaceDialog();
    else if (id === "tgArchive") archiveTaggerDialog(idx);                                                                   // #173
    else if (id === "tgPlaylist") { e.stopPropagation(); tgPlaylistMenu(e.target.closest("button"), idx); }                  // #268
    else if (id === "tgRecipe") tgRecipeDialog();                                                                            // #111
    else if (id === "tgFolderCover") tgFolderCoverDialog();
    else if (id === "tgAdded") tgAddedDialog();
    else if (id === "tgExport") tgExportDialog();
    else if (id === "tgOrigin") tgOriginDialog();
    else if (id === "tgStemTags") tgStemTagsDialog();
    else if (id === "tgSrcDel") tgOriginDialog(e.target.closest("button").dataset.src);
    else if (id === "tgSrcF") {                                    // #198: Mehrfachauswahl mit Kennzeichen
      e.stopPropagation();
      srcPickMenu(e.target.closest("button"), TG.srcCounts || {}, TG.srcSel || new Set(), (sel) => { TG.srcSel = sel; renderTgEditor(); });
    }
    else if (id === "tgMoreSort") { LAYOUT.tg_more_sort = LAYOUT.tg_more_sort === "src" ? "key" : "src"; saveUi("tg_more_sort"); renderTgEditor(); }   // #141
    else if (id === "tgCoverWeb") tgCoverWeb();                                                                             // #150
    else if (id === "tgKeyBtn") keyWheelOpen();
    const pb = e.target.closest("[data-plugin]");
    if (pb) pluginRun(pb.dataset.plugin, pb.dataset.action);
    const sf = e.target.closest("[data-srcf]");                 // #50: Klick auf Kennzeichen filtert
    if (sf) {                                                    // #198: Klick auf Kennzeichen = nur diese Herkunft
      const k = sf.dataset.srcf, only = TG.srcSel && TG.srcSel.size === 1 && TG.srcSel.has(k);
      TG.srcSel = only ? new Set() : new Set([k]); renderTgEditor(); return;
    }
    const row = e.target.closest(".tg-f");
    if (row && e.target.closest("[data-tdel]")) taggerApplyDetail(await call("tag_remove", [idx[0]], [row.dataset.key]));
    else if (row && e.target.closest("[data-txml]")) openXml(null, row.dataset.key, { tag: idx[0] });
    else if (row && e.target.closest("[data-tedit]")) {
      const fd = TG.detail.fields.find((x) => x.key === row.dataset.key);
      if (fd && fd.blob) tgBlobEditor(row.dataset.key); else tgFieldEditor(row.dataset.key);
    }
  });
  ed.addEventListener("dblclick", (e) => { const row = e.target.closest(".tg-f"); if (row && !e.target.closest("button")) tgEditMore(row); });
  // Splitter zwischen Liste und Bearbeitungsbereich
  const setW = (w) => { LAYOUT.tg_edit_w = clamp(Math.round(w), 340, Math.max(360, innerWidth * 0.6)); document.documentElement.style.setProperty("--tg-edit-w", LAYOUT.tg_edit_w + "px"); };
  draggable($("#tgSplit"), {
    onStart: () => ({ w: $("#tgEdit").getBoundingClientRect().width }),
    onMove: (dx, st) => setW(st.w - dx),
    onEnd: () => saveUi("tg_edit_w"),
    onDouble: () => { setW(430); saveUi("tg_edit_w"); },
    onKey: (d) => { setW((LAYOUT.tg_edit_w || 430) - d); saveUi("tg_edit_w"); },
  });
})();

// ====================================================================== #450 Gleicher Titel in mehreren Formaten
/** Fassungen in anderen Formaten holen (nur wenn ausser MP3 etwas geladen ist). */
async function tgVersLoad() {
  if (!TG.rows || !TG.rows.some((r) => r.fmt && r.fmt !== "MP3")) { TG.vers = null; return; }
  try { TG.vers = (await call("tag_versions")).of; } catch (_e) { TG.vers = null; }
  drawTgList();
}

function tgVersOf(i) { return (TG.vers && TG.vers[String(i)]) || []; }

function tgVersChip(r) {
  const o = tgVersOf(r.i);
  if (!o.length) return "";
  const fm = [...new Set(o.map((j) => (TG.rows[j] && TG.rows[j].fmt) || "?"))].join(", ");
  return ` <span class="tg-vers" title="Gleicher Titel auch als ${esc(fm)} geladen – Rechtsklick › Tags auf andere Fassung übertragen …">+${esc(fm)}</span>`;
}

/** Einträge für das Kontextmenü des Taggers */
function tgVersMenuItems(i) {
  const items = [];
  for (const j of tgVersOf(i)) {
    const r = TG.rows[j];
    if (r) items.push({ label: `Tags auf andere Fassung übertragen → ${r.fmt}: ${r.name} …`, run: () => tgVersionDialog(i, j) });
  }
  if (TG.vers && Object.keys(TG.vers).length) items.push({ label: "Nur Titel in mehreren Formaten zeigen", run: () => tgSetFieldFilter("@versions", "has") });
  return items;
}

async function tgVersionDialog(src, dst) {
  let pv;
  try { pv = await call("tag_version_plan", src, dst); } catch (e) { return toast(String(e.message || e)); }
  const st = { copy: "übertragen", same: "gleich", lost: "geht verloren", bound: "" };
  const rows = pv.rows.filter((x) => x.state !== "same");
  const nSame = pv.rows.length - rows.length;
  const notes = [`Von <b translate="no">${esc(pv.src_name)}</b> (${esc(pv.src_fmt)}) auf <b translate="no">${esc(pv.dst_name)}</b> (${esc(pv.dst_fmt)}). Im Ziel wird nichts gelöscht, das Audio bleibt unverändert; gespeichert wird erst mit „Speichern“, Rückgängig ist möglich.`];
  if (nSame) notes.push(`${fmtN(nSame)} Feld(er) sind schon gleich.`);
  if (pv.bound.length) notes.push(`Nicht übertragen (gehören zur Datei bzw. zum Audio, z. B. Serato-Analysen, Wellenform, Beatgrid, Lautheit): ${esc(pv.bound.join(", "))}`);
  if (rows.some((x) => x.state === "lost")) notes.push(`Felder mit „geht verloren“ kann ${esc(pv.dst_fmt)} nicht speichern.`);
  if (pv.dirty) notes.push("<b>Hinweis:</b> Die Ziel-Datei hat ungespeicherte Änderungen – sie bleiben erhalten.");
  const html = `<div class="hint">${notes.join("<br>")}</div>
    <div class="fx-table" style="max-height:45vh;margin-top:8px"><table><thead><tr><th></th><th>Feld</th><th>Bisher</th><th>Neu</th><th></th></tr></thead><tbody>${rows.map((x) =>
      `<tr class="${x.state === "lost" ? "gone" : ""}"><td>${x.state === "copy" ? `<input type="checkbox" checked data-vk="${esc(x.key)}">` : ""}</td><td translate="no">${esc(x.key)}</td><td class="sm" translate="no">${esc(x.old)}</td><td class="sm" translate="no">${esc(x.new)}</td><td class="sm">${st[x.state] || ""}</td></tr>`).join("") || `<tr><td colspan="5">Nichts zu übertragen.</td></tr>`}</tbody></table></div>`;
  const keys = await modal({ title: "Tags auf andere Fassung übertragen", wide: true, html,
    buttons: [{ label: "Abbrechen", value: null }, { label: "Übertragen", value: true, primary: true }],
    collect: (b) => [...b.querySelectorAll("[data-vk]:checked")].map((c) => c.dataset.vk) });
  if (!keys) return;
  if (!keys.length) return toast("Keine Felder ausgewählt.");
  taggerApplyDetail(await call("tag_version_apply", src, dst, keys));
}
