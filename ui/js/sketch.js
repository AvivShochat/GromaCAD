// Sketch mode: constraint sketching.
// Geometry lives in feature.sketch = {points, curves, cons} and is solved by solver.js.
import { isAround, useAroundEdge } from './fits.js';
import * as THREE from 'three';
import { app } from './state.js';
import { icons } from './icons.js';
import { el, fmt, parseLength, prompt, toast, uid } from './util.js';
import { dimKind, parseField, refreshDimValues } from './mathx.js';
import { entityPolyline, textLoops, vp } from './viewport.js';
import { analyze, curveById, curveDetermined, emptySketch, solve, textRatio, toEngineEntities } from './solver.js';
import { addChamfer, addFillet, chamferGeom, cornerAt, cornerBetween, cornersAmong, dropSizeCons, filletGeom, pruneSharps } from './sketchcorners.js';
import { focusText, optValue, opts, paintPanel, setOpt, textError } from './sketchpanel.js';
import { textOutline } from './sketchtext.js';
import { DxfPlacing, added, chooseFile, isDxf } from './sketchdxf.js';
import { PICTURES, PictureTool, isPicture, showPictures } from './sketchpicture.js';

const PLANE_FRAMES = {
  Top: { o: [0, 0, 0], x: [1, 0, 0], y: [0, 1, 0], n: [0, 0, 1] },
  Front: { o: [0, 0, 0], x: [1, 0, 0], y: [0, 0, 1], n: [0, -1, 0] },
  Right: { o: [0, 0, 0], x: [0, 1, 0], y: [0, 0, 1], n: [1, 0, 0] },
};

export const SK_COLORS = {
  under: 0x1f62d6,      // under-defined (blue)
  defined: 0x1b1f24,    // fully defined (black)
  construction: 0x6f7d8c,
  selected: 0xf08c00,
  hover: 0xffb240,
  preview: 0x3d7fff,
  snap: 0xf08c00,
  dim: 0x1c3f78,
};

let datumLookup = () => null;
export function setDatumLookup(fn) { datumLookup = fn; }

// Same rule as engine/regen.py plane_frame_from_face
export function frameFromRef(plane) {
  if (typeof plane === 'string') return PLANE_FRAMES[plane];
  if (!plane) return null;
  if (plane.kind === 'datum') return datumLookup(plane.id);
  if (plane.kind === 'plane') return plane.datum ? datumLookup(plane.datum) : PLANE_FRAMES[plane.name];
  const n = new THREE.Vector3(...plane.n).normalize();
  const c = new THREE.Vector3(...plane.c);
  const o = n.clone().multiplyScalar(n.dot(c));
  const ref = Math.abs(n.x) < 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
  const x = ref.clone().sub(n.clone().multiplyScalar(ref.dot(n))).normalize();
  const y = n.clone().cross(x);
  return { o: o.toArray(), x: x.toArray(), y: y.toArray(), n: n.toArray() };
}

// Legacy (entity-list) sketches -> constraint model
export function migrateSketch(f) {
  if (f.sketch) return f;
  const sk = emptySketch();
  const pt = (p) => { const id = uid('p'); sk.points[id] = { x: p[0], y: p[1] }; return id; };
  for (const e of f.entities || []) {
    if (e.type === 'line') sk.curves.push({ id: e.id, type: 'line', p1: pt(e.a), p2: pt(e.b), construction: e.construction });
    if (e.type === 'circle') sk.curves.push({ id: e.id, type: 'circle', c: pt(e.c), r: e.r, construction: e.construction });
    if (e.type === 'rect') addRect(sk, pt(e.p1), pt(e.p2), e.construction);
  }
  f.sketch = sk;
  delete f.entities;
  return f;
}

function addRect(sk, a, c, construction, centerId) {
  const A = sk.points[a], C = sk.points[c];
  const b = uid('p'), d = uid('p');
  sk.points[b] = { x: C.x, y: A.y };
  sk.points[d] = { x: A.x, y: C.y };
  const ids = [a, b, c, d];
  const lines = ids.map((p, i) => ({ id: uid('c'), type: 'line', p1: p, p2: ids[(i + 1) % 4], construction }));
  sk.curves.push(...lines);
  sk.cons.push(
    { id: uid('k'), type: 'horizontal', l: lines[0].id }, { id: uid('k'), type: 'vertical', l: lines[1].id },
    { id: uid('k'), type: 'horizontal', l: lines[2].id }, { id: uid('k'), type: 'vertical', l: lines[3].id });
  if (centerId) {
    const d1 = { id: uid('c'), type: 'line', p1: a, p2: c, construction: true };
    const d2 = { id: uid('c'), type: 'line', p1: b, p2: d, construction: true };
    sk.curves.push(d1, d2);
    sk.cons.push({ id: uid('k'), type: 'midpoint', pt: centerId, l: d1.id });
  }
  return lines;
}

// ------------------------------------------------------------ state
export const sketch = { active: null };
const S = () => sketch.active;
const SK = () => sketch.active.d.f.sketch;

const DRAW_TOOLS = ['point', 'line', 'rect', 'centerRect', 'alignedRect', 'circle', 'circle3', 'arc', 'centerArc', 'tangentArc', 'slot', 'polygon', 'ellipse', 'spline', 'text'];
const PICK_TOOLS = ['use', 'mirror', 'trim', 'extend', 'split', 'fillet', 'chamfer'];
const CONS_TOOLS = ['coincident', 'horizontal', 'vertical', 'parallel', 'perpendicular', 'equal', 'midpoint', 'concentric', 'tangent', 'fix', 'symmetric', 'normal', 'pierce'];
const ACTIONS = ['offset', 'linearPattern', 'circularPattern'];

// Show / hide constraint glyphs and dimensions. A view preference, not part of the sketch:
// it lasts across sketches and sessions (localStorage) and never changes the model.
const VIS_KEY = 'groma.sketch.visibility';
const skVis = (() => {
  try { const v = JSON.parse(localStorage.getItem(VIS_KEY) || '{}'); return { constraints: v.constraints !== false, dimensions: v.dimensions !== false }; }
  catch { return { constraints: true, dimensions: true }; }
})();
function setSkVis(which, on) {
  skVis[which] = on;
  try { localStorage.setItem(VIS_KEY, JSON.stringify(skVis)); } catch {}
  const s = S();
  if (s && !on) {
    // hidden items can't stay selected: they could be deleted without being seen
    const pre = which === 'constraints' ? (k) => !isDim(k) : isDim;
    for (const key of [...s.selected]) if (key.startsWith('cn:') && SK().cons.some((k) => 'cn:' + k.id === key && pre(k))) s.selected.delete(key);
  }
  app.emit('sketch:tool');
  draw();
}

export function enterSketch(d) {
  const frame = frameFromRef(d.f.plane);
  if (!frame) return;
  migrateSketch(d.f);
  const prev = sketch.active && sketch.active.d === d ? sketch.active : null;
  sketch.active = { d, frame, tool: prev?.tool || null, pts: [], cursor: null, selected: new Set(), hover: null,
    view: prev?.view || vp.camera.quaternion.clone(), drag: null, dxf: prev?.dxf || null, picture: prev?.picture || null, undo: prev?.undo || [], redo: prev?.redo || [], analysis: null };
  d.f.editing = true;
  d.paintFields?.();
  vp.handlers = handlers;
  vp.normalTo(frame);
  app.emit('sketch:enter');
  const hasExpr = (d.f.sketch?.cons || []).some((k) => k.expr);
  if (hasExpr) { const err = refreshDimValues(d.f.sketch, d.env?.() || {}); if (err) toast(err, 4000); }
  resolveAndDraw(hasExpr);
  // a picture to trace is shown only now, so the view so far did not allow for it: show all of it, once the view has turned
  if (!prev && d.f.sketch?.pictures?.length) setTimeout(() => { if (sketch.active?.d === d) vp.fitIfOutside([vp.backdrop]); }, 320);
}

// Leaving a sketch turns the view back to where it was before, unless the user has turned it since. It was flat on the
// sketch already: the 3D view, or the next step (an extrude) could not be seen.
function turnBack({ frame, view }) {
  const n = vp.frameBasis(frame).n, flat = (q) => Math.abs(new n.constructor(0, 0, 1).applyQuaternion(q).dot(n)) > 0.999;
  if (!flat(vp.camera.quaternion)) return;
  if (flat(view)) vp.setView('iso'); else vp.animateTo(view, true);
}

export function exitSketch() {
  if (!sketch.active) return;
  dropDxf();
  closePicture();
  showPictures(null);
  delete sketch.active.d.f.editing;
  turnBack(sketch.active);
  sketch.active = null;
  vp.handlers = null;
  closeDimInput();
  vp.clearGroup(vp.overlay);
  clearLabels();
  app.emit('sketch:exit:done');
  vp.requestRender();
}

export function sketchState() {
  const s = S();
  if (!s) return null;
  return { tool: s.tool, construction: !!s.construction, constraintsHidden: !skVis.constraints, dimensionsHidden: !skVis.dimensions, canUndo: s.undo.length > 0, canRedo: s.redo.length > 0,
    dof: s.analysis?.dof ?? null };
}

function snapshot() {
  const s = S();
  s.undo.push(JSON.stringify(SK()));
  // (an imported drawing can be a megabyte a step)
  setTimeout(() => S() === s && app.emit('sketch:tool'), 0);       // the Undo button
  if (s.undo.length > 200 || (s.undo.length > 20 && s.undo.length * s.undo[s.undo.length - 1].length > 6e7)) s.undo.shift();
  s.redo = [];
}

function changed() {
  S().d.preview();
  resolveAndDraw(false);
  app.emit('sketch:tool');
}

function resolveAndDraw(doSolve = true) {
  if (doSolve) solve(SK());
  S().analysis = analyze(SK());
  draw();
}

export function sketchTool(name) {
  const s = S();
  if (!s) return;
  closeDimInput();
  if (name === 'dxf') { chooseFile('.dxf').then((f) => { if (f && S()?.d === s.d) placeDxf(f); }); return; }
  if (s.tool === 'dxfPlace' && !name.startsWith('toggle') && name !== '__redraw') {
    // Esc (the tool itself again) and undo leave it out; any other tool means the drawing is fine where it is
    if (name === 'dxfPlace' || name === 'undo') { dropDxf(); app.emit('sketch:tool'); draw(); return; }
    addDxf();
  }
  if (s.picture && !name.startsWith('toggle') && name !== '__redraw' && name !== 'undo' && name !== 'redo') {
    if (name === 'picture' && s.picture.mode) { s.picture.measure(s.picture.mode); return; }      // Esc first leaves the two clicks
    closePicture();
    if (name === 'picture') { app.emit('sketch:tool'); draw(); return; }
  }
  if (name === 'picture') { pictureTool(); return; }
  if (name === 'undo' || name === 'redo') {
    const from = name === 'undo' ? s.undo : s.redo, to = name === 'undo' ? s.redo : s.undo;
    if (!from.length) return;
    to.push(JSON.stringify(SK()));
    s.d.f.sketch = JSON.parse(from.pop());
    s.selected.clear();
    s.pts = [];
    if (s.picture) { s.picture.rev++; s.picture.fill(); }
    changed();
    return;
  }
  if (name === 'construction') {
    const curves = [...s.selected].filter((k) => k.startsWith('cv:')).map((k) => curveById(SK(), k.slice(3)));
    if (curves.length) { snapshot(); for (const c of curves) c.construction = !c.construction; changed(); }
    else { s.construction = !s.construction; app.emit('sketch:tool'); }
    return;
  }
  if (name === 'delete') { deleteSelected(); return; }
  if (name === 'toggleDriven') { toggleDriven(); return; }
  if (ACTIONS.includes(name)) { runAction(name); return; }
  if (s.tool === 'spline' && s.pts.length >= 2) finishSpline();
  if (name === 'toggleConstraints') { setSkVis('constraints', !skVis.constraints); return; }
  if (name === 'toggleDimensions') { setSkVis('dimensions', !skVis.dimensions); return; }
  if (CONS_TOOLS.includes(name)) {
    // selection-first: apply immediately if the selection fits
    if (s.selected.size && applyConstraint(name, selectionItems())) { s.selected.clear(); s.tool = null; changed(); return; }
    s.tool = s.tool === name ? null : name;
    s.pts = [];
    app.emit('sketch:tool');
    draw();
    return;
  }
  s.tool = (DRAW_TOOLS.includes(name) || PICK_TOOLS.includes(name) || name === 'dimension') && s.tool !== name ? name : null;
  s.pts = [];
  s.chainStart = null;
  s.like = null;
  s.trimHover = null;
  if (s.tool === 'fillet' || s.tool === 'chamfer') cornerSelection();
  if (s.tool === 'text') { s.selected.clear(); loadToolText(); }
  if (s.tool === 'mirror') { s.mirrorAxis = null; s.mirrorSel = selectionItems().filter((i) => i.kind === 'cv'); s.selected.clear(); }
  app.emit('sketch:tool');
  draw();
}

// ------------------------------------------------------------ geometry helpers
const P = (id) => { const p = SK().points[id]; return p ? [p.x, p.y] : [0, 0]; };
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
// put the sketch back as it was at the last snapshot, and forget that snapshot
function restoreSnapshot() { S().d.f.sketch = JSON.parse(S().undo.pop()); }
const tolW = (px = 8) => vp.worldPerPixel() * px;

// What a curve looks like now, worked out again only when one of its points or its radius moved:
// { e: the curve as the engine gets it, pl: its polyline, pls: what is drawn and clicked (one line, or a text's letters), box }
const shapes = new WeakMap();
function shapeOf(c) {
  const ids = curvePts(c), pts = SK().points, now = [c.r, c.closed, c.outline, ids.length];
  for (const id of ids) { const p = pts[id]; now.push(p?.x, p?.y); }
  const old = shapes.get(c);
  if (old && old.now.length === now.length && old.now.every((v, i) => v === now[i])) return old;
  const own = {};
  for (const id of ids) if (pts[id]) own[id] = { x: pts[id].x, y: pts[id].y };
  const e = toEngineEntities({ points: own, curves: [c] })[0];
  const pl = e ? entityPolyline(e) : [];
  const pls = c.type !== 'text' ? [pl] : e ? textLoops(e) : [];
  const box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const q of pls) for (const [x, y] of q) { if (x < box[0]) box[0] = x; if (y < box[1]) box[1] = y; if (x > box[2]) box[2] = x; if (y > box[3]) box[3] = y; }
  const out = { now, e, pl, pls, box };
  shapes.set(c, out);
  return out;
}
const curvePolyline = (c) => shapeOf(c).pl;
const curvePolylines = (c) => shapeOf(c).pls;
const inBox = (p, b, tol) => p[0] >= b[0] - tol && p[0] <= b[2] + tol && p[1] >= b[1] - tol && p[1] <= b[3] + tol;

function segDist(p, a, b) {
  const vx = b[0] - a[0], vy = b[1] - a[1];
  const L = vx * vx + vy * vy || 1e-12;
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L));
  return { d: Math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy), q: [a[0] + t * vx, a[1] + t * vy] };
}

// the points some curve uses, for going through all of them (pointUsed asks about one)
function usedPoints() {
  const out = new Set(['O']);
  for (const c of SK().curves) for (const id of curvePts(c)) out.add(id);
  for (const [id, p] of Object.entries(SK().points)) if (p.standalone) out.add(id);
  return out;
}

// a point is shown and pickable when a curve uses it, or when it was drawn as a point of its own (Point tool)
function pointUsed(id) {
  return id === 'O' || !!SK().points[id]?.standalone || SK().curves.some((c) => c.p1 === id || c.p2 === id || c.c === id || c.s === id || c.e === id || c.a === id || c.pts?.includes(id));
}

function hitPoint(p, exclude) {
  let best = null, bd = tolW(7);
  for (const [id, pt] of Object.entries(SK().points)) {
    if (exclude?.has(id)) continue;
    const d = dist(p, [pt.x, pt.y]);
    if (d < bd && pointUsed(id)) { bd = d; best = id; }
  }
  return best;
}

function hitCurve(p, exclude) {
  let best = null, bd = tolW(6);
  for (const c of SK().curves) {
    if (exclude?.has(c.id) || !inBox(p, shapeOf(c).box, bd)) continue;
    for (const pl of curvePolylines(c)) for (let i = 0; i + 1 < pl.length; i++) {
      const { d, q } = segDist(p, pl[i], pl[i + 1]);
      if (d < bd) { bd = d; best = { c, q }; }
    }
  }
  return best;
}

// ---- curve intersections (for auto-intersection snapping)
const curveGeom = (c) => shapeOf(c).e;

function angleIn(e, t) {
  if (e.type !== 'arc') return true;
  let a = t;
  while (a < e.a0) a += 2 * Math.PI;
  while (a > e.a0 + 2 * Math.PI) a -= 2 * Math.PI;
  return a <= e.a1 + 1e-9;
}

function intersect(e1, e2) {
  const out = [];
  const round = (e) => e.type === 'circle' || e.type === 'arc';
  if (e1.type === 'line' && e2.type === 'line') {
    const [a, b, c, d] = [e1.a, e1.b, e2.a, e2.b];
    const r = [b[0] - a[0], b[1] - a[1]], s = [d[0] - c[0], d[1] - c[1]];
    const den = r[0] * s[1] - r[1] * s[0];
    if (Math.abs(den) < 1e-12) return out;
    const t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den;
    const u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den;
    if (t >= -1e-9 && t <= 1 + 1e-9 && u >= -1e-9 && u <= 1 + 1e-9) out.push([a[0] + t * r[0], a[1] + t * r[1]]);
    return out;
  }
  if (e1.type === 'line' && round(e2)) {
    const [a, b] = [e1.a, e1.b], d = [b[0] - a[0], b[1] - a[1]], f = [a[0] - e2.c[0], a[1] - e2.c[1]];
    const A = d[0] * d[0] + d[1] * d[1], B = 2 * (f[0] * d[0] + f[1] * d[1]), C = f[0] * f[0] + f[1] * f[1] - e2.r * e2.r;
    const disc = B * B - 4 * A * C;
    if (disc < 0 || A < 1e-12) return out;
    for (const sg of [-1, 1]) {
      const t = (-B + sg * Math.sqrt(disc)) / (2 * A);
      if (t < -1e-9 || t > 1 + 1e-9) continue;
      const p = [a[0] + t * d[0], a[1] + t * d[1]];
      if (angleIn(e2, Math.atan2(p[1] - e2.c[1], p[0] - e2.c[0]))) out.push(p);
    }
    return out;
  }
  if (round(e1) && e2.type === 'line') return intersect(e2, e1);
  if (round(e1) && round(e2)) {
    const dx = e2.c[0] - e1.c[0], dy = e2.c[1] - e1.c[1], d = Math.hypot(dx, dy);
    if (d < 1e-12 || d > e1.r + e2.r || d < Math.abs(e1.r - e2.r)) return out;
    const a = (e1.r * e1.r - e2.r * e2.r + d * d) / (2 * d), h = Math.sqrt(Math.max(e1.r * e1.r - a * a, 0));
    const m = [e1.c[0] + a * dx / d, e1.c[1] + a * dy / d];
    for (const sg of [-1, 1]) {
      const p = [m[0] + sg * h * dy / d, m[1] - sg * h * dx / d];
      if (angleIn(e1, Math.atan2(p[1] - e1.c[1], p[0] - e1.c[0])) && angleIn(e2, Math.atan2(p[1] - e2.c[1], p[0] - e2.c[0]))) out.push(p);
    }
  }
  return out;
}

