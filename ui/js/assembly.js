// Assemblies: mate connectors, mates (fastened / revolute / slider), solving, instance dragging.
import * as THREE from 'three';
import { activeTab, app, commit, partName, tabById } from './state.js';
import { el, ico, parseLength, toast, uid } from './util.js';
import { fieldValue, variablesBefore } from './mathx.js';
import { icons } from './icons.js';
import { placementMatrix, vp } from './viewport.js';

export const MATE_TYPES = {
  fastened: { label: 'Fastened', icon: 'mate', dof: null },
  revolute: { label: 'Revolute', icon: 'revoluteMate', dof: 'angle' },
  slider: { label: 'Slider', icon: 'sliderMate', dof: 'distance' },
};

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

function mateTransform(mate) {
  const m = new THREE.Matrix4();
  const val = mateValue(mate);
  const ang = ((mate.type === 'revolute' ? val : 0) + 90 * (mate.rot || 0)) * Math.PI / 180;
  m.makeRotationZ(ang);
  if (mate.type === 'slider') m.multiply(new THREE.Matrix4().makeTranslation(0, 0, val));
  if (!mate.flip) m.multiply(new THREE.Matrix4().makeRotationX(Math.PI)); // faces meet (Z axes opposed)
  return m;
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
export function solveAssembly(as, extraMate) {
  const mats = new Map(), driven = new Map();
  const insts = as.instances;
  const byId = new Map(insts.map((i) => [i.id, i]));
  // a connector on a part of a whole instance moves with that part's joints
  const cm = (c) => {
    const M = connectorMatrix(c);
    const pid = subPart(c.inst);
    if (!pid) return M;
    const inst = byId.get(nodeOf(c.inst));
    const L = inst && partLocal(tabById(inst.studio), pid, inst.joints);
    return L ? L.multiply(M) : M;
  };
  const mates = [...(as.mates || []).filter((m) => !m.suppressed), ...(extraMate ? [extraMate] : [])]
    .filter((m) => m.a?.inst && m.b?.inst && byId.has(nodeOf(m.a.inst)) && byId.has(nodeOf(m.b.inst)) && nodeOf(m.a.inst) !== nodeOf(m.b.inst));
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
    b.append(el('div', { class: 'seg' }, Object.entries(MATE_TYPES).map(([k, t]) =>
      el('button', { class: this.m.type === k ? 'on' : '', onclick: () => { this.m.type = k; if (this.isNew) this.m.name = t.label + ' ' + this.m.name.split(' ').pop(); this.open(); } }, t.label))));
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
    const dof = MATE_TYPES[this.m.type].dof;
    if (dof) {
      const unit = dof === 'angle' ? 'deg' : 'mm';
      const inp = el('input', { type: 'text', value: `${this.m.value || 0} ${unit}` });
      const apply = () => { const v = dof === 'angle' ? parseFloat(inp.value) : parseLength(inp.value); if (Number.isFinite(v)) { this.m.value = v; this.preview(); } };
      inp.addEventListener('change', apply);
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.stopPropagation(); } });
      b.append(el('div', { class: 'field' }, el('label', {}, dof === 'angle' ? 'Angle' : 'Distance'), el('div', { class: 'grow' }, inp)));
      // optional limits: dragging and animation stay inside them
      const lim = (k, label) => {
        const li = el('input', { type: 'text', placeholder: 'none', value: this.m[k] == null ? '' : `${this.m[k]} ${unit}` });
        const set = () => {
          const t = li.value.trim();
          if (!t) delete this.m[k];
          else { const v = dof === 'angle' ? parseFloat(t) : parseLength(t); if (Number.isFinite(v)) this.m[k] = v; }
          this.preview();
        };
        li.addEventListener('change', set);
        li.addEventListener('keydown', (e) => { if (e.key === 'Enter') { set(); e.stopPropagation(); } });
        return el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, li));
      };
      b.append(lim('min', 'Minimum'), lim('max', 'Maximum'));
      b.append(el('div', { class: 'fd-note' }, 'Tip: drag the moving part in the graphics area to rotate or slide it.'));
    }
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
  new MateDialog(as, { id: uid('M'), type, name: `${MATE_TYPES[type].label} ${n}`, a: null, b: null, value: 0 }, true).open();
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
        const { driven } = solveAssembly(as);
        drag.mate = driven.get(inst.id);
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
        const startV = mateValue(drag.start);
        if (mate.type === 'revolute') mate.value = clampRange(Math.round(startV + sign * dx * 0.6), mate.min, mate.max);
        if (mate.type === 'slider') mate.value = clampRange(Math.round((startV + sign * dx * vp.worldPerPixel()) * 100) / 100, mate.min, mate.max);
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

// Write every instance's solved pose into its placement (before removing mates, so nothing jumps)
export function bakePlacements(as) {
  const { mats } = solveAssembly(as);
  for (const i of as.instances) i.placement = matrixToPlacement(mats.get(i.id));
}
