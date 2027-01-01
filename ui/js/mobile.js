// Phone viewer (ui/mobile.html): view-only. Lists the documents, opens one, shows its Part Designs and Assemblies
// with touch navigation (one finger turns, two fingers pan and pinch to zoom, double tap fits), the feature and
// part tree, show/hide, standard views, section view and sheet metal flat patterns. Technical drawings show as
// their sheet (mobilePaper.js; the tab kind comes from the Drawings plugin's ui/phone.js).
// It reuses the desktop window's document model and rebuild code (state.js), viewport (viewport.js) and assembly
// solver (assembly.js). Nothing here commits or saves: show/hide and the section are this phone's own view.
import * as THREE from 'three';
import { CURVE_FEATURES, planeShown, sketchShown, usedSketches, app, applyAsmConfig, engineFeatures, partName, regenStudio, rollbackIndex, tabById } from './state.js';
import { api, engineFetch } from './util.js';
import { vp } from './viewport.js';
import { flatInstances, solveAssembly, studioPoseMats } from './assembly.js';
import { toEngineEntities } from './solver.js';
import { icons } from './icons.js';
import { initRebuildLine } from './rebuildline.js';
import { ghostsOf, lookOf, standinsFor, watchBuild } from './standins.js';
import { fitPaper, loadPhonePlugins, panPaper, paperKind, paperTypes, setPaper, showPaper, zoomPaper } from './mobilePaper.js';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const CLOSE = '<svg viewBox="0 0 24 24" fill="none" stroke="#3b4148" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const BACK = '<svg viewBox="0 0 24 24" fill="none" stroke="#2f6fd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg>';
const MODEL_TABS = ['partStudio', 'assembly'];
const viewable = (t) => MODEL_TABS.includes(t.type) || paperTypes().includes(t.type);

const view = {
  docs: [],            // [{name, modified}]
  doc: null,           // open document name
  modified: 0,         // its modification time when loaded
  vis: {},             // this phone's show/hide: "<tab>|<kind>|<id>" -> bool (true = shown)
  planes: null,        // null: as the document says; true/false: shown/hidden here
  section: null,       // { plane: 'Top'|'Front'|'Right', offset, flip }
  fitted: {},          // tab id -> fitted once
  sel: null,           // { kind: 'part'|'instance', id, label }
  sheet: null,         // which bottom sheet is open
  paper: {},           // tab id -> { doc, r } | { doc, error }: the last sheet of a drawing
};

function toast(msg, ms = 2400) {
  const t = $('m-toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, ms);
}
const ago = (t) => {
  const s = Date.now() / 1000 - t;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t * 1000).toLocaleDateString();
};

// ------------------------------------------------------------ routing: #doc=<name>&tab=<id>
function route() {
  const q = new URLSearchParams(location.hash.slice(1));
  const name = q.get('doc');
  if (!name) { showDocs(); return; }
  openDoc(name, q.get('tab'));
}
function setHash(name, tab, replace = true) {
  const h = '#' + new URLSearchParams({ doc: name, ...(tab ? { tab } : {}) }).toString();
  if (location.hash === h) return;
  if (replace) history.replaceState(null, '', h); else location.hash = h;
}

// ------------------------------------------------------------ document list
async function loadDocs() {
  try { view.docs = (await api('/api/docs')).sort((a, b) => b.modified - a.modified); }
  catch (e) { $('m-doclist').innerHTML = `<li class="m-empty">Can't reach GromaCAD: ${esc(e.message)}</li>`; return; }
  renderDocs();
}
function renderDocs() {
  const f = $('m-filter').value.trim().toLowerCase();
  const list = view.docs.filter((d) => !f || d.name.toLowerCase().includes(f));
  $('m-doclist').innerHTML = list.length ? list.map((d) => `<li data-doc="${esc(d.name)}"><span class="ic">${icons.partStudio}</span>
    <span class="nm"><b>${esc(d.name)}</b><small>${ago(d.modified)}</small></span></li>`).join('')
    : `<li class="m-empty">${view.docs.length ? 'No document matches.' : 'No documents yet.'}</li>`;
}
function showDocs() {
  stopPoll();
  closeSheet();
  view.doc = null;
  $('m-doc').hidden = true;
  $('m-docs').hidden = false;
  document.title = 'Groma';
  loadDocs();
}