function intersectionNear(raw, tol, excludeCurves) {
  const cs = SK().curves.filter((c) => c.type !== 'text' && !excludeCurves?.has(c.id) && inBox(raw, shapeOf(c).box, tol));
  const geo = cs.map(curveGeom);
  let best = null, bd = tol;
  for (let i = 0; i < cs.length; i++) for (let j = i + 1; j < cs.length; j++) {
    for (const p of intersect(geo[i], geo[j])) {
      const d = dist(raw, p);
      if (d < bd) { bd = d; best = { p, curves: [cs[i].id, cs[j].id] }; }
    }
  }
  return best;
}

// Snap for creation: point > intersection > midpoint > on-curve > H/V inference
function snap(raw, fromId, excludePts, excludeCurves, refExclude, extraRefs) {
  const pid = hitPoint(raw, excludePts);
  if (pid) return { p: P(pid), point: pid };
  const tol = tolW(8);
  const ix = intersectionNear(raw, tol, excludeCurves);
  if (ix) return { p: ix.p, intersection: ix.curves };
  for (const c of SK().curves) {
    if (c.type !== 'line' || excludeCurves?.has(c.id)) continue;
    const m = mid(P(c.p1), P(c.p2));
    if (dist(raw, m) < tol) return { p: m, midOf: c.id };
  }
  const letters = SK().curves.filter((c) => c.type === 'text').map((c) => c.id);
  const hc = hitCurve(raw, letters.length ? new Set([...(excludeCurves || []), ...letters]) : excludeCurves);
  if (hc) return { p: hc.q, onCurve: hc.c.id };
  let out = { p: raw };
  if (fromId) {
    const f = P(fromId);
    const dx = raw[0] - f[0], dy = raw[1] - f[1];
    const ang = Math.abs(Math.atan2(dy, dx) * 180 / Math.PI);
    if (Math.abs(dy) < tol * 0.6 || ang < 3 || ang > 177) out = { p: [raw[0], f[1]], hv: 'horizontal' };
    else if (Math.abs(dx) < tol * 0.6 || Math.abs(ang - 90) < 3) out = { p: [f[0], raw[1]], hv: 'vertical' };
  }
  return refAlign(out, fromId, refExclude || excludePts, extraRefs);
}

// Points the mouse passed over (newest first) become references: moving straight across or up/down from
// one lines the new point up with it, and the point gets a horizontal / vertical constraint to it.
// Away from the line-up nothing is added.
function noteRef(pid) {
  const s = S();
  if (!pid) return;
  s.refs = [pid, ...(s.refs || []).filter((r) => r !== pid)].slice(0, 2);
}
function refAlign(out, fromId, excludePts, extraRefs) {
  const tol = tolW(6);
  let h = null, v = null;
  for (const id of [...(S().refs || []), ...(extraRefs || [])]) {
    if (id === fromId || excludePts?.has(id) || !SK().points[id] || !pointUsed(id)) continue;
    const q = P(id);
    if (!h && out.hv !== 'horizontal' && Math.abs(out.p[1] - q[1]) < tol) h = id;
    if (!v && out.hv !== 'vertical' && Math.abs(out.p[0] - q[0]) < tol) v = id;
  }
  if (h && h === v) return out; // on the reference point itself
  if (!h && !v) return out;
  return { ...out, p: [v ? P(v)[0] : out.p[0], h ? P(h)[1] : out.p[1]], unaligned: out.p, alignH: h || undefined, alignV: v || undefined };
}
const stripAlign = (sn) => (sn.alignH || sn.alignV ? { ...sn, p: sn.unaligned, alignH: undefined, alignV: undefined } : sn);
// whether the next click of the drawing tool places a point (a radius or bulge click does not: no H / V there)
function clickMakesPoint(s) {
  const n = s.pts.length;
  switch (s.tool) {
    case 'circle': case 'polygon': return n === 0;
    case 'slot': case 'ellipse': case 'arc': case 'centerArc': case 'alignedRect': return n < 2;
    case 'circle3': return false;
    case 'tangentArc': return n === 1;
    default: return true;
  }
}
const alignCons = (pid, sn) => [
  ...(sn.alignH ? [{ type: 'horizontal', p: pid, q: sn.alignH }] : []),
  ...(sn.alignV ? [{ type: 'vertical', p: pid, q: sn.alignV }] : [])];

// Create (or reuse) a point for a snap result, adding inferred constraints
function pointFromSnap(sn) {
  const sk = SK();
  if (sn.point) return sn.point;
  const id = uid('p');
  sk.points[id] = { x: sn.p[0], y: sn.p[1] };
  if (sn.midOf) sk.cons.push({ id: uid('k'), type: 'midpoint', pt: id, l: sn.midOf });
  for (const k of alignCons(id, sn)) sk.cons.push({ id: uid('k'), ...k });
  for (const cid of sn.intersection || []) {
    const c = curveById(sk, cid);
    sk.cons.push(c.type === 'line' ? { id: uid('k'), type: 'onLine', pt: id, l: c.id } : { id: uid('k'), type: 'onCircle', pt: id, c: c.id });
  }
  if (sn.onCurve) {
    const c = curveById(sk, sn.onCurve);
    sk.cons.push(c.type === 'line' ? { id: uid('k'), type: 'onLine', pt: id, l: c.id } : { id: uid('k'), type: 'onCircle', pt: id, c: c.id });
  }
  return id;
}

// Automatic constraints are only made where the solver has a matching one: a point on a line, circle or arc
// (not yet on an ellipse or spline). A snap onto another curve keeps its position and adds nothing.
const autoCurve = (id) => ['line', 'circle', 'arc'].includes(curveById(SK(), id)?.type);
function autoSnap(sn) {
  if (sn.onCurve && !autoCurve(sn.onCurve)) return { p: sn.p };
  if (sn.intersection && !sn.intersection.every(autoCurve)) return { p: sn.p };
  return sn;
}

const curvePts = (c) => [c.p1, c.p2, c.c, c.s, c.e, c.a, ...(c.pts || [])].filter(Boolean);

// Dragging a point onto another point, a line's middle or a curve snaps it there; on release the matching
// constraint is added (coincident, midpoint, point on curve). Hold Shift while dragging to place it freely.
function dragSnapSetup(dr) {
  const sk = SK();
  const me = P(dr.id);
  // never snap to what moves with the point: its own curves, curves it already lies on, points on top of it
  dr.exCurves = new Set(sk.curves.filter((c) => curvePts(c).includes(dr.id)).map((c) => c.id));
  for (const k of sk.cons) if (k.pt === dr.id && (k.type === 'onLine' || k.type === 'onCircle' || k.type === 'midpoint')) dr.exCurves.add(k.l || k.c);
  dr.exPts = new Set([dr.id]);
  for (const [id, q] of Object.entries(sk.points)) if (Math.hypot(q.x - me[0], q.y - me[1]) < 1e-6) dr.exPts.add(id);
  dr.refEx = new Set(dr.exPts);
  // the other end of each of its lines lines it up too: dragging a line's end level with the other end makes it H / V
  dr.refExtra = sk.curves.filter((c) => c.type === 'line' && (c.p1 === dr.id || c.p2 === dr.id)).map((c) => (c.p1 === dr.id ? c.p2 : c.p1))
    .filter((id) => !dr.refEx.has(id));
  for (const c of sk.curves) if (dr.exCurves.has(c.id)) curvePts(c).forEach((id) => dr.exPts.add(id));
}
// is there already an H / V constraint between points a and b (directly, or on the line joining them)?
function hasHV(type, a, b) {
  const pair = (x, y) => (x === a && y === b) || (x === b && y === a);
  return SK().cons.some((k) => k.type === type && (pair(k.p, k.q) || (k.l && ((c) => c && pair(c.p1, c.p2))(curveById(SK(), k.l)))));
}
function dragSnap(dr, raw) {
  let sn = autoSnap(snap(raw, null, dr.exPts, dr.exCurves, dr.refEx, dr.refExtra));
  if (sn.alignH && hasHV('horizontal', dr.id, sn.alignH)) sn = { ...sn, alignH: undefined };
  if (sn.alignV && hasHV('vertical', dr.id, sn.alignV)) sn = { ...sn, alignV: undefined };
  if (sn.point) noteRef(sn.point);
  return sn.point || sn.midOf || sn.onCurve || sn.intersection || sn.alignH || sn.alignV ? sn : null;
}
function dragSnapConstraints(pid, sn) {
  const sk = SK();
  const on = (cid) => (curveById(sk, cid).type === 'line' ? { type: 'onLine', pt: pid, l: cid } : { type: 'onCircle', pt: pid, c: cid });
  if (sn.point) return [{ type: 'coincident', p: pid, q: sn.point }];
  if (sn.midOf) return [{ type: 'midpoint', pt: pid, l: sn.midOf }];
  if (sn.onCurve) return [on(sn.onCurve)];
  if (sn.intersection) return sn.intersection.map(on);
  return alignCons(pid, sn);
}
function finishDragSnap(dr) {
  const sk = SK();
  const add = dragSnapConstraints(dr.id, dr.snap).map((k) => ({ id: uid('k'), ...k }));
  sk.cons.push(...add);
  if (!solve(sk).ok) {
    sk.cons = sk.cons.filter((x) => !add.includes(x));
    solve(sk);
    toast('Not constrained there: it would over-define the sketch');
  }
}

function arcFrom3(a, b, m) {
  const [ax, ay] = a, [bx, by] = m, [cx, cy] = b;
  const D = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by));
  if (Math.abs(D) < 1e-9) return null;
  const ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / D;
  const uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / D;
  const ang = (p) => Math.atan2(p[1] - uy, p[0] - ux);
  const A = ang(a);
  let B = ang(b), M = ang(m);
  while (B <= A) B += 2 * Math.PI;
  while (M <= A) M += 2 * Math.PI;
  return { c: [ux, uy], ccw: M < B }; // ccw: a -> b counter-clockwise passes through m
}

// ------------------------------------------------------------ selection model
function itemAt(raw) {
  const pid = hitPoint(raw);
  if (pid) return 'pt:' + pid;
  const hc = hitCurve(raw);
  if (hc) return 'cv:' + hc.c.id;
  return null;
}

function selectionItems() {
  return [...S().selected].map((k) => ({ kind: k.slice(0, 2), id: k.slice(3) }));
}

// ------------------------------------------------------------ mouse
const handlers = {
  down(e) {
    const s = S();
    const raw = vp.screenToPlane(e.clientX, e.clientY, s.frame);
    if (s.picture) { s.picture.down(raw); return; }
    if (s.tool === 'dxfPlace') return;
    if (s.tool === 'dimension') { dimensionClick(raw, e); return; }
    if (s.tool === 'use') { useClick(e); return; }
    if (s.tool === 'mirror') { mirrorClick(raw); return; }
    if (s.tool === 'trim') { trimClick(raw); return; }
    if (s.tool === 'extend') { extendClick(raw); return; }
    if (s.tool === 'split') { splitClick(raw); return; }
    if (s.tool === 'fillet' || s.tool === 'chamfer') { cornerClick(raw, e); return; }
    if (s.tool === 'pierce') { pierceClick(e, raw); return; }
    if (DRAW_TOOLS.includes(s.tool)) { toolClick(raw); return; }
    if (CONS_TOOLS.includes(s.tool)) { constraintToolClick(raw); return; }
    const it = itemAt(raw);
    if (it) {
      const multi = e.shiftKey || e.ctrlKey;
      if (!multi && !s.selected.has(it)) s.selected.clear();
      if (multi && s.selected.has(it)) s.selected.delete(it); else s.selected.add(it);
      if (it !== 'pt:O') startDrag(it, raw);
    } else {
      if (!e.shiftKey && !e.ctrlKey) s.selected.clear();
      s.box = { a: raw, b: raw };
    }
    draw();
  },
  move(e) {
    const s = S();
    if (!s) return;
    const raw = vp.screenToPlane(e.clientX, e.clientY, s.frame);
    s.mouse = raw;
    if (s.picture) { s.picture.move(raw, e.shiftKey); return; }
    if (s.tool === 'dxfPlace') { vp.canvas.style.cursor = 'default'; return; }
    if (s.drag) { dragTo(raw, e.shiftKey); return; }
    if (s.box) { s.box.b = raw; draw(); return; }
    if (DRAW_TOOLS.includes(s.tool)) {
      const from = s.tool === 'line' ? s.pts[s.pts.length - 1]?.id : null;
      s.cursor = snap(raw, from);
      if (!clickMakesPoint(s)) s.cursor = stripAlign(s.cursor);
      if (s.cursor.point) noteRef(s.cursor.point);
      s.hover = null;
    } else if (s.tool === 'use' || (s.tool === 'pierce' && s.pts.length)) {
      const hit = vp.pick(e.clientX, e.clientY, ['edge']);
      vp.setHover(hit ? hit.obj : null);
      vp.canvas.style.cursor = hit ? 'pointer' : 'default';
      return;
    } else if (s.tool === 'fillet' || s.tool === 'chamfer') {
      s.cursor = { p: raw };
      s.hover = null;
      cornerHover(raw);
    } else if (s.tool === 'trim' || s.tool === 'extend' || s.tool === 'split') {
      s.cursor = { p: raw };
      s.hover = null;
      trimHover(raw);
    } else {
      s.cursor = { p: raw };
      s.hover = itemAt(raw);
      if (s.hover?.startsWith('pt:')) noteRef(s.hover.slice(3)); // a reference for H / V when a point is dragged next
    }
    vp.canvas.style.cursor = DRAW_TOOLS.includes(s.tool) ? 'crosshair' : s.hover ? 'pointer' : 'default';
    draw();
  },
  up() {
    const s = S();
    if (!s) return;
    if (s.picture) { s.picture.up(); return; }
    if (s.box) { finishBox(); return; }
    if (s.drag) {
      const moved = s.drag.moved;
      if (!moved) s.undo.pop(); // no change: drop the snapshot
      if (moved && s.drag.snap) finishDragSnap(s.drag);
      s.drag = null;
      if (moved) changed();
    }
  },
  dbl(e) {
    const s = S();
    if (s.picture || s.dxf) return;
    if (s.tool === 'line') { s.pts = []; s.chainStart = null; draw(); return; }
    if (s.tool === 'spline') { finishSpline(); return; }
    if (!s.tool) {
      const raw = vp.screenToPlane(e.clientX, e.clientY, s.frame);
      const hc = hitCurve(raw);
      if (hc && hc.c.type === 'spline' && !hitPoint(raw)) { insertSplinePoint(hc.c, hc.q); return; }
      if (hc?.c.type === 'text') { s.selected.clear(); s.selected.add('cv:' + hc.c.id); drawNow(); focusText(s.d.sketchPanel); return; }
      if (hc && hc.c.type !== 'line') { s.tool = 'dimension'; s.pts = []; app.emit('sketch:tool'); dimensionClick(raw, e); }
    }
  },
  leave() { if (S()) { S().cursor = null; draw(); } },
};

// Double-click on a spline adds a point there (between the two points it passes)
function insertSplinePoint(c, q) {
  const s = S();
  snapshot();
  const pts = c.pts.map((id) => P(id));
  const n = pts.length;
  // which span: walk the drawn curve, 24 samples per span, as splinePolyline does
  const pl = curvePolyline(c);
  let bi = 0, bd = Infinity;
  for (let i = 0; i + 1 < pl.length; i++) { const { d } = segDist(q, pl[i], pl[i + 1]); if (d < bd) { bd = d; bi = i; } }
  const span = Math.min(Math.floor(bi / 24), (c.closed ? n : n - 1) - 1);
  const id = uid('p');
  SK().points[id] = { x: q[0], y: q[1] };
  c.pts.splice(span + 1, 0, id);
  s.selected.clear();
  s.selected.add('pt:' + id);
  changed();
}

