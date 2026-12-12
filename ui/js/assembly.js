// Assemblies: mate connectors, mates (fastened / revolute / slider / cylindrical / pin slot / planar / ball /
// parallel / screw), relations between mates (gear, rack and pinion), solving, instance dragging.
import * as THREE from 'three';
import { activeTab, app, commit, partName, tabById } from './state.js';
import { el, ico, parseLength, toast, uid } from './util.js';
import { fieldValue, variablesBefore } from './mathx.js';
import { icons } from './icons.js';
import { placementMatrix, vp } from './viewport.js';

// A mate places the second connector on the first one (Z axes facing each other unless flipped), then lets it move
// by its free motions (dofs). Each dof: [key, 'a' (angle, deg) | 'd' (distance, mm), label]. Keys name the motion in
// the first connector's frame: tx/ty/tz slide along X/Y/Z, rx/ry/rz turn about them. The first dof is the mate's
// primary one and keeps the old fields (value, min, max: what revolute and slider always had, what configurations
// and "M|<id>" Animate keys drive); the others live in mate.dofs[key] = { value, min, max }.
export const MATE_TYPES = {
  fastened: { label: 'Fastened', icon: 'mate', dofs: [], tip: 'No motion: the parts are locked together.' },
  revolute: { label: 'Revolute', icon: 'revoluteMate', dofs: [['rz', 'a', 'Angle']], tip: 'Turns about the connector axis.' },
  slider: { label: 'Slider', icon: 'sliderMate', dofs: [['tz', 'd', 'Distance']], tip: 'Slides along the connector axis.' },
  cylindrical: { label: 'Cylindrical', icon: 'cylMate', dofs: [['rz', 'a', 'Angle'], ['tz', 'd', 'Along axis']],
    tip: 'Turns about and slides along the connector axis, like a shaft in a plain bearing. Drag slides it; Shift+drag turns it.' },
  pinSlot: { label: 'Pin slot', icon: 'pinSlotMate', dofs: [['tx', 'd', 'Along slot'], ['rz', 'a', 'Angle']],
    tip: 'A pin turning in a slot: slides along the first connector\'s X axis (red) and turns about its Z axis. Use ↻ 90° to turn the slot direction. Drag slides it; Shift+drag turns it.' },
  planar: { label: 'Planar', icon: 'planarMate', dofs: [['tx', 'd', 'X'], ['ty', 'd', 'Y'], ['rz', 'a', 'Angle']],
    tip: 'The faces stay on each other: slides anywhere in the plane and turns about its normal. Drag slides it; Shift+drag turns it.' },
  ball: { label: 'Ball', icon: 'ballMate', dofs: [['rz', 'a', 'Spin'], ['ry', 'a', 'Tilt Y'], ['rx', 'a', 'Tilt X']],
    tip: 'Turns any way about the connector point, like a ball joint. Drag to turn it.' },
  parallel: { label: 'Parallel', icon: 'parallelMate', dofs: [['tx', 'd', 'X'], ['ty', 'd', 'Y'], ['tz', 'd', 'Gap (Z)'], ['rz', 'a', 'Angle']],
    tip: 'The connector axes stay parallel: moves freely and turns about the axis. Drag moves it in the view; Shift+drag turns it.' },
  screw: { label: 'Screw', icon: 'screwMate', dofs: [['rz', 'a', 'Angle']], lead: true,
    tip: 'Turning moves it along the axis by the lead per turn (negative lead: left-hand thread).' },
};
export const mateDofs = (m) => MATE_TYPES[m?.type]?.dofs || [];
export const canMoveMate = (m) => mateDofs(m).length > 0;
const isPrimary = (m, k) => mateDofs(m)[0]?.[0] === k;
// { value, min, max } of one free motion of a mate
export function dofGet(m, k) {
  if (isPrimary(m, k)) return { value: m.value, min: m.min, max: m.max };
  return m.dofs?.[k] || {};
}
export const dofValue = (m, k) => { const d = dofGet(m, k); return clampRange(d.value, d.min, d.max); };
// set a free motion's value (kept inside its limits); f: 'value' | 'min' | 'max', v null removes a limit
export function dofPut(m, k, v, f = 'value') {
  if (isPrimary(m, k)) {
    if (v == null && f !== 'value') delete m[f]; else m[f] = v;
    if (f === 'value') m.value = clampRange(v, m.min, m.max);
    return;
  }
  m.dofs ||= {};
  const d = m.dofs[k] = { ...(m.dofs[k] || {}) };
  if (v == null && f !== 'value') delete d[f]; else d[f] = v;
  if (f === 'value') d.value = clampRange(v, d.min, d.max);
}
// the Animate / check key of a free motion: "M|<mate>" for the primary one, "M|<mate>|<dof>" for the others
export const dofKey = (m, k) => isPrimary(m, k) ? 'M|' + m.id : `M|${m.id}|${k}`;
export const dofLabel = (m, k) => {
  const ds = mateDofs(m);
  return ds.length < 2 ? m.name : `${m.name} · ${ds.find((d) => d[0] === k)?.[2] || k}`;
};
export const dofUnit = (m, k) => (mateDofs(m).find((d) => d[0] === k)?.[1] === 'a' ? 'deg' : 'mm');
export const angleDof = (m) => mateDofs(m).find((d) => d[1] === 'a')?.[0] || null;
export const distanceDof = (m) => mateDofs(m).find((d) => d[1] === 'd')?.[0] || null;