// ------------------------------------------------------------ open a document
let vpReady = false;
let openSeq = 0;
async function openDoc(name, tabId) {
  $('m-docs').hidden = true;
  $('m-doc').hidden = false;
  if (!vpReady) { vp.init(); vpReady = true; bindTouch(); }
  if (view.doc === name && app.doc) {          // only the tab changed (back / forward)
    if (tabId && tabId !== app.activeTabId && tabById(tabId)) switchTab(tabId, false);
    return;
  }
  const my = ++openSeq;
  view.doc = name; view.vis = {}; view.fitted = {}; view.section = null; view.sel = null; view.planes = null; view.paper = {};
  app.selection = [];
  $('m-docname').textContent = name;
  $('m-tabname').textContent = 'Loading…';
  document.title = `${name} · Groma`;
  let d;
  try { d = await api(`/api/doc?name=${encodeURIComponent(name)}`); }
  catch (e) { toast(`Can't open "${name}": ${e.message}`); location.hash = ''; return; }
  if (my !== openSeq) return;
  delete d._rev;
  view.modified = view.docs.find((x) => x.name === name)?.modified || 0;
  takeDoc(d, tabId);
  startPoll();
}

function takeDoc(d, tabId) {
  for (const t of d.tabs) if (t.type === 'assembly') { t.instances ||= []; t.mates ||= []; applyAsmConfig(t); }
  app.doc = d;
  app.docName = view.doc;
  app.results = {}; app.preview = null;
  const tabs = d.tabs.filter(viewable);
  const pick = [tabId, app.activeTabId, d.activeTab].find((id) => id && tabs.some((t) => t.id === id)) || tabs[0]?.id;
  app.activeTabId = pick || d.tabs[0]?.id;
  if (!pick) { showPaper(false); $('m-tabname').textContent = 'Nothing to show'; vp.setStudio(null); toast('This document has no Part Design or Assembly'); return; }
  switchTab(pick, false);
}

const curTab = () => app.doc && tabById(app.activeTabId);

function switchTab(id, push = true) {
  app.activeTabId = id;
  view.sel = null; app.selection = [];
  view.section = null; vp.setSection(null);
  const t = curTab();
  $('m-tabname').textContent = t.name;
  setHash(view.doc, id, !push);
  const flat = !!paperKind(t.type);
  showPaper(flat);
  $('m-chip').hidden = true;
  for (const b of document.querySelectorAll('.m-tool')) b.hidden = flat && b.dataset.act !== 'fit';
  if (flat && ['tree', 'views', 'section'].includes(view.sheet)) closeSheet();
  rebuild(t);
  draw();
  if (view.sheet === 'tree') renderTree();
}

// rebuild what the tab shows (the engine keeps unchanged Part Designs cached; regenStudio skips them)
function rebuild(t) {
  if (paperKind(t.type)) { loadPaper(t); return; }
  if (t.type === 'partStudio') { regenStudio(t, { unchanged: true }); return; }
  if (t.type === 'assembly') {
    for (const sid of new Set(t.instances.map((i) => i.studio))) {
      const st = tabById(sid);
      if (st) regenStudio(st, { unchanged: true });
    }
  }
}

// a drawing: the engine projects its views and answers with the sheet; the last one stays until the new one is there
async function loadPaper(t) {
  const doc = app.doc;
  if (view.paper[t.id]?.doc === doc) return;
  const seen = (view.paper[t.id] = { ...view.paper[t.id], doc });
  try { seen.r = { ...await paperKind(t.type).paper(t, { name: view.doc, tabs: doc.tabs }), id: t.id }; seen.error = null; }
  catch (e) { seen.error = e.message; seen.doc = null; }        // asked again next time
  if (view.paper[t.id] === seen && curTab()?.id === t.id) draw();
}