// exact: a snap result to use as it is (a size typed while drawing) instead of snapping at raw
function toolClick(raw, exact) {
  const s = S();
  const sk = SK();
  const fromId = s.tool === 'line' ? s.pts[s.pts.length - 1]?.id : null;
  const free = exact || autoSnap(snap(raw, fromId));
  const sn = clickMakesPoint(s) ? free : stripAlign(free);
  const c = s.construction || undefined;
  if (!s.pts.length) snapshot();
  switch (s.tool) {
    case 'point': {
      // a point of its own; on a line's middle, a curve or another point it gets the matching constraint
      if (sn.point) { s.undo.pop(); return; } // already a point there
      const id = pointFromSnap(autoSnap(sn));
      sk.points[id].standalone = true;
      resolveAndDraw(); s.d.preview();
      return;
    }
    case 'line': {
      const id = pointFromSnap(sn);
      if (!s.pts.length) { s.pts = [{ id }]; s.chainStart = id; break; }
      const a = s.pts[s.pts.length - 1].id;
      if (a !== id) {
        const line = { id: uid('c'), type: 'line', p1: a, p2: id, construction: c };
        sk.curves.push(line);
        if (sn.hv) sk.cons.push({ id: uid('k'), type: sn.hv, l: line.id });
      }
      // closing the loop on the chain's first point ends the chain
      if (id === s.chainStart) { s.pts = []; s.chainStart = null; } else s.pts = [{ id }];
      resolveAndDraw(); s.d.preview();
      if (s.pts.length) snapshot();
      break;
    }
    case 'rect': case 'centerRect': {
      if (!s.pts.length) { s.pts = [{ p: sn.p, sn }]; break; }
      const first = s.pts[0];
      if (Math.abs(first.p[0] - sn.p[0]) < 1e-9 || Math.abs(first.p[1] - sn.p[1]) < 1e-9) return;
      if (s.tool === 'rect') addRect(sk, pointFromSnap(first.sn), pointFromSnap(sn), c);
      else {
        const ctr = pointFromSnap(first.sn);
        const dx = Math.abs(sn.p[0] - first.p[0]), dy = Math.abs(sn.p[1] - first.p[1]);
        const a = uid('p'), cc = uid('p');
        sk.points[a] = { x: first.p[0] - dx, y: first.p[1] - dy };
        sk.points[cc] = { x: first.p[0] + dx, y: first.p[1] + dy };
        addRect(sk, a, cc, c, ctr);
      }
      s.pts = [];
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'text': { placeText(sn); return; }
    case 'alignedRect': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const [a, b, m] = s.pts;
      s.pts = [];
      const g = alignedRectGeom(a.p, b.p, m.p);
      if (!g) { s.undo.pop(); break; }
      const ids = [pointFromSnap(a.sn), pointFromSnap(b.sn), newPoint(g[2]), newPoint(g[3])];
      const l = ids.map((p, i) => ({ id: uid('c'), type: 'line', p1: p, p2: ids[(i + 1) % 4], construction: c }));
      sk.curves.push(...l);
      sk.cons.push({ id: uid('k'), type: 'perpendicular', l1: l[0].id, l2: l[1].id }, { id: uid('k'), type: 'parallel', l1: l[0].id, l2: l[2].id },
        { id: uid('k'), type: 'parallel', l1: l[1].id, l2: l[3].id });
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'circle3': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const pts = s.pts;
      s.pts = [];
      const g = arcFrom3(pts[0].p, pts[1].p, pts[2].p);
      if (!g) { s.undo.pop(); toast('Those three points are in one line'); break; }
      const curve = { id: uid('c'), type: 'circle', c: newPoint(g.c), r: dist(g.c, pts[0].p), construction: c };
      sk.curves.push(curve);
      for (const q of pts) if (q.sn.point) sk.cons.push({ id: uid('k'), type: 'onCircle', pt: q.sn.point, c: curve.id });
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'circle': {
      if (!s.pts.length) { s.pts = [{ p: sn.p, sn }]; break; }
      const r = dist(s.pts[0].p, sn.p);
      if (r < 1e-9) return;
      sk.curves.push({ id: uid('c'), type: 'circle', c: pointFromSnap(s.pts[0].sn), r, construction: c });
      s.pts = [];
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'centerArc': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const [pc, ps, pe] = s.pts;
      s.pts = [];
      const r = dist(pc.p, ps.p);
      if (r < 1e-9) break;
      const ang = Math.atan2(pe.p[1] - pc.p[1], pe.p[0] - pc.p[0]);
      const endSn = { ...pe.sn, p: [pc.p[0] + r * Math.cos(ang), pc.p[1] + r * Math.sin(ang)] };
      if (pe.sn.point) delete endSn.point;
      delete endSn.alignH; delete endSn.alignV; // the end lies on the radius, not where it was clicked
      const cId = pointFromSnap(pc.sn), sId = pointFromSnap(ps.sn), eId = pointFromSnap(endSn);
      sk.curves.push({ id: uid('c'), type: 'arc', c: cId, s: sId, e: eId, construction: c });
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'tangentArc': {
      if (!s.pts.length) {
        if (!sn.point || !tangentAt(sn.point)) { s.undo.pop(); toast('Start a tangent arc on the end of a line or arc'); return; }
        s.pts = [{ id: sn.point, p: sn.p, sn }];
        break;
      }
      const st = s.pts[0];
      const t = tangentAt(st.id);
      const arc = tangentArcGeom(st.p, t, sn.p);
      s.pts = [];
      if (!arc) break;
      const eId = pointFromSnap(sn), cId = uid('p');
      sk.points[cId] = { x: arc.c[0], y: arc.c[1] };
      const curve = { id: uid('c'), type: 'arc', c: cId, s: arc.ccw ? st.id : eId, e: arc.ccw ? eId : st.id, construction: c };
      sk.curves.push(curve);
      const prev = tangentCurve(st.id, curve.id);
      if (prev?.type === 'line') sk.cons.push({ id: uid('k'), type: 'tangent', l: prev.id, c: curve.id });
      else if (prev) sk.cons.push({ id: uid('k'), type: 'tangent', c1: prev.id, c2: curve.id });
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'slot': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const [a, b, m] = s.pts;
      s.pts = [];
      addSlot(sk, a, b, m.p, c);
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'polygon': {
      if (!s.pts.length) { s.pts = [{ p: sn.p, sn }]; break; }
      const ctr = s.pts[0];
      s.pts = [];
      if (dist(ctr.p, sn.p) < 1e-9) break;
      addPolygon(sk, ctr, sn.p, opts.sides, c, opts.around);
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'ellipse': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const [pc, pa, pm] = s.pts;
      s.pts = [];
      const u = [pa.p[0] - pc.p[0], pa.p[1] - pc.p[1]], L = Math.hypot(...u);
      if (L < 1e-9) break;
      const r = Math.abs(((pm.p[0] - pc.p[0]) * -u[1] + (pm.p[1] - pc.p[1]) * u[0]) / L);
      if (r < 1e-9) break;
      sk.curves.push({ id: uid('c'), type: 'ellipse', c: pointFromSnap(pc.sn), a: pointFromSnap(pa.sn), r, construction: c });
      resolveAndDraw(); s.d.preview();
      break;
    }
    case 'spline': {
      const id = pointFromSnap(sn);
      if (s.pts.length >= 2 && id === s.pts[0].id) { finishSpline(true); return; }
      s.pts.push({ id, p: P(id) });
      break;
    }
    case 'arc': {
      s.pts.push({ p: sn.p, sn });
      if (s.pts.length < 3) break;
      const [p0, p1, pm] = s.pts;
      const a = arcFrom3(p0.p, p1.p, pm.p);
      s.pts = [];
      if (!a) break;
      const sId = pointFromSnap(p0.sn), eId = pointFromSnap(p1.sn);
      const cId = uid('p');
      sk.points[cId] = { x: a.c[0], y: a.c[1] };
      sk.curves.push({ id: uid('c'), type: 'arc', c: cId, s: a.ccw ? sId : eId, e: a.ccw ? eId : sId, construction: c });
      resolveAndDraw(); s.d.preview();
      break;
    }
  }
  draw();
}

function startDrag(item, raw) {
  const s = S();
  snapshot();
  const kind = item.slice(0, 2), id = item.slice(3);
  const drag = { kind, id, start: raw, moved: false };
  if (kind === 'pt') dragSnapSetup(drag);
  if (kind === 'cv') {
    const c = curveById(SK(), id);
    drag.curve = c;
    if (c.type === 'circle') drag.mode = 'radius';
    else drag.pts = (c.type === 'line' ? [c.p1, c.p2] : c.type === 'spline' || c.type === 'text' ? [...new Set(c.pts)] : c.type === 'ellipse' ? [c.c, c.a] : [c.c, c.s, c.e])
      .filter((pid) => pid && pid !== 'O' && !SK().points[pid]?.fixed).map((pid) => [pid, ...P(pid)]);
  }
  s.drag = drag;
}

let dragQueued = false;
function dragTo(raw, free) {
  const s = S();
  const dr = s.drag;
  if (!dr.moved && dist(raw, dr.start) < tolW(2)) return;
  dr.moved = true;
  dr.target = raw;
  if (dr.kind === 'pt' && !SK().points[dr.id]?.fixed) {
    dr.snap = free ? null : dragSnap(dr, raw);
    if (dr.snap) dr.target = dr.snap.p;
  }
  if (dragQueued) return;
  dragQueued = true;
  requestAnimationFrame(() => {
    dragQueued = false;
    const d = S()?.drag;
    if (!d) return;
    const t = d.target;
    if (d.kind === 'pt') solve(SK(), { drag: { pointId: d.id, x: t[0], y: t[1] } });
    else if (d.mode === 'radius') solve(SK(), { drag: { radiusOf: d.id, r: dist(t, P(d.curve.c)) } });
    else {
      const dx = t[0] - d.start[0], dy = t[1] - d.start[1];
      solve(SK(), { drag: { points: d.pts.map(([pid, x, y]) => [pid, x + dx, y + dy]) } });
    }
    S().analysis = analyze(SK());
    draw();
    S().d.preview();
  });
}

function finishBox() {
  const s = S();
  const { a, b } = s.box;
  s.box = null;
  const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  if (x1 - x0 < tolW(3) && y1 - y0 < tolW(3)) { draw(); return; }
  const inside = (p) => p[0] >= x0 && p[0] <= x1 && p[1] >= y0 && p[1] <= y1;
  for (const c of SK().curves) if (curvePolyline(c).every(inside)) s.selected.add('cv:' + c.id);
  const used = usedPoints();
  for (const [id, p] of Object.entries(SK().points)) if (id !== 'O' && used.has(id) && inside([p.x, p.y])) s.selected.add('pt:' + id);
  draw();
}

function deleteSelected() {
  const s = S();
  if (!s.selected.size) return;
  snapshot();
  const sk = SK();
  const delPts = new Set(), delCurves = new Set(), delCons = new Set();
  for (const k of s.selected) {
    const id = k.slice(3);
    if (k.startsWith('pt:') && id !== 'O') delPts.add(id);
    if (k.startsWith('cv:')) delCurves.add(id);
    if (k.startsWith('cn:')) delCons.add(id);
  }
  for (const c of sk.curves) {
    if (c.type === 'spline' && !delCurves.has(c.id) && c.pts.some((p) => delPts.has(p))) {
      // deleting points of a spline removes them from it; the spline stays while it has enough points
      const keep = c.pts.filter((p) => !delPts.has(p));
      if (keep.length >= (c.closed ? 3 : 2)) { c.pts = keep; continue; }
      delCurves.add(c.id);
    }
    if ([c.p1, c.p2, c.c, c.s, c.e, c.a].some((p) => delPts.has(p)) || (c.type === 'text' && c.pts.some((p) => delPts.has(p)))) delCurves.add(c.id);
  }
  for (const c of sk.curves) if (c.box && delCurves.has(c.box)) delCurves.add(c.id); // a text takes its box along
  sk.curves = sk.curves.filter((c) => !delCurves.has(c.id));
  const used = usedPoints();
  for (const id of Object.keys(sk.points)) if (id !== 'O' && !used.has(id)) delPts.add(id);
  const refs = (k) => Object.values(k).flat();
  for (const k of sk.cons) if ((k.type === 'fixMarker' || k.type === 'pierce') && delCons.has(k.id)) k.pts.forEach((p) => { if (sk.points[p]) delete sk.points[p].fixed; });
  sk.cons = sk.cons.filter((k) => !delCons.has(k.id) && !refs(k).some((v) => delCurves.has(v) || delPts.has(v)));
  for (const id of delPts) delete sk.points[id];
  pruneSharps(sk);
  s.selected.clear();
  changed();
}

// ------------------------------------------------------------ Use (project part edges)
function useClick(e) {
  const hit = vp.pick(e.clientX, e.clientY, ['edge']);
  if (!hit) return;
  const d = hit.data;
  if (isAround(d.part)) {        // an edge of a neighbour in the assembly: the curves follow it
    snapshot();
    const err = useAroundEdge(SK(), d, S().frame);
    if (err) { S().undo.pop(); toast(err, 4000); } else changed();
    return;
  }
  const b = vp.frameBasis(S().frame);
  const to2 = (p3) => { const v = new THREE.Vector3(...p3).sub(b.o); return [v.dot(b.x), v.dot(b.y)]; };
  const sk = SK();
  const fixedPt = (p) => {
    for (const [id, q] of Object.entries(sk.points)) if (Math.hypot(q.x - p[0], q.y - p[1]) < 1e-6) return id;
    const id = uid('p');
    sk.points[id] = { x: p[0], y: p[1], fixed: true };
    return id;
  };
  snapshot();
  const before = sk.curves.length;
  if (d.curve === 'line' && d.a && d.b) {
    const a = fixedPt(to2(d.a)), c = fixedPt(to2(d.b));
    if (a !== c) sk.curves.push({ id: uid('c'), type: 'line', p1: a, p2: c, used: true });
  } else if (d.curve === 'circle' && d.center) {
    if (Math.abs(new THREE.Vector3(...d.axis).normalize().dot(b.n)) < 0.999) { S().undo.pop(); toast('That circle is not parallel to the sketch plane'); return; }
    if (d.arc) {
      const A = to2(d.a), B = to2(d.b), M = to2(d.m);
      const arc = arcFrom3(A, B, M);
      if (arc) {
        const sId = fixedPt(A), eId = fixedPt(B), cId = fixedPt(to2(d.center));
        sk.curves.push({ id: uid('c'), type: 'arc', c: cId, s: arc.ccw ? sId : eId, e: arc.ccw ? eId : sId, used: true });
      }
    } else {
      sk.curves.push({ id: uid('c'), type: 'circle', c: fixedPt(to2(d.center)), r: d.r, fixedR: true, used: true });
    }
  } else {
    // other curves: follow the tessellated polyline
    const p = hit.obj.geometry.attributes.position;
    let prev = null;
    for (let i = 0; i < p.count; i++) {
      const id = fixedPt(to2([p.getX(i), p.getY(i), p.getZ(i)]));
      if (prev && prev !== id) sk.curves.push({ id: uid('c'), type: 'line', p1: prev, p2: id, used: true });
      prev = id;
    }
  }
  if (sk.curves.length === before) { S().undo.pop(); return; }
  changed();
}

// ------------------------------------------------------------ constraints
const isLine = (it) => it.kind === 'cv' && curveById(SK(), it.id)?.type === 'line';
const isRound = (it) => it.kind === 'cv' && ['circle', 'arc'].includes(curveById(SK(), it.id)?.type);
const isPt = (it) => it.kind === 'pt';

function applyConstraint(type, items) {
  const sk = SK();
  const add = [];
  const lines = items.filter(isLine), rounds = items.filter(isRound), pts = items.filter(isPt);
  const k = (o) => add.push({ id: uid('k'), ...o });
  switch (type) {
    case 'horizontal': case 'vertical':
      if (lines.length && !pts.length) lines.forEach((l) => k({ type, l: l.id }));
      else if (pts.length === 2) k({ type, p: pts[0].id, q: pts[1].id });
      break;
    case 'coincident':
      if (pts.length === 2) k({ type: 'coincident', p: pts[0].id, q: pts[1].id });
      else if (pts.length === 1 && lines.length === 1) k({ type: 'onLine', pt: pts[0].id, l: lines[0].id });
      else if (pts.length === 1 && rounds.length === 1) k({ type: 'onCircle', pt: pts[0].id, c: rounds[0].id });
      else if (lines.length === 2 && !pts.length) { // in line with each other
        const [l1, l2] = lines.map((l) => curveById(sk, l.id));
        for (const p of [l2.p1, l2.p2]) if (p !== l1.p1 && p !== l1.p2) k({ type: 'onLine', pt: p, l: l1.id });
      }
      break;
    case 'parallel': case 'perpendicular':
      if (lines.length === 2) k({ type, l1: lines[0].id, l2: lines[1].id });
      break;
    case 'equal':
      if (lines.length >= 2) for (let i = 1; i < lines.length; i++) k({ type, c1: lines[0].id, c2: lines[i].id });
      else if (rounds.length >= 2) for (let i = 1; i < rounds.length; i++) k({ type, c1: rounds[0].id, c2: rounds[i].id });
      break;
    case 'midpoint':
      if (pts.length === 1 && lines.length === 1) k({ type, pt: pts[0].id, l: lines[0].id });
      break;
    case 'concentric':
      if (rounds.length === 2) k({ type, c1: rounds[0].id, c2: rounds[1].id });
      else if (rounds.length === 1 && pts.length === 1) k({ type: 'coincident', p: curveById(sk, rounds[0].id).c, q: pts[0].id });
      break;
    case 'tangent':
      if (lines.length === 1 && rounds.length === 1) k({ type, l: lines[0].id, c: rounds[0].id });
      else if (rounds.length === 2) {
        const [a, b] = rounds.map((x) => curveGeom(curveById(sk, x.id)));
        k({ type, c1: rounds[0].id, c2: rounds[1].id, ...(dist(a.c, b.c) < Math.max(a.r, b.r) ? { inside: true } : {}) });
      }
      break;
    case 'symmetric':
      if (pts.length === 2 && lines.length === 1) k({ type, p: pts[0].id, q: pts[1].id, l: lines[0].id });
      else if (lines.length === 3) { // two lines symmetric about the third: pair their end points
        const [l1, l2, ax] = lines.map((l) => curveById(sk, l.id));
        k({ type, p: l1.p1, q: l2.p1, l: ax.id }); k({ type, p: l1.p2, q: l2.p2, l: ax.id });
      }
      break;
    case 'normal':
      if (lines.length === 1 && rounds.length === 1) k({ type, l: lines[0].id, c: rounds[0].id });
      break;
    case 'fix': {
      const ids = new Set(pts.map((p) => p.id));
      for (const it of items.filter((i) => i.kind === 'cv')) {
        const c = curveById(sk, it.id);
        [c.p1, c.p2, c.c, c.s, c.e].filter(Boolean).forEach((p) => ids.add(p));
      }
      ids.delete('O');
      if (!ids.size) return false;
      snapshot();
      ids.forEach((id) => { if (sk.points[id]) sk.points[id].fixed = true; });
      sk.cons.push({ id: uid('k'), type: 'fixMarker', pts: [...ids] });
      return true;
    }
  }
  if (!add.length) return false;
  snapshot();
  sk.cons.push(...add);
  const r = solve(sk);
  if (!r.ok) {
    sk.cons = sk.cons.filter((x) => !add.includes(x));
    S().undo.pop();
    solve(sk);
    toast('That constraint would over-define the sketch');
  }
  return true;
}

function constraintToolClick(raw) {
  const s = S();
  const it = itemAt(raw);
  if (!it) return;
  s.pts.push({ kind: it.slice(0, 2), id: it.slice(3) });
  s.selected.add(it);
  const need = { horizontal: 1, vertical: 1, fix: 1, symmetric: 3 }[s.tool] || 2;
  if (s.pts.length >= need) {
    const single = need === 1 && s.pts[0].kind === 'pt' && s.tool !== 'fix'; // H/V on points needs two
    if (!single) {
      const ok = applyConstraint(s.tool, s.pts);
      if (ok || s.pts.length >= 3) { s.pts = []; s.selected.clear(); changed(); }
    }
  }
  draw();
}

// ------------------------------------------------------------ dimensions
let dimInput = null;
function closeDimInput() {
  if (!dimInput) return;
  const id = dimInput.dataset.con;
  dimInput.remove(); dimInput = null;
  labelEls.find((l) => l.dataset.con === id)?.style.removeProperty('visibility');
}

const DIM_TEXT = {
  distance: (k) => dimText(k), hDistance: (k) => dimText(k), vDistance: (k) => dimText(k),
  length: (k) => dimText(k), pointLineDistance: (k) => dimText(k), lineDistance: (k) => dimText(k),
  diameter: (k) => 'Ø ' + dimText(k), radius: (k) => 'R ' + dimText(k), angle: (k) => dimText(k),
};
const isDim = (k) => k.type in DIM_TEXT;

function measure(k) {
  const sk = SK();
  const len = (v) => Math.hypot(v[0], v[1]);
  const L = (id) => { const c = curveById(sk, id); return [P(c.p1), P(c.p2)]; };
  switch (k.type) {
    case 'distance': return dist(P(k.p), P(k.q));
    case 'hDistance': return Math.abs(P(k.q)[0] - P(k.p)[0]);
    case 'vDistance': return Math.abs(P(k.q)[1] - P(k.p)[1]);
    case 'length': { const [a, b] = L(k.l); return dist(a, b); }
    case 'pointLineDistance': { const [a, b] = L(k.l); const d = [b[0] - a[0], b[1] - a[1]]; const p = P(k.pt); return Math.abs(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0])) / (len(d) || 1); }
    case 'lineDistance': { const [a, b] = L(k.l1); const [c] = L(k.l2); const d = [b[0] - a[0], b[1] - a[1]]; return Math.abs(d[0] * (c[1] - a[1]) - d[1] * (c[0] - a[0])) / (len(d) || 1); }
    case 'diameter': case 'radius': {
      const c = curveById(sk, k.c);
      const r = c.type === 'circle' || c.type === 'ellipse' ? c.r : dist(P(c.s), P(c.c));
      return k.type === 'diameter' ? 2 * r : r;
    }
    case 'angle': {
      const [a, b] = L(k.l1), [c, d] = L(k.l2);
      const u = [b[0] - a[0], b[1] - a[1]], v = [d[0] - c[0], d[1] - c[1]];
      const ang = Math.atan2(Math.abs(u[0] * v[1] - u[1] * v[0]), u[0] * v[0] + u[1] * v[1]) * 180 / Math.PI;
      return Math.min(ang, 180 - ang);
    }
  }
  return 0;
}

// The first click picks an item and a live dimension follows the mouse; clicking another
// point or curve turns it into a dimension between the two; clicking empty space places it.
function dimCandidate(items, cur) {
  const sk = SK();
  const [a, b] = items;
  const cv = (it) => (it.kind === 'cv' ? curveById(sk, it.id) : null);
  const round = (c) => c && (c.type === 'circle' || c.type === 'arc');
  if (!b) {
    const c = cv(a);
    if (!c) return null;
    if (c.type === 'circle') return { type: 'diameter', c: c.id };
    if (c.type === 'arc') return { type: 'radius', c: c.id };
    if (c.type === 'line') return { type: 'length', l: c.id };
    return null;
  }
  // circles and arcs take part through their centres
  const asPt = (it) => (it.kind === 'pt' ? it.id : round(cv(it)) ? cv(it).c : null);
  const pa = asPt(a), pb = asPt(b);
  if (pa && pb) {
    if (pa === pb) return null;
    const A = P(pa), B = P(pb);
    const inX = cur[0] > Math.min(A[0], B[0]) && cur[0] < Math.max(A[0], B[0]);
    const inY = cur[1] > Math.min(A[1], B[1]) && cur[1] < Math.max(A[1], B[1]);
    let type = 'distance';
    if (Math.abs(A[0] - B[0]) < 1e-6) type = 'vDistance';
    else if (Math.abs(A[1] - B[1]) < 1e-6) type = 'hDistance';
    else if (inX && !inY) type = 'hDistance';
    else if (inY && !inX) type = 'vDistance';
    return { type, p: pa, q: pb };
  }
  if (pa && isLine(b)) return { type: 'pointLineDistance', pt: pa, l: b.id };
  if (pb && isLine(a)) return { type: 'pointLineDistance', pt: pb, l: a.id };
  if (isLine(a) && isLine(b) && a.id !== b.id) {
    const la = curveById(sk, a.id), lb = curveById(sk, b.id);
    const u = [P(la.p2)[0] - P(la.p1)[0], P(la.p2)[1] - P(la.p1)[1]], v = [P(lb.p2)[0] - P(lb.p1)[0], P(lb.p2)[1] - P(lb.p1)[1]];
    const sinA = Math.abs(u[0] * v[1] - u[1] * v[0]) / (Math.hypot(...u) * Math.hypot(...v) || 1);
    return sinA < 1e-3 ? { type: 'lineDistance', l1: la.id, l2: lb.id } : { type: 'angle', l1: la.id, l2: lb.id };
  }
  return null;
}

function dimensionClick(raw, ev) {
  const s = S();
  const pid = hitPoint(raw);
  const hc = pid ? null : hitCurve(raw);
  const item = pid ? { kind: 'pt', id: pid } : hc ? { kind: 'cv', id: hc.c.id } : null;
  if (!s.pts.length) {
    if (!item) return;
    s.pts = [item];
    s.selected.add(item.kind + ':' + item.id);
    draw();
    return;
  }
  const first = s.pts[0];
  if (item && s.pts.length === 1 && !(item.kind === first.kind && item.id === first.id) && dimCandidate([first, item], raw)) {
    s.pts.push(item);
    s.selected.add(item.kind + ':' + item.id);
    draw();
    return;
  }
  const k = dimCandidate(s.pts, raw);
  s.pts = [];
  s.selected.clear();
  s.dimPreview = null;
  if (!k) { draw(); return; }
  createDim(k, raw, ev);
}

function createDim(k, pos, ev) {
  const sk = SK();
  k.id = uid('k');
  k.value = measure(k);
  k.pos = pos;
  if (!skVis.dimensions) setSkVis('dimensions', true); // a new dimension must be seen
  snapshot();
  const free = analyze(sk).dof;
  sk.cons.push(k);
  if (!solve(sk).ok || analyze(sk).dof === free) {      // the sketch fixes that size already
    k.driven = true;
    solve(sk);
    toast('Other dimensions already fix that size, so this one is for reference', 3500);
    changed();
    sketch.active.placedRef = k.id; // no size box opens, so the Enter people press out of habit must not finish the sketch
    addEventListener('pointerdown', () => { if (sketch.active) sketch.active.placedRef = null; }, { once: true, capture: true });
    return;
  }
  changed();
  editDim(k, ev, true);
}

// the one selected dimension: 'driving', 'driven' (a reference dimension) or null
const selectedDim = () => {
  const s = S();
  const id = s?.selected.size === 1 ? [...s.selected][0] : '';
  return id.startsWith('cn:') ? SK().cons.find((k) => 'cn:' + k.id === id && isDim(k)) : null;
};
export function dimensionRole() { const k = selectedDim(); return k ? (k.driven ? 'driven' : 'driving') : null; }
function toggleDriven() {
  const k = selectedDim();
  if (!k) return;
  const sk = SK();
  snapshot();
  if (!k.driven) { k.driven = true; delete k.expr; changed(); return; }
  const free = analyze(sk).dof;
  k.value = measure(k);
  delete k.driven;
  if (!solve(sk).ok || analyze(sk).dof === free) {
    restoreSnapshot();
    toast('Other dimensions already fix that size. Delete one of them, or make it a reference, first', 4000);
    draw();
    return;
  }
  changed();
}

// a dimension's label: its value, and the formula when it has one ("L*2 = 100 mm")
function dimText(k) {
  const v = k.type === 'angle' ? `${+k.value.toFixed(3)}°` : fmt(k.value);
  if (k.driven) return `(${v})`;
  return k.expr ? `${k.expr.replace(/^=/, '')} = ${v}` : v;
}
// variables and configuration inputs the sketch can use (those above it in the feature list)
const sketchEnv = () => S()?.d?.env?.() || {};

function editDim(k, ev, isNew) {
  closeDimInput();
  if (k.driven) { toast('A reference dimension only shows a size. Right-click it to make it drive the sketch', 3500); return; }
  const r = vp.canvas.getBoundingClientRect();
  const sp = vp.project(vp.sk2w(S().frame, k.pos || [0, 0]));
  const shown = k.expr ? k.expr.replace(/^=/, '') : k.type === 'angle' ? `${+k.value.toFixed(4)} deg` : fmt(k.value);
  dimInput = el('input', { class: 'dim-input', type: 'text', value: shown, title: 'A value with or without units (12, 3in, 30deg) or a formula over variables (L/2 + 3mm)' });
  dimInput.style.left = (ev ? ev.clientX - r.left : sp.x) + 'px';
  dimInput.style.top = (ev ? ev.clientY - r.top : sp.y) + 'px';
  document.getElementById('labels').append(dimInput);
  const inp = dimInput;
  inp.dataset.con = k.id;
  labelEls.find((l) => l.dataset.con === k.id)?.style.setProperty('visibility', 'hidden');      // its number would lie over what is typed
  setTimeout(() => { if (document.activeElement !== inp) { inp.focus(); inp.select(); } }, 30);
  const apply = () => {
    const pr = parseField(inp.value, dimKind(k), sketchEnv());
    const v = pr.error ? NaN : pr.value;
    if (!Number.isFinite(v) || v < 0 || (v === 0 && k.type !== 'angle')) { inp.style.borderColor = 'var(--error)'; inp.title = pr.error || 'Must be more than 0'; return false; }
    const sk = SK();
    const kk = sk.cons.find((x) => x.id === k.id);
    if (!kk) { closeDimInput(); return false; }
    const old = kk.value, oldExpr = kk.expr;
    if (!isNew) snapshot();
    kk.value = v;
    if (typeof pr.stored === 'string') kk.expr = pr.stored; else delete kk.expr;
    const res = solve(sk);
    if (!res.ok) {
      kk.value = old; if (oldExpr) kk.expr = oldExpr; else delete kk.expr; solve(sk);
      if (!isNew) S().undo.pop();
      inp.style.borderColor = 'var(--error)';
      toast('Could not solve the sketch with that value');
      return false;
    }
    closeDimInput();
    toolDimEdited(kk);
    changed();
    return true;
  };
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') apply();
    if (e.key === 'Escape') closeDimInput();
  });
  inp.addEventListener('blur', () => setTimeout(() => { if (dimInput === inp && document.activeElement !== inp) closeDimInput(); }, 150));
}