// Relations tie one mate's motion to another's: { id, name, type: 'gear' | 'rack', a: {mate, dof} (drives),
// b: {mate, dof} (follows), ratio, reverse, offset, suppressed }. The follower's value is
// offset + k * driver value, k = ratio (gear: turns of b per turn of a) or ratio / 360 (rack: mm per turn).
export const RELATION_TYPES = {
  gear: { label: 'Gear', icon: 'gearRelation', b: 'a', ratioLabel: 'Ratio', ratioUnit: '',
    tip: 'The second mate turns this many times per turn of the first (gear teeth: first / second). Tick Reverse for meshing gears that turn opposite ways.' },
  rack: { label: 'Rack and pinion', icon: 'rackRelation', b: 'd', ratioLabel: 'Travel per turn', ratioUnit: 'mm',
    tip: 'One turn of the first (pinion) mate slides the second (rack) by this much: π × pitch diameter.' },
};
export const relationK = (r) => (+r.ratio || 0) * (r.reverse ? -1 : 1) / (r.type === 'rack' ? 360 : 1);
const liveRelations = (as) => (as.relations || []).filter((r) => !r.suppressed && r.a?.mate && r.b?.mate && r.a.mate !== r.b.mate);
// the relation that drives this free motion of a mate, if any
export const drivingRelation = (as, mateId, k) => liveRelations(as).find((r) => r.b.mate === mateId && r.b.dof === k) || null;
// copies of the mates with every relation's follower set from its driver (chains such as gear trains work in order)
export function applyRelations(as, mates) {
  const rels = liveRelations(as);
  if (!rels.length) return mates;
  const out = mates.map((m) => ({ ...m, dofs: m.dofs ? { ...m.dofs } : undefined }));
  const byId = new Map(out.map((m) => [m.id, m]));
  for (let pass = 0; pass < Math.min(8, rels.length); pass++) {
    for (const r of rels) {
      const A = byId.get(r.a.mate), B = byId.get(r.b.mate);
      if (!A || !B || A.suppressed || B.suppressed) continue;
      dofPut(B, r.b.dof, (+r.offset || 0) + relationK(r) * dofValue(A, r.a.dof));
    }
  }
  return out;
}
// set a free motion by hand (a drag): a motion that a relation drives moves its driver instead
export function setDofDriven(as, m, k, v, depth = 0) {
  const r = depth < 8 && drivingRelation(as, m.id, k);
  const kk = r && relationK(r);
  if (!r || !kk) { dofPut(m, k, v); return; }
  const src = as.mates.find((x) => x.id === r.a.mate);
  if (src) setDofDriven(as, src, r.a.dof, (v - (+r.offset || 0)) / kk, depth + 1);
}

// ------------------------------------------------------------ math
const V = (a) => new THREE.Vector3(...a);

// ------------------------------------------------------------ part motion (joints inside a Part Design)
// A Part Design or Library item may hold joints: { id, name, type: 'revolute'|'slider', axis: {o, z, part, label},
// parts: [moving part ids], min, max, value }. They never change geometry: features are built in the modelled
// pose, and a joint only moves its parts' display (value 0 = as modelled). A joint whose axis sits on a part
// another joint moves rides on that joint (a chain). An assembly instance with `whole: true` places every part
// of its Part Design and keeps their motion; its own joint values are in inst.joints {jointId: value}.
// Parts of a whole instance are addressed as "<instId>/<partId>" (mate connectors, viewport picks, matrices).
export const JOINT_TYPES = {
  revolute: { label: 'Revolute', unit: 'deg', icon: 'revoluteMate' },
  slider: { label: 'Slider', unit: 'mm', icon: 'sliderMate' },
};
export const nodeOf = (id) => String(id ?? '').split('/')[0];
export const subPart = (id) => { const s = String(id ?? ''); const i = s.indexOf('/'); return i < 0 ? null : s.slice(i + 1); };
export const liveJoints = (st) => (st?.joints || []).filter((j) => !j.suppressed && j.axis && (j.parts || []).length);

