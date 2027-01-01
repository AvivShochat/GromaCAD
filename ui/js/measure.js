// Measure panel: whatever is selected in a Part Design or an assembly is measured right away in the
// bottom-right corner — lengths, radius and diameter, areas, volumes, and between two picks the min / max
// distance with its ΔX ΔY ΔZ, the parallel or axis distance, the angle and the center distance.
// Values come from the display meshes at once (ui/js/measuremath.js); when the FreeCAD engine is running,
// the min distance is then replaced by its exact value (POST /api/measure). Hovering a distance row draws its
// line, and hovering an X, Y or Z row draws what it measures along that axis.
import * as THREE from '../vendor/three/three.module.js';
import { activeTab, app, displayResult, engineFeatures, rollbackIndex, tabById } from './state.js';
import { measureRows } from './measuremath.js';
import { vp } from './viewport.js';
import { sketch } from './sketch.js';
import { api, toast } from './util.js';

const V = (a) => [a.x, a.y, a.z];
const nodeId = (p) => String(p).split('/')[0];

// ------------------------------------------------------------ selection -> entities (world coordinates)
export function findKey(key) {
  let found = vp.objByKey(key);
  if (found) return found;
  for (const g of [vp.planes, vp.datums]) g.traverse((o) => { if (!found && o.userData?.key === key) found = o; });
  return found;
}

function worldPts(o, idx = null) {
  o.updateWorldMatrix(true, false);
  const p = o.geometry.attributes.position, M = o.matrixWorld, v = new THREE.Vector3();
  const take = (i) => V(v.set(p.getX(i), p.getY(i), p.getZ(i)).applyMatrix4(M));
  if (!idx) { const out = []; for (let i = 0; i < p.count; i++) out.push(take(i)); return { pts: out }; }
  const map = new Map(), pts = [], tris = [];
  const at = (i) => { let q = map.get(i); if (!q) { q = take(i); map.set(i, q); pts.push(q); } return q; };
  for (let t = 0; t + 2 < idx.count; t += 3) tris.push([at(idx.getX(t)), at(idx.getX(t + 1)), at(idx.getX(t + 2))]);
  return { pts, tris };
}

const wPoint = (o, a) => V(new THREE.Vector3(...a).applyMatrix4(o.matrixWorld));
const wDir = (o, d) => V(new THREE.Vector3(...d).transformDirection(o.matrixWorld));
const triArea = (tris) => tris.reduce((s, [a, b, c]) => {
  const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], w = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
  return s + Math.hypot(u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]) / 2;
}, 0);

function edgeEntity(o, name) {
  const ud = o.userData;
  const { pts } = worldPts(o);
  const segs = [];
  for (let i = 1; i < pts.length; i++) segs.push([pts[i - 1], pts[i]]);
  let L = 0;
  for (const [a, b] of segs) L += Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
  const e = { kind: 'edge', name, pts, segs, len: ud.len ?? L };
  if (ud.curve === 'circle' && ud.center && ud.r) e.circle = { center: wPoint(o, ud.center), axis: wDir(o, ud.axis || [0, 0, 1]), r: ud.r, arc: !!ud.a };
  else if (ud.curve === 'line' && ud.a && ud.b) e.line = { a: wPoint(o, ud.a), b: wPoint(o, ud.b) };
  else if (pts.length === 2) e.line = { a: pts[0], b: pts[1] };
  return e;
}

function faceEntity(o, name) {
  const ud = o.userData;
  // a plane (Top, Front, Right or one the user made) goes on forever: the square drawn for it has no size to measure
  if (ud.kind === 'plane') {
    o.updateWorldMatrix(true, false);
    return { kind: 'plane', name, plane: { o: wPoint(o, ud.frame.o), n: wDir(o, ud.frame.n), infinite: true } };
  }
  const { pts, tris } = worldPts(o, o.geometry.index);
  const e = { kind: 'face', name, pts, tris, area: ud.area ?? (ud.kind === 'region' ? ud.a : null) ?? triArea(tris) };
  const n = ud.n || ud.frame?.n;
  if ((ud.planar || ud.kind === 'region') && n) {
    const o0 = ud.frame?.o ? wPoint(o, ud.frame.o) : ud.c ? wPoint(o, ud.c) : pts[0];
    e.plane = { o: o0, n: wDir(o, n), infinite: false };
  }
  if (ud.surf === 'cylinder' && ud.axisPt && ud.axis) e.cyl = { pt: wPoint(o, ud.axisPt), axis: wDir(o, ud.axis), r: ud.r };
  if (ud.surf === 'sphere' && ud.center) e.sphere = { center: wPoint(o, ud.center), r: ud.r };
  if (ud.surf === 'cone') e.cone = ud.cone;
  return e;
}