// ------------------------------------------------------------ drawing
const labelEls = [];
function clearLabels() { while (labelEls.length) labelEls.pop().remove(); }

let drawQueued = false;
function draw() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => { drawQueued = false; drawNow(); });
}

// The looks of lines and points are kept from one drawing to the next: with the last of a kind gone, the graphics card
// would have to prepare its program again at every mouse move.
const looks = new Map();
const look = (Kind, color, size) => {
  const k = `${Kind.name}|${color}|${size || ''}`;
  let m = looks.get(k);
  if (!m) {
    looks.set(k, m = new Kind({ color, depthTest: false, ...(size ? { size, sizeAttenuation: false } : { transparent: true }) }));
    m.shared = true;       // vp.clearGroup leaves it alone
  }
  return m;
};
const lineLook = (color, dashed) => (dashed ? Object.assign(look(THREE.LineDashedMaterial, color), { dashSize: tolW(5), gapSize: tolW(4) }) : look(THREE.LineBasicMaterial, color));

function drawNow() {
  const s = S();
  vp.clearGroup(vp.overlay);
  clearLabels();
  if (!s) return;
  const fr = s.frame;
  const sk = SK();
  showPictures(fr, sk.pictures);
  const det = s.analysis?.determined || new Set();
  const g = new THREE.Group();
  const W = (p) => vp.sk2w(fr, p);
  const basis = vp.frameBasis(fr);
  const addLine = (pts, color, dashed, thick) => {
    const mat = lineLook(color, dashed);
    const offs = thick ? [[0, 0], [0.7, 0], [0, 0.7], [-0.7, 0], [0, -0.7]] : [[0, 0]];
    for (const [ox, oy] of offs) {
      const w = tolW(1);
      const geo = new THREE.BufferGeometry().setFromPoints(pts.map((p) => W(p).addScaledVector(basis.x, ox * w).addScaledVector(basis.y, oy * w)));
      const l = new THREE.Line(geo, mat);
      if (dashed) l.computeLineDistances();
      l.renderOrder = 10;
      g.add(l);
    }
  };
  // Curves that aren't hovered or selected are drawn together, one object per colour: thousands of lines stay quick
  const many = new Map();
  const o3 = W([0, 0]), lift = (p, out) => out.push(o3.x + p[0] * basis.x.x + p[1] * basis.y.x, o3.y + p[0] * basis.x.y + p[1] * basis.y.y, o3.z + p[0] * basis.x.z + p[1] * basis.y.z);
  const addMany = (pl, color, dashed) => {
    const k = `${color}|${!!dashed}`;
    if (!many.has(k)) many.set(k, { color, dashed, at: [], along: [] });
    const m = many.get(k);
    let d = 0;
    for (let i = 0; i + 1 < pl.length; i++) {
      lift(pl[i], m.at); lift(pl[i + 1], m.at);
      if (dashed) { m.along.push(d); d += dist(pl[i], pl[i + 1]); m.along.push(d); }
    }
  };
  paintToolPanel();
  const hov = s.hover;
  for (const c of sk.curves) {
    const key = 'cv:' + c.id;
    let color = c.construction ? SK_COLORS.construction : curveDetermined(sk, c, det) ? SK_COLORS.defined : SK_COLORS.under;
    const sel = s.selected.has(key);
    if (sel) color = SK_COLORS.selected; else if (hov === key) color = SK_COLORS.hover;
    for (const pl of curvePolylines(c)) if (sel || hov === key) addLine(pl, color, c.construction, true); else addMany(pl, color, c.construction);
  }
  for (const e of s.dxf?.preview || []) if (e.pl) addMany(e.pl, SK_COLORS.preview, e.dashed);
  for (const { color, dashed, at, along } of many.values()) {
    const geo = new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(at, 3));
    if (dashed) geo.setAttribute('lineDistance', new THREE.Float32BufferAttribute(along, 1));
    const l = new THREE.LineSegments(geo, lineLook(color, dashed));
    l.renderOrder = 10;
    g.add(l);
  }
  const ptsDef = [], ptsUnder = [], ptsSel = [], ptsSharp = [];
  const used = usedPoints();
  for (const [id, p] of Object.entries(sk.points)) {
    if (!used.has(id)) continue;
    const w = W([p.x, p.y]);
    if (s.selected.has('pt:' + id) || hov === 'pt:' + id) ptsSel.push(w);
    else if (p.sharp) ptsSharp.push(w);
    else if (det.has(id)) ptsDef.push(w); else ptsUnder.push(w);
  }
  const addPts = (arr, color, size) => {
    if (!arr.length) return;
    const m = new THREE.Points(new THREE.BufferGeometry().setFromPoints(arr), look(THREE.PointsMaterial, color, size));
    m.renderOrder = 11;
    g.add(m);
  };
  addPts(ptsSharp, SK_COLORS.construction, 4);
  addPts(ptsDef, SK_COLORS.defined, 5);
  addPts(ptsUnder, SK_COLORS.under, 5);
  addPts(ptsSel, SK_COLORS.selected, 8);
  if (s.dxf) {
    addPts(s.dxf.preview.filter((e) => e.p).map((e) => W(e.p)), SK_COLORS.preview, 7);
    addPts(s.dxf.loose.map(W), SK_COLORS.snap, 8);
  }
  const pm = s.picture?.marks();
  if (pm) {
    for (const l of pm.lines) addLine(l, pm.colour);
    addPts(pm.dots.map(W), pm.colour, 9);
    if (pm.turn) addPts([W(pm.turn)], pm.turnColour, 11);
  }

  const cur = s.cursor?.p;
  if (DRAW_TOOLS.includes(s.tool) && cur && s.pts.length) {
    const rb = SK_COLORS.preview;
    const p0 = s.pts[0].id ? P(s.pts[0].id) : s.pts[0].p;
    if (s.tool === 'line') addLine([P(s.pts[s.pts.length - 1].id), cur], rb);
    if (s.tool === 'rect') addLine(entityPolyline({ type: 'rect', p1: p0, p2: cur }), rb);
    if (s.tool === 'centerRect') {
      const dx = Math.abs(cur[0] - p0[0]), dy = Math.abs(cur[1] - p0[1]);
      addLine(entityPolyline({ type: 'rect', p1: [p0[0] - dx, p0[1] - dy], p2: [p0[0] + dx, p0[1] + dy] }), rb);
      addLine([[p0[0] - dx, p0[1] - dy], [p0[0] + dx, p0[1] + dy]], rb, true);
      addLine([[p0[0] + dx, p0[1] - dy], [p0[0] - dx, p0[1] + dy]], rb, true);
    }
    if (s.tool === 'circle') addLine(entityPolyline({ type: 'circle', c: p0, r: dist(p0, cur) }), rb);
    for (const pl of previewNew(s, p0, cur)) addLine(pl.pts, rb, pl.dashed);
    if (s.tool === 'arc') {
      if (s.pts.length === 1) addLine([p0, cur], rb, true);
      else {
        const a = arcFrom3(s.pts[0].p, s.pts[1].p, cur);
        if (a) {
          const r = dist(a.c, s.pts[0].p);
          let a0 = Math.atan2(s.pts[0].p[1] - a.c[1], s.pts[0].p[0] - a.c[0]), a1 = Math.atan2(s.pts[1].p[1] - a.c[1], s.pts[1].p[0] - a.c[0]);
          if (!a.ccw) [a0, a1] = [a1, a0];
          while (a1 <= a0) a1 += 2 * Math.PI;
          addLine(entityPolyline({ type: 'arc', c: a.c, r, a0, a1 }), rb);
        }
      }
    }
    liveLabel(cur);
  }
  if (DRAW_TOOLS.includes(s.tool) && s.cursor) {
    const sn = s.cursor;
    if (sn.point || sn.midOf || sn.onCurve || sn.intersection) addPts([W(sn.p)], SK_COLORS.snap, 9);
    if (sn.hv || sn.midOf || sn.intersection) {
      const sp = vp.project(W(sn.p));
      const ic = sn.hv === 'horizontal' ? 'cHorizontal' : sn.hv === 'vertical' ? 'cVertical' : sn.intersection ? 'cCoincident' : 'cMidpoint';
      const tag = el('div', { class: 'cons-glyph infer', html: icons[ic] });
      tag.style.left = sp.x + 14 + 'px'; tag.style.top = sp.y - 14 + 'px';
      document.getElementById('labels').append(tag); labelEls.push(tag);
    }
  }
  if (s.tool === 'text' && cur && s.toolText) for (const pl of toolTextLoops(cur)) addLine(pl, SK_COLORS.preview);
  if (s.tool === 'point' && s.cursor && !s.cursor.point) addPts([W(s.cursor.p)], SK_COLORS.preview, 7);
  const al = s.drag?.snap || (DRAW_TOOLS.includes(s.tool) ? s.cursor : null);
  if (al && (al.alignH || al.alignV)) { // dashed line from the reference point, and H / V beside it
    for (const [ref, t] of [[al.alignH, 'H'], [al.alignV, 'V']]) {
      if (!ref) continue;
      addLine([P(ref), al.p], SK_COLORS.snap, true);
      const sp = vp.project(W(al.p));
      const tag = el('div', { class: 'cons-glyph infer', html: icons[t === 'H' ? 'cHorizontal' : 'cVertical'] });
      tag.style.left = sp.x + (t === 'H' ? 14 : -28) + 'px'; tag.style.top = sp.y + 6 + 'px';
      document.getElementById('labels').append(tag); labelEls.push(tag);
    }
    addPts([W(al.p)], SK_COLORS.snap, 9);
  }
  if (s.drag?.snap && !s.drag.snap.alignH && !s.drag.snap.alignV) { // a dragged point about to snap: mark the spot and say what it will become
    const sn = s.drag.snap;
    addPts([W(sn.p)], SK_COLORS.snap, 11);
    const sp = vp.project(W(sn.p));
    const tag = el('div', { class: 'cons-glyph infer', html: icons[sn.midOf ? 'cMidpoint' : 'cCoincident'] });
    tag.style.left = sp.x + 14 + 'px'; tag.style.top = sp.y - 14 + 'px';
    document.getElementById('labels').append(tag); labelEls.push(tag);
  }
  if (PICK_TOOLS.includes(s.tool) && s.trimHover) {
    const th = s.trimHover;
    if (th.pl) addLine(th.pl, th.color, th.dashed, true);
    if (th.pt) addPts([W(th.pt)], SK_COLORS.snap, 10);
  }
  s.dimPreview = null;
  if (s.tool === 'dimension' && s.pts.length && s.mouse) {
    const k = dimCandidate(s.pts, s.mouse);
    if (k) { k.id = 'preview'; k.value = measure(k); k.pos = s.mouse; s.dimPreview = k; }
  }
  if (s.box) {
    const { a, b } = s.box;
    addLine([[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]], [a[0], a[1]]], SK_COLORS.preview, true);
  }
  vp.overlay.add(g);
  drawDimensions(g, !skVis.dimensions);
  drawConstraintGlyphs();
  vp.requestRender();
}