// a joint number field: a number or an "=expression" over the Part Design's variables
export function jointNum(v, st, fallback = 0) {
  if (v == null || v === '') return fallback;
  const x = fieldValue(v, variablesBefore(st?.features || []));
  return Number.isFinite(x) ? x : fallback;
}
export function jointLimits(j, st) {
  const lo = j.min == null || j.min === '' ? null : jointNum(j.min, st, null);
  const hi = j.max == null || j.max === '' ? null : jointNum(j.max, st, null);
  return { min: lo, max: hi };
}
// value of a joint: the instance's own value, else the joint's home value, kept inside its limits
export function jointValue(j, st, values) {
  const v = values && j.id in values ? +values[j.id] : jointNum(j.value, st, 0);
  const { min, max } = jointLimits(j, st);
  return clampRange(v, min, max);
}
export function jointMatrix(j, v) {
  const o = V(j.axis.o), z = V(j.axis.z).normalize();
  if (j.type === 'slider') return new THREE.Matrix4().makeTranslation(z.x * v, z.y * v, z.z * v);
  return new THREE.Matrix4().makeTranslation(o.x, o.y, o.z)
    .multiply(new THREE.Matrix4().makeRotationAxis(z, v * Math.PI / 180))
    .multiply(new THREE.Matrix4().makeTranslation(-o.x, -o.y, -o.z));
}
const parentJoint = (js, j) => js.find((q) => q !== j && (q.parts || []).includes(j.axis.part));
// joints that move a part, root first: the ones listing it, plus every joint that carries their axis part
export function jointChain(st, pid) {
  const js = liveJoints(st);
  const out = new Set();
  const visit = (j, depth) => {
    if (out.has(j) || depth > 20) return;
    out.add(j);
    for (const p of js) if (p !== j && (p.parts || []).includes(j.axis.part)) visit(p, depth + 1);
  };
  for (const j of js) if ((j.parts || []).includes(pid)) visit(j, 0);
  const depth = (j, d = 0) => { const p = parentJoint(js, j); return p && d < 20 ? depth(p, d + 1) : d; };
  return [...out].sort((a, b) => depth(a) - depth(b));
}
// where a part sits after its joints moved it, in its Part Design's coordinates (null: it does not move)
export function partLocal(st, pid, values) {
  const chain = jointChain(st, pid);
  if (!chain.length) return null;
  const M = new THREE.Matrix4();
  for (const j of chain) M.multiply(jointMatrix(j, jointValue(j, st, values)));
  return M;
}
// every moving part of a Part Design at the given joint values: Map(partId -> Matrix4)
export function studioPoseMats(st, parts, values) {
  const out = new Map();
  if (!liveJoints(st).length) return out;
  for (const p of parts || []) { const M = partLocal(st, p.id, values); if (M) out.set(p.id, M); }
  return out;
}
// the joint a drag on this part turns: the deepest joint that lists it
export function dragJoint(st, pid) {
  const ch = jointChain(st, pid);
  return ch.filter((j) => (j.parts || []).includes(pid)).pop() || ch.pop() || null;
}

// One entry per drawn part: plain instances as they are, whole instances split into their parts
export function flatInstances(as) {
  const out = [];
  for (const inst of as.instances) {
    if (inst.suppressed) continue;      // suppressed (by hand or by the assembly's configuration): not drawn or solved
    if (!inst.whole) { out.push(inst); continue; }
    const st = tabById(inst.studio);
    for (const p of app.results[inst.studio]?.parts || []) {
      if (st?.hidden?.[p.id]) continue;
      out.push({ ...inst, id: `${inst.id}/${p.id}`, part: p.id, owner: inst.id, name: `${inst.name} › ${partName(st, p.id)}` });
    }
  }
  return out;
}
// "Horn of Servo <1>" for a connector or pick on a part of a whole instance
export function instLabel(as, id) {
  const inst = as.instances.find((i) => i.id === nodeOf(id));
  if (!inst) return '?';
  const pid = subPart(id);
  return pid ? `${partName(tabById(inst.studio), pid)} of ${inst.name}` : inst.name;
}

export function connectorMatrix(c) {
  const z = V(c.z).normalize();
  let x = c.x ? V(c.x) : (Math.abs(z.x) < 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0));
  x.sub(z.clone().multiplyScalar(x.dot(z))).normalize();
  const y = z.clone().cross(x);
  const m = new THREE.Matrix4().makeBasis(x, y, z);
  m.setPosition(V(c.o));
  return m;
}

// a mate's value kept inside its optional limits (min / max)
export function clampRange(v, min, max) {
  let x = +v || 0;
  if (min != null && min !== '' && Number.isFinite(+min)) x = Math.max(x, +min);
  if (max != null && max !== '' && Number.isFinite(+max)) x = Math.min(x, +max);
  return x;
}
export const mateValue = (m) => clampRange(m.value, m.min, m.max);

const RAD = Math.PI / 180;
// the free motion of a mate, in the first connector's frame (after its quarter turns)
function freeMatrix(mate) {
  const v = (k) => dofValue(mate, k);
  const T = (x, y, z) => new THREE.Matrix4().makeTranslation(x, y, z);
  const Rz = (a) => new THREE.Matrix4().makeRotationZ(a * RAD);
  switch (mate.type) {
    case 'revolute': return Rz(v('rz'));
    case 'slider': return T(0, 0, v('tz'));
    case 'cylindrical': return Rz(v('rz')).multiply(T(0, 0, v('tz')));
    case 'screw': { const a = v('rz'); return Rz(a).multiply(T(0, 0, (+mate.lead || 0) * a / 360)); }
    case 'pinSlot': return T(v('tx'), 0, 0).multiply(Rz(v('rz')));
    case 'planar': return T(v('tx'), v('ty'), 0).multiply(Rz(v('rz')));
    case 'parallel': return T(v('tx'), v('ty'), v('tz')).multiply(Rz(v('rz')));
    case 'ball': return new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(v('rx') * RAD, v('ry') * RAD, v('rz') * RAD, 'ZYX'));
    default: return new THREE.Matrix4();
  }
}
const quarterTurns = (mate) => new THREE.Matrix4().makeRotationZ(90 * (mate.rot || 0) * RAD);
const flipMatrix = (mate) => mate.flip ? new THREE.Matrix4() : new THREE.Matrix4().makeRotationX(Math.PI); // faces meet (Z axes opposed)
function mateTransform(mate) {
  return quarterTurns(mate).multiply(freeMatrix(mate)).multiply(flipMatrix(mate));
}

export function matrixToPlacement(m) {
  const p = new THREE.Vector3(), q = new THREE.Quaternion(), s = new THREE.Vector3();
  m.decompose(p, q, s);
  const e = new THREE.Euler().setFromQuaternion(q, 'XYZ');
  const r = (x) => Math.round(x * 1e6) / 1e6;
  return { t: p.toArray().map(r), r: [e.x, e.y, e.z].map((a) => r(a * 180 / Math.PI)) };
}