app.on('results', (sid) => {
  const t = curTab();
  if (!t) return;
  if (t.id === sid || (t.type === 'assembly' && t.instances.some((i) => i.studio === sid))) {
    draw();
    if (view.sheet === 'tree') renderTree();
  }
});
initRebuildLine();
app.watchBuild = watchBuild;
app.on('ghost', showStandins);
app.on('look', showStandins);
/** the model as far as it is built (standins.js) */
function showStandins() {
  const t = curTab();
  if (!t || !vpReady || paperKind(t.type)) return;
  const id = t.id, show = t.type === 'partStudio' ? [...(lookOf(id)?.parts || []), ...ghostsOf(id)].map((data) => ({ id: data.id, data }))
    : t.type === 'assembly' ? t.instances.filter((i) => instShown(t, i) && !app.results[i.studio]).flatMap((i) => standinsFor(i).map((s) => ({ ...s, id: `${i.id}/${s.data?.id}`, m: app.asmMats?.get(i.id) }))) : [];
  vp.setStandins(show);
  if (show.length && !view.fitted[id] && view.peek !== id) { view.peek = id; vp.fit(false); }
}
app.on('engine', (msg) => { if (app.engine === 'down') toast(`GromaCAD isn't answering${msg ? ': ' + msg : ''}`); });

// ------------------------------------------------------------ visibility (this phone only)
const shown = (t, kind, id, dflt) => { const v = view.vis[`${t.id}|${kind}|${id}`]; return v === undefined ? dflt : v; };
const partShown = (t, pid) => shown(t, 'p', pid, !t.hidden?.[pid]);
const featShown = (t, f) => shown(t, 'f', f.id, f.type === 'plane' ? f.visible !== false : sketchShown(f, usedSketches(t, app.results[t.id]?.errors)));
const instShown = (t, inst) => shown(t, 'i', inst.id, !inst.hidden);
function toggle(t, kind, id, now) { view.vis[`${t.id}|${kind}|${id}`] = !now; draw(); renderTree(); }

// ------------------------------------------------------------ drawing
function draw() {
  const t = curTab();
  if (!t || !vpReady) return;
  if (paperKind(t.type)) { setPaper(view.paper[t.id]?.r); showErrors(t); return; }
  if (t.type === 'assembly') drawAssembly(t); else drawStudio(t);
  showStandins();
  applySection();
  vp.applyHighlight();
  showErrors(t);
}

function drawStudio(t) {
  const res = app.results[t.id];
  const sketches = t.features.filter((f) => f.type === 'sketch' || CURVE_FEATURES.has(f.type)).map((f) => ({ id: f.id, name: f.name,
    entities: CURVE_FEATURES.has(f.type) ? [] : f.sketch ? toEngineEntities(f.sketch) : f.entities || [], visible: featShown(t, f) }));
  const datumNames = {};
  for (const f of t.features) if (f.type === 'plane') datumNames[f.id] = { name: f.name, hidden: !featShown(t, f) };
  const hidden = {};
  for (const p of res?.parts || []) if (!partShown(t, p.id)) hidden[p.id] = true;
  vp.setStudio(res, { colors: t.partColors, hidden, sketches, datumNames, matrices: studioPoseMats(t, res?.parts) });
  const pl = (n) => (view.planes == null ? planeShown(t, n, res) : view.planes);
  vp.setPlanesVisible({ Top: pl('Top'), Front: pl('Front'), Right: pl('Right') });
  if (view.planes === false) vp.origin.visible = false;
  if (res && !view.fitted[t.id]) { view.fitted[t.id] = true; vp.fit(false); }
}

function drawAssembly(t) {
  const { mats } = solveAssembly(t);
  app.asmMats = mats;
  const flat = flatInstances(t).map((i) => ({ ...i, hidden: i.hidden || !instShown(t, i) || (i.owner && !instShown(t, { id: i.owner, hidden: t.instances.find((x) => x.id === i.owner)?.hidden })) }));
  vp.setAssembly(flat, (inst) => {
    const st = tabById(inst.studio);
    const p = app.results[inst.studio]?.parts?.find((x) => x.id === inst.part);
    return p ? { data: p, color: st?.partColors?.[inst.part] } : null;
  }, mats);
  vp.origin.visible = view.planes !== false;
  const ready = t.instances.length && t.instances.every((i) => i.suppressed || app.results[i.studio] || !tabById(i.studio));
  if (ready && !view.fitted[t.id]) { view.fitted[t.id] = true; vp.fit(false); }
}