function liveLabel(cur) {
  const s = S();
  const last = s.pts[s.pts.length - 1];
  const a = last.id ? P(last.id) : last.p;
  let txt = '';
  if (s.tool === 'line') txt = fmt(dist(a, cur));
  if (s.tool === 'rect') txt = `${fmt(Math.abs(cur[0] - a[0]))} × ${fmt(Math.abs(cur[1] - a[1]))}`;
  if (s.tool === 'centerRect') txt = `${fmt(2 * Math.abs(cur[0] - a[0]))} × ${fmt(2 * Math.abs(cur[1] - a[1]))}`;
  if (s.tool === 'circle') txt = 'Ø ' + fmt(2 * dist(a, cur));
  if (s.tool === 'alignedRect') txt = fmt(s.pts.length === 1 ? dist(a, cur) : segLineDist(cur, P0(s.pts[0]), P0(s.pts[1])));
  if (s.tool === 'polygon') txt = `${opts.sides} sides (press 3–9) · R ${fmt(dist(a, cur))}`;
  if (s.tool === 'slot' && s.pts.length === 2) txt = 'Width ' + fmt(2 * segDist(cur, P0(s.pts[0]), P0(s.pts[1])).d);
  if (!txt) return;
  const p = vp.project(vp.sk2w(s.frame, cur));
  const l = el('div', { class: 'live-label' }, txt);
  l.style.left = p.x + 'px'; l.style.top = p.y + 'px';
  document.getElementById('labels').append(l);
  labelEls.push(l);
}

// Dimension graphics: extension lines, dimension line, label at k.pos
function drawDimensions(g, previewOnly) {
  const s = S();
  const sk = SK();
  const host = document.getElementById('labels');
  const line = (pts) => {
    const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts.map((p) => vp.sk2w(s.frame, p))),
      new THREE.LineBasicMaterial({ color: SK_COLORS.dim, depthTest: false, transparent: true, opacity: 0.8 }));
    l.renderOrder = 9;
    g.add(l);
  };
  const list = previewOnly ? [] : sk.cons;
  for (const k of s.dimPreview ? [...list, s.dimPreview] : list) {
    if (!isDim(k)) continue;
    if (k.driven) k.value = measure(k);
    let pos = k.pos;
    try {
      if (['distance', 'hDistance', 'vDistance', 'length'].includes(k.type)) {
        let a, b;
        if (k.type === 'length') { const c = curveById(sk, k.l); a = P(c.p1); b = P(c.p2); } else { a = P(k.p); b = P(k.q); }
        pos ||= mid(a, b);
        let A, B;
        if (k.type === 'hDistance') { A = [a[0], pos[1]]; B = [b[0], pos[1]]; }
        else if (k.type === 'vDistance') { A = [pos[0], a[1]]; B = [pos[0], b[1]]; }
        else {
          const d = [b[0] - a[0], b[1] - a[1]], L = Math.hypot(...d) || 1, n = [-d[1] / L, d[0] / L];
          const off = (pos[0] - a[0]) * n[0] + (pos[1] - a[1]) * n[1];
          A = [a[0] + n[0] * off, a[1] + n[1] * off]; B = [b[0] + n[0] * off, b[1] + n[1] * off];
        }
        line([a, A]); line([b, B]); line([A, B]);
        arrowHeads(line, A, B);
      } else if (k.type === 'diameter' || k.type === 'radius') {
        const c = curveById(sk, k.c);
        const C = P(c.c), r = c.type === 'circle' || c.type === 'ellipse' ? c.r : dist(P(c.s), C);
        pos ||= [C[0] + r * 0.8, C[1] + r * 0.8];
        let d = [pos[0] - C[0], pos[1] - C[1]], L = Math.hypot(...d) || 1, u = [d[0] / L, d[1] / L];
        if (c.type === 'ellipse') { // minor radius: always drawn along the minor axis, on the side of the label
          const A = P(c.a), m = [-(A[1] - C[1]), A[0] - C[0]], mL = Math.hypot(...m) || 1;
          const s = Math.sign(m[0] * d[0] + m[1] * d[1]) || 1;
          u = [s * m[0] / mL, s * m[1] / mL];
        }
        const rim = [C[0] + u[0] * r, C[1] + u[1] * r];
        if (k.type === 'diameter') line([[C[0] - u[0] * r, C[1] - u[1] * r], pos]); else line([C, pos]);
        arrowHeads(line, k.type === 'diameter' ? [C[0] - u[0] * r, C[1] - u[1] * r] : C, rim, k.type === 'radius');
      } else if (k.type === 'pointLineDistance') {
        const c = curveById(sk, k.l), a = P(c.p1), b = P(c.p2), p = P(k.pt);
        const d = [b[0] - a[0], b[1] - a[1]], L2 = d[0] * d[0] + d[1] * d[1] || 1;
        const t = ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / L2;
        const foot = [a[0] + t * d[0], a[1] + t * d[1]];
        pos ||= mid(p, foot);
        line([p, foot]);
        arrowHeads(line, p, foot);
      } else if (k.type === 'lineDistance') {
        const a = curveById(sk, k.l1), b = curveById(sk, k.l2);
        pos ||= mid(mid(P(a.p1), P(a.p2)), mid(P(b.p1), P(b.p2)));
      } else if (k.type === 'angle') {
        const a = curveById(sk, k.l1);
        pos ||= mid(P(a.p1), P(a.p2));
      }
    } catch { continue; }
    k.pos = pos;
    const sp = vp.project(vp.sk2w(s.frame, pos));
    const sel = s.selected.has('cn:' + k.id);
    const lab = el('div', { class: 'dim-label' + (sel ? ' sel' : '') + (k.id === 'preview' ? ' preview' : '') + (k.driven ? ' driven' : ''), title: k.driven ? 'Reference dimension: shows a size the sketch already fixes' : 'Drag to move, double-click to edit' }, DIM_TEXT[k.type](k));
    lab.style.left = sp.x + 'px'; lab.style.top = sp.y + 'px';
    lab.dataset.con = k.id;
    if (dimInput?.dataset.con === k.id) lab.style.visibility = 'hidden';
    if (k.id === 'preview') { host.append(lab); labelEls.push(lab); continue; }
    lab.addEventListener('mousedown', (ev) => {
      ev.stopPropagation(); ev.preventDefault();
      if (ev.button === 0) dragLabel(k, ev);
    });
    lab.addEventListener('dblclick', (ev) => { ev.stopPropagation(); editDim(k, ev, false); });
    host.append(lab); labelEls.push(lab);
  }
}

function arrowHeads(line, A, B, onlyB) {
  const d = [B[0] - A[0], B[1] - A[1]], L = Math.hypot(...d);
  if (L < 1e-9) return;
  const u = [d[0] / L, d[1] / L], n = [-u[1], u[0]], s = tolW(7), w = tolW(2.5);
  const head = (P0, dir) => line([[P0[0] - dir[0] * s + n[0] * w, P0[1] - dir[1] * s + n[1] * w], P0, [P0[0] - dir[0] * s - n[0] * w, P0[1] - dir[1] * s - n[1] * w]]);
  head(B, u);
  if (!onlyB) head(A, [-u[0], -u[1]]);
}

function dragLabel(k, ev) {
  const s = S();
  const x0 = ev.clientX, y0 = ev.clientY;
  let moved = false;
  const mv = (e) => {
    if (!moved && Math.abs(e.clientX - x0) + Math.abs(e.clientY - y0) < 3) return;
    moved = true;
    k.pos = vp.screenToPlane(e.clientX, e.clientY, s.frame);
    draw();
  };
  const up = (e) => {
    removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
    if (!moved) {
      if (s.selected.has('cn:' + k.id) && s.selected.size === 1) editDim(k, e, false);
      else { s.selected.clear(); s.selected.add('cn:' + k.id); draw(); }
    }
  };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}

// constraint type -> [icon in icons.js, name shown on hover]
const GLYPH = {
  horizontal: ['cHorizontal', 'Horizontal'], vertical: ['cVertical', 'Vertical'], parallel: ['cParallel', 'Parallel'],
  perpendicular: ['cPerpendicular', 'Perpendicular'], equal: ['cEqual', 'Equal'], midpoint: ['cMidpoint', 'Midpoint'],
  concentric: ['cConcentric', 'Concentric'], tangent: ['cTangent', 'Tangent'], coincident: ['cCoincident', 'Coincident'],
  onLine: ['cCoincident', 'Coincident (on line)'], onCircle: ['cCoincident', 'Coincident (on curve)'], fixMarker: ['cFix', 'Fix'],
  equalDistance: ['cEqual', 'Equal'], symmetric: ['cSymmetric', 'Symmetric'], normal: ['cNormal', 'Normal'], pierce: ['cPierce', 'Pierce'] };

// the point and curve ids a constraint refers to
const NOT_REFS = new Set(['id', 'type', 'value', 'pos', 'quiet', 'expr', 'formula']);
// (also used on curves: their string fields are their point ids)
function consRefs(k) {
  const out = new Set();
  for (const [f, v] of Object.entries(k)) {
    if (NOT_REFS.has(f)) continue;
    if (typeof v === 'string') out.add(v);
    else if (Array.isArray(v)) for (const x of v) if (typeof x === 'string') out.add(x);
  }
  return out;
}

// All glyphs when constraints are shown; when hidden, only those of the point or curve under the mouse.
// Either way the hovered item's glyphs are highlighted.
function drawConstraintGlyphs() {
  const s = S();
  const sk = SK();
  const host = document.getElementById('labels');
  const hovId = s.hover && /^(pt|cv):/.test(s.hover) ? s.hover.slice(3) : null;
  if (!skVis.constraints && !hovId) return;
  // a hovered point brings the curves through it; a hovered curve brings its points
  const hovSet = new Set(hovId ? [hovId] : []);
  if (hovId) {
    for (const c of sk.curves) {
      const pts = consRefs(c);
      if (c.id === hovId) for (const x of pts) hovSet.add(x);
      else if (pts.has(hovId)) hovSet.add(c.id);
    }
  }
  // in an imported drawing most of hundreds of level and upright marks would cover each other: the short lines get theirs when zoomed in
  const crowded = sk.cons.length > 150, room = tolW(30), view = vp.canvas.getBoundingClientRect();
  const curves = new Map(sk.curves.map((c) => [c.id, c]));
  const perAnchor = {};
  const place = (k, anchor, hl) => {
    const sp = vp.project(vp.sk2w(s.frame, anchor));
    if (crowded && (sp.x < 0 || sp.y < 0 || sp.x > view.width || sp.y > view.height)) return;
    const key = Math.round(sp.x / 8) + ':' + Math.round(sp.y / 8);
    const n = (perAnchor[key] = (perAnchor[key] || 0) + 1) - 1;
    const sel = s.selected.has('cn:' + k.id);
    const [icon, name] = GLYPH[k.type];
    const gl = el('div', { class: 'cons-glyph' + (sel ? ' sel' : '') + (hl ? ' hl' : ''), title: name, 'data-cons': k.type, html: icons[icon] });
    gl.style.left = sp.x + 8 + n * 21 + 'px';
    gl.style.top = sp.y + 8 + 'px';
    gl.addEventListener('mousedown', (e) => {
      e.stopPropagation(); e.preventDefault();
      if (!e.shiftKey) s.selected.clear();
      s.selected.add('cn:' + k.id);
      draw();
    });
    host.append(gl); labelEls.push(gl);
  };
  const lineMid = (id) => { const c = curves.get(id); return c?.type === 'line' ? mid(P(c.p1), P(c.p2)) : null; };
  const roundAnchor = (id) => { const c = curves.get(id); return c ? P(c.c) : null; };
  for (const k of sk.cons) {
    if (isDim(k) || !GLYPH[k.type] || k.quiet) continue;
    const hl = hovSet.size > 0 && [...consRefs(k)].some((x) => hovSet.has(x));
    if (!skVis.constraints && !hl) continue;
    if (crowded && !hl && k.l && (k.type === 'horizontal' || k.type === 'vertical') && !s.selected.has('cn:' + k.id)) {
      const c = curves.get(k.l);
      if (c && dist(P(c.p1), P(c.p2)) < room) continue;
    }
    let a = null, b = null;
    if (k.type === 'midpoint' && k.pt) a = P(k.pt);
    else if (k.type === 'equalDistance') { a = mid(P(k.p), P(k.q)); b = mid(P(k.p1), P(k.p2)); }
    else if (k.l) a = lineMid(k.l);
    else if (k.l1) { a = lineMid(k.l1); b = lineMid(k.l2); }
    else if (k.c1) { a = lineMid(k.c1) || roundAnchor(k.c1); b = lineMid(k.c2) || roundAnchor(k.c2); }
    else if (k.pt) a = P(k.pt);
    else if (k.p) a = P(k.p);
    else if (k.pts) a = P(k.pts[0]);
    if (a) place(k, a, hl);
    if (b && k.type !== 'concentric') place(k, b, hl);
  }
}

vp.onViewChange.push(() => { if (sketch.active) draw(); });