export function partGroups(s) {
  const out = [];
  for (const g of [...vp.parts.children, ...vp.asm.children]) {
    const u = g.userData;
    if (u?.kind !== 'partGroup') continue;
    if (s.kind === 'part' ? u.part === s.part && !u.inst : nodeId(u.inst) === s.inst) out.push(g);
  }
  return out;
}

function partEntity(s, name) {
  const groups = partGroups(s);
  if (!groups.length) return null;
  const e = { kind: 'part', name, pts: [], tris: [], volume: 0, area: 0 };
  for (const g of groups) {
    const geo = g.userData.fullGeo;
    const tmp = new THREE.Mesh(geo);
    g.updateWorldMatrix(true, false);
    tmp.matrixWorld.copy(g.matrixWorld);
    tmp.updateWorldMatrix = () => {};
    const r = worldPts(tmp, geo.index);
    e.pts.push(...r.pts); e.tris.push(...r.tris);
    const res = g.userData.inst ? app.results[g.userData.studio] : g.userData.around ? null : displayResult(activeTab().id);
    const p = res?.parts?.find((x) => x.id === g.userData.part);
    e.volume += p?.volume || 0;
    e.area += p?.faces?.every((f) => f.area != null) ? p.faces.reduce((t, f) => t + f.area, 0) : triArea(r.tris);
  }
  if (!e.volume) delete e.volume;
  return e;
}

export function entityOf(s) {
  const kind = s.sub?.kind || s.kind;
  const name = s.label || kind;
  if (kind === 'vertex') {
    const o = findKey(s.edgeKey);
    if (!o) return null;
    o.updateWorldMatrix(true, false);
    return { kind: 'vertex', name, point: wPoint(o, s.local), pts: [wPoint(o, s.local)] };
  }
  if (kind === 'origin') return { kind: 'vertex', name: 'Origin', point: [0, 0, 0], pts: [[0, 0, 0]] };
  if (kind === 'part' || (kind === 'instance' && !s.sub)) return partEntity(s, name);
  const o = findKey(s.key);
  if (!o) return null;
  if (o.isLine) return edgeEntity(o, name);
  if (o.isMesh) return faceEntity(o, name);
  return null;
}

// ------------------------------------------------------------ the exact min distance from the engine
// what the engine needs to find one pick: the Part Design's features, the part, which face / edge, where it is
function engineRef(s) {
  const kind = s.sub?.kind || s.kind;
  const o = kind === 'vertex' ? findKey(s.edgeKey) : kind === 'part' || (kind === 'instance' && !s.sub) ? partGroups(s)[0] : findKey(s.key);
  if (!o) return null;
  const near = (o.userData.kind === 'partGroup' ? o : o.parent).userData.around;      // a part of the assembly around the one that is edited
  const ud = near ? { ...o.userData, inst: near.id, studio: near.studio, part: near.part } : o.userData;
  if (kind === 'instance' && !s.sub && partGroups(s).length !== 1) return null;   // a whole sub-assembly
  if (!['face', 'edge', 'vertex', 'part', 'instance'].includes(kind) || !ud.part) return null;
  const st = ud.inst ? tabById(ud.studio) : activeTab();
  if (!st?.features || st.type !== 'partStudio') return null;
  const g = o.userData.kind === 'partGroup' ? o : o.parent;
  g.updateWorldMatrix(true, false);
  const ref = { features: engineFeatures(st.features), rollback: ud.inst ? null : rollbackIndex(st), part: ud.part,
    kind: kind === 'instance' ? 'part' : kind, matrix: Array.from(g.matrixWorld.elements) };
  if (kind === 'face') Object.assign(ref, { index: ud.faceIndex, area: ud.area ?? null });
  if (kind === 'edge') Object.assign(ref, { index: ud.edgeIndex, len: ud.len ?? null });
  if (kind === 'vertex') ref.point = s.local;
  return ref;
}

const exactCache = new Map();   // selection signature -> {d, a, b} | false

// ------------------------------------------------------------ panel and overlay
const fmt = (v) => (Math.abs(v) < 5e-5 ? 0 : +v).toFixed(3);
let timer = null, hover = null, lastLines = {};     // hover: the panel row under the mouse