function showErrors(t) {
  const box = $('m-errors');
  if (paperKind(t.type)) {
    const p = view.paper[t.id], notes = p?.error ? [p.error] : p?.r?.notes || [];
    box.hidden = !notes.length;
    box.textContent = notes.join('\n');
    return;
  }
  const errs = t.type === 'partStudio' ? Object.keys(app.results[t.id]?.errors || {}) : [];
  box.hidden = !errs.length;
  if (errs.length) box.textContent = `${errs.length} feature${errs.length > 1 ? 's' : ''} failed to build. Open Tree for details.`;
}

// ------------------------------------------------------------ selection (tap)
function select(hit) {
  const t = curTab();
  if (!hit || !['face', 'edge', 'bigFaces', 'bigEdges'].includes(hit.data.kind)) { view.sel = null; app.selection = []; }
  else if (t.type === 'assembly') {
    const id = hit.data.owner || hit.data.inst;
    const inst = t.instances.find((i) => i.id === id);
    const sub = hit.data.owner ? ` › ${partName(tabById(inst?.studio) || t, hit.data.part)}` : '';
    view.sel = { kind: 'instance', id, label: (inst?.name || id) + sub };
    app.selection = [{ kind: 'instance', inst: id, key: 'I|' + id }];
  } else {
    const pid = hit.data.part;
    view.sel = { kind: 'part', id: pid, label: partName(t, pid) };
    app.selection = [{ kind: 'part', part: pid, key: 'P|' + pid }];
  }
  vp.applyHighlight();
  const chip = $('m-chip');
  chip.hidden = !view.sel;
  if (view.sel) chip.textContent = view.sel.label;
  if (view.sheet === 'tree') renderTree();
}
function selectId(kind, id, label) {
  if (view.sel?.id === id) { select(null); return; }
  view.sel = { kind, id, label };
  app.selection = [kind === 'part' ? { kind, part: id, key: 'P|' + id } : { kind, inst: id, key: 'I|' + id }];
  vp.applyHighlight();
  $('m-chip').hidden = false; $('m-chip').textContent = label;
  renderTree();
}

// ------------------------------------------------------------ touch navigation
// One finger turns the model about the point under it, two fingers pan and pinch-zoom, a tap selects a part,
// a double tap fits. Mouse and pen keep the desktop mapping (viewport.js).
function bindTouch() {
  const host = $('viewport');
  const pts = new Map();
  let g = null;           // current gesture
  let lastTap = 0;
  const two = () => { const [a, b] = [...pts.values()]; return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, d: Math.hypot(a.x - b.x, a.y - b.y) || 1 }; };
  const own = (e) => e.pointerType === 'touch';
  const onPaper = () => !!paperKind(curTab()?.type);        // a drawing moves and zooms; it has nothing to turn or pick
  host.addEventListener('pointerdown', (e) => {
    if (!own(e)) return;
    e.stopPropagation(); e.preventDefault();
    try { host.setPointerCapture(e.pointerId); } catch { /* synthetic or already gone */ }
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 1) {
      const hit = onPaper() ? null : vp.pick(e.clientX, e.clientY, ['face', 'edge']);
      g = { mode: 'orbit', x0: e.clientX, y0: e.clientY, t0: performance.now(), moved: false, multi: false,
        pivot: hit ? hit.point.clone() : vp.target.clone() };
    } else if (pts.size === 2 && g) {
      g.mode = 'pinch'; g.multi = true; g.prev = two();
    }
  }, true);
  host.addEventListener('pointermove', (e) => {
    if (!own(e)) return;
    e.stopPropagation();
    const p = pts.get(e.pointerId);
    if (!p || !g) return;
    const dx = e.clientX - p.x, dy = e.clientY - p.y;
    p.x = e.clientX; p.y = e.clientY;
    if (g.mode === 'orbit') {
      if (!g.moved && Math.hypot(e.clientX - g.x0, e.clientY - g.y0) < 8) return;
      g.moved = true;
      if (onPaper()) panPaper(dx, dy); else vp.rotateBy(dx, dy, g.pivot);
    } else if (g.mode === 'pinch' && pts.size >= 2) {
      const c = two();
      if (onPaper()) { panPaper(c.x - g.prev.x, c.y - g.prev.y); zoomPaper(c.x, c.y, c.d / g.prev.d); }
      else { vp.panBy(c.x - g.prev.x, c.y - g.prev.y); vp.zoomAt(c.x, c.y, c.d / g.prev.d); }
      g.prev = c;
    }
  }, true);
  const up = (e) => {
    if (!own(e)) return;
    e.stopPropagation();
    pts.delete(e.pointerId);
    if (!g) return;
    if (pts.size === 1 && g.mode === 'pinch') {      // one finger left: carry on turning from where it is
      g.mode = 'orbit-after';
      return;
    }
    if (pts.size) return;
    const tap = e.type === 'pointerup' && !g.moved && !g.multi && performance.now() - g.t0 < 400;
    g = null;
    if (!tap) return;
    const now = performance.now();
    if (now - lastTap < 320) { lastTap = 0; fitView(); return; }
    lastTap = now;
    if (onPaper()) return;
    select(vp.pick(e.clientX, e.clientY, ['face', 'edge']));
  };
  host.addEventListener('pointerup', up, true);
  host.addEventListener('pointercancel', up, true);
  // Safari: stop the page itself from zooming on a pinch
  document.addEventListener('gesturestart', (e) => e.preventDefault());
  // mouse: a plain click selects too (handy when testing on a computer)
  vp.onPick = (e, hit) => select(hit);
}