// Polygon tool: number keys 3-9 set the side count. Line, circle and rectangles: typing a number while drawing
// sets the exact size (see typeSize).
window.addEventListener('keydown', (e) => {
  const s = S();
  // a dimension's box gets the focus a moment after the click that placed it; keys typed before that are meant for it too
  if (s && dimInput?.isConnected && document.activeElement === document.body && !e.ctrlKey && !e.altKey && !e.metaKey) {
    dimInput.focus(); dimInput.select(); e.stopPropagation();
    if (e.key.length > 1) { e.preventDefault(); dimInput.dispatchEvent(new KeyboardEvent('keydown', { key: e.key })); }
    return;
  }
  if (s?.tool === 'polygon' && /^[3-9]$/.test(e.key) && !e.ctrlKey && document.activeElement?.tagName !== 'INPUT') {
    setOpt('sides', +e.key); e.stopPropagation(); e.preventDefault(); draw();
  } else if (/^[0-9.]$/.test(e.key) && !e.ctrlKey && !e.altKey && !e.metaKey && s && TYPED[s.tool] && s.pts.length && s.cursor
    && !['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName)) {
    e.stopPropagation(); e.preventDefault(); typeSize(e.key);
  }
}, true);

export { toEngineEntities };

// ============================================================ more sketch tools
const P0 = (it) => (it.id ? P(it.id) : it.p);
const unit = (v) => { const L = Math.hypot(v[0], v[1]) || 1; return [v[0] / L, v[1] / L]; };

// Curve (line or arc) that ends at point pid, other than `exclude`
function tangentCurve(pid, exclude) {
  return SK().curves.find((c) => c.id !== exclude && ((c.type === 'line' && (c.p1 === pid || c.p2 === pid)) ||
    (c.type === 'arc' && (c.s === pid || c.e === pid))));
}

// Direction a curve leaves its end point `pid` (pointing away from the curve)
function tangentAt(pid) {
  const c = tangentCurve(pid);
  if (!c) return null;
  const p = P(pid);
  if (c.type === 'line') return unit([p[0] - P(c.p1 === pid ? c.p2 : c.p1)[0], p[1] - P(c.p1 === pid ? c.p2 : c.p1)[1]]);
  const C = P(c.c), u = unit([p[0] - C[0], p[1] - C[1]]);
  return c.e === pid ? [-u[1], u[0]] : [u[1], -u[0]];
}

function tangentArcGeom(S0, t, E) {
  const n = [-t[1], t[0]], d = [E[0] - S0[0], E[1] - S0[1]];
  const dn = d[0] * n[0] + d[1] * n[1];
  if (Math.abs(dn) < 1e-9) return null;
  const k = (d[0] * d[0] + d[1] * d[1]) / (2 * dn);
  return { c: [S0[0] + n[0] * k, S0[1] + n[1] * k], ccw: k > 0, r: Math.abs(k) };
}

function arcPolyline(C, S0, E0, ccw) {
  const r = dist(C, S0);
  let a0 = Math.atan2(S0[1] - C[1], S0[0] - C[0]), a1 = Math.atan2(E0[1] - C[1], E0[0] - C[0]);
  if (!ccw) [a0, a1] = [a1, a0];
  while (a1 <= a0) a1 += 2 * Math.PI;
  return entityPolyline({ type: 'arc', c: C, r, a0, a1 });
}

function slotGeom(A, B, r) {
  const d = unit([B[0] - A[0], B[1] - A[1]]), n = [-d[1], d[0]];
  const off = (p, s) => [p[0] + n[0] * r * s, p[1] + n[1] * r * s];
  return { A1: off(A, 1), A2: off(A, -1), B1: off(B, 1), B2: off(B, -1) };
}

function addSlot(sk, a, b, m, construction) {
  const A = P0(a), B = P0(b);
  if (dist(A, B) < 1e-9) return;
  const r = segDist(m, A, B).d;
  if (r < 1e-9) return;
  const g = slotGeom(A, B, r);
  const aId = pointFromSnap(a.sn), bId = pointFromSnap(b.sn);
  const pt = (p) => { const id = uid('p'); sk.points[id] = { x: p[0], y: p[1] }; return id; };
  const [a1, a2, b1, b2] = [pt(g.A1), pt(g.A2), pt(g.B1), pt(g.B2)];
  const arcB = { id: uid('c'), type: 'arc', c: bId, s: b2, e: b1, construction };
  const arcA = { id: uid('c'), type: 'arc', c: aId, s: a1, e: a2, construction };
  const l1 = { id: uid('c'), type: 'line', p1: a1, p2: b1, construction };
  const l2 = { id: uid('c'), type: 'line', p1: b2, p2: a2, construction };
  const axis = { id: uid('c'), type: 'line', p1: aId, p2: bId, construction: true };
  sk.curves.push(arcA, arcB, l1, l2, axis);
  for (const l of [l1, l2]) for (const c of [arcA, arcB]) sk.cons.push({ id: uid('k'), type: 'tangent', l: l.id, c: c.id });
  sk.cons.push({ id: uid('k'), type: 'equal', c1: arcA.id, c2: arcB.id });
}

function polygonPoints(C, V, n) {
  const r = dist(C, V), a = Math.atan2(V[1] - C[1], V[0] - C[0]);
  return Array.from({ length: n }, (_, i) => [C[0] + r * Math.cos(a + 2 * Math.PI * i / n), C[1] + r * Math.sin(a + 2 * Math.PI * i / n)]);
}

// around: the sides touch the circle (V is the middle of one), else the corners lie on it (V is one)
function addPolygon(sk, ctr, M, n, construction, around) {
  const C = P0(ctr);
  const V = around ? aroundCorner(C, M, n) : M;
  const cId = pointFromSnap(ctr.sn);
  const circ = { id: uid('c'), type: 'circle', c: cId, r: dist(C, M), construction: true };
  sk.curves.push(circ);
  const ids = polygonPoints(C, V, n).map((p) => { const id = uid('p'); sk.points[id] = { x: p[0], y: p[1] }; return id; });
  const lines = ids.map((p, i) => ({ id: uid('c'), type: 'line', p1: p, p2: ids[(i + 1) % n], construction }));
  sk.curves.push(...lines);
  for (const p of ids) sk.cons.push({ id: uid('k'), type: 'onCircle', pt: p, c: circ.id, quiet: true });
  for (let i = 1; i < n; i++) sk.cons.push({ id: uid('k'), type: 'equal', c1: lines[0].id, c2: lines[i].id });
}

function finishSpline(closed = false) {
  const s = S();
  const ids = s.pts.map((p) => p.id).filter(Boolean);
  s.pts = [];
  if (ids.length >= 2) {
    SK().curves.push({ id: uid('c'), type: 'spline', pts: ids, closed: closed && ids.length >= 3, construction: s.construction || undefined });
    resolveAndDraw(); s.d.preview();
  }
  draw();
}

// Rubber-band shapes for the newer tools
function previewNew(s, p0, cur) {
  const out = [];
  const add = (pts, dashed) => out.push({ pts, dashed });
  const n = s.pts.length;
  switch (s.tool) {
    case 'centerArc':
      if (n === 1) add([p0, cur], true);
      if (n === 2) { const r = dist(p0, s.pts[1].p), a = Math.atan2(cur[1] - p0[1], cur[0] - p0[0]); add(arcPolyline(p0, s.pts[1].p, [p0[0] + r * Math.cos(a), p0[1] + r * Math.sin(a)], true)); }
      break;
    case 'tangentArc': {
      const t = n ? tangentAt(s.pts[0].id) : null;
      const g = t && tangentArcGeom(p0, t, cur);
      if (g) add(arcPolyline(g.c, g.ccw ? p0 : cur, g.ccw ? cur : p0, true));
      break;
    }
    case 'slot':
      if (n === 1) add([p0, cur], true);
      if (n === 2) {
        const A = P0(s.pts[0]), B = P0(s.pts[1]), r = segDist(cur, A, B).d;
        if (r > 1e-9) {
          const g = slotGeom(A, B, r);
          add([g.A1, g.B1]); add([g.B2, g.A2]); add(arcPolyline(B, g.B2, g.B1, true)); add(arcPolyline(A, g.A1, g.A2, true));
        }
      }
      break;
    case 'alignedRect': {
      if (n === 1) add([p0, cur]);
      const g = n === 2 && alignedRectGeom(p0, P0(s.pts[1]), cur);
      if (g) add([...g, g[0]]);
      break;
    }
    case 'circle3': {
      if (n === 1) add([p0, cur], true);
      const g = n === 2 && arcFrom3(p0, P0(s.pts[1]), cur);
      if (g) add(entityPolyline({ type: 'circle', c: g.c, r: dist(g.c, p0) }));
      break;
    }
    case 'polygon':
      if (n === 1 && dist(p0, cur) > 1e-9) { const pts = polygonPoints(p0, opts.around ? aroundCorner(p0, cur, opts.sides) : cur, opts.sides); add([...pts, pts[0]]); add(entityPolyline({ type: 'circle', c: p0, r: dist(p0, cur) }), true); }
      break;
    case 'ellipse':
      if (n === 1) add([p0, cur], true);
      if (n === 2) {
        const A = s.pts[1].p, u = [A[0] - p0[0], A[1] - p0[1]], L = Math.hypot(...u) || 1;
        const r = Math.abs(((cur[0] - p0[0]) * -u[1] + (cur[1] - p0[1]) * u[0]) / L);
        if (r > 1e-9) add(entityPolyline({ type: 'ellipse', c: p0, a: A, r }));
      }
      break;
    case 'spline':
      if (n >= 1) add(entityPolyline({ type: 'spline', pts: [...s.pts.map(P0), cur] }));
      break;
  }
  return out;
}

const aroundCorner = (C, M, n) => {
  const k = 1 / Math.cos(Math.PI / n), a = Math.PI / n, d = [M[0] - C[0], M[1] - C[1]];
  return [C[0] + k * (d[0] * Math.cos(a) - d[1] * Math.sin(a)), C[1] + k * (d[0] * Math.sin(a) + d[1] * Math.cos(a))];
};
// how far p is from the (endless) line through a and b
const segLineDist = (p, a, b) => Math.abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / (dist(a, b) || 1);
// corners of a rectangle with side a-b, reaching to m
function alignedRectGeom(a, b, m) {
  const L = dist(a, b);
  if (L < 1e-9) return null;
  const n = [-(b[1] - a[1]) / L, (b[0] - a[0]) / L], w = (m[0] - a[0]) * n[0] + (m[1] - a[1]) * n[1];
  if (Math.abs(w) < 1e-9) return null;
  return [a, b, [b[0] + n[0] * w, b[1] + n[1] * w], [a[0] + n[0] * w, a[1] + n[1] * w]];
}

// ------------------------------------------------------------ Trim / Extend / Split
// Curves are cut at their intersections with every other sketch curve (construction curves included).
const TAU = 2 * Math.PI;
const normA = (a) => { a %= TAU; return a < 0 ? a + TAU : a; };

// parameter of point p on curve geometry e: line t in [0,1]; circle/arc: angle
function paramOf(e, p) {
  if (e.type === 'line') {
    const d = [e.b[0] - e.a[0], e.b[1] - e.a[1]], L = d[0] * d[0] + d[1] * d[1] || 1e-12;
    return ((p[0] - e.a[0]) * d[0] + (p[1] - e.a[1]) * d[1]) / L;
  }
  const a = Math.atan2(p[1] - e.c[1], p[0] - e.c[0]);
  if (e.type === 'arc') { let x = a; while (x < e.a0 - 1e-9) x += TAU; while (x > e.a0 + TAU) x -= TAU; return x; }
  return normA(a);
}
function pointAt(e, t) {
  if (e.type === 'line') return [e.a[0] + t * (e.b[0] - e.a[0]), e.a[1] + t * (e.b[1] - e.a[1])];
  return [e.c[0] + e.r * Math.cos(t), e.c[1] + e.r * Math.sin(t)];
}

// intersections of polylines (splines, ellipses)
function polyIntersect(pa, pb) {
  const out = [];
  for (let i = 0; i + 1 < pa.length; i++) for (let j = 0; j + 1 < pb.length; j++) {
    const ip = intersect({ type: 'line', a: pa[i], b: pa[i + 1] }, { type: 'line', a: pb[j], b: pb[j + 1] });
    for (const p of ip) if (!out.some((q) => dist(p, q) < 1e-7)) out.push(p);
  }
  return out;
}
function curveIntersections(c, geoOverride) {
  const e = geoOverride || curveGeom(c);
  const simple = (g) => g.type === 'line' || g.type === 'circle' || g.type === 'arc';
  const pts = [];
  for (const o of SK().curves) {
    if (o.id === c.id) continue;
    const g = curveGeom(o);
    const ip = simple(e) && simple(g) ? intersect(e, g) : polyIntersect(entityPolyline(e), entityPolyline(g));
    for (const p of ip) pts.push({ p, with: o });
  }
  return pts;
}

function newPoint(p) { const id = uid('p'); SK().points[id] = { x: p[0], y: p[1] }; return id; }
// a curve end that other curves share must not move with this curve: give this curve its own point
function ownEnd(c, key) {
  const id = c[key];
  const shared = id === 'O' || SK().curves.some((o) => o !== c && [o.p1, o.p2, o.c, o.s, o.e, o.a].includes(id)) || SK().cons.some((k) => k.type === 'coincident' && (k.p === id || k.q === id));
  if (!shared) return id;
  const nid = newPoint(P(id));
  c[key] = nid;
  return nid;
}
function stickTo(pid, other) {
  if (!other) return;
  if (other.type === 'line') SK().cons.push({ id: uid('k'), type: 'onLine', pt: pid, l: other.id });
  else if (other.type === 'circle' || other.type === 'arc') SK().cons.push({ id: uid('k'), type: 'onCircle', pt: pid, c: other.id });
}
function cleanupSketch() {
  const sk = SK();
  const ids = new Set(sk.curves.map((c) => c.id));
  for (const id of Object.keys(sk.points)) if (id !== 'O' && !pointUsed(id) && !sk.cons.some((k) => (k.type === 'fixMarker' || k.type === 'pierce') && k.pts?.includes(id))) delete sk.points[id];
  const has = (v) => typeof v !== 'string' || ids.has(v) || sk.points[v] || !/^(c|p)/.test(v) || v === 'O';
  pruneSharps(sk);
  sk.cons = sk.cons.filter((k) => Object.entries(k).every(([f, v]) => f === 'id' || f === 'expr' || f === 'type' || f === 'value' || f === 'pos' || (Array.isArray(v) ? v.every(has) : has(v))));
}
// constraints that describe a line's direction carry over to a new piece of it
function copyLineCons(from, to) {
  for (const k of [...SK().cons]) if ((k.type === 'horizontal' || k.type === 'vertical') && k.l === from.id) SK().cons.push({ ...k, id: uid('k'), l: to.id });
}

// the piece of curve c around param tc, bounded by intersections: [lo, hi, loWith, hiWith]
function pieceAround(c, raw) {
  const e = curveGeom(c);
  if (!['line', 'circle', 'arc'].includes(e.type)) return null;
  const tc = paramOf(e, raw);
  const cuts = curveIntersections(c, e).map((x) => ({ t: paramOf(e, x.p), with: x.with }));
  if (e.type === 'circle') {
    const ts = cuts.map((x) => ({ ...x, d: normA(x.t - tc) })).sort((a, b) => a.d - b.d);
    // unique angles
    const u = ts.filter((x, i) => i === 0 || Math.abs(x.d - ts[i - 1].d) > 1e-7);
    if (u.length < 2) return { e, whole: true };
    const hi = u[0], lo = u[u.length - 1];
    return { e, lo: tc - normA(tc - lo.t), hi: tc + hi.d, loWith: lo.with, hiWith: hi.with };
  }
  const t0 = e.type === 'line' ? 0 : e.a0, t1 = e.type === 'line' ? 1 : e.a1, eps = e.type === 'line' ? 1e-7 : 1e-7;
  let lo = { t: t0, with: null }, hi = { t: t1, with: null };
  for (const x of cuts) {
    if (x.t > t0 + eps && x.t < tc && x.t > lo.t) lo = x;
    if (x.t < t1 - eps && x.t > tc && x.t < hi.t) hi = x;
  }
  return { e, lo: lo.t, hi: hi.t, loWith: lo.with, hiWith: hi.with, atStart: lo.t <= t0 + eps, atEnd: hi.t >= t1 - eps };
}

function piecePolyline(pc) {
  const e = pc.e;
  if (pc.whole) return entityPolyline(e);
  if (e.type === 'line') return [pointAt(e, pc.lo), pointAt(e, pc.hi)];
  return entityPolyline({ type: 'arc', c: e.c, r: e.r, a0: pc.lo, a1: pc.hi });
}

function trimClick(raw) {
  const hc = hitCurve(raw);
  if (!hc) return;
  const c = hc.c;
  if (c.type === 'spline' || c.type === 'ellipse' || c.type === 'text') { toast('Trim works on lines, arcs and circles'); return; }
  const pc = pieceAround(c, hc.q);
  if (!pc) return;
  snapshot();
  const sk = SK();
  const e = pc.e;
  if (pc.whole || (pc.atStart && pc.atEnd)) {
    sk.curves = sk.curves.filter((x) => x !== c);
  } else if (e.type === 'circle') {
    // what is left is the arc from hi round to lo
    const s = newPoint(pointAt(e, pc.hi)), en = newPoint(pointAt(e, pc.lo));
    c.type = 'arc'; c.s = s; c.e = en; delete c.r;
    stickTo(s, pc.hiWith); stickTo(en, pc.loWith);
  } else if (e.type === 'line') {
    dropSizeCons(sk, c.id);           // its length is no longer what was dimensioned
    if (pc.atStart) { const id = ownEnd(c, 'p1'); Object.assign(sk.points[id], xy(pointAt(e, pc.hi))); stickTo(id, pc.hiWith); }
    else if (pc.atEnd) { const id = ownEnd(c, 'p2'); Object.assign(sk.points[id], xy(pointAt(e, pc.lo))); stickTo(id, pc.loWith); }
    else {
      const a = newPoint(pointAt(e, pc.lo)), b = newPoint(pointAt(e, pc.hi));
      const n = { id: uid('c'), type: 'line', p1: b, p2: c.p2, construction: c.construction };
      c.p2 = a;
      sk.curves.push(n);
      copyLineCons(c, n);
      stickTo(a, pc.loWith); stickTo(b, pc.hiWith);
    }
  } else if (e.type === 'arc') {
    if (pc.atStart) { const id = ownEnd(c, 's'); Object.assign(sk.points[id], xy(pointAt(e, pc.hi))); stickTo(id, pc.hiWith); }
    else if (pc.atEnd) { const id = ownEnd(c, 'e'); Object.assign(sk.points[id], xy(pointAt(e, pc.lo))); stickTo(id, pc.loWith); }
    else {
      const a = newPoint(pointAt(e, pc.lo)), b = newPoint(pointAt(e, pc.hi));
      const n = { id: uid('c'), type: 'arc', c: c.c, s: b, e: c.e, construction: c.construction };
      c.e = a;
      sk.curves.push(n);
      sk.cons.push({ id: uid('k'), type: 'equal', c1: c.id, c2: n.id });
      stickTo(a, pc.loWith); stickTo(b, pc.hiWith);
    }
  }
  cleanupSketch();
  S().selected.clear();
  S().trimHover = null;
  changed();
}
const xy = (p) => ({ x: p[0], y: p[1] });

function splitClick(raw) {
  const hc = hitCurve(raw);
  if (!hc) return;
  const c = hc.c;
  if (!['line', 'arc', 'circle'].includes(c.type)) { toast('Split works on lines, arcs and circles'); return; }
  const e = curveGeom(c);
  const cuts = curveIntersections(c, e);
  // split at the intersection nearest the click if it is close, else where you clicked
  let at = hc.q, with_ = null;
  let bd = tolW(10);
  for (const x of cuts) { const d = dist(x.p, hc.q); if (d < bd) { bd = d; at = x.p; with_ = x.with; } }
  snapshot();
  const sk = SK();
  if (e.type === 'line') {
    const t = paramOf(e, at);
    if (t <= 1e-6 || t >= 1 - 1e-6) { S().undo.pop(); toast('Click away from the ends to split'); return; }
    const m = newPoint(at);
    const n = { id: uid('c'), type: 'line', p1: m, p2: c.p2, construction: c.construction };
    c.p2 = m;
    sk.curves.push(n);
    copyLineCons(c, n);
    sk.cons.push({ id: uid('k'), type: 'parallel', l1: c.id, l2: n.id });
    stickTo(m, with_);
  } else if (e.type === 'arc') {
    const t = paramOf(e, at);
    if (t <= e.a0 + 1e-6 || t >= e.a1 - 1e-6) { S().undo.pop(); toast('Click away from the ends to split'); return; }
    const m = newPoint(at);
    const n = { id: uid('c'), type: 'arc', c: c.c, s: m, e: c.e, construction: c.construction };
    c.e = m;
    sk.curves.push(n);
    sk.cons.push({ id: uid('k'), type: 'equal', c1: c.id, c2: n.id });
    stickTo(m, with_);
  } else {
    // a circle splits into two arcs: at the click (or intersection) and at the next intersection round, else opposite
    const t = paramOf(e, at);
    const others = cuts.map((x) => ({ t: paramOf(e, x.p), with: x.with })).filter((x) => Math.abs(normA(x.t - t)) > 1e-6 && Math.abs(normA(x.t - t) - TAU) > 1e-6)
      .sort((a, b) => normA(a.t - t) - normA(b.t - t));
    const t2 = others.length ? others[0].t : t + Math.PI;
    const m1 = newPoint(pointAt(e, t)), m2 = newPoint(pointAt(e, t2));
    c.type = 'arc'; c.s = m1; c.e = m2; delete c.r;
    const n = { id: uid('c'), type: 'arc', c: c.c, s: m2, e: m1, construction: c.construction };
    sk.curves.push(n);
    sk.cons.push({ id: uid('k'), type: 'equal', c1: c.id, c2: n.id });
    stickTo(m1, with_); if (others.length) stickTo(m2, others[0].with);
  }
  cleanupSketch();
  S().selected.clear();
  changed();
}

// Extend: the end of a line or arc nearest the click grows to the next curve it would meet
function extendTarget(raw) {
  const hc = hitCurve(raw);
  if (!hc) return null;
  const c = hc.c;
  if (c.type !== 'line' && c.type !== 'arc') return null;
  const e = curveGeom(c);
  let endKey, from, dir;
  if (c.type === 'line') {
    endKey = dist(hc.q, e.a) < dist(hc.q, e.b) ? 'p1' : 'p2';
    from = endKey === 'p1' ? e.a : e.b;
    const other = endKey === 'p1' ? e.b : e.a;
    dir = unit([from[0] - other[0], from[1] - other[1]]);
    const far = 1e5 * Math.max(1, dist(e.a, e.b));
    const ray = { type: 'line', a: [from[0] + dir[0] * 1e-6, from[1] + dir[1] * 1e-6], b: [from[0] + dir[0] * far, from[1] + dir[1] * far] };
    let best = null;
    for (const x of curveIntersections(c, ray)) { const d = dist(x.p, from); if (d > 1e-6 && (!best || d < best.d)) best = { d, p: x.p, with: x.with }; }
    return best ? { c, endKey, p: best.p, with: best.with, pl: [from, best.p] } : { c, none: true };
  }
  // arc: continue round the circle past the nearer end
  const tq = paramOf(e, hc.q);
  endKey = (tq - e.a0) < (e.a1 - tq) ? 's' : 'e';
  const circ = { type: 'circle', c: e.c, r: e.r };
  let best = null;
  for (const x of curveIntersections(c, circ)) {
    const a = Math.atan2(x.p[1] - e.c[1], x.p[0] - e.c[0]);
    const d = endKey === 'e' ? normA(a - e.a1) : normA(e.a0 - a);
    const room = TAU - (e.a1 - e.a0);
    if (d > 1e-6 && d < room - 1e-6 && (!best || d < best.d)) best = { d, p: x.p, with: x.with };
  }
  if (!best) return { c, none: true };
  const pl = endKey === 'e' ? entityPolyline({ type: 'arc', c: e.c, r: e.r, a0: e.a1, a1: e.a1 + best.d })
    : entityPolyline({ type: 'arc', c: e.c, r: e.r, a0: e.a0 - best.d, a1: e.a0 });
  return { c, endKey, p: best.p, with: best.with, pl };
}

function extendClick(raw) {
  const tg = extendTarget(raw);
  if (!tg) return;
  if (tg.none) { toast('Nothing to extend to in that direction'); return; }
  snapshot();
  if (tg.c.type === 'line') dropSizeCons(SK(), tg.c.id);
  const id = ownEnd(tg.c, tg.endKey);
  Object.assign(SK().points[id], xy(tg.p));
  stickTo(id, tg.with);
  cleanupSketch();
  S().selected.clear();
  changed();
}

function trimHover(raw) {
  const s = S();
  s.trimHover = null;
  const hc = hitCurve(raw);
  if (!hc) return;
  if (s.tool === 'trim') {
    const pc = ['line', 'arc', 'circle'].includes(hc.c.type) ? pieceAround(hc.c, hc.q) : null;
    if (pc) s.trimHover = { pl: piecePolyline(pc), color: 0xd4443b };
  } else if (s.tool === 'extend') {
    const tg = extendTarget(raw);
    if (tg && !tg.none) s.trimHover = { pl: tg.pl, color: SK_COLORS.preview, dashed: true };
  } else if (s.tool === 'split') {
    let at = hc.q, bd = tolW(10);
    for (const x of curveIntersections(hc.c)) { const d = dist(x.p, hc.q); if (d < bd) { bd = d; at = x.p; } }
    s.trimHover = { pt: at };
  }
}

// ---- copying curves (mirror / pattern)
function copyCurves(picked, mapPoint, { flip = false } = {}) {
  const sk = SK();
  const made = [];
  // a text goes with its box
  const curves = [...new Set(picked.flatMap((c) => (c.type === 'text' ? [c, ...sk.curves.filter((l) => l.box === c.id)] : [c])))];
  for (const c of curves) {
    const n = { ...c, id: uid('c') };
    if (c.type === 'line') { n.p1 = mapPoint(c.p1); n.p2 = mapPoint(c.p2); }
    if (c.type === 'circle') n.c = mapPoint(c.c);
    if (c.type === 'ellipse') { n.c = mapPoint(c.c); n.a = mapPoint(c.a); }
    if (c.type === 'arc') { n.c = mapPoint(c.c); [n.s, n.e] = flip ? [mapPoint(c.e), mapPoint(c.s)] : [mapPoint(c.s), mapPoint(c.e)]; }
    if (c.type === 'spline' || c.type === 'text') n.pts = c.pts.map(mapPoint);
    if (c.type === 'text' && flip) n.mirror = !c.mirror;
    delete n.used; delete n.corner;
    sk.curves.push(n);
    made.push([c, n]);
  }
  for (const [, n] of made) if (n.box) { const t = made.find(([o]) => o.id === n.box); if (t) n.box = t[1].id; else delete n.box; }
  return made;
}

function mirrorCurves(curveIds, axisId) {
  const sk = SK();
  const ax = curveById(sk, axisId);
  const A = P(ax.p1), d = unit([P(ax.p2)[0] - A[0], P(ax.p2)[1] - A[1]]);
  const reflect = (p) => { const v = [p[0] - A[0], p[1] - A[1]], t = v[0] * d[0] + v[1] * d[1]; const f = [A[0] + d[0] * t, A[1] + d[1] * t]; return [2 * f[0] - p[0], 2 * f[1] - p[1]]; };
  const map = {};
  const mapPoint = (id) => {
    if (map[id]) return map[id];
    const p = P(id), q = reflect(p);
    if (dist(p, q) < 1e-6) return (map[id] = id); // on the axis: shared
    const nid = uid('p');
    sk.points[nid] = { x: q[0], y: q[1] };
    sk.cons.push({ id: uid('k'), type: 'symmetric', p: id, q: nid, l: axisId });
    return (map[id] = nid);
  };
  const made = copyCurves(curveIds.map((id) => curveById(sk, id)).filter((c) => c && c.id !== axisId), mapPoint, { flip: true });
  for (const [o, n] of made) if (o.type === 'circle' || o.type === 'arc') sk.cons.push({ id: uid('k'), type: 'equal', c1: o.id, c2: n.id });
}

function mirrorClick(raw) {
  const s = S();
  const hc = hitCurve(raw);
  if (!hc) return;
  if (!s.mirrorAxis) {
    if (hc.c.type !== 'line') { toast('Pick a line to mirror about'); return; }
    s.mirrorAxis = hc.c.id;
    s.selected.add('cv:' + hc.c.id);
    if (s.mirrorSel?.length) {
      snapshot();
      mirrorCurves(s.mirrorSel.map((i) => i.id), s.mirrorAxis);
      s.mirrorSel = [];
      changed();
    } else toast('Now click the curves to mirror');
    draw();
    return;
  }
  if (hc.c.id === s.mirrorAxis) return;
  snapshot();
  mirrorCurves([hc.c.id], s.mirrorAxis);
  changed();
}

// ---- pierce: put a sketch point where a part edge passes through the sketch plane
function pierceClick(e, raw) {
  const s = S();
  if (!s.pts.length) {
    const pid = hitPoint(raw);
    if (!pid || pid === 'O') { toast('Pick a sketch point, then a part edge'); return; }
    s.pts = [{ id: pid }];
    s.selected.add('pt:' + pid);
    draw();
    return;
  }
  const hit = vp.pick(e.clientX, e.clientY, ['edge']);
  if (!hit) return;
  const b = vp.frameBasis(s.frame);
  const pos = hit.obj.geometry.attributes.position;
  const M = hit.obj.matrixWorld;
  let found = null;
  const V = (i) => new THREE.Vector3(pos.getX(i), pos.getY(i), pos.getZ(i)).applyMatrix4(M);
  for (let i = 0; i + 1 < pos.count && !found; i++) {
    const a = V(i), c = V(i + 1);
    const da = a.clone().sub(b.o).dot(b.n), dc = c.clone().sub(b.o).dot(b.n);
    if (da === dc || da * dc > 0) continue;
    const q = a.clone().lerp(c, da / (da - dc)).sub(b.o);
    found = [q.dot(b.x), q.dot(b.y)];
  }
  const pid = s.pts[0].id;
  s.pts = [];
  if (!found) { toast('That edge doesn’t pass through the sketch plane'); s.selected.clear(); draw(); return; }
  snapshot();
  const sk = SK();
  sk.points[pid].x = found[0]; sk.points[pid].y = found[1]; sk.points[pid].fixed = true;
  sk.cons.push({ id: uid('k'), type: 'pierce', pts: [pid] });
  s.selected.clear();
  solve(sk);
  changed();
}

// ---- offset / patterns (selection first, then the action)
async function runAction(name) {
  const s = S();
  const curves = [...s.selected].filter((k) => k.startsWith('cv:')).map((k) => curveById(SK(), k.slice(3))).filter(Boolean);
  if (!curves.length) { toast('Select sketch curves first'); return; }
  if (name === 'offset') {
    const v = await prompt('Offset distance (negative = other side)', '2 mm');
    const d = v == null ? NaN : parseLength(v);
    if (!Number.isFinite(d) || d === 0) return;
    snapshot(); offsetCurves(curves, d); s.selected.clear(); changed();
  }
  if (name === 'linearPattern') {
    const v = await prompt('Copies, spacing, angle (deg)', '3, 20 mm, 0');
    if (v == null) return;
    const [n, sp, ang] = v.split(',').map((x, i) => (i === 1 ? parseLength(x) : parseFloat(x)));
    if (!(n >= 2) || !Number.isFinite(sp)) return;
    const a = (ang || 0) * Math.PI / 180, dv = [Math.cos(a) * sp, Math.sin(a) * sp];
    snapshot();
    for (let k = 1; k < Math.round(n); k++) patternCopy(curves, (p) => [p[0] + dv[0] * k, p[1] + dv[1] * k]);
    s.selected.clear(); changed();
  }
  if (name === 'circularPattern') {
    const v = await prompt('Copies, total angle (deg)', '6, 360');
    if (v == null) return;
    const [n, tot] = v.split(',').map(parseFloat);
    if (!(n >= 2)) return;
    const cp = [...s.selected].find((k) => k.startsWith('pt:'));
    const C = cp ? P(cp.slice(3)) : [0, 0];
    const step = (Math.abs((tot || 360) - 360) < 1e-9 ? 360 / n : (tot || 360) / (n - 1)) * Math.PI / 180;
    snapshot();
    for (let k = 1; k < Math.round(n); k++) {
      const c = Math.cos(step * k), sn = Math.sin(step * k);
      patternCopy(curves, (p) => [C[0] + (p[0] - C[0]) * c - (p[1] - C[1]) * sn, C[1] + (p[0] - C[0]) * sn + (p[1] - C[1]) * c]);
    }
    s.selected.clear(); changed();
  }
}

function patternCopy(curves, xf) {
  const sk = SK();
  const map = {};
  const mapPoint = (id) => {
    if (map[id]) return map[id];
    const q = xf(P(id));
    const nid = uid('p');
    sk.points[nid] = { x: q[0], y: q[1] };
    return (map[id] = nid);
  };
  copyCurves(curves, mapPoint);
}

// Chains of connected lines/arcs, in order: [{c, rev}] (rev: walked end -> start)
function orderChains(edges) {
  const ends = (c) => (c.type === 'line' ? [c.p1, c.p2] : [c.s, c.e]);
  const left = new Set(edges);
  const chains = [];
  const deg = {};
  for (const c of edges) for (const p of ends(c)) deg[p] = (deg[p] || 0) + 1;
  while (left.size) {
    let start = [...left].find((c) => ends(c).some((p) => deg[p] === 1)) || [...left][0];
    const [a, b] = ends(start);
    let cur = deg[a] === 1 || deg[b] !== 1 ? a : b;
    const chain = [];
    let c = start;
    while (c) {
      left.delete(c);
      const [p, q] = ends(c);
      const rev = p !== cur;
      chain.push({ c, rev });
      cur = rev ? p : q;
      c = [...left].find((x) => ends(x).includes(cur));
    }
    chains.push(chain);
  }
  return chains;
}

function offsetCurves(curves, d) {
  const sk = SK();
  const newPt = {};
  const mk = (p) => { const id = uid('p'); sk.points[id] = { x: p[0], y: p[1] }; return id; };
  // full circles / ellipses: concentric copies
  for (const c of curves.filter((x) => x.type === 'circle')) sk.curves.push({ id: uid('c'), type: 'circle', c: c.c, r: Math.max(c.r + d, 1e-3), construction: c.construction });
  const edges = curves.filter((x) => x.type === 'line' || x.type === 'arc');
  for (const chain of orderChains(edges)) {
    const seq = chain.map(({ c, rev }) => { const [a, b] = c.type === 'line' ? [c.p1, c.p2] : [c.s, c.e]; return rev ? [b, a] : [a, b]; });
    const closed = seq.length > 1 && seq[0][0] === seq[seq.length - 1][1];
    const poly = seq.map((e) => P(e[0]));
    const area = poly.reduce((acc, p, i) => { const q = poly[(i + 1) % poly.length]; return acc + p[0] * q[1] - q[0] * p[1]; }, 0);
    const side = closed && area > 0 ? -1 : 1; // positive distance goes outward on closed loops, left on open chains
    const off = chain.map(({ c }, i) => {
      const [a, b] = seq[i];
      if (c.type === 'line') { const t = unit([P(b)[0] - P(a)[0], P(b)[1] - P(a)[1]]); return { line: true, v: [-t[1] * side * d, t[0] * side * d] }; }
      const C = P(c.c), A0 = P(a), B0 = P(b);
      const mAng = Math.atan2(A0[1] - C[1], A0[0] - C[0]);
      const ccwTravel = a === c.s;
      const u = [Math.cos(mAng), Math.sin(mAng)], t = ccwTravel ? [-u[1], u[0]] : [u[1], -u[0]];
      const leftN = [-t[1], t[0]];
      const r = dist(C, A0), dr = (leftN[0] * u[0] + leftN[1] * u[1]) * side * d;
      return { arc: true, C, r, r2: r + dr };
    });
    const ptFor = (pid, iEdge) => {
      const o = off[iEdge], p = P(pid);
      if (o.arc) { const u = unit([p[0] - o.C[0], p[1] - o.C[1]]); return [o.C[0] + u[0] * o.r2, o.C[1] + u[1] * o.r2]; }
      return [p[0] + o.v[0], p[1] + o.v[1]];
    };
    const lineIx = (i, j, pid) => {
      const p = P(pid);
      const [a1, b1] = seq[i], [a2, b2] = seq[j];
      const A1 = [P(a1)[0] + off[i].v[0], P(a1)[1] + off[i].v[1]], B1 = [P(b1)[0] + off[i].v[0], P(b1)[1] + off[i].v[1]];
      const A2 = [P(a2)[0] + off[j].v[0], P(a2)[1] + off[j].v[1]], B2 = [P(b2)[0] + off[j].v[0], P(b2)[1] + off[j].v[1]];
      const r = [B1[0] - A1[0], B1[1] - A1[1]], q = [B2[0] - A2[0], B2[1] - A2[1]];
      const den = r[0] * q[1] - r[1] * q[0];
      if (Math.abs(den) < 1e-12) return [p[0] + off[i].v[0], p[1] + off[i].v[1]];
      const t = ((A2[0] - A1[0]) * q[1] - (A2[1] - A1[1]) * q[0]) / den;
      return [A1[0] + r[0] * t, A1[1] + r[1] * t];
    };
    // vertex points
    for (let i = 0; i < seq.length; i++) {
      const [a, b] = seq[i];
      const prev = i > 0 ? i - 1 : closed ? seq.length - 1 : -1;
      if (!newPt[a]) {
        if (prev < 0) newPt[a] = mk(ptFor(a, i));
        else if (off[i].line && off[prev].line) newPt[a] = mk(lineIx(prev, i, a));
        else newPt[a] = mk(ptFor(a, off[i].arc ? i : prev));
      }
      const next = i < seq.length - 1 ? i + 1 : closed ? 0 : -1;
      if (!newPt[b] && next < 0) newPt[b] = mk(ptFor(b, i));
    }
    chain.forEach(({ c }, i) => {
      const [a, b] = seq[i];
      if (c.type === 'line') {
        const nl = { id: uid('c'), type: 'line', p1: newPt[a], p2: newPt[b], construction: c.construction };
        sk.curves.push(nl);
        sk.cons.push({ id: uid('k'), type: 'parallel', l1: c.id, l2: nl.id, quiet: true },
          { id: uid('k'), type: 'lineDistance', l1: c.id, l2: nl.id, value: Math.abs(d), pos: mid(P(a), P(nl.p1)) });
      } else {
        const ccwTravel = a === c.s;
        sk.curves.push({ id: uid('c'), type: 'arc', c: c.c, s: ccwTravel ? newPt[a] : newPt[b], e: ccwTravel ? newPt[b] : newPt[a], construction: c.construction });
      }
    });
  }
  solve(sk);
}

// ============================================================ corner fillets and chamfers
// Size of the corner tool in use, from the panel: { value, expr? } fields; null (with a message) if a formula fails
function cornerSpec() {
  const env = sketchEnv(), g = (k) => optValue(k, env);
  const s = S().tool === 'fillet' ? { r: g('radius') } : { d1: g('d1'), ...(opts.chamfer === 'two' ? { d2: g('d2') } : opts.chamfer === 'angle' ? { angle: g('angle') } : {}) };
  return Object.values(s).every(Boolean) ? s : null;
}
function cornerPreview(corner) {
  const sp = cornerSpec();
  if (!sp) return null;
  if (sp.r) {
    const g = filletGeom(SK(), corner, sp.r.value);
    if (g.error) return g;
    const ccw = (g.T[0][0] - g.C[0]) * (g.T[1][1] - g.C[1]) - (g.T[0][1] - g.C[1]) * (g.T[1][0] - g.C[0]) > 0;
    return { pl: arcPolyline(g.C, g.T[0], g.T[1], ccw) };
  }
  const g = chamferGeom(SK(), corner, { d1: sp.d1.value, d2: sp.d2?.value, angle: sp.angle?.value });
  return g.error ? g : { pl: g.T };
}
// Apply the tool to one corner. The first one of a run gets the dimension, the rest stay equal to it.
function doCorner(corner) {
  const s = S(), sp = cornerSpec();
  if (!sp) return { error: 'The size in the panel does not work here' };
  const r = sp.r ? addFillet(SK(), corner, sp.r, s.like) : addChamfer(SK(), corner, sp, s.like);
  if (!r.error) s.like ||= r.curve;
  return r;
}
function cornerSelection() {
  const s = S(), items = selectionItems();
  const curves = items.filter((i) => i.kind === 'cv').map((i) => curveById(SK(), i.id)).filter(Boolean);
  const at = [...new Set([...items.filter((i) => i.kind === 'pt' && cornerAt(SK(), i.id)).map((i) => i.id), ...cornersAmong(SK(), curves)])];
  s.selected.clear();
  if (!at.length) return;
  snapshot();
  let made = 0, error = null;
  for (const id of at) {
    const c = cornerAt(SK(), id);
    const r = c ? doCorner(c) : null;
    if (r?.error) error = r.error; else if (r) made++;
  }
  if (!made) s.undo.pop();
  if (error) toast(made ? `${made} of ${at.length} corners done. ${error}` : error, 4000);
  if (made) { showNewDims(); changed(); }
}
const showNewDims = () => { if (!skVis.dimensions) setSkVis('dimensions', true); };

function cornerClick(raw, ev) {
  const s = S(), sk = SK();
  const pid = hitPoint(raw);
  let corner = pid && !s.pts.length ? cornerAt(sk, pid) : null;
  if (!corner) {
    const hc = hitCurve(raw);
    if (!hc || !['line', 'arc'].includes(hc.c.type)) { if (pid || hc) toast('Click a corner where two lines or arcs meet'); return; }
    if (!s.pts.length) {
      s.pts = [{ id: hc.c.id, near: hc.q }];
      s.selected.clear(); s.selected.add('cv:' + hc.c.id);
      draw();
      return;
    }
    const [a] = s.pts;
    if (hc.c.id === a.id) return;
    corner = cornerBetween(sk, curveById(sk, a.id), a.near, hc.c, hc.q);
    s.pts = [];
    s.selected.clear();
    if (!corner) { toast('Those two do not meet in a corner'); draw(); return; }
  }
  const first = !s.like;
  snapshot();
  const r = doCorner(corner);
  if (r.error) { s.undo.pop(); toast(r.error, 3500); draw(); return; }
  s.trimHover = null;
  showNewDims();
  changed();
  if (first) { const k = toolDims()[0]; if (k) editDim(k, ev, true); }   // type the size right away, as with a dimension
}

// the dimensions that belong to the run of corners being made
function toolDims() {
  const s = S(), c = s.like && curveById(SK(), s.like);
  if (!c) return [];
  if (c.type === 'arc') return SK().cons.filter((k) => k.type === 'radius' && k.c === c.id);
  return SK().cons.filter((k) => (k.type === 'distance' && k.p === c.corner && (k.q === c.p1 || k.q === c.p2)) || (k.type === 'angle' && k.l2 === c.id));
}
// a size typed on the sketch becomes the tool's size for the next corners
function toolDimEdited(k) {
  const s = S();
  if (!['fillet', 'chamfer'].includes(s.tool) || !toolDims().includes(k)) return;
  const c = curveById(SK(), s.like);
  setOpt(k.type === 'radius' ? 'radius' : k.type === 'angle' ? 'angle' : k.q === c.p1 ? 'd1' : 'd2', k.expr || k.value);
  const inp = s.d.sketchPanel?.querySelector(`[data-opt="${k.type === 'radius' ? 'radius' : k.type === 'angle' ? 'angle' : k.q === c.p1 ? 'd1' : 'd2'}"]`);
  if (inp) inp.value = k.expr ? k.expr.replace(/^=/, '') : k.type === 'angle' ? `${+k.value.toFixed(4)} deg` : fmt(k.value);
}

function cornerHover(raw) {
  const s = S(), sk = SK();
  s.trimHover = null;
  const pid = s.pts.length ? null : hitPoint(raw);
  let corner = pid && cornerAt(sk, pid);
  if (!corner) {
    const hc = hitCurve(raw);
    if (hc) s.hover = 'cv:' + hc.c.id;
    if (hc && s.pts.length && hc.c.id !== s.pts[0].id && ['line', 'arc'].includes(hc.c.type)) corner = cornerBetween(sk, curveById(sk, s.pts[0].id), s.pts[0].near, hc.c, hc.q);
  }
  if (!corner) return;
  const g = cornerPreview(corner);
  s.trimHover = { pt: corner.p ? P(corner.p) : corner.x, ...(g?.pl ? { pl: g.pl, color: SK_COLORS.preview } : {}) };
}

// ============================================================ text
const selectedText = () => {
  const s = S();
  const cv = s ? [...s.selected].filter((k) => k.startsWith('cv:')).map((k) => curveById(SK(), k.slice(3))) : [];
  return cv.length === 1 && cv[0]?.type === 'text' ? cv[0] : null;
};

async function loadToolText() {
  const s = S();
  try {
    const o = await textOutline(opts.text, opts.font);
    if (S() !== s) return;
    s.toolText = o;
    textError(s.d.sketchPanel, null);
  } catch (e) { if (S() === s) { s.toolText = null; textError(s.d.sketchPanel, e.message); } }
  draw();
}
function toolTextLoops(at) {
  const o = S().toolText, h = optValue('height', sketchEnv())?.value;
  if (!(h > 0)) return [];
  const k = h / o.h;
  return textLoops({ o: at, u: [k, 0], v: [0, k], outline: o });
}

function placeText(sn) {
  const s = S(), sk = SK();
  const o = s.toolText, h = optValue('height', sketchEnv());
  if (!o || !(h?.value > 0)) { s.undo.pop(); toast(o ? 'The height does not work here' : 'Type a text that this font can draw first'); return; }
  const a = pointFromSnap(sn), A = P(a), H = h.value, w = H * o.w / o.h;
  const ids = [a, newPoint([A[0] + w, A[1]]), newPoint([A[0] + w, A[1] + H]), newPoint([A[0], A[1] + H])];
  const c = { id: uid('c'), type: 'text', pts: ids, text: opts.text, font: opts.font, outline: o, construction: s.construction || undefined };
  // its box as construction lines: what the text is dimensioned and constrained by
  const box = ids.map((p, i) => ({ id: uid('c'), type: 'line', p1: p, p2: ids[(i + 1) % 4], construction: true, box: c.id }));
  sk.curves.push(c, ...box);
  sk.cons.push({ id: uid('k'), type: 'horizontal', l: box[0].id }, { id: uid('k'), type: 'length', l: box[3].id, ...h, pos: [A[0] - Math.max(H * 0.5, tolW(18)), A[1] + H / 2] });
  s.tool = null;
  s.pts = [];
  s.cursor = null;
  s.selected.clear();
  s.selected.add('cv:' + c.id);
  showNewDims();
  resolveAndDraw(); s.d.preview();
  app.emit('sketch:tool');
  drawNow();
  focusText(s.d.sketchPanel);
}

let textSeq = 0;
// typing in the panel: a new text's preview, or the selected text itself
async function textEdited({ text, font }) {
  const s = S(), c = selectedText();
  if (!c) {
    if (text != null) setOpt('text', text);
    if (font) setOpt('font', font);
    loadToolText();
    return;
  }
  const want = { text: text ?? c.text, font: font ?? c.font }, my = ++textSeq;
  let o;
  try { o = await textOutline(want.text, want.font); } catch (e) { if (S() === s && my === textSeq) textError(s.d.sketchPanel, e.message); return; }
  if (S() !== s || my !== textSeq) return;
  const t = curveById(SK(), c.id);
  if (!t) return;
  textError(s.d.sketchPanel, null);
  if (s.textUndo !== t.id) { snapshot(); s.textUndo = t.id; } // one undo step for one visit to the field
  const before = JSON.stringify(SK());
  Object.assign(t, want, { outline: o });
  // grow from the start of the baseline; constraints (a centred text, a fixed width) then have their say
  const [A, , , D] = t.pts.map(P), up = [D[0] - A[0], D[1] - A[1]], q = textRatio(t) * (t.mirror ? -1 : 1);
  const move = (id, p) => { if (id !== 'O' && !SK().points[id].fixed) Object.assign(SK().points[id], xy(p)); };
  move(t.pts[1], [A[0] + q * up[1], A[1] - q * up[0]]);
  move(t.pts[2], [A[0] + q * up[1] + up[0], A[1] - q * up[0] + up[1]]);
  if (!solve(SK()).ok) {
    s.d.f.sketch = JSON.parse(before);
    textError(s.d.sketchPanel, 'The text’s dimensions leave no room for that. Delete its width or its height');
    draw();
    return;
  }
  setOpt('font', want.font);
  changed();
}

function paintToolPanel() {
  const s = S(), text = selectedText();
  if (!text) s.textUndo = null;
  const own = s.dxf || (s.picture && { key: s.picture.key, nodes: () => s.picture.nodes(choosePicture) });
  paintPanel(s.d.sketchPanel, { own, tool: s.tool, text, dof: SK().curves.length || Object.keys(SK().points).length > 1 ? s.analysis?.dof : null, env: sketchEnv,
    onText: textEdited, onOption: (k) => { if (k !== 'height') s.like = null; draw(); } });
}
app.on('sketch:panel', (d) => { if (S()?.d === d) draw(); });

// ============================================================ sizes typed while drawing
const TYPED = { line: 'Length', circle: 'Diameter', rect: 'Width, height', centerRect: 'Width, height' };
function typeSize(key) {
  closeDimInput();
  const s = S(), tool = s.tool, cur = s.cursor.p;
  const sp = vp.project(vp.sk2w(s.frame, cur));
  const inp = dimInput = el('input', { class: 'dim-input', type: 'text', value: key, title: `${TYPED[tool]}. Enter draws it, Esc goes back to the mouse`, 'data-typed': tool });
  inp.style.left = sp.x + 'px'; inp.style.top = sp.y - 20 + 'px';
  document.getElementById('labels').append(inp);
  inp.focus();
  inp.setSelectionRange(1, 1);
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Escape') { closeDimInput(); return; }
    if (e.key !== 'Enter' && !(e.key === 'Tab' && /Rect|rect/.test(tool))) return;
    e.preventDefault();
    if (e.key === 'Tab') { if (!inp.value.includes(',')) inp.value += ', '; return; }
    const v = splitValues(inp.value).map((t) => { const r = parseField(t, 'length', sketchEnv()); return r.error || !(r.value > 0) ? null : { value: r.value, ...(typeof r.stored === 'string' ? { expr: r.stored } : {}) }; });
    if (v.includes(null) || v.length > (/rect/i.test(tool) ? 2 : 1)) { inp.style.borderColor = 'var(--error)'; return; }
    if (S() !== s || s.tool !== tool || !s.pts.length) { closeDimInput(); return; }
    closeDimInput();
    drawTyped(tool, cur, v);
  });
}
// 'a, b' as two values; a comma inside brackets belongs to its formula
function splitValues(t) {
  const out = [''];
  let deep = 0;
  for (const ch of t) { if (ch === '(') deep++; if (ch === ')') deep--; if (ch === ',' && !deep) out.push(''); else out[out.length - 1] += ch; }
  return out.map((x) => x.trim()).filter(Boolean);
}
function drawTyped(tool, cur, [a, b = a]) {
  const s = S(), sk = SK();
  const from = s.pts[s.pts.length - 1].id ? P(s.pts[s.pts.length - 1].id) : s.pts[0].p;
  const n = sk.curves.length;
  const dir = dist(cur, from) > 1e-9 ? unit([cur[0] - from[0], cur[1] - from[1]]) : [1, 0];
  const sg = [cur[0] < from[0] ? -1 : 1, cur[1] < from[1] ? -1 : 1];
  const k = tool === 'centerRect' ? 0.5 : 1;
  const to = tool === 'line' ? [from[0] + dir[0] * a.value, from[1] + dir[1] * a.value]
    : tool === 'circle' ? [from[0] + dir[0] * a.value / 2, from[1] + dir[1] * a.value / 2]
      : [from[0] + sg[0] * a.value * k, from[1] + sg[1] * b.value * k];
  toolClick(to, { p: to, ...(tool === 'line' && s.cursor?.hv ? { hv: s.cursor.hv } : {}) });
  const made = sk.curves.slice(n).filter((c) => !c.construction || s.construction);
  const off = tolW(24);
  const size = (con, val, pos) => {     // skipped when the sketch fixes it already
    const free = analyze(sk).dof, was = JSON.stringify(sk.points);
    const c = { id: uid('k'), ...con, ...val, pos };
    sk.cons.push(c);
    if (!solve(sk).ok || analyze(sk).dof === free) { sk.cons.pop(); sk.points = JSON.parse(was); }
  };
  if (tool === 'line' && made[0]) size({ type: 'length', l: made[0].id }, a, [(from[0] + to[0]) / 2 - dir[1] * off, (from[1] + to[1]) / 2 + dir[0] * off]);
  if (tool === 'circle' && made[0]) size({ type: 'diameter', c: made[0].id }, a, [from[0] + a.value * 0.4 + off, from[1] + a.value * 0.4 + off]);
  if (made.length >= 4) {
    const [m0, m1] = [made[0], made[1]].map((l) => mid(P(l.p1), P(l.p2)));
    size({ type: 'length', l: made[0].id }, a, [m0[0], m0[1] - sg[1] * off]);
    size({ type: 'length', l: made[1].id }, b, [m1[0] + sg[0] * off, m1[1]]);
  }
  showNewDims();
  changed();
}