/**
 * World matrix for every instance. Fixed instances (or the first instance when none is fixed)
 * keep their placement; mates then place the rest breadth-first.
 * Returns { mats: Map(instId -> Matrix4), driven: Map(instId -> mate) }.
 */
// a connector in its instance's frame; on a part of a whole instance it moves with that part's joints
export function connectorWorkMatrix(as, c) {
  const M = connectorMatrix(c);
  const pid = subPart(c.inst);
  if (!pid) return M;
  const inst = as.instances.find((i) => i.id === nodeOf(c.inst));
  const L = inst && partLocal(tabById(inst.studio), pid, inst.joints);
  return L ? L.multiply(M) : M;
}

export function solveAssembly(as, extraMate) {
  const mats = new Map(), driven = new Map();
  const insts = as.instances;
  const byId = new Map(insts.map((i) => [i.id, i]));
  const cm = (c) => connectorWorkMatrix(as, c);
  const all = (as.mates || []).filter((m) => !m.suppressed && (!extraMate || m.id !== extraMate.id));
  const mates = applyRelations(as, [...all, ...(extraMate ? [extraMate] : [])])
    .filter((m) => m.a?.inst && m.b?.inst && byId.has(nodeOf(m.a.inst)) && byId.has(nodeOf(m.b.inst)) && nodeOf(m.a.inst) !== nodeOf(m.b.inst)
      && !byId.get(nodeOf(m.a.inst)).suppressed && !byId.get(nodeOf(m.b.inst)).suppressed);
  const fixed = insts.filter((i) => i.fixed);
  const roots = fixed.length ? fixed : insts.slice(0, 1);
  for (const r of roots) mats.set(r.id, placementMatrix(r.placement));
  let progress = true;
  while (progress) {
    progress = false;
    for (const m of mates) {
      const na = nodeOf(m.a.inst), nb = nodeOf(m.b.inst);
      const A = mats.get(na), B = mats.get(nb);
      if (A && !B) {
        mats.set(nb, A.clone().multiply(cm(m.a)).multiply(mateTransform(m)).multiply(cm(m.b).invert()));
        driven.set(nb, m); progress = true;
      } else if (B && !A) {
        const T = cm(m.a).multiply(mateTransform(m)).multiply(cm(m.b).invert());
        mats.set(na, B.clone().multiply(T.invert()));
        driven.set(na, { ...m, reversed: true }); progress = true;
      }
    }
    if (!progress) {
      // a mated group with no fixed member: anchor its first instance at its own placement
      const loose = insts.find((i) => !mats.has(i.id) && mates.some((m) => nodeOf(m.a.inst) === i.id || nodeOf(m.b.inst) === i.id));
      if (loose) { mats.set(loose.id, placementMatrix(loose.placement)); progress = true; }
    }
  }
  for (const i of insts) if (!mats.has(i.id)) mats.set(i.id, placementMatrix(i.placement));
  // every part of a whole instance: the instance's pose times the part's joint pose
  for (const i of insts) {
    if (!i.whole) continue;
    const st = tabById(i.studio), M = mats.get(i.id);
    for (const p of app.results[i.studio]?.parts || []) {
      const L = partLocal(st, p.id, i.joints);
      mats.set(`${i.id}/${p.id}`, L ? M.clone().multiply(L) : M.clone());
    }
  }
  return { mats, driven };
}

// Mate connector inferred from a face or edge hit, in the part's own coordinates
export function connectorFromHit(hit) {
  const d = hit?.data;
  if (!d || !d.inst) return null;
  if (d.kind === 'edge' && d.curve === 'circle') return { inst: d.inst, o: d.center, z: d.axis, label: 'Circular edge' };
  if (d.kind === 'edge' && d.curve === 'line' && d.a && d.b) {
    const a = V(d.a), b = V(d.b);
    return { inst: d.inst, o: a.clone().add(b).multiplyScalar(0.5).toArray(), z: b.sub(a).normalize().toArray(), label: 'Edge midpoint' };
  }
  if (d.kind === 'face' && d.c && d.n) return { inst: d.inst, o: d.c, z: d.n, label: d.planar ? 'Face center' : 'Face' };
  return null;
}

// ------------------------------------------------------------ connector display
export function drawConnectors(list, mats) {
  vp.clearGroup(vp.overlay);
  for (const c of list) {
    if (!c) continue;
    const M = (mats.get(c.inst) || new THREE.Matrix4()).clone().multiply(connectorMatrix(c));
    const s = vp.worldPerPixel() * 28;
    const o = new THREE.Vector3().applyMatrix4(M);
    const axis = (v, color) => {
      const p = new THREE.Vector3(...v).multiplyScalar(s).applyMatrix4(M);
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints([o, p]), new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true }));
      l.renderOrder = 30;
      vp.overlay.add(l);
    };
    axis([1, 0, 0], 0xd4443b); axis([0, 1, 0], 0x3aa346); axis([0, 0, 1], 0x2f6fd6);
    const dot = new THREE.Points(new THREE.BufferGeometry().setFromPoints([o]),
      new THREE.PointsMaterial({ color: c.hover ? 0xf08c00 : 0x1b1f24, size: 8, sizeAttenuation: false, depthTest: false }));
    dot.renderOrder = 31;
    vp.overlay.add(dot);
  }
  vp.requestRender();
}

// ------------------------------------------------------------ mate dialog
let current = null;
export const activeMateDialog = () => current;