const fitView = () => (paperKind(curTab()?.type) ? fitPaper() : vp.fit());

// a mouse on a drawing: drag moves it, the wheel zooms
function bindPaperMouse() {
  const p = $('m-paper');
  p.addEventListener('pointerdown', (e) => { if (e.pointerType === 'mouse') { e.stopPropagation(); p.setPointerCapture(e.pointerId); } });
  p.addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse' && e.buttons) panPaper(e.movementX, e.movementY); });
  p.addEventListener('wheel', (e) => { e.preventDefault(); e.stopPropagation(); zoomPaper(e.clientX, e.clientY, Math.exp(-e.deltaY / 500)); }, { passive: false });
  window.addEventListener('resize', () => { if (paperKind(curTab()?.type)) fitPaper(); });        // the phone was turned
}

// ------------------------------------------------------------ bottom sheets
function openSheet(kind, title, html, short = false) {
  view.sheet = kind;
  $('m-sheet-title').textContent = title;
  $('m-sheet-body').innerHTML = html;
  $('m-sheet').classList.toggle('short', short);
  $('m-sheet').hidden = false;
  for (const b of document.querySelectorAll('.m-tool')) b.classList.toggle('on', b.dataset.act === kind);
}
function closeSheet() {
  view.sheet = null;
  $('m-sheet').hidden = true;
  for (const b of document.querySelectorAll('.m-tool')) b.classList.toggle('on', b.dataset.act === 'section' && !!view.section);
}
const eye = (on, data) => `<button class="m-eye" ${data} aria-label="${on ? 'Hide' : 'Show'}">${on ? icons.eye : icons.eyeOff}</button>`;
const ico = (name) => `<span class="i">${icons[name] || icons.part}</span>`;

