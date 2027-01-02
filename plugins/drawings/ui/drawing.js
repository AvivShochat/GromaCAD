// Drawings plugin: the Drawing tab, a technical drawing sheet. The engine (plugins/drawings/engine/drawing.py) projects the views with hidden-line removal
// and lays out the whole sheet (views, dimensions, notes, balloons, parts list, title block) as SVG; this module shows
// it, lets you pan and zoom, place and drag views and annotations, and exports PDF, DXF and SVG.
//
// Views keep their geometry in their own 2D coordinates (model mm, x right, y up on the paper); dimensions, balloons,
// section lines and detail circles are stored in those coordinates, so they move with their view and follow the model.
import { activeTab, app, commit, tabById } from '/js/plugin-sdk.js';
import { contextMenu, el, engineFetch, ico, modal, toast, uid } from '/js/plugin-sdk.js';

const dw = { res: {}, seq: {}, key: {}, view: {}, sel: null, tool: null, hooks: {} };
const SVGNS = 'http://www.w3.org/2000/svg';

export const SHEET_SIZES = ['A4', 'A3', 'A2', 'A1', 'A0', 'Letter', 'Tabloid', 'ANSI C', 'ANSI D'];
export const SCALE_LIST = ['auto', '10:1', '5:1', '2:1', '1:1', '1:2', '1:5', '1:10', '1:20', '1:50', '1:100'];
const ORIENTS = [['front', 'Front'], ['top', 'Top'], ['right', 'Right'], ['back', 'Back'], ['bottom', 'Bottom'], ['left', 'Left'], ['iso', 'Isometric']];

export function setDrawingHooks(h) { Object.assign(dw.hooks, h); }
export const isDrawing = (t) => t?.type === 'drawing';
export const drawingResult = (t) => dw.res[t.id];

export function newDrawingTab(d) {
  const n = d.tabs.filter((t) => t.type === 'drawing').length + 1;
  return { id: uid('T'), type: 'drawing', name: `Drawing ${n}`,
    sheet: { size: 'A3', orient: 'landscape', angle: 'first', scale: 'auto', decimals: 1 },
    title: { title: '', number: '', author: '', date: '', material: '', tolerance: 'ISO 2768-m' },
    views: [], dims: [], notes: [], balloons: [], partsList: { show: false, cols: ['item', 'name', 'qty', 'size', 'material', 'totalMass'] } };
}

// ------------------------------------------------------------ host element
function host() {
  let h = document.getElementById('sheetHost');
  if (h) return h;
  const vpEl = document.getElementById('viewport');
  h = el('div', { id: 'sheetHost', tabindex: '0' });
  const wrap = el('div', { class: 'sheet-wrap' });
  const paper = el('div', { class: 'sheet-svg' });
  const over = document.createElementNS(SVGNS, 'svg');
  over.setAttribute('class', 'sheet-over');
  wrap.append(paper, over);
  const msg = el('div', { class: 'sheet-msg', hidden: true });
  h.append(wrap, msg);
  vpEl.append(h);
  bindEvents(h);
  return h;
}
const parts = () => { const h = host(); return { h, wrap: h.querySelector('.sheet-wrap'), paper: h.querySelector('.sheet-svg'), over: h.querySelector('.sheet-over'), msg: h.querySelector('.sheet-msg')}; };

export function showDrawing(on) {
  document.getElementById('viewport').classList.toggle('drawing-on', !!on);
  if (!on) { const h = document.getElementById('sheetHost'); if (h) h.hidden = true; cancelTool(); return; }
  host().hidden = false;
}

// ------------------------------------------------------------ rebuild
export function refreshDrawing(t) {
  showDrawing(true);
  if (dw.res[t.id]) paint(t);
  request(t);
}

function docForEngine() {
  // the engine needs the drawing and every tab a view can show (Part Designs, assemblies, libraries)
  return { name: app.docName, tabs: app.doc.tabs.filter((x) => x.type !== 'simulation' && x.type !== 'generative' || true) };
}

async function request(t, force = false) {
  const doc = docForEngine();
  const key = JSON.stringify(doc.tabs);
  if (!force && dw.key[t.id] === key && dw.res[t.id]) return;
  dw.key[t.id] = key;
  const my = (dw.seq[t.id] || 0) + 1;
  dw.seq[t.id] = my;
  if (!t.views?.length) { dw.res[t.id] = null; paintEmpty(t); }
  let r;
  try {
    r = await engineFetch('/api/p/drawings/render', { doc, tab: t.id }).then((x) => x.json());
  } catch (e) {
    r = { error: 'The engine could not be reached: ' + e.message };
  }
  if (dw.seq[t.id] !== my) return;
  if (r.error) { dw.key[t.id] = null; showMsg(r.error); return; }
  dw.res[t.id] = r;
  if (activeTab().id === t.id) { paint(t); dw.hooks.renderPanel?.(); }
}

function showMsg(s) { const { msg } = parts(); msg.hidden = !s; msg.textContent = s || ''; }

function paintEmpty(t) {
  const { paper, over } = parts();
  paper.innerHTML = '';
  over.innerHTML = '';
  showMsg(t.views?.length ? '' : 'Empty sheet. Click "Base view" in the toolbar to add views of a Part Design or an assembly.');
}

function paint(t) {
  const r = dw.res[t.id];
  if (!r) { paintEmpty(t); return; }
  const { paper, over, wrap } = parts();
  paper.innerHTML = r.svg;
  const svg = paper.querySelector('svg');
  svg.setAttribute('width', r.W);
  svg.setAttribute('height', r.H);
  over.setAttribute('viewBox', `0 0 ${r.W} ${r.H}`);
  over.setAttribute('width', r.W);
  over.setAttribute('height', r.H);
  wrap.style.width = r.W + 'px';
  wrap.style.height = r.H + 'px';
  const errs = (r.errors || []).map((e) => e.message);
  showMsg(errs.length ? errs.join('\n') : (t.views?.length ? '' : 'Empty sheet. Click "Base view" in the toolbar.'));
  const v = dw.view[t.id];
  if (!v || v.W !== r.W || v.H !== r.H) fit(t);
  else applyView(t);
  markSelection();
}

export function fit(t = activeTab()) {
  const r = dw.res[t.id];
  const { h } = parts();
  if (!r) return;
  const bw = h.clientWidth || 800, bh = h.clientHeight || 600;
  const z = Math.min(bw / r.W, bh / r.H) * 0.94;
  dw.view[t.id] = { W: r.W, H: r.H, z, x: (bw - r.W * z) / 2, y: (bh - r.H * z) / 2 };
  applyView(t);
}