export class MateDialog {
  constructor(as, mate, isNew) {
    this.as = as;
    this.m = mate;
    this.isNew = isNew;
    this.field = mate.a ? (mate.b ? null : 'b') : 'a';
  }

  open() {
    current?.cancel();
    current = this;
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    const spec = MATE_TYPES[this.m.type];
    this.root = el('div', { class: 'fdialog' },
      el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons[spec.icon] }), el('div', { class: 'fd-title' }, this.m.name),
        el('button', { class: 'fd-btn ok', html: icons.check, title: 'Accept (Enter)', onclick: () => this.ok() }),
        el('button', { class: 'fd-btn cancel', html: icons.x, title: 'Cancel (Esc)', onclick: () => this.cancel() })),
      this.body = el('div', { class: 'fd-body' }));
    host.append(this.root);
    app.miniDialog = { ok: () => this.ok(), cancel: () => this.cancel() };
    app.emit('dialog', this);
    this.render();
    this.preview();
  }

  render() {
    const b = this.body;
    b.innerHTML = '';
    b.append(el('div', { class: 'seg wrap mate-types' }, Object.entries(MATE_TYPES).map(([k, t]) =>
      el('button', { class: this.m.type === k ? 'on' : '', title: t.tip, onclick: () => { this.setType(k); } }, el('span', { class: 'ico', html: icons[t.icon] }), t.label))));
    for (const key of ['a', 'b']) {
      const c = this.m[key];
      const box = el('div', { class: 'selbox' + (this.field === key ? ' active' : '') },
        c ? el('div', { class: 'item' }, `${c.label} of ${instLabel(this.as, c.inst)}`,
          el('span', { class: 'x', html: icons.xs, onclick: (e) => { e.stopPropagation(); this.m[key] = null; this.field = key; this.render(); this.preview(); } }))
          : el('div', { class: 'ph' }, 'Select a face or edge…'));
      box.addEventListener('mousedown', () => { this.field = key; this.render(); });
      b.append(el('div', {}, el('div', { class: 'selbox-label' }, key === 'a' ? 'First mate connector' : 'Second mate connector'), box));
    }
    const row = el('div', { class: 'field' },
      el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!this.m.flip, onchange: (e) => { this.m.flip = e.target.checked; this.preview(); } }), 'Flip primary axis'),
      el('button', { class: 'btn', style: { marginLeft: 'auto' }, title: 'Rotate 90°', onclick: () => { this.m.rot = ((this.m.rot || 0) + 1) % 4; this.preview(); } }, '↻ 90°'));
    b.append(row);
    const spec = MATE_TYPES[this.m.type];
    if (spec.lead) {
      const inp = el('input', { type: 'text', value: `${this.m.lead ?? 1} mm` });
      const apply = () => { const v = parseLength(inp.value); if (Number.isFinite(v)) { this.m.lead = v; this.preview(); } };
      inp.addEventListener('change', apply);
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.stopPropagation(); } });
      b.append(el('div', { class: 'field', title: 'How far it moves along the axis per turn (the thread pitch). Negative: left-hand.' },
        el('label', {}, 'Lead per turn'), el('div', { class: 'grow' }, inp)));
    }
    const dofs = spec.dofs;
    if (dofs.length) {
      const num = (k, kind, f) => {
        const unit = kind === 'a' ? 'deg' : 'mm';
        const cur = dofGet(this.m, k)[f];
        const inp = el('input', { type: 'text', placeholder: f === 'value' ? '0' : 'none', value: cur == null || cur === '' ? (f === 'value' ? `0 ${unit}` : '') : `${cur} ${unit}` });
        const set = () => {
          const t = inp.value.trim();
          if (!t && f !== 'value') dofPut(this.m, k, null, f);
          else { const v = kind === 'a' ? parseFloat(t) : parseLength(t); if (Number.isFinite(v)) dofPut(this.m, k, v, f); }
          if (f !== 'value') dofPut(this.m, k, dofGet(this.m, k).value || 0);    // keep the value inside new limits
          this.preview();
        };
        inp.addEventListener('change', set);
        inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { set(); e.stopPropagation(); } });
        return inp;
      };
      if (dofs.length === 1) {
        const [k, kind, label] = dofs[0];
        const row = (f, lab) => el('div', { class: 'field' }, el('label', {}, lab), el('div', { class: 'grow' }, num(k, kind, f)));
        b.append(row('value', label), row('min', 'Minimum'), row('max', 'Maximum'));
      } else {
        // one row per free motion: value, then optional limits (dragging and Animate stay inside them)
        const grid = el('div', { class: 'mate-dofs' }, el('span', {}), el('span', { class: 'h' }, 'Value'), el('span', { class: 'h' }, 'Min'), el('span', { class: 'h' }, 'Max'));
        for (const [k, kind, label] of dofs) {
          const rel = drivingRelation(this.as, this.m.id, k);
          grid.append(el('label', { title: rel ? `Driven by ${rel.name}` : '' }, label + (rel ? ' ƒ' : '')), num(k, kind, 'value'), num(k, kind, 'min'), num(k, kind, 'max'));
        }
        b.append(grid);
      }
    }
    b.append(el('div', { class: 'fd-note' }, spec.tip + (dofs.length && this.m.type !== 'ball' && !spec.tip.includes('Drag') ? ' Drag the moving part in the graphics area to move it.' : '')));
  }

  setType(k) {
    // keep values that carry over (same motion key), drop the rest
    const old = this.m, keep = {};
    for (const [dk] of mateDofs(old)) keep[dk] = dofGet(old, dk);
    this.m.type = k;
    delete this.m.value; delete this.m.min; delete this.m.max; delete this.m.dofs;
    for (const [dk] of mateDofs(this.m)) {
      const d = keep[dk];
      if (!d) continue;
      for (const f of ['min', 'max']) if (d[f] != null && d[f] !== '') dofPut(this.m, dk, d[f], f);
      dofPut(this.m, dk, d.value || 0);
    }
    this.m.value ??= 0;
    if (MATE_TYPES[k].lead) this.m.lead ??= 1; else delete this.m.lead;
    if (this.isNew) this.m.name = MATE_TYPES[k].label + ' ' + this.m.name.split(' ').pop();
    this.open();
  }

  acceptPick(hit) {
    const c = connectorFromHit(hit);
    if (!c || !this.field) return false;
    const other = this.m[this.field === 'a' ? 'b' : 'a'];
    if (other && nodeOf(other.inst) === nodeOf(c.inst)) { toast('Pick a connector on a different instance'); return true; }
    this.m[this.field] = c;
    this.field = !this.m.a ? 'a' : !this.m.b ? 'b' : null;
    this.render();
    this.preview();
    return true;
  }

  preview() {
    app.asmPreviewMate = this.m.a && this.m.b ? this.m : null;
    app.emit('results', this.as.id);
  }

  ok() {
    if (!this.m.a || !this.m.b) { toast('Select two mate connectors'); return; }
    const m = JSON.parse(JSON.stringify(this.m));
    this.close();
    commit(() => {
      const a = tabById(this.as.id);
      a.mates ||= [];
      const i = a.mates.findIndex((x) => x.id === m.id);
      if (i >= 0) a.mates[i] = m; else a.mates.push(m);
    }, { regen: false });
  }

  cancel() { this.close(); app.emit('results', this.as.id); }

  close() {
    current = null;
    app.asmPreviewMate = null;
    app.miniDialog = null;
    document.getElementById('dialogHost').innerHTML = '';
    vp.clearGroup(vp.overlay);
    app.emit('dialog', null);
  }
}