export function scheduleMeasure() {
  clearTimeout(timer);
  timer = setTimeout(updateMeasure, 40);
}

export function updateMeasure() {
  const box = document.getElementById('measure');
  const t = activeTab();
  const off = !box || !['partStudio', 'assembly'].includes(t?.type) || !!sketch.active;
  const list = off ? [] : app.selection.map(entityOf).filter(Boolean);
  if (!list.length) { if (box) box.hidden = true; hover = null; drawOverlay({}, []); return; }
  const sig = selectionSig();
  const exact = exactCache.get(sig) || null;
  const { rows, lines } = measureRows(list, exact);
  lastLines = lines;
  // the rows are made anew (the exact distance arrived, another pick): keep showing the row under the mouse
  const id = (r) => `${r.kind || ''} ${r.label}`;
  hover = (hover && rows.find((r) => id(r) === id(hover))) || null;
  box.hidden = !rows.length;
  box.innerHTML = '';
  const head = document.createElement('div');
  head.className = 'mhead';
  head.textContent = list.length === 1 ? list[0].name : list.length === 2 ? `${list[0].name}  ↔  ${list[1].name}` : `${list.length} items`;
  box.appendChild(head);
  for (const r of rows) {
    const row = document.createElement('div');
    row.className = 'mrow' + (r.sub ? ' msub' : '') + (r.path || (r.kind && r.kind !== 'self') ? ' mline' : '');
    if (r.path) row.style.setProperty('--axis', '#' + AXIS_COLOR[r.axis].toString(16));
    const val = r.text ?? `${r.approx && !exact && r.kind === 'min' ? '≈ ' : ''}${fmt(r.value)} ${r.unit || ''}`;
    row.innerHTML = '<span></span><b></b>';
    row.firstChild.textContent = r.label;
    row.lastChild.textContent = val;
    row.title = 'Click to copy';
    row.addEventListener('click', () => {
      const text = r.text ?? fmt(r.value);
      navigator.clipboard?.writeText(text).then(() => toast(`Copied ${r.label}: ${text}`), () => {});
    });
    if (r.path || (r.kind && r.kind !== 'self')) {
      row.addEventListener('mouseenter', () => { hover = r; drawOverlay(lastLines, list); });
      row.addEventListener('mouseleave', () => { hover = null; drawOverlay(lastLines, list); });
    }
    box.appendChild(row);
  }
  drawOverlay(lines, list);
  if (list.length === 2 && app.engine === 'freecad' && !exactCache.has(sig)) requestExact(sig);
}

function selectionSig() {
  const parts = app.selection.map((s) => {
    const o = s.edgeKey ? findKey(s.edgeKey) : findKey(s.key) || partGroups(s)[0];
    o?.updateWorldMatrix?.(true, false);
    return s.key + '@' + (o ? Array.from(o.matrixWorld.elements).map((v) => v.toFixed(4)).join(',') : '');
  });
  const st = new Set(app.selection.map((s) => s.studio || findKey(s.key)?.userData?.studio || activeTab().id));
  return parts.join('|') + '#' + [...st].map((id) => JSON.stringify(tabById(id)?.features?.length) + (app.results[id] ? '' : '?')).join();
}

let pending = null;
async function requestExact(sig) {
  if (pending === sig) return;
  const refs = app.selection.map(engineRef);
  if (refs.some((r) => !r)) { exactCache.set(sig, false); return; }
  pending = sig;
  try {
    const r = await api('/api/measure', { items: refs });
    exactCache.set(sig, r && Number.isFinite(r.min) && r.a && r.b ? { d: r.min, a: r.a, b: r.b } : false);
  } catch {
    exactCache.set(sig, false);
  } finally {
    pending = null;
  }
  if (exactCache.size > 50) exactCache.delete(exactCache.keys().next().value);
  if (selectionSig() === sig) updateMeasure();
}

const MAT = {
  min: new THREE.LineBasicMaterial({ color: 0xe8590c, depthTest: false, transparent: true }),
  max: new THREE.LineBasicMaterial({ color: 0x7048e8, depthTest: false, transparent: true }),
  center: new THREE.LineBasicMaterial({ color: 0x1c7ed6, depthTest: false, transparent: true }),
};
const AXIS_COLOR = [0xd4443b, 0x3aa346, 0x2f6fd6];      // X, Y, Z as in the view cube
const LEG = AXIS_COLOR.map((color) => new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true, opacity: 0.6 }));
const LEG_ON = AXIS_COLOR.map((color) => new THREE.MeshBasicMaterial({ color, depthTest: false, transparent: true }));
for (const m of [...Object.values(MAT), ...LEG, ...LEG_ON]) m.shared = true;

