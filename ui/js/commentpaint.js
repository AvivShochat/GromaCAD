// Pointing at a place no click can name: brush over an area of a part, or draw a line on it, for the comment that is being
// written (comments.js). The geometry is in paintmath.js.
import * as THREE from 'three';
import { activeTab, app } from './state.js';
import { areaOf, closest, paint, pointsOf, strokesOn } from './paintmath.js';
import { el } from './util.js';
import { vp } from './viewport.js';
import { isAround } from './fitmath.js';

const COLOR = 0xe8590c, ON = 0x1f6fff, LINE_PX = 2.5;
export const groupOf = (owner) => [...vp.parts.children, ...vp.asm.children].find((g) => g.userData.kind === 'partGroup' && (g.userData.inst || g.userData.part) === owner);

let tool = null, size = 16;           // size: the brush's radius on the screen, in pixels
const drafts = new Map();             // tab id -> { list: anchors, past: [lists] }
let now = null;                       // the stroke being made: [{ owner, part, inst, r, pts, mesh }]
let ring = null, partAt = null, changed = () => {};
const draft = () => drafts.get(activeTab()?.id) || { list: [], past: [] };

export const paintTool = () => tool;
export const brushSize = () => size;
export const painted = () => draft().list;
export const allPainted = () => [...drafts].map(([tab, d]) => ({ tab, anchors: d.list }));
export const canUndoPaint = () => draft().past.length > 0;
function put(list, past) { drafts.set(activeTab().id, { list, past }); changed(); }
export function dropPaint(a) { put(painted().filter((x) => x !== a), [...draft().past, painted()]); }
export function undoPaint() { const { past } = draft(); if (past.length) put(past[past.length - 1], past.slice(0, -1)); }
export function clearPaint(all = false) { if (all) drafts.clear(); else drafts.delete(activeTab().id); changed(); }
/** the model was rebuilt: earlier states of the draft are about the old one */
export function forgetPaintUndo() { for (const d of drafts.values()) d.past = []; }

export function setBrushSize(px) { size = Math.min(80, Math.max(4, Math.round(px))); ringTo(null); changed(); }
export function setPaintTool(t) {
  if (t === tool) return;
  tool = t;
  end();
  ringTo(null);
  vp.setHover?.(null);
  vp.canvas.style.cursor = t ? 'crosshair' : 'default';
  changed();
}

// ------------------------------------------------------------ on the model
/** the surface under the mouse: { owner, part, inst, g, data, p, n, f } in the part's own coordinates */
function under(x, y) {
  const h = vp.pick(x, y, ['face']), u = h?.data;
  if (!h || u.kind !== 'face' || isAround(u.part)) return null;
  const owner = u.inst || u.part, g = groupOf(owner), data = partAt({ part: u.part, ...(u.inst ? { inst: u.inst } : {}) }, activeTab());
  if (!g || !data) return null;
  g.updateWorldMatrix(true, false);
  const p = h.point.clone().applyMatrix4(g.matrixWorld.clone().invert()).toArray(), q = closest(data, p, Infinity, u.faceIndex);
  return q && { owner, part: u.part, inst: u.inst, g, data, p: q.p, n: q.n, f: q.f };
}
let last = null;
function to(x, y) {
  const r = (tool === 'line' ? LINE_PX : size), gap = last ? Math.hypot(x - last[0], y - last[1]) : 0, steps = Math.min(16, Math.max(1, Math.ceil(gap / Math.max(5, r * 0.6)))), from = last || [x, y];
  for (let i = 1; i <= steps; i++) {
    const h = under(from[0] + (x - from[0]) * i / steps, from[1] + (y - from[1]) * i / steps);
    let s = now[now.length - 1];
    if (!h) { if (s?.pts.length) now.push({ pts: [] }); continue; }          // off the part: the next bit is a stroke of its own
    if (!s || s.owner !== h.owner) { if (s && !s.pts.length) now.pop(); now.push(s = { owner: h.owner, part: h.part, inst: h.inst, g: h.g, data: h.data, r: now.r, tool: now.tool, pts: [] }); }
    s.pts.push({ p: h.p, n: h.n, f: h.f });
    s.dirty = true;
  }
  last = [x, y];
  vp.requestRender();
}
function end() {
  const strokes = (now || []).filter((s) => s.pts.length);
  for (const s of now || []) if (s.mesh) drop(s.mesh);
  now = null; last = null;
  if (!strokes.length) return;
  const was = painted();
  let list = [...was];
  for (const s of strokes) {
    const like = list.find((a) => (a.inst || a.part) === s.owner && a.tool === s.tool && Math.abs(a.r - s.r) < 1e-3);
    const name = partLabel(s), base = { tool: s.tool, part: s.part, ...(s.inst ? { inst: s.inst } : {}), label: `${s.tool === 'line' ? 'Line on' : 'Brushed area of'} ${name}` };
    const a = areaOf(s.data, base, [...(like ? strokesOn(s.data, like) : []), s.pts], s.r);
    list = like ? list.map((x) => (x === like ? a : x)) : [...list, a];
  }
  put(list, [...draft().past, was].slice(-50));
}
let partLabel = (s) => s.part;