export function startMate(as, type, edit) {
  if (as.instances.length < 2) { toast('Insert at least two instances first'); return; }
  if (edit) { new MateDialog(as, JSON.parse(JSON.stringify(edit)), false).open(); return; }
  const n = (as.mates || []).filter((m) => m.type === type).length + 1;
  new MateDialog(as, { id: uid('M'), type, name: `${MATE_TYPES[type].label} ${n}`, a: null, b: null, value: 0, ...(MATE_TYPES[type].lead ? { lead: 1 } : {}) }, true).open();
}

// ------------------------------------------------------------ relation dialog (gear, rack and pinion)
export class RelationDialog {
  constructor(as, rel, isNew) { this.as = as; this.r = rel; this.isNew = isNew; this.m = {}; }   // m: no connectors to draw

  // mates that can take part: first = something that turns, second = turns (gear) or slides (rack)
  choices(which) {
    const want = which === 'a' ? 'a' : RELATION_TYPES[this.r.type].b;
    return (this.as.mates || []).filter((m) => mateDofs(m).some((d) => d[1] === want));
  }

  open() {
    current?.cancel();
    current = this;
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    this.root = el('div', { class: 'fdialog' },
      el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons[RELATION_TYPES[this.r.type].icon] }), el('div', { class: 'fd-title' }, this.r.name),
        el('button', { class: 'fd-btn ok', html: icons.check, title: 'Accept (Enter)', onclick: () => this.ok() }),
        el('button', { class: 'fd-btn cancel', html: icons.x, title: 'Cancel (Esc)', onclick: () => this.cancel() })),
      this.body = el('div', { class: 'fd-body' }));
    host.append(this.root);
    app.miniDialog = { ok: () => this.ok(), cancel: () => this.cancel() };
    app.emit('dialog', this);
    this.render();
  }

  render() {
    const b = this.body, r = this.r, spec = RELATION_TYPES[r.type];
    b.innerHTML = '';
    b.append(el('div', { class: 'seg' }, Object.entries(RELATION_TYPES).map(([k, t]) =>
      el('button', { class: r.type === k ? 'on' : '', onclick: () => {
        r.type = k;
        if (this.isNew) { r.name = t.label + ' ' + r.name.split(' ').pop(); r.ratio = k === 'rack' ? 31.42 : 1; }
        for (const w of ['a', 'b']) if (r[w] && !this.choices(w).some((m) => m.id === r[w].mate)) r[w] = null;
        this.open();
      } }, t.label))));
    for (const w of ['a', 'b']) {
      const list = this.choices(w);
      const sel = el('select', { onchange: (e) => {
        const m = this.as.mates.find((x) => x.id === e.target.value);
        r[w] = m ? { mate: m.id, dof: w === 'a' ? angleDof(m) : (spec.b === 'a' ? angleDof(m) : distanceDof(m)) } : null;
      } }, el('option', { value: '' }, list.length ? 'Pick a mate…' : (w === 'a' || spec.b === 'a' ? 'No mate here can turn' : 'No mate here can slide')),
      ...list.map((m) => el('option', { value: m.id, selected: r[w]?.mate === m.id }, `${m.name} (${MATE_TYPES[m.type].label})`)));
      const label = w === 'a' ? (r.type === 'rack' ? 'Pinion (turns, drives)' : 'Driving mate (turns)') : (r.type === 'rack' ? 'Rack (slides, follows)' : 'Driven mate (turns, follows)');
      b.append(el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, sel)));
    }
    const inp = el('input', { type: 'text', value: `${r.ratio}${spec.ratioUnit ? ' ' + spec.ratioUnit : ''}` });
    const apply = () => { const v = r.type === 'rack' ? parseLength(inp.value) : parseFloat(inp.value); if (Number.isFinite(v)) r.ratio = v; };
    inp.addEventListener('change', apply);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.stopPropagation(); } });
    b.append(el('div', { class: 'field' }, el('label', {}, spec.ratioLabel), el('div', { class: 'grow' }, inp)));
    b.append(el('div', { class: 'field' }, el('label', { class: 'check' },
      el('input', { type: 'checkbox', checked: !!r.reverse, onchange: (e) => { r.reverse = e.target.checked; } }), 'Reverse direction')));
    b.append(el('div', { class: 'fd-note' }, spec.tip + ' Drag or animate either mate; the other follows.'));
  }

  ok() {
    const r = this.r;
    if (!r.a || !r.b) { toast('Pick both mates'); return; }
    if (r.a.mate === r.b.mate) { toast('Pick two different mates'); return; }
    if (drivingRelation(this.as, r.b.mate, r.b.dof) && drivingRelation(this.as, r.b.mate, r.b.dof).id !== r.id) {
      toast('Another relation already drives that mate: pick it as the driving one instead', 4000); return;
    }
    if (!Number.isFinite(+r.ratio) || !+r.ratio) { toast('Give a ratio other than 0'); return; }
    // nothing jumps: the follower keeps its current value at the driver's current value
    const others = { ...this.as, relations: (this.as.relations || []).filter((x) => x.id !== r.id) };
    const eff = applyRelations(others, this.as.mates || []);
    const A = eff.find((m) => m.id === r.a.mate), B = eff.find((m) => m.id === r.b.mate);
    r.offset = Math.round((dofValue(B, r.b.dof) - relationK(r) * dofValue(A, r.a.dof)) * 1e6) / 1e6;
    const rel = JSON.parse(JSON.stringify(r));
    this.close();
    commit(() => {
      const a = tabById(this.as.id);
      a.relations ||= [];
      const i = a.relations.findIndex((x) => x.id === rel.id);
      if (i >= 0) a.relations[i] = rel; else a.relations.push(rel);
    }, { regen: false });
  }

  acceptPick() { return false; }
  preview() {}
  cancel() { this.close(); app.emit('results', this.as.id); }
  close() {
    current = null;
    app.miniDialog = null;
    document.getElementById('dialogHost').innerHTML = '';
    app.emit('dialog', null);
  }
}