function renderTree() {
  const t = curTab();
  if (!t) return;
  let h = '';
  if (t.type === 'partStudio') {
    const res = app.results[t.id];
    const errs = res?.errors || {};
    const rb = rollbackIndex(t);
    h += '<div class="m-group">Features</div>';
    if (!t.features.length) h += '<div class="m-empty">No features yet.</div>';
    t.features.forEach((f, i) => {
      const canHide = f.type === 'sketch' || f.type === 'plane' || CURVE_FEATURES.has(f.type);
      const on = canHide ? featShown(t, f) : true;
      const err = errs[f.id] || f.__exprError;
      h += `<div class="m-row${err ? ' err' : ''}${i >= rb ? ' rolled' : ''}${f.suppressed ? ' off' : ''}">${ico(f.type === 'standard' ? 'library' : f.type)}
        <span class="nm">${esc(f.name || f.type)}${err ? `<small>${esc(err)}</small>` : ''}</span>
        ${canHide ? eye(on, `data-f="${esc(f.id)}" data-on="${on ? 1 : 0}"`) : ''}</div>`;
      if (i === rb - 1 && rb < t.features.length) h += '<div class="m-group">Rolled back below here</div>';
    });
    const parts = res?.parts || [];
    h += `<div class="m-group">Parts (${parts.length})</div>`;
    if (!res) h += '<div class="m-empty">Building…</div>';
    for (const p of parts) {
      const on = partShown(t, p.id);
      const nm = partName(t, p.id, res);
      h += `<div class="m-row${on ? '' : ' off'}${view.sel?.id === p.id ? ' sel' : ''}" data-sel-part="${esc(p.id)}">${ico(p.surface ? 'fillSurface' : p.sheet ? (p.sheet.flat ? 'flatPattern' : 'sheetBase') : 'part')}
        <span class="nm">${esc(nm)}</span>
        ${p.sheet ? `<button class="m-mini" data-flat="${esc(p.id)}">Flat</button>` : ''}
        ${eye(on, `data-p="${esc(p.id)}" data-on="${on ? 1 : 0}"`)}</div>`;
    }
  } else {
    h += `<div class="m-group">Instances (${t.instances.length})</div>`;
    if (!t.instances.length) h += '<div class="m-empty">Nothing inserted yet.</div>';
    for (const inst of t.instances) {
      const on = instShown(t, inst);
      const missing = !tabById(inst.studio);
      h += `<div class="m-row${on && !inst.suppressed ? '' : ' off'}${missing ? ' err' : ''}${view.sel?.id === inst.id ? ' sel' : ''}" data-sel-inst="${esc(inst.id)}">${ico(inst.whole ? 'partStudio' : 'part')}
        <span class="nm">${esc(inst.name)}${inst.suppressed ? ' (suppressed)' : ''}${missing ? '<small>Its Part Design is missing</small>' : ''}</span>
        ${eye(on, `data-i="${esc(inst.id)}" data-on="${on ? 1 : 0}"`)}</div>`;
    }
    const mates = t.mates || [];
    if (mates.length) {
      h += `<div class="m-group">Mates (${mates.length})</div>`;
      for (const m of mates) h += `<div class="m-row${m.suppressed ? ' off' : ''}">${ico(m.type === 'fastened' ? 'mate' : m.type + 'Mate')}<span class="nm">${esc(m.name || m.type)}</span></div>`;
    }
  }
  const body = $('m-sheet-body');
  const keep = view.sheet === 'tree' ? body.scrollTop : 0;
  openSheet('tree', t.type === 'assembly' ? 'Assembly' : 'Part Design', h);
  body.scrollTop = keep;
}

function renderViews() {
  const t = curTab();
  const planesOn = view.planes == null ? (t?.type === 'assembly' || (!!t && ['Top', 'Front', 'Right'].some((n) => planeShown(t, n, app.results[t.id])))) : view.planes;
  const v = (k, l) => `<button class="m-chipbtn" data-view="${k}">${l}</button>`;
  openSheet('views', 'Views', `<div class="m-grid">${v('iso', 'Iso')}${v('front', 'Front')}${v('top', 'Top')}${v('right', 'Right')}
    ${v('back', 'Back')}${v('bottom', 'Bottom')}${v('left', 'Left')}<button class="m-chipbtn" data-act2="fit">Fit</button></div>
    <div class="m-row"><span class="nm">${t?.type === 'assembly' ? 'Origin' : 'Planes and origin'}</span>${eye(planesOn, `data-planes="1" data-on="${planesOn ? 1 : 0}"`)}</div>`, true);
}