// Hovering an X, Y or Z row: the way from one point to the other along the axes, this row's leg thick with its value
function drawLegs(g, r) {
  const P = r.path.map((p) => new THREE.Vector3(...p));
  const anchor = P[r.axis].clone().add(P[r.axis + 1]).multiplyScalar(0.5);
  const tag = document.createElement('div');
  tag.className = 'measure-tag';
  tag.style.background = '#' + AXIS_COLOR[r.axis].toString(16);
  tag.textContent = `${r.label} ${fmt(r.value)}`;
  vp.labels.append(tag);
  for (let k = 0; k < 3; k++) {
    const L = P[k].distanceTo(P[k + 1]);
    if (L < 1e-9) continue;
    let o;
    if (k === r.axis) {        // a rod with the same thickness on screen at any zoom
      o = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 10), LEG_ON[k]);
      o.position.copy(anchor);
      o.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), P[k + 1].clone().sub(P[k]).divideScalar(L));
      o.onBeforeRender = () => { const w = vp.worldPerPixel() * 1.6; o.scale.set(w, L, w); o.updateMatrixWorld(); };
      o.frustumCulled = false;
      o.renderOrder = 43;
    } else {
      o = new THREE.Line(new THREE.BufferGeometry().setFromPoints([P[k], P[k + 1]]), LEG[k]);
      o.renderOrder = 42;
    }
    g.add(o);
  }
  return () => { const p = vp.project(anchor); tag.style.left = p.x + 'px'; tag.style.top = p.y + 'px'; };
}

function drawOverlay(lines, list) {
  const g = vp.measureGroup;
  if (!g) return;
  vp.clearGroup(g);
  vp.labels.querySelectorAll('.measure-tag').forEach((n) => n.remove());
  const dots = [];
  const add = (kind) => {
    const L = lines[kind];
    if (!L || Math.hypot(L[1][0] - L[0][0], L[1][1] - L[0][1], L[1][2] - L[0][2]) < 1e-9) return;
    const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(L.map((p) => new THREE.Vector3(...p))), MAT[kind]);
    l.renderOrder = 40;
    g.add(l);
    dots.push(...L);
  };
  add('min');
  if (hover?.kind && hover.kind !== 'min') add(hover.kind);
  let place = null;
  if (hover?.path) { place = drawLegs(g, hover); dots.push(hover.path[0], hover.path[3]); }
  for (const e of list) if (e.kind === 'vertex') dots.push(e.point);
  if (dots.length) {
    const pm = new THREE.Points(new THREE.BufferGeometry().setFromPoints(dots.map((p) => new THREE.Vector3(...p))),
      new THREE.PointsMaterial({ color: 0xe8590c, size: 7, sizeAttenuation: false, depthTest: false }));
    pm.renderOrder = 41;
    if (place) { pm.frustumCulled = false; pm.onBeforeRender = place; }      // the value follows the view
    g.add(pm);
  }
  vp.requestRender();
}

// ------------------------------------------------------------ picking vertices
// A click on an edge near one of its ends picks that end (a vertex). Returns {local, at} or null: in the part's own
// coordinates, and in those of the open Part Design (they differ for a part of the assembly around it).
export function vertexNear(hit, x, y, px = 9) {
  const o = hit?.obj;
  if (!o?.isLine || hit.data.kind !== 'edge') return null;
  const p = o.geometry.attributes.position;
  if (p.count < 2) return null;
  o.updateWorldMatrix(true, false);
  const ends = [0, p.count - 1].map((i) => new THREE.Vector3(p.getX(i), p.getY(i), p.getZ(i)));
  if (ends[0].distanceTo(ends[1]) < 1e-6) return null;      // a closed edge (circle) has no ends
  const r = vp.canvas.getBoundingClientRect();
  let best = null;
  for (const v of ends) {
    const s = vp.project(v.clone().applyMatrix4(o.matrixWorld));
    const d = Math.hypot(s.x + r.left - x, s.y + r.top - y);
    if (d <= px && (!best || d < best.d)) best = { d, local: [v.x, v.y, v.z], at: o.parent?.userData.around ? v.clone().applyMatrix4(o.matrixWorld).toArray() : [v.x, v.y, v.z] };
  }
  return best;
}