export function startRelation(as, type, edit) {
  if (edit) { new RelationDialog(as, JSON.parse(JSON.stringify(edit)), false).open(); return; }
  if (!(as.mates || []).some((m) => angleDof(m))) { toast('Add a revolute (or cylindrical, screw…) mate first: a relation ties two mates together', 4500); return; }
  const n = (as.relations || []).filter((r) => r.type === type).length + 1;
  new RelationDialog(as, { id: uid('R'), type, name: `${RELATION_TYPES[type].label} ${n}`, a: null, b: null, ratio: type === 'rack' ? 31.42 : 1, reverse: type === 'gear' }, true).open();
}

// ------------------------------------------------------------ instance dragging (no dialog open)
export function assemblyHandlers(onPick) {
  let drag = null;
  return {
    down(e) {
      const hit = vp.pick(e.clientX, e.clientY, ['face', 'edge']);
      drag = { x0: e.clientX, y0: e.clientY, hit, moved: false };
    },
    move(e) {
      const as = activeTab();
      if (!drag) {
        const hit = vp.pick(e.clientX, e.clientY, ['face', 'edge']);
        vp.setHover(hit ? hit.obj : null);
        vp.canvas.style.cursor = hit ? 'pointer' : 'default';
        app.emit('asm:hover', hit);
        return;
      }
      if (!drag.hit || activeMateDialog()) return;
      const dx = e.clientX - drag.x0, dy = e.clientY - drag.y0;
      if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
      const inst = as.instances.find((i) => i.id === nodeOf(drag.hit.data.inst));
      if (!inst) return;
      if (!drag.moved) {
        drag.moved = true;
        drag.snapshot = JSON.stringify(app.doc);
        const pid = inst.whole && subPart(drag.hit.data.inst);
        const st = pid && tabById(inst.studio);
        const j = st && dragJoint(st, pid);
        if (j && !inst.locked?.[j.id]) {
          drag.joint = { j, st, start: jointValue(j, st, inst.joints) };
          return;
        }
        const { driven, mats } = solveAssembly(as);
        drag.mate = driven.get(inst.id);
        drag.mats = mats;
        drag.eff = drag.mate && JSON.parse(JSON.stringify(drag.mate));   // the mate's values as solved (relations applied)
        drag.start = JSON.parse(JSON.stringify(drag.mate ? as.mates.find((m) => m.id === drag.mate.id) : inst.placement));
        if (inst.fixed && !drag.mate) { toast('This instance is fixed'); drag.hit = null; return; }
        if (drag.mate?.type === 'fastened') { toast('Fastened instances move with what they are mated to'); drag.hit = null; return; }
      }
      if (drag.joint) {
        const { j, st, start } = drag.joint;
        const raw = j.type === 'revolute' ? Math.round(start + dx * 0.6) : Math.round((start + dx * vp.worldPerPixel()) * 100) / 100;
        const { min, max } = jointLimits(j, st);
        inst.joints = { ...(inst.joints || {}), [j.id]: clampRange(raw, min, max) };
      } else if (drag.mate) {
        const mate = as.mates.find((m) => m.id === drag.mate.id);
        const sign = drag.mate.reversed ? -1 : 1;
        const startV = mateValue(drag.eff);
        if (mate.type === 'revolute' || mate.type === 'screw') setDofDriven(as, mate, 'rz', Math.round(startV + sign * dx * 0.6));
        else if (mate.type === 'slider') setDofDriven(as, mate, 'tz', Math.round((startV + sign * dx * vp.worldPerPixel()) * 100) / 100);
        else dragMultiDof(as, drag, mate, inst, dx, dy, sign, e.shiftKey);
      } else {
        const q = vp.camera.quaternion;
        const wpp = vp.worldPerPixel();
        const right = new THREE.Vector3(1, 0, 0).applyQuaternion(q), up = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
        const d = right.multiplyScalar(dx * wpp).add(up.multiplyScalar(-dy * wpp));
        inst.placement = { ...inst.placement, t: drag.start.t.map((v, k) => Math.round((v + d.getComponent(k)) * 1000) / 1000) };
      }
      app.emit('results', as.id);
    },
    up(e, moved) {
      const d = drag; drag = null;
      if (!d) return;
      if (!d.moved || !moved) { onPick(e, d.hit); return; }
      if (activeMateDialog()) return;
      if (!d.snapshot) return;
      // commit the drag as one undoable step
      const after = JSON.stringify(app.doc);
      app.doc = JSON.parse(d.snapshot);
      commit(() => { app.doc = JSON.parse(after); }, { regen: false });
    },
  };
}