// ============================================================ a DXF drawing, and pictures to trace
function placeDxf(file) {
  const s = S();
  dropDxf();
  closePicture();
  s.tool = 'dxfPlace';
  s.pts = [];
  s.selected.clear();
  const mine = s.dxf = new DxfPlacing(file, { env: sketchEnv, add: addDxf, cancel: () => { if (S()?.dxf === mine) sketchTool('dxfPlace'); },
    changed: (first) => { if (S()?.dxf !== mine) return; drawNow(); if (first) vp.fit(); } });
  app.emit('sketch:tool');
  draw();
}
function dropDxf() {
  const s = S();
  if (!s?.dxf) return;
  s.dxf.gone = true;
  s.dxf = null;
  s.tool = null;
}
// Put the drawing into the sketch as it is shown. Nothing when it isn't ready: then there is nothing to see either.
function addDxf() {
  const s = S(), b = s?.dxf?.built;
  if (!s?.dxf) return;
  dropDxf();
  if (b) {
    snapshot();
    const sk = SK();
    Object.assign(sk.points, b.sketch.points);
    sk.curves.push(...b.sketch.curves);
    sk.cons.push(...b.sketch.cons);
    changed();
    added(b.count);
  }
  app.emit('sketch:tool');
  draw();
}
/** The sketch is being finished with the check mark: a drawing that is still being placed belongs to it */
export function finishPlacing() {
  const x = S()?.dxf;
  if (x && !x.built && !x.error) throw new Error('The drawing is still being read. Wait a moment, or cancel it above');
  addDxf();
}
/** Enter: take the drawing, or be done with the picture. False when neither is going on */
export function acceptPlacing() {
  const s = S();
  if (s?.dxf) { if (s.dxf.built) addDxf(); return true; }
  if (s?.picture) { sketchTool('picture'); return true; }
  return false;
}