// ------------------------------------------------------------ section view (this phone only, nothing saved)
const PLANE_N = { Top: [0, 0, 1], Front: [0, -1, 0], Right: [1, 0, 0] };
function sectionRange(plane) {
  const box = new THREE.Box3();
  for (const g of [vp.parts, vp.asm]) if (g.children.length) box.expandByObject(g);
  if (box.isEmpty()) return [-50, 50];
  const n = new THREE.Vector3(...PLANE_N[plane]);
  const ds = [];
  for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) ds.push(n.dot(new THREE.Vector3(x, y, z)));
  return [Math.min(...ds), Math.max(...ds)];
}
function applySection() {
  const s = view.section;
  vp.setSection(s ? { o: [0, 0, 0], n: PLANE_N[s.plane], offset: s.offset, flip: s.flip } : null);
}
function renderSection() {
  const s = view.section;
  const c = (k, l, on) => `<button class="m-chipbtn${on ? ' on' : ''}" data-sec="${k}">${l}</button>`;
  let h = `<div class="m-grid">${c('off', 'Off', !s)}${c('Top', 'Top', s?.plane === 'Top')}${c('Front', 'Front', s?.plane === 'Front')}${c('Right', 'Right', s?.plane === 'Right')}</div>`;
  if (s) {
    const [lo, hi] = sectionRange(s.plane);
    const step = Math.max((hi - lo) / 400, 0.01);
    h += `<div class="m-slider"><label><span>Offset</span><b id="m-secval">${s.offset.toFixed(1)} mm</b></label>
      <input type="range" id="m-secoff" min="${lo - step}" max="${hi + step}" step="${step}" value="${s.offset}"></div>
      <div class="m-grid"><button class="m-chipbtn${s.flip ? ' on' : ''}" data-sec="flip">Flip</button><button class="m-chipbtn" data-sec="mid">Middle</button>
      <button class="m-chipbtn" data-sec="look">Look at</button></div>`;
  }
  openSheet('section', 'Section view', h, true);
}

function renderTabPicker() {
  const tabs = app.doc?.tabs.filter(viewable) || [];
  openSheet('tabs', view.doc, tabs.map((t) => `<div class="m-row${t.id === app.activeTabId ? ' sel' : ''}" data-tab="${esc(t.id)}">
    ${ico(paperKind(t.type)?.icon || t.type)}<span class="nm">${esc(t.name)}</span></div>`).join('') || '<div class="m-empty">Nothing to show.</div>');
}

// ------------------------------------------------------------ flat pattern (sheet metal / foam board)
let flatZoom = 1;
async function showFlat(pid) {
  const t = curTab();
  toast('Unfolding…', 8000);
  let svg;
  try {
    const r = await engineFetch('/api/export', { features: engineFeatures(t.features), part: pid, format: 'svg', name: partName(t, pid) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || 'No flat pattern'); return; }
    svg = await r.text();
  } catch (e) { toast('Flat pattern failed: ' + e.message); return; }
  $('m-toast').hidden = true;
  $('m-full-title').textContent = `${partName(t, pid)} · flat`;
  const body = $('m-full-body');
  body.innerHTML = svg;
  const s = body.querySelector('svg');
  if (s) { s.removeAttribute('width'); s.removeAttribute('height'); s.style.width = '100%'; }
  flatZoom = 1;
  $('m-full').hidden = false;
}
function zoomFlat(f) {
  const s = $('m-full-body').querySelector('svg');
  if (!s) return;
  flatZoom = Math.min(Math.max(flatZoom * f, 1), 12);
  s.style.width = `${flatZoom * 100}%`;
}

// ------------------------------------------------------------ follow changes made on the computer
let pollTimer = 0;
function startPoll() { stopPoll(); pollTimer = setInterval(poll, 5000); }
function stopPoll() { clearInterval(pollTimer); pollTimer = 0; }
async function poll() {
  if (!view.doc || document.hidden) return;
  let docs;
  try { docs = await fetch('/api/docs').then((r) => (r.ok ? r.json() : null)); } catch { return; }
  const me = docs?.find((d) => d.name === view.doc);
  if (!me || me.modified === view.modified) return;
  view.modified = me.modified;
  const name = view.doc;
  let d;
  try { d = await api(`/api/doc?name=${encodeURIComponent(name)}`); } catch { return; }
  if (name !== view.doc) return;
  delete d._rev;
  if (JSON.stringify(d) === JSON.stringify(app.doc)) return;
  const results = app.results;
  const tab = app.activeTabId;
  for (const t of d.tabs) if (t.type === 'assembly') { t.instances ||= []; t.mates ||= []; applyAsmConfig(t); }
  app.doc = d;
  app.results = results;           // keep what is drawn until the rebuild answers (no blank flash)
  if (!d.tabs.some((t) => t.id === tab && viewable(t))) { takeDoc(d); return; }
  const t = curTab();
  $('m-tabname').textContent = t.name;
  rebuild(t);
  draw();
  if (view.sheet === 'tree') renderTree();
  toast('Updated from the computer', 1600);
}