// get_view / set_view of an AI agent: zoom and centre of the sheet, and what is selected on it
export function sheetView(t, spec) {
  if (spec?.fit) fit(t);
  const v = dw.view[t.id], { h } = parts();
  if (!v) return { note: 'the sheet is still being drawn' };
  const bw = h.clientWidth, bh = h.clientHeight, mid = () => [(bw / 2 - v.x) / v.z, (bh / 2 - v.y) / v.z];
  if (spec?.zoom || spec?.center) {
    const c = spec.center || mid();
    v.z = Math.min(Math.max(v.z * (spec.zoom || 1), 0.05), 60);
    v.x = bw / 2 - c[0] * v.z; v.y = bh / 2 - c[1] * v.z;
    applyView(t);
  }
  return { sheet: [v.W, v.H], center: mid().map((x) => +x.toFixed(1)), mm_top_to_bottom: +(bh / v.z).toFixed(1), selected: dw.sel || null };
}

function applyView(t) {
  const v = dw.view[t.id];
  if (!v) return;
  parts().wrap.style.transform = `translate(${v.x}px, ${v.y}px) scale(${v.z})`;
}

function markSelection() {
  const { paper } = parts();
  paper.querySelectorAll('.dw-sel').forEach((g) => g.classList.remove('dw-sel'));
  if (dw.sel) paper.querySelectorAll(`g[data-k="${CSS.escape(dw.sel)}"]`).forEach((g) => g.classList.add('dw-sel'));
}

// ------------------------------------------------------------ geometry helpers
function sheetPt(e) {
  const t = activeTab();
  const v = dw.view[t.id];
  const r = parts().h.getBoundingClientRect();
  return [(e.clientX - r.left - v.x) / v.z, (e.clientY - r.top - v.y) / v.z];
}
const metaOf = (id) => (dw.res[activeTab().id]?.views || []).find((v) => v.id === id && v.at);
const toLocal = (m, p) => [(p[0] - m.at[0]) / m.scale + m.c[0], -(p[1] - m.at[1]) / m.scale + m.c[1]];
const toSheet = (m, q) => [m.at[0] + (q[0] - m.c[0]) * m.scale, m.at[1] - (q[1] - m.c[1]) * m.scale];
const d2 = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const pxTol = () => 9 / (dw.view[activeTab().id]?.z || 1);     // 9 screen pixels in sheet mm

function viewAt(p, pad = 4) {
  const vs = (dw.res[activeTab().id]?.views || []).filter((m) => m.box && p[0] >= m.box[0] - pad && p[0] <= m.box[2] + pad && p[1] >= m.box[1] - pad && p[1] <= m.box[3] + pad);
  vs.sort((a, b) => (a.box[2] - a.box[0]) * (a.box[3] - a.box[1]) - (b.box[2] - b.box[0]) * (b.box[3] - b.box[1]));
  return vs[0] || null;
}

// what is under the cursor in a view: a point (vertex / centre), a circle, or a straight edge
function pickIn(m, p, { points = true, circles = true, lines = true } = {}) {
  const q = toLocal(m, p);
  const tol = pxTol() / m.scale;
  if (points) {
    let best = null, bd = tol;
    for (const s of m.snaps || []) { const d = d2(q, s); if (d < bd) { bd = d; best = s; } }
    if (best) return { kind: 'point', q: best, m };
  }
  if (circles) {
    let best = null, bd = tol;
    for (const c of m.circles || []) { const d = Math.abs(d2(q, c) - c[2]); if (d < bd) { bd = d; best = c; } }
    if (best) return { kind: 'circle', c: best, m };
  }
  if (lines) {
    let best = null, bd = tol;
    for (const l of m.lines || []) {
      const a = [l[0], l[1]], b = [l[2], l[3]];
      const dx = b[0] - a[0], dy = b[1] - a[1], L2 = dx * dx + dy * dy;
      const u = Math.max(0, Math.min(1, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / (L2 || 1)));
      const d = d2(q, [a[0] + dx * u, a[1] + dy * u]);
      if (d < bd) { bd = d; best = [a, b]; }
    }
    if (best) return { kind: 'line', a: best[0], b: best[1], m };
  }
  return null;
}