// Drag a part held by a mate with several free motions: the part follows the mouse as far as the mate lets it.
// Plain drag moves it (planar: in the plane, pin slot: along the slot, cylindrical: along the axis, parallel: in the
// view), Shift+drag turns it about the connector axis; a ball mate always turns, like a trackball about its centre.
function dragMultiDof(as, drag, mate, inst, dx, dy, sign, shift) {
  const start = drag.eff;              // the mate as it was when the drag began
  const dofs = mateDofs(mate);
  const hasMove = dofs.some((d) => d[1] === 'd');
  if (mate.type !== 'ball' && (shift || !hasMove)) {
    const a0 = dofValue(start, 'rz');
    setDofDriven(as, mate, 'rz', Math.round((a0 + sign * dx * 0.6) * 10) / 10);
    return;
  }
  const mats = drag.mats;
  const na = nodeOf(mate.a.inst), nb = nodeOf(mate.b.inst);
  const A0 = mats.get(na), B0 = mats.get(nb);
  if (!A0 || !B0) return;
  const q = vp.camera.quaternion;
  const right = new THREE.Vector3(1, 0, 0).applyQuaternion(q), up = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
  let W;   // where the dragged instance should go (world)
  const W0 = drag.mate.reversed ? A0 : B0;
  if (mate.type === 'ball') {
    const c = new THREE.Vector3().setFromMatrixPosition(A0.clone().multiply(connectorWorkMatrix(as, mate.a)));
    const axis = up.clone().multiplyScalar(dx).add(right.clone().multiplyScalar(dy));
    const ang = Math.hypot(dx, dy) * 0.6 * RAD;
    if (axis.lengthSq() < 1e-12) return;
    const R = new THREE.Matrix4().makeRotationAxis(axis.normalize(), ang);
    W = new THREE.Matrix4().makeTranslation(c.x, c.y, c.z).multiply(R).multiply(new THREE.Matrix4().makeTranslation(-c.x, -c.y, -c.z)).multiply(W0);
  } else {
    const wpp = vp.worldPerPixel();
    const d = right.multiplyScalar(dx * wpp).add(up.multiplyScalar(-dy * wpp));
    W = new THREE.Matrix4().makeTranslation(d.x, d.y, d.z).multiply(W0);
  }
  // the mate's transform that puts the dragged instance at W, then its free motion
  const ca = connectorWorkMatrix(as, mate.a), cb = connectorWorkMatrix(as, mate.b);
  const M = drag.mate.reversed
    ? ca.clone().invert().multiply(W.clone().invert()).multiply(B0).multiply(cb)
    : ca.clone().invert().multiply(A0.clone().invert()).multiply(W).multiply(cb);
  const F = quarterTurns(mate).invert().multiply(M).multiply(flipMatrix(mate).invert());
  if (mate.type === 'ball') {
    const e = new THREE.Euler().setFromRotationMatrix(F, 'ZYX');
    const r = (x) => Math.round(x / RAD * 10) / 10;
    setDofDriven(as, mate, 'rx', r(e.x)); setDofDriven(as, mate, 'ry', r(e.y)); setDofDriven(as, mate, 'rz', r(e.z));
    return;
  }
  const p = new THREE.Vector3().setFromMatrixPosition(F);
  const r2 = (x) => Math.round(x * 100) / 100;
  for (const [k, kind] of dofs) {
    if (kind !== 'd') continue;
    setDofDriven(as, mate, k, r2(k === 'tx' ? p.x : k === 'ty' ? p.y : p.z));
  }
}

// Write every instance's solved pose into its placement (before removing mates, so nothing jumps)
export function bakePlacements(as) {
  const { mats } = solveAssembly(as);
  for (const i of as.instances) i.placement = matrixToPlacement(mats.get(i.id));
}