// ------------------------------------------------------------ wiring
function wire() {
  for (const n of document.querySelectorAll('[data-icon]')) n.innerHTML = icons[n.dataset.icon] || '';
  $('m-back').innerHTML = BACK;
  $('m-sheet-close').innerHTML = CLOSE;
  $('m-full-close').innerHTML = CLOSE;
  $('m-filter').addEventListener('input', renderDocs);
  $('m-doclist').addEventListener('click', (e) => {
    const li = e.target.closest('[data-doc]');
    if (li) location.hash = new URLSearchParams({ doc: li.dataset.doc }).toString();
  });
  $('m-desktop').onclick = () => { sessionStorage.setItem('groma.desktop', '1'); location.href = 'index.html'; };
  $('m-back').onclick = () => { location.hash = ''; };
  $('m-tabpick').onclick = () => (view.sheet === 'tabs' ? closeSheet() : renderTabPicker());
  $('m-sheet-close').onclick = closeSheet;
  $('m-full-close').onclick = () => { $('m-full').hidden = true; $('m-full-body').innerHTML = ''; };
  $('m-full-in').onclick = () => zoomFlat(1.5);
  $('m-full-out').onclick = () => zoomFlat(1 / 1.5);
  $('m-chip').onclick = () => select(null);
  $('m-errors').onclick = () => { if (!paperKind(curTab()?.type)) renderTree(); };
  for (const b of document.querySelectorAll('.m-tool')) {
    b.onclick = () => {
      const act = b.dataset.act;
      if (act === 'fit') { fitView(); return; }
      if (view.sheet === act) { closeSheet(); return; }
      ({ tree: renderTree, views: renderViews, section: renderSection })[act]();
    };
  }
  $('m-sheet-body').addEventListener('click', (e) => {
    const t = curTab();
    const b = e.target.closest('button, [data-tab], [data-sel-part], [data-sel-inst]');
    if (!b || !t) return;
    const d = b.dataset;
    if (d.tab) { closeSheet(); if (d.tab !== app.activeTabId) switchTab(d.tab); return; }
    if (d.f) { toggle(t, 'f', d.f, d.on === '1'); return; }
    if (d.p) { toggle(t, 'p', d.p, d.on === '1'); return; }
    if (d.i) { toggle(t, 'i', d.i, d.on === '1'); return; }
    if (d.flat) { showFlat(d.flat); return; }
    if (d.selPart) { selectId('part', d.selPart, partName(t, d.selPart)); return; }
    if (d.selInst) { selectId('instance', d.selInst, t.instances.find((i) => i.id === d.selInst)?.name || d.selInst); return; }
    if (d.view) { vp.setView(d.view); setTimeout(() => vp.fit(), 300); return; }
    if (d.act2 === 'fit') { vp.fit(); return; }
    if (d.planes) {
      view.planes = d.on !== '1';
      draw(); renderViews(); return;
    }
    if (d.sec) {
      const s = view.section;
      if (d.sec === 'off') view.section = null;
      else if (d.sec === 'flip') s.flip = !s.flip;
      else if (d.sec === 'mid') { const [lo, hi] = sectionRange(s.plane); s.offset = (lo + hi) / 2; }
      else if (d.sec === 'look') { const n = PLANE_N[s.plane]; vp.setView({ dir: new THREE.Vector3(...n).multiplyScalar(s.flip ? -1 : 1), up: new THREE.Vector3(...(s.plane === 'Top' ? [0, 1, 0] : [0, 0, 1])) }); }
      else { const [lo, hi] = sectionRange(d.sec); view.section = { plane: d.sec, offset: (lo + hi) / 2, flip: false }; }
      applySection();
      renderSection();
    }
  });
  $('m-sheet-body').addEventListener('input', (e) => {
    if (e.target.id !== 'm-secoff' || !view.section) return;
    view.section.offset = +e.target.value;
    $('m-secval').textContent = `${view.section.offset.toFixed(1)} mm`;
    vp.setSection({ o: [0, 0, 0], n: PLANE_N[view.section.plane], offset: view.section.offset, flip: view.section.flip }, { apply: false });
    vp.updateSectionCaps();
    vp.requestRender();
  });
  window.addEventListener('hashchange', route);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && view.doc) poll(); });
}

wire();
bindPaperMouse();
loadPhonePlugins(api).then(route);