// ------------------------------------------------------------ overlay (previews while a tool runs)
function ov(tag, attrs) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  parts().over.append(n);
  return n;
}
const clearOv = () => { parts().over.innerHTML = ''; };
function markPick(pk) {
  if (!pk) return;
  const z = dw.view[activeTab().id].z;
  const w = 2 / z;
  if (pk.kind === 'point') { const s = toSheet(pk.m, pk.q); ov('circle', { cx: s[0], cy: s[1], r: 5 / z, class: 'ov-pt', 'stroke-width': w }); }
  if (pk.kind === 'circle') { const s = toSheet(pk.m, pk.c); ov('circle', { cx: s[0], cy: s[1], r: pk.c[2] * pk.m.scale, class: 'ov-hi', 'stroke-width': w }); }
  if (pk.kind === 'line') { const a = toSheet(pk.m, pk.a), b = toSheet(pk.m, pk.b); ov('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: 'ov-hi', 'stroke-width': w }); }
}
function ovBox(m, cx, cy, cls = 'ov-ghost') {
  const w = m.box[2] - m.box[0], h = m.box[3] - m.box[1];
  ov('rect', { x: cx - w / 2, y: cy - h / 2, width: w, height: h, class: cls, 'stroke-width': 1 / dw.view[activeTab().id].z });
}

// ------------------------------------------------------------ tools
const TOOL_HINT = {
  projected: 'Projected view: click a view, then move to its side and click to place',
  section: 'Section view: click the first point of the cut line on a view, then the second point',
  detail: 'Detail view: click the centre of the area to enlarge, then click to set its size',
  dim: 'Dimension: click two points, an edge, a circle, or two edges for an angle; then click to place the text',
  note: 'Note: click where the note goes',
  balloon: 'Balloon: click a part in a view, then click where the balloon goes',
};

export function startTool(name) {
  cancelTool();
  dw.tool = { name, step: 0 };
  if (name === 'projected' && dw.sel?.startsWith('v:')) { dw.tool.parent = dw.sel.slice(2); dw.tool.step = 1; }
  parts().h.classList.add('tool-on');
  toast(TOOL_HINT[name] || '', 4000);
  dw.hooks.refreshToolbar?.();
}
export function cancelTool() {
  if (!dw.tool) return false;
  dw.tool = null;
  const h = document.getElementById('sheetHost');
  if (h) { h.classList.remove('tool-on'); clearOv(); }
  dw.hooks.refreshToolbar?.();
  return true;
}
export const activeDrawingTool = () => dw.tool?.name || null;

const set = (fn) => commit((d) => fn(d.tabs.find((x) => x.id === activeTab().id)), { regen: false });

function axisDir(m, p) {
  const dx = p[0] - m.at[0], dy = p[1] - m.at[1];
  const a = Math.atan2(-dy, dx) * 180 / Math.PI;       // up on paper is +
  const sector = Math.round(((a + 360) % 360) / 45) % 8;
  return ['right', 'ur', 'above', 'ul', 'left', 'dl', 'below', 'dr'][sector];
}

function toolMove(p, e) {
  const T = dw.tool;
  clearOv();
  const m = T.parent ? metaOf(T.parent) : null;
  if (T.name === 'projected') {
    if (!m) { const vm = viewAt(p); if (vm) ovBox(vm, vm.at[0], vm.at[1], 'ov-hi-box'); return; }
    const pos = axisDir(m, p);
    const c = ['left', 'right'].includes(pos) ? [p[0], m.at[1]] : ['above', 'below'].includes(pos) ? [m.at[0], p[1]] : p;
    ovBox(m, c[0], c[1]);
    return;
  }
  if (T.name === 'section' || T.name === 'detail' || T.name === 'balloon') {
    const vm = m || viewAt(p);
    if (!vm) return;
    if (!m) ovBox(vm, vm.at[0], vm.at[1], 'ov-hi-box');
    let q = toLocal(vm, p);
    const pk = pickIn(vm, p, { circles: false, lines: false });
    if (pk && T.name !== 'balloon') { q = pk.q; markPick(pk); }
    if (T.name === 'section' && T.a) {
      if (!pk) {     // lock horizontal / vertical
        if (Math.abs(q[1] - T.a[1]) * vm.scale < 3) q = [q[0], T.a[1]];
        else if (Math.abs(q[0] - T.a[0]) * vm.scale < 3) q = [T.a[0], q[1]];
      }
      const A = toSheet(vm, T.a), B = toSheet(vm, q);
      ov('line', { x1: A[0], y1: A[1], x2: B[0], y2: B[1], class: 'ov-cut', 'stroke-width': 0.5 });
      T.b = q;
    }
    if (T.name === 'detail' && T.c) {
      const C = toSheet(vm, T.c);
      ov('circle', { cx: C[0], cy: C[1], r: d2(C, p), class: 'ov-cut', 'stroke-width': 0.4 });
    }
    if (T.name === 'balloon' && T.p) {
      const P = toSheet(vm, T.p);
      ov('line', { x1: P[0], y1: P[1], x2: p[0], y2: p[1], class: 'ov-hi', 'stroke-width': 0.3 });
      ov('circle', { cx: p[0], cy: p[1], r: 4.5, class: 'ov-hi', 'stroke-width': 0.3 });
    }
    T.cur = q;
    return;
  }
  if (T.name === 'dim') {
    const vm = m || viewAt(p);
    if (!vm) return;
    if (T.step === 0 || (T.step === 1 && T.first.kind === 'point')) {
      const pk = pickIn(vm, p);
      markPick(pk);
      if (T.step === 1) markPick(T.first);
      return;
    }
    // placing
    markPick(T.first);
    if (T.second) markPick(T.second);
    const pk = T.first.kind === 'line' && !T.second ? pickIn(vm, p, { points: false, circles: false }) : null;
    if (pk && !(pk.a[0] === T.first.a[0] && pk.a[1] === T.first.a[1] && pk.b[0] === T.first.b[0])) markPick(pk);
    const spec = dimSpec(T, vm, p, e);
    if (spec) {
      const z = dw.view[activeTab().id].z;
      ov('text', { x: p[0], y: p[1] - 2, class: 'ov-text', 'font-size': 3.5, 'text-anchor': 'middle' }).textContent = dimPreviewText(spec);
      ov('circle', { cx: p[0], cy: p[1], r: 1.5 / z * 2, class: 'ov-pt', 'stroke-width': 1 / z });
    }
  }
}

function dimSpec(T, m, p, e) {
  const t = toLocal(m, p);
  const f = T.first;
  if (f.kind === 'circle') return { kind: e?.shiftKey || !f.c[3] ? 'radius' : 'diameter', c: [f.c[0], f.c[1]], r: f.c[2], t };
  let a, b;
  if (f.kind === 'line' && T.second?.kind === 'line') {
    // angle between two edges: vertex where they meet
    const [p1, p2] = [f.a, f.b], [p3, p4] = [T.second.a, T.second.b];
    const den = (p1[0] - p2[0]) * (p3[1] - p4[1]) - (p1[1] - p2[1]) * (p3[0] - p4[0]);
    if (Math.abs(den) < 1e-9) return null;
    const u = ((p1[0] - p3[0]) * (p3[1] - p4[1]) - (p1[1] - p3[1]) * (p3[0] - p4[0])) / den;
    const c = [p1[0] + u * (p2[0] - p1[0]), p1[1] + u * (p2[1] - p1[1])];
    const far = (x, y) => (d2(x, c) > d2(y, c) ? x : y);
    return { kind: 'angle', c, a: far(p1, p2), b: far(p3, p4), t };
  }
  if (f.kind === 'line') { a = f.a; b = f.b; } else { a = f.q; b = T.second?.q; }
  if (!a || !b) return null;
  const A = toSheet(m, a), B = toSheet(m, b);
  const inX = p[0] > Math.min(A[0], B[0]) && p[0] < Math.max(A[0], B[0]);
  const inY = p[1] > Math.min(A[1], B[1]) && p[1] < Math.max(A[1], B[1]);
  let kind = 'aligned';
  if (Math.abs(A[1] - B[1]) < 1e-6) kind = 'h';
  else if (Math.abs(A[0] - B[0]) < 1e-6) kind = 'v';
  else if (inX && !inY) kind = 'h';
  else if (inY && !inX) kind = 'v';
  return { kind, a, b, t };
}

function dimPreviewText(s) {
  const dec = activeTab().sheet?.decimals ?? 1;
  const f = (v) => String(+v.toFixed(dec));
  if (s.kind === 'diameter') return 'Ø' + f(2 * s.r);
  if (s.kind === 'radius') return 'R' + f(s.r);
  if (s.kind === 'angle') {
    let ang = Math.abs(Math.atan2(s.a[1] - s.c[1], s.a[0] - s.c[0]) - Math.atan2(s.b[1] - s.c[1], s.b[0] - s.c[0])) * 180 / Math.PI;
    if (ang > 180) ang = 360 - ang;
    return f(ang) + '°';
  }
  if (s.kind === 'h') return f(Math.abs(s.b[0] - s.a[0]));
  if (s.kind === 'v') return f(Math.abs(s.b[1] - s.a[1]));
  return f(d2(s.a, s.b));
}

// A dimension, balloon, section line, detail circle or note arrow remembers what the view it lies on looks like now: that is
// how its place is found again when the model changes (engine/anchors.py, holders() there is the same list). Balloons and the
// like from before drawings kept this get it here too. Looks nothing needs any more go.
function holders(x) {
  return [...(x.dims || []).map((d) => [d, d.view, true]), ...(x.balloons || []).map((b) => [b, b.view]),
    ...(x.views || []).filter((v) => v.kind === 'section' || v.kind === 'detail').map((v) => [v, v.parent]),
    ...(x.notes || []).filter((n) => n.leader).map((n) => [n.leader, n.leader.view])];
}
function keepLook(x, d) {
  const all = holders(x);
  for (const [y, view, dim] of all) {
    if (y !== d && (dim || y.look)) continue;
    const look = metaOf(view)?.look;
    delete y.look;
    if (look) { y.look = look.id; (x.looks ||= {})[look.id] = look; }
  }
  const used = new Set(all.map(([y]) => y.look));
  for (const id of Object.keys(x.looks || {})) if (!used.has(id)) delete x.looks[id];
}

// "Keep it": what lost its place stays where it is drawn now
function keepIt(e) {
  const [kind, id] = e.on.split(':');
  set((x) => {
    const q = (x[{ d: 'dims', b: 'balloons', n: 'notes', v: 'views' }[kind]] || []).find((y) => y.id === id);
    const y = q?.leader || q;
    if (y) { Object.assign(y, e.now); keepLook(x, y); }
  });
}

// the part under a balloon's tip: the balloon stays with it. Asked on the first click, so that it is there by the second
const partAt = (t, vm, p) => Promise.race([
  engineFetch('/api/p/drawings/pick', { doc: docForEngine(), tab: t.id, view: vm.id, p }).then((r) => r.json()).then((r) => r.part || null).catch(() => null),
  new Promise((done) => setTimeout(done, 3000, null))]);

async function toolClick(p, e) {
  const T = dw.tool;
  const t = activeTab();
  if (T.name === 'projected') {
    if (!T.parent) { const vm = viewAt(p); if (vm) { T.parent = vm.id; T.step = 1; } return; }
    const m = metaOf(T.parent);
    if (!m) { cancelTool(); return; }
    const pos = axisDir(m, p);
    const v = { id: uid('V'), kind: 'projected', parent: m.id, pos };
    if (pos === 'left' || pos === 'right') v.off = p[0] - m.at[0];
    else if (pos === 'above' || pos === 'below') v.off = p[1] - m.at[1];
    else v.at = p;
    set((x) => x.views.push(v));
    dw.sel = 'v:' + v.id;
    T.step = 1;      // keep placing more views from the same parent; Esc stops
    return;
  }
  if (T.name === 'section' || T.name === 'detail' || T.name === 'balloon') {
    const vm = T.parent ? metaOf(T.parent) : viewAt(p);
    if (!vm) { toast('Click inside a view'); return; }
    T.parent = vm.id;
    toolMove(p, e);
    const q = T.cur;
    if (T.name === 'section') {
      if (!T.a) { T.a = q; return; }
      if (d2(T.a, T.b) * vm.scale < 2) return;
      const v = { id: uid('V'), kind: 'section', parent: vm.id, cut: { a: T.a, b: T.b } };
      set((x) => { x.views.push(v); keepLook(x, v); });
      dw.sel = 'v:' + v.id;
      cancelTool();
      return;
    }
    if (T.name === 'detail') {
      if (!T.c) { T.c = q; return; }
      const r = d2(toSheet(vm, T.c), p) / vm.scale;
      if (r * vm.scale < 2) return;
      const v = { id: uid('V'), kind: 'detail', parent: vm.id, c: T.c, r: +r.toFixed(3), k: 2 };
      set((x) => { x.views.push(v); keepLook(x, v); });
      dw.sel = 'v:' + v.id;
      cancelTool();
      return;
    }
    if (!T.p) { T.p = toLocal(vm, p); T.part = partAt(t, vm, T.p); return; }
    const b = { id: uid('B'), view: vm.id, p: T.p, t: toLocal(vm, p) };
    const asked = T.part;
    T.p = null;      // next balloon
    const part = await asked;
    if (activeTab().id !== t.id) return;
    if (part) b.part = part;
    set((x) => { (x.balloons ||= []).push(b); keepLook(x, b); });
    return;
  }
  if (T.name === 'note') {
    const text = await askText('Note', '');
    if (text) set((x) => { (x.notes ||= []).push({ id: uid('N'), at: p, text }); });
    cancelTool();
    return;
  }
  if (T.name === 'dim') {
    const vm = T.parent ? metaOf(T.parent) : viewAt(p);
    if (!vm) return;
    if (T.step === 0) {
      const pk = pickIn(vm, p);
      if (!pk) return;
      T.parent = vm.id;
      T.first = pk;
      T.step = pk.kind === 'point' ? 1 : 2;
      return;
    }
    if (T.step === 1) {
      const pk = pickIn(vm, p, { circles: false, lines: false });
      if (!pk || (pk.q[0] === T.first.q[0] && pk.q[1] === T.first.q[1])) return;
      T.second = pk;
      T.step = 2;
      return;
    }
    if (T.first.kind === 'line' && !T.second) {
      const pk = pickIn(vm, p, { points: false, circles: false });
      if (pk && !(pk.a[0] === T.first.a[0] && pk.a[1] === T.first.a[1] && pk.b[0] === T.first.b[0] && pk.b[1] === T.first.b[1])) { T.second = pk; return; }
    }
    const spec = dimSpec(T, vm, p, e);
    if (!spec) { toast('Those edges are parallel'); return; }
    const d = { id: uid('D'), view: vm.id, ...spec };
    set((x) => { (x.dims ||= []).push(d); keepLook(x, d); });
    dw.tool = { name: 'dim', step: 0 };
    clearOv();
  }
}

// ------------------------------------------------------------ mouse
function bindEvents(h) {
  let pan = null, drag = null, downAt = null;
  h.addEventListener('contextmenu', (e) => e.preventDefault());
  h.addEventListener('wheel', (e) => {
    e.preventDefault();
    const t = activeTab();
    const v = dw.view[t.id];
    if (!v) return;
    const r = h.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const k = Math.exp(-e.deltaY * 0.0015);
    const z = Math.max(0.2, Math.min(60, v.z * k));
    v.x = mx - (mx - v.x) * z / v.z;
    v.y = my - (my - v.y) * z / v.z;
    v.z = z;
    applyView(t);
    if (dw.tool) toolMove(sheetPt(e), e);
  }, { passive: false });
  h.addEventListener('mousedown', (e) => {
    h.focus();
    const t = activeTab();
    if (!dw.view[t.id]) return;
    downAt = [e.clientX, e.clientY];
    if (e.button === 1 || e.button === 2) { pan = { x: e.clientX, y: e.clientY, moved: false, button: e.button }; e.preventDefault(); return; }
    if (e.button !== 0) return;
    const p = sheetPt(e);
    if (dw.tool) { toolClick(p, e); return; }
    const k = hitKey(e);
    if (!k) { select(null); return; }
    select(k);
    drag = { k, p0: p, moved: false };
  });
  window.addEventListener('mousemove', (e) => {
    const t = activeTab();
    if (!isDrawing(t) || !dw.view[t.id]) return;
    if (pan) {
      const v = dw.view[t.id];
      v.x += e.clientX - pan.x; v.y += e.clientY - pan.y;
      pan.x = e.clientX; pan.y = e.clientY; pan.moved = true;
      applyView(t);
      return;
    }
    const p = sheetPt(e);
    if (drag) {
      if (!drag.moved && Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) < 3) return;
      drag.moved = true;
      dragMove(drag, p);
      return;
    }
    if (dw.tool && e.target.closest?.('#sheetHost')) toolMove(p, e);
  });
  window.addEventListener('mouseup', (e) => {
    const t = activeTab();
    if (pan) {
      const was = pan; pan = null;
      if (was.button === 2 && !was.moved && isDrawing(t)) openMenu(e);
      return;
    }
    if (drag) {
      const d = drag; drag = null;
      if (d.moved) dragEnd(d, sheetPt(e));
    }
  });
  h.addEventListener('dblclick', (e) => {
    if (dw.tool) return;
    const k = hitKey(e);
    if (k) editItem(k);
  });
}

// thin lines are hard to hit: look a few pixels around the cursor too
function hitKey(e) {
  const at = (x, y) => {
    for (const n of document.elementsFromPoint(x, y)) {
      const k = n.closest?.('#sheetHost g[data-k]')?.dataset.k;
      if (k && k !== 'frame') return k;
    }
    return null;
  };
  const k0 = at(e.clientX, e.clientY);
  if (k0) return k0;
  for (const r of [3, 6]) {
    for (let i = 0; i < 8; i++) {
      const a = i * Math.PI / 4;
      const k = at(e.clientX + r * Math.cos(a), e.clientY + r * Math.sin(a));
      if (k) return k;
    }
  }
  return null;
}

function select(k) {
  dw.sel = k;
  markSelection();
  dw.hooks.renderPanel?.();
}
export const drawingSelection = () => dw.sel;
export function selectDrawingItem(k) { select(k); }

// moving a view drags its projected children and its annotations along
function movingKeys(t, k) {
  const out = [k];
  if (!k.startsWith('v:')) return out;
  const ids = [k.slice(2)];
  for (let i = 0; i < ids.length; i++) {
    for (const v of t.views) if (v.parent === ids[i] && v.kind === 'projected') { ids.push(v.id); out.push('v:' + v.id); }
  }
  for (const d of t.dims || []) if (ids.includes(d.view)) out.push('d:' + d.id);
  for (const b of t.balloons || []) if (ids.includes(b.view)) out.push('b:' + b.id);
  return out;
}

function dragDelta(d, p) {
  const t = activeTab();
  let dx = p[0] - d.p0[0], dy = p[1] - d.p0[1];
  if (d.k.startsWith('v:')) {
    const v = t.views.find((x) => 'v:' + x.id === d.k);
    if (v?.kind === 'projected' && v.off !== undefined) { if (v.pos === 'left' || v.pos === 'right') dy = 0; else dx = 0; }
  }
  return [dx, dy];
}

function dragMove(d, p) {
  const t = activeTab();
  const [dx, dy] = dragDelta(d, p);
  const { paper } = parts();
  for (const k of movingKeys(t, d.k)) paper.querySelectorAll(`g[data-k="${CSS.escape(k)}"]`).forEach((g) => g.setAttribute('transform', `translate(${dx} ${dy})`));
}

function dragEnd(d, p) {
  const t = activeTab();
  const r = dw.res[t.id];
  const [dx, dy] = dragDelta(d, p);
  const [kind, id] = d.k.includes(':') ? d.k.split(':') : [d.k, null];
  set((x) => {
    if (kind === 'v') {
      const v = x.views.find((q) => q.id === id);
      const m = metaOf(id);
      if (!v || !m) return;
      if (v.kind === 'projected' && (v.pos === 'left' || v.pos === 'right')) v.off = m.at[0] + dx - metaOf(v.parent).at[0];
      else if (v.kind === 'projected' && (v.pos === 'above' || v.pos === 'below')) v.off = m.at[1] + dy - metaOf(v.parent).at[1];
      else v.at = [m.at[0] + dx, m.at[1] + dy];
    } else if (kind === 'd' || kind === 'b') {
      const it = (kind === 'd' ? x.dims : x.balloons).find((q) => q.id === id);
      const m = it && metaOf(it.view);
      if (!m) return;
      const tip = kind === 'b' && it.p && r.tips?.[id];
      let t0 = it.t || it.p || m.c;
      if (tip && d2(tip, it.p) > 1e-9) {          // its tip followed the model, and its number with it: it counts from here now
        t0 = [t0[0] + tip[0] - it.p[0], t0[1] + tip[1] - it.p[1]];
        it.p = tip;
        keepLook(x, it);
      }
      const s = toSheet(m, t0);
      it.t = toLocal(m, [s[0] + dx, s[1] + dy]);
    } else if (kind === 'n') {
      const n = x.notes.find((q) => q.id === id);
      if (n) n.at = [n.at[0] + dx, n.at[1] + dy];
    } else if (kind === 'pl') {
      x.partsList = { ...(x.partsList || {}), at: [r.plAt[0] + dx, r.plAt[1] + dy] };
    }
  });
}

function openMenu(e) {
  const t = activeTab();
  const k = hitKey(e);
  const items = [];
  if (k && k !== 'frame') {
    select(k);
    items.push({ label: 'Edit…', icon: 'edit', action: () => editItem(k) });
    if (k !== 'tb') items.push({ label: 'Delete', icon: 'trash', action: () => deleteItem(k) });
    if (k.startsWith('v:')) {
      items.push({ label: 'Projected view from here', icon: 'dwProjected', action: () => { dw.sel = k; startTool('projected'); } });
      items.push({ label: 'Section view', icon: 'dwSection', action: () => { startTool('section'); dw.tool.parent = k.slice(2); } });
      items.push({ label: 'Detail view', icon: 'dwDetail', action: () => { startTool('detail'); dw.tool.parent = k.slice(2); } });
    }
  }
  items.push({ label: 'Fit sheet', icon: 'fit', action: () => fit(t) });
  items.push({ label: 'Sheet and title block…', icon: 'drawing', action: () => editItem('tb') });
  contextMenu(e.clientX, e.clientY, items);
}

// ------------------------------------------------------------ edit / delete
export function deleteItem(k) {
  const [kind, id] = k.includes(':') ? k.split(':') : [k, null];
  set((x) => {
    if (kind === 'v') {
      const gone = new Set([id]);
      let grew = true;
      while (grew) { grew = false; for (const v of x.views) if (v.parent && gone.has(v.parent) && !gone.has(v.id)) { gone.add(v.id); grew = true; } }
      x.views = x.views.filter((v) => !gone.has(v.id));
      x.dims = (x.dims || []).filter((d) => !gone.has(d.view));
      x.balloons = (x.balloons || []).filter((b) => !gone.has(b.view));
      for (const n of x.notes || []) if (n.leader && gone.has(n.leader.view)) delete n.leader;
      if (x.partsList?.view && gone.has(x.partsList.view)) delete x.partsList.view;
    }
    if (kind === 'd') x.dims = x.dims.filter((d) => d.id !== id);
    if (kind === 'b') x.balloons = x.balloons.filter((d) => d.id !== id);
    if (kind === 'n') x.notes = x.notes.filter((d) => d.id !== id);
    if (kind === 'pl') x.partsList = { ...(x.partsList || {}), show: false };
    keepLook(x);
  });
  dw.sel = null;
}

export function drawingAction(action) {
  const t = activeTab();
  if (action === 'escape') { if (cancelTool()) return true; if (dw.sel) { select(null); return true; } return false; }
  if (action === 'delete') { if (dw.sel && dw.sel !== 'tb' && dw.sel !== 'frame') { deleteItem(dw.sel); return true; } return false; }
  if (action === 'fit') { fit(t); return true; }
  return false;
}

async function askText(title, value) {
  const ta = el('textarea', { rows: 4, style: { width: '100%', font: 'inherit' } });
  ta.value = value;
  setTimeout(() => ta.focus(), 30);
  const r = await modal(title, ta, [{ label: 'Cancel', value: null }, { label: 'OK', primary: true, value: 'ok' }]);
  return r === 'ok' ? ta.value.trim() : null;
}

const row = (label, ctrl, hint) => el('div', { class: 'sim-field', title: hint || '' }, el('label', {}, label), ctrl);
const sel = (val, opts) => el('select', {}, ...opts.map(([k, l]) => el('option', { value: k, selected: String(k) === String(val) }, l)));
const txt = (val, ph = '') => el('input', { type: 'text', value: val ?? '', placeholder: ph });
const chk = (val) => el('input', { type: 'checkbox', checked: !!val });

async function form(title, fields) {
  const body = el('div', { class: 'dw-form' }, ...fields.map((f) => row(f[0], f[1], f[2])));
  const r = await modal(title, body, [{ label: 'Cancel', value: null }, { label: 'OK', primary: true, value: 'ok' }]);
  return r === 'ok';
}
const scaleStr = (s) => (s == null || s === '' ? '' : typeof s === 'number' ? (s >= 1 ? `${+s.toFixed(3)}:1` : `1:${+(1 / s).toFixed(3)}`) : s);

export async function editItem(k) {
  const t = activeTab();
  const [kind, id] = k.includes(':') ? k.split(':') : [k, null];
  if (kind === 'tb' || kind === 'frame') return editSheet(t);
  if (kind === 'pl') {
    const views = t.views.filter((v) => v.kind === 'base');
    const vs = sel(t.partsList?.view || '', [['', 'First base view'], ...views.map((v) => [v.id, viewName(t, v)])]);
    const now = t.partsList?.cols || ['item', 'name', 'qty', 'description'];
    const all = dw.res[t.id]?.items?.[0]?.columns || [];        // none without the Parts lists plugin
    const boxes = all.map((c) => [c, chk(now.includes(c.key))]);
    if (await form('Parts list', [['Items from', vs], ...boxes.map(([c, b]) => [c.label, b])])) {
      const on = boxes.filter(([, b]) => b.checked).map(([c]) => c.key);
      const cols = [...now.filter((k) => on.includes(k)), ...on.filter((k) => !now.includes(k))];
      set((x) => { x.partsList = { ...(x.partsList || {}), view: vs.value || undefined, ...(cols.length ? { cols } : {}) }; });
    }
    return;
  }
  if (kind === 'n') {
    const n = t.notes.find((q) => q.id === id);
    const ta = el('textarea', { rows: 4, style: { width: '100%', font: 'inherit' } }); ta.value = n.text || '';
    const size = el('input', { type: 'number', value: n.size || 3.5, step: 0.5, min: 1.8 });
    const bold = chk(n.bold);
    if (await form('Note', [['Text', ta], ['Text height (mm)', size], ['Bold', bold]])) {
      set((x) => { const q = x.notes.find((z) => z.id === id); q.text = ta.value; q.size = +size.value || 3.5; q.bold = bold.checked; });
    }
    return;
  }
  if (kind === 'b') {
    const b = t.balloons.find((q) => q.id === id);
    const item = txt(b.item || '', 'automatic');
    if (await form('Balloon', [['Item number', item, 'Leave empty to take the number of the part under the arrow']])) set((x) => { x.balloons.find((z) => z.id === id).item = item.value.trim() || undefined; });
    return;
  }
  if (kind === 'd') {
    const d = t.dims.find((q) => q.id === id);
    const r = dw.res[t.id];
    const text = txt(d.text || '', '<> is the measured value, e.g. 4x <> THRU');
    const tol = txt(d.tol || '', 'e.g. ±0.1 or +0.2/-0.1 or H7');
    const dec = el('input', { type: 'number', value: d.decimals ?? '', min: 0, max: 4, placeholder: String(t.sheet?.decimals ?? 1) });
    const kindSel = ['h', 'v', 'aligned'].includes(d.kind) ? sel(d.kind, [['h', 'Horizontal'], ['v', 'Vertical'], ['aligned', 'Aligned']])
      : ['diameter', 'radius'].includes(d.kind) ? sel(d.kind, [['diameter', 'Diameter'], ['radius', 'Radius']]) : null;
    const fields = [['Measured', el('b', {}, String(r?.dims?.[id] ?? '?'))], ['Text', text], ['Tolerance', tol], ['Decimals', dec]];
    if (kindSel) fields.splice(1, 0, ['Type', kindSel]);
    if (await form('Dimension', fields)) {
      set((x) => {
        const q = x.dims.find((z) => z.id === id);
        q.text = text.value.trim() || undefined;
        q.tol = tol.value.trim() || undefined;
        q.decimals = dec.value === '' ? undefined : +dec.value;
        if (kindSel) q.kind = kindSel.value;
      });
    }
    return;
  }
  if (kind === 'v') return editView(t, id);
}

export const viewName = (t, v) => {
  const m = dw.res[t.id]?.views?.find((x) => x.id === v.id);
  const L = m?.letter || v.letter || '';
  if (v.kind === 'base') return `Base view (${(v.orientation || 'custom').replace(/^iso$/, 'isometric')})`;
  if (v.kind === 'projected') return `Projected view (${{ right: 'right', left: 'left', above: 'above', below: 'below', ur: 'corner', ul: 'corner', dr: 'corner', dl: 'corner' }[v.pos] || ''})`;
  if (v.kind === 'section') return `Section ${L}-${L}`;
  return `Detail ${L}`;
};

async function editView(t, id) {
  const v = t.views.find((q) => q.id === id);
  if (!v) return;
  const fields = [];
  const hidden = sel(v.hidden === undefined ? '' : v.hidden ? '1' : '0', [['', 'Automatic'], ['1', 'Show'], ['0', 'Hide']]);
  const tangent = chk(v.tangent !== false);
  const centers = chk(v.centerMarks !== false);
  const label = txt(v.label ?? '', 'automatic');
  let src, orient, scale, flip, k, letter;
  if (v.kind === 'base') {
    src = sourceSelect(v.source);
    orient = sel(v.orientation || 'front', ORIENTS);
    fields.push(['Model', src], ['Orientation', orient]);
  }
  if (v.kind !== 'detail') {
    scale = sel(scaleStr(v.scale) || '', [['', v.kind === 'base' ? 'Sheet scale' : 'Same as its parent'], ...SCALE_LIST.slice(1).map((s) => [s, s])]);
    fields.push(['Scale', scale]);
  }
  if (v.kind === 'section') { flip = chk(v.cut?.flip); fields.push(['Look the other way', flip]); }
  if (v.kind === 'detail') { k = el('input', { type: 'number', value: v.k || 2, min: 0.1, step: 0.5 }); fields.push(['Enlargement (×)', k]); }
  if (v.kind === 'section' || v.kind === 'detail') { letter = txt(v.letter || '', 'automatic'); fields.push(['Letter', letter]); }
  fields.push(['Hidden lines', hidden], ['Tangent edges', tangent], ['Centre marks', centers], ['Label', label]);
  if (!(await form(viewName(t, v), fields))) return;
  set((x) => {
    const q = x.views.find((z) => z.id === id);
    if (src) q.source = JSON.parse(src.value);
    if (orient && orient.value !== q.orientation) { q.orientation = orient.value; delete q.dir; delete q.up; }
    if (scale) { if (scale.value) q.scale = scale.value; else delete q.scale; }
    if (flip) q.cut = { ...q.cut, flip: flip.checked };
    if (k) q.k = Math.max(0.1, +k.value || 2);
    if (letter) { if (letter.value.trim()) q.letter = letter.value.trim().toUpperCase(); else delete q.letter; }
    if (hidden.value === '') delete q.hidden; else q.hidden = hidden.value === '1';
    q.tangent = tangent.checked;
    q.centerMarks = centers.checked;
    if (label.value.trim()) q.label = label.value.trim(); else delete q.label;
  });
}

// models a view can show: Part Designs (all parts or one), assemblies, library items
function sourceOptions() {
  const out = [];
  for (const t of app.doc.tabs) {
    if (t.type === 'partStudio' && !t.genOf) {
      out.push([JSON.stringify({ tab: t.id }), `${t.name} (all parts)`]);
      const res = app.results[t.id];
      for (const p of res?.parts || []) if (!t.hidden?.[p.id] && res.parts.length > 1) out.push([JSON.stringify({ tab: t.id, part: p.id }), `${t.name} › ${t.partNames?.[p.id] || p.defaultName}`]);
    }
    if (t.type === 'assembly' && t.instances?.length) out.push([JSON.stringify({ tab: t.id }), `${t.name} (assembly)`]);
    if (t.type === 'library') for (const it of t.items || []) out.push([JSON.stringify({ tab: it.id }), `${it.name} (library)`]);
  }
  return out;
}
function sourceSelect(cur) {
  const opts = sourceOptions();
  const c = cur ? JSON.stringify(cur.part ? { tab: cur.tab, part: cur.part } : { tab: cur.tab }) : opts[0]?.[0];
  return sel(c, opts);
}

async function editSheet(t) {
  const s = t.sheet || {};
  const ti = t.title || {};
  const size = sel(s.size || 'A3', SHEET_SIZES.map((x) => [x, x]));
  const orient = sel(s.orient || 'landscape', [['landscape', 'Landscape'], ['portrait', 'Portrait']]);
  const angle = sel(s.angle || 'first', [['first', 'First angle (ISO)'], ['third', 'Third angle (US)']]);
  const scale = sel(scaleStr(s.scale) || 'auto', SCALE_LIST.map((x) => [x, x === 'auto' ? 'Automatic' : x]));
  const dec = el('input', { type: 'number', value: s.decimals ?? 1, min: 0, max: 4 });
  const F = ['title', 'number', 'revision', 'author', 'checked', 'date', 'material', 'finish', 'weight', 'tolerance', 'company'];
  const LBL = { title: 'Title', number: 'Drawing number', revision: 'Revision', author: 'Drawn by', checked: 'Checked by', date: 'Date (empty: today)',
    material: 'Material', finish: 'Finish', weight: 'Weight', tolerance: 'General tolerance', company: 'Company' };
  const inputs = Object.fromEntries(F.map((f) => [f, txt(ti[f] ?? (f === 'tolerance' ? 'ISO 2768-m' : ''), f === 'title' ? t.name : '')]));
  const ok = await form('Sheet and title block', [['Sheet size', size], ['Orientation', orient], ['Projection', angle], ['Scale', scale],
    ['Decimals', dec], ...F.map((f) => [LBL[f], inputs[f]])]);
  if (!ok) return;
  set((x) => {
    x.sheet = { ...(x.sheet || {}), size: size.value, orient: orient.value, angle: angle.value, scale: scale.value, decimals: Math.max(0, Math.min(4, +dec.value || 0)) };
    x.title = { ...(x.title || {}) };
    for (const f of F) x.title[f] = inputs[f].value;
    for (const v of x.views) if (v.kind === 'projected' && v.off !== undefined && x.sheet.angle !== s.angle) delete v.off;
  });
}

// ------------------------------------------------------------ base view (also the first step of a new drawing)
export async function addBaseView(t = activeTab()) {
  const opts = sourceOptions();
  if (!opts.length) { toast('Make a part or an assembly first'); return; }
  const src = sourceSelect(null);
  const orient = sel('front', ORIENTS);
  const first = !t.views.length;
  const three = chk(first);
  const iso = chk(first);
  const ok = await form('Base view', [['Model', src], ['Orientation', orient],
    ['Add the views next to it', three, 'A top and a side view, projected from this one'], ['Add an isometric view', iso]]);
  if (!ok) return;
  const source = JSON.parse(src.value);
  const st = tabById(source.tab);
  set((x) => {
    const b = { id: uid('V'), kind: 'base', source, orientation: orient.value };
    x.views.push(b);
    const ang = x.sheet?.angle || 'first';
    if (three.checked) {
      x.views.push({ id: uid('V'), kind: 'projected', parent: b.id, pos: ang === 'third' ? 'above' : 'below' });
      x.views.push({ id: uid('V'), kind: 'projected', parent: b.id, pos: 'right' });
    }
    if (iso.checked) x.views.push({ id: uid('V'), kind: 'projected', parent: b.id, pos: ang === 'third' ? 'ur' : 'dr' });
    if (first && st) {
      x.title = { ...(x.title || {}) };
      if (!x.title.title) x.title.title = st.name;
      if (st.type === 'assembly') x.partsList = { ...(x.partsList || {}), show: true };
    }
    dw.sel = 'v:' + b.id;
  });
}

// ------------------------------------------------------------ export
export async function exportDrawing(t, format) {
  try {
    const r = await engineFetch('/api/p/drawings/export', { doc: docForEngine(), tab: t.id, format });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || 'Export failed'); return; }
    const blob = await r.blob();
    const a = el('a', { href: URL.createObjectURL(blob), download: `${t.name}.${format}` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { toast('Export failed: ' + e.message); }
}

export function runDrawingAction(action, t) {
  switch (action) {
    case 'dw.base': addBaseView(t); return true;
    case 'dw.projected': if (!t.views.length) { toast('Add a base view first'); return true; } startTool('projected'); return true;
    case 'dw.section': if (!t.views.length) { toast('Add a base view first'); return true; } startTool('section'); return true;
    case 'dw.detail': if (!t.views.length) { toast('Add a base view first'); return true; } startTool('detail'); return true;
    case 'dw.dim': startTool('dim'); return true;
    case 'dw.note': startTool('note'); return true;
    case 'dw.balloon': startTool('balloon'); return true;
    case 'dw.partsList': set((x) => { x.partsList = { ...(x.partsList || {}), show: !x.partsList?.show }; }); return true;
    case 'dw.sheet': editSheet(t); return true;
    case 'dw.pdf': exportDrawing(t, 'pdf'); return true;
    case 'dw.dxf': exportDrawing(t, 'dxf'); return true;
    case 'dw.svg': exportDrawing(t, 'svg'); return true;
  }
  return false;
}

// ------------------------------------------------------------ left panel
export function renderDrawingPanel(t, p) {
  const r = dw.res[t.id];
  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Drawing')));
  const body = el('div', { class: 'sim-panel dw-panel' });
  p.append(body);
  const s = t.sheet || {};
  body.append(el('div', { class: 'dw-sheet-line' }, `${s.size || 'A3'} ${s.orient === 'portrait' ? 'portrait' : 'landscape'} · ${r ? scaleStr(r.scale) : scaleStr(s.scale)}${s.scale === 'auto' || !s.scale ? ' (auto)' : ''} · ${s.angle === 'third' ? 'third' : 'first'} angle`),
    el('button', { class: 'btn', onclick: () => editSheet(t) }, 'Sheet and title block…'));
  body.append(el('div', { class: 'sim-sec' }, 'Views'));
  if (!t.views.length) body.append(el('div', { class: 'sim-note' }, 'No views yet. Start with "Base view" in the toolbar.'));
  const meta = Object.fromEntries((r?.views || []).map((m) => [m.id, m]));
  const depth = (v) => { let n = 0; let q = v; while (q?.parent) { n++; q = t.views.find((z) => z.id === q.parent); } return n; };
  for (const v of t.views) {
    const m = meta[v.id];
    const k = 'v:' + v.id;
    const icon = { base: 'dwBase', projected: 'dwProjected', section: 'dwSection', detail: 'dwDetail' }[v.kind];
    const line = el('div', { class: 'dw-row' + (dw.sel === k ? ' sel' : '') + (m?.error ? ' err' : ''), style: { paddingLeft: 6 + depth(v) * 14 + 'px' },
      title: m?.error || '', onclick: () => select(k), ondblclick: () => editItem(k) },
    ico(icon), el('span', { class: 'nm' }, viewName(t, v)), m?.scale ? el('span', { class: 'sc' }, scaleStr(m.scale)) : null,
    el('button', { class: 'icon-btn xs', title: 'Delete', html: '', onclick: (e) => { e.stopPropagation(); deleteItem(k); } }, ico('trash')));
    body.append(line);
  }
  const n = (t.dims || []).length, nb = (t.balloons || []).length, nn = (t.notes || []).length;
  body.append(el('div', { class: 'sim-sec' }, 'Annotations'),
    el('div', { class: 'sim-note' }, `${n} dimension${n === 1 ? '' : 's'}, ${nn} note${nn === 1 ? '' : 's'}, ${nb} balloon${nb === 1 ? '' : 's'}. Drag them to move, double-click to edit, Delete to remove.`));
  body.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!t.partsList?.show,
    onchange: (e) => set((x) => { x.partsList = { ...(x.partsList || {}), show: e.target.checked }; }) }), 'Parts list'));
  if (r?.items?.length && t.partsList?.show) {
    body.append(el('div', { class: 'sim-note' }, r.items.map((it) => `${it.item}. ${it.name} × ${it.qty}`).join('\n')));
  }
  body.append(el('div', { class: 'sim-sec' }, 'Export'),
    el('div', { class: 'dw-export' },
      el('button', { class: 'btn primary', onclick: () => exportDrawing(t, 'pdf') }, 'PDF'),
      el('button', { class: 'btn', onclick: () => exportDrawing(t, 'dxf') }, 'DXF'),
      el('button', { class: 'btn', onclick: () => exportDrawing(t, 'svg') }, 'SVG')));
  const errs = r?.errors || [];
  if (errs.length) body.append(el('div', { class: 'sim-sec' }, 'Problems'), ...errs.map((e) => el('div', { class: 'dw-err' }, e.message,
    e.now && el('div', { class: 'dw-err-do' }, el('button', { class: 'btn', onclick: () => select(e.on) }, 'Show'),
      el('button', { class: 'btn', title: 'It is in the right place: keep it there', onclick: () => keepIt(e) }, 'Keep it')))));
}