// ------------------------------------------------------------ drawing it
const layer = new THREE.Group();
function material(color, opacity) {
  return new THREE.MeshBasicMaterial({ color, transparent: true, opacity, side: THREE.DoubleSide, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2, clippingPlanes: vp.clipList() });
}
function meshOf(pos, color, opacity) {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  const m = new THREE.Mesh(geo, material(color, opacity));
  m.matrixAutoUpdate = false; m.frustumCulled = false; m.renderOrder = 1;
  m.raycast = () => {};
  layer.add(m);
  return m;
}
function drop(m) { layer.remove(m); m.geometry.dispose(); m.material.dispose(); }
const cover = new WeakMap();          // strokes of an anchor -> { part, pos }
function posOf(a, part) {
  let c = cover.get(a.strokes);
  if (c?.part !== part) cover.set(a.strokes, c = { part, pos: paint(part, strokesOn(part, a), a.r, a.tool === 'line' ? 0.8 : 0.35).pos });
  return c.pos;
}
let shown = [];                       // [{ a, strokes, part, owner, on, mesh }]
/** draw these: [{ a, part, on }]; on: of the comment the panel stands at */
export function showPaint(items) {
  const keep = [];
  for (const { a, part, on } of items) {
    const i = shown.findIndex((x) => x.strokes === a.strokes && x.part === part && x.on === !!on);
    if (i >= 0) { keep.push(...shown.splice(i, 1)); continue; }
    const pos = posOf(a, part);
    if (pos.length) keep.push({ strokes: a.strokes, part, owner: a.inst || a.part, on: !!on, mesh: meshOf(pos, on ? ON : COLOR, a.tool === 'line' ? 0.95 : 0.5) });
  }
  for (const x of shown) drop(x.mesh);
  shown = keep;
  place();
  vp.requestRender();
}
/** where the parts are now (they move in an assembly, and when it is exploded) */
function place() {
  for (const x of [...shown, ...(now || []).filter((s) => s.mesh)]) {
    const g = groupOf(x.owner), m = x.mesh;
    m.visible = !!g && g.visible;
    if (g) { g.updateWorldMatrix(true, false); m.matrix.copy(g.matrixWorld); }
    const clip = vp.clipList();
    if (m.material.clippingPlanes.length !== clip.length) { m.material.clippingPlanes = clip; m.material.needsUpdate = true; }
  }
}
function beforeDraw() {
  for (const s of now || []) {
    if (!s.dirty) continue;
    s.dirty = false;
    if (s.mesh) drop(s.mesh);
    s.mesh = meshOf(paint(s.data, [s.pts], s.r, tool === 'line' ? 0.8 : 0.5).pos, COLOR, tool === 'line' ? 0.95 : 0.5);
  }
  if (shown.length || now) place();
}

function ringTo(e) {
  if (!ring) return;
  ring.hidden = !e || tool !== 'brush';
  if (ring.hidden) return;
  const b = ring.parentElement.getBoundingClientRect();
  Object.assign(ring.style, { width: `${size * 2}px`, height: `${size * 2}px`, transform: `translate(${e.clientX - b.left - size}px, ${e.clientY - b.top - size}px)` });
}

/** part(anchor, tab): the part an anchor is on; label(stroke): what the user calls it; onChange: the draft or the tool changed */
export function initPaint({ host, part, label, onChange }) {
  partAt = part; partLabel = label; changed = onChange;
  ring = el('div', { class: 'cm-ring', hidden: true });
  host.append(ring);
  vp.scene.add(layer);
  vp.beforeRender = beforeDraw;
  const c = vp.canvas, stop = (e) => { e.stopImmediatePropagation(); e.preventDefault(); };
  let id = null;
  c.addEventListener('pointerdown', (e) => {
    if (!tool || e.button !== 0) return;
    stop(e);
    c.setPointerCapture(id = e.pointerId);
    document.activeElement?.blur?.();
    now = Object.assign([], { tool });
    now.r = (tool === 'line' ? LINE_PX : size) * vp.worldPerPixel();
    to(e.clientX, e.clientY);
  }, true);
  c.addEventListener('pointermove', (e) => {
    if (!tool) return;
    ringTo(e);
    if (now && e.pointerId === id) { stop(e); to(e.clientX, e.clientY); return; }
    if (!e.buttons) { e.stopImmediatePropagation(); c.style.cursor = 'crosshair'; }          // turning and moving the view go on as always
  }, true);
  const up = (e) => { if (!now || e.pointerId !== id) return; stop(e); end(); };
  c.addEventListener('pointerup', up, true);
  c.addEventListener('pointercancel', up, true);
  c.addEventListener('pointerleave', () => ringTo(null));
  addEventListener('keydown', (e) => {
    if (!tool || document.querySelector('.modal-back') || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) return;
    if (e.key === 'Escape') { stop(e); setPaintTool(null); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey && canUndoPaint()) { stop(e); undoPaint(); }
    else if ((e.key === '[' || e.key === ']') && tool === 'brush') { stop(e); setBrushSize(size * (e.key === ']' ? 1.25 : 0.8)); }
  }, true);
}

/** the middle of an area's longest stroke: where its pin stands */
export function spotOfArea(a) {
  const s = a.strokes.reduce((m, x) => (x.p.length > m.p.length ? x : m), a.strokes[0]), pts = pointsOf(s);
  return pts[Math.floor(pts.length / 2)];
}
/** what is under points of the 3D view (pixels from its corner), for an AI agent that reads a drawing made on its picture */
export function underPicture(points) {
  const b = vp.canvas.getBoundingClientRect();
  return points.map(([x, y]) => under(b.left + x, b.top + y)).filter(Boolean).map((h) => ({ part: h.part, ...(h.inst ? { inst: h.inst } : {}), p: h.p.map((v) => +v.toFixed(3)) }));
}