function pictureTool(ask = true) {
  const s = S();
  const first = !SK().pictures?.length;
  s.tool = 'picture';
  s.pts = [];
  s.selected.clear();
  s.picture = new PictureTool({ list: () => SK().pictures || [], keep: (l) => { if (l.length) SK().pictures = l; else delete SK().pictures; }, frame: () => S().frame, env: sketchEnv,
    step: () => { snapshot(); app.emit('sketch:tool'); }, draw, done: () => sketchTool('picture') });
  app.emit('sketch:tool');
  draw();
  if (first && ask) choosePicture();
}
function closePicture() {
  const s = S();
  if (!s?.picture) return;
  s.picture.close();
  s.picture = null;
  if (s.tool === 'picture') s.tool = null;
}
async function addPicture(file) {
  const s = S();
  if (!s.picture) { dropDxf(); pictureTool(false); }
  try { await S().picture.add(file); } catch (e) { if (e.message !== 'stopped') toast(e.message, 5000); }
}
async function choosePicture() {
  const d = S().d, f = await chooseFile(PICTURES);
  if (f && S()?.d === d) addPicture(f);
}

/** A file dropped on the window or pasted while a sketch is open. True when the sketch takes it. */
export function fileToSketch(file) {
  if (!S()) return false;
  if (isDxf(file)) { placeDxf(file); return true; }
  if (isPicture(file)) { addPicture(file); return true; }
  return false;
}
window.addEventListener('paste', (e) => {
  if (!S() || ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
  const f = [...(e.clipboardData?.files || [])].find((x) => isPicture(x) || isDxf(x));
  if (f && fileToSketch(f)) e.preventDefault();
});
