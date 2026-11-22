// Assemblies: mate connectors, mates (fastened / revolute / slider), solving, instance dragging.
import * as THREE from 'three';
import { activeTab, app, commit, tabById } from './state.js';
import { el, ico, parseLength, toast, uid } from './util.js';
import { icons } from './icons.js';
import { placementMatrix, vp } from './viewport.js';

export const MATE_TYPES = {
  fastened: { label: 'Fastened', icon: 'mate', dof: null },
  revolute: { label: 'Revolute', icon: 'revoluteMate', dof: 'angle' },
  slider: { label: 'Slider', icon: 'sliderMate', dof: 'distance' },
};

// ------------------------------------------------------------ math
const V = (a) => new THREE.Vector3(...a);

export function connectorMatrix(c) {
  const z = V(c.z).normalize();
  let x = c.x ? V(c.x) : (Math.abs(z.x) < 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0));
  x.sub(z.clone().multiplyScalar(x.dot(z))).normalize();
  const y = z.clone().cross(x);
  const m = new THREE.Matrix4().makeBasis(x, y, z);
  m.setPosition(V(c.o));
  return m;
}

function mateTransform(mate) {
  const m = new THREE.Matrix4();
  const ang = ((mate.type === 'revolute' ? mate.value || 0 : 0) + 90 * (mate.rot || 0)) * Math.PI / 180;
  m.makeRotationZ(ang);
  if (mate.type === 'slider') m.multiply(new THREE.Matrix4().makeTranslation(0, 0, mate.value || 0));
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
  const mates = [...(as.mates || []).filter((m) => !m.suppressed), ...(extraMate ? [extraMate] : [])]
    .filter((m) => m.a?.inst && m.b?.inst && insts.some((i) => i.id === m.a.inst) && insts.some((i) => i.id === m.b.inst));
  const fixed = insts.filter((i) => i.fixed);
  const roots = fixed.length ? fixed : insts.slice(0, 1);
  for (const r of roots) mats.set(r.id, placementMatrix(r.placement));
  let progress = true;
  while (progress) {
    progress = false;
    for (const m of mates) {
      const A = mats.get(m.a.inst), B = mats.get(m.b.inst);
      if (A && !B) {
        mats.set(m.b.inst, A.clone().multiply(connectorMatrix(m.a)).multiply(mateTransform(m)).multiply(connectorMatrix(m.b).invert()));
        driven.set(m.b.inst, m); progress = true;
      } else if (B && !A) {
        const T = connectorMatrix(m.a).multiply(mateTransform(m)).multiply(connectorMatrix(m.b).invert());
        mats.set(m.a.inst, B.clone().multiply(T.invert()));
        driven.set(m.a.inst, { ...m, reversed: true }); progress = true;
      }
    }
    if (!progress) {
      // a mated group with no fixed member: anchor its first instance at its own placement
      const loose = insts.find((i) => !mats.has(i.id) && mates.some((m) => m.a.inst === i.id || m.b.inst === i.id));
      if (loose) { mats.set(loose.id, placementMatrix(loose.placement)); progress = true; }
    }
  }
  for (const i of insts) if (!mats.has(i.id)) mats.set(i.id, placementMatrix(i.placement));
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
      const inst = c && this.as.instances.find((i) => i.id === c.inst);
      const box = el('div', { class: 'selbox' + (this.field === key ? ' active' : '') },
        c ? el('div', { class: 'item' }, `${c.label} of ${inst?.name || '?'}`,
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
      b.append(el('div', { class: 'fd-note' }, 'Tip: drag the moving part in the graphics area to rotate or slide it.'));
    }
  }

  acceptPick(hit) {
    const c = connectorFromHit(hit);
    if (!c || !this.field) return false;
    const other = this.m[this.field === 'a' ? 'b' : 'a'];
    if (other && other.inst === c.inst) { toast('Pick a connector on a different instance'); return true; }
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
      const inst = as.instances.find((i) => i.id === drag.hit.data.inst);
      if (!inst) return;
      if (!drag.moved) {
        drag.moved = true;
        drag.snapshot = JSON.stringify(app.doc);
        const { driven } = solveAssembly(as);
        drag.mate = driven.get(inst.id);
        drag.start = JSON.parse(JSON.stringify(drag.mate ? as.mates.find((m) => m.id === drag.mate.id) : inst.placement));
        if (inst.fixed && !drag.mate) { toast('This instance is fixed'); drag.hit = null; return; }
        if (drag.mate?.type === 'fastened') { toast('Fastened instances move with what they are mated to'); drag.hit = null; return; }
      }
      if (drag.mate) {
        const mate = as.mates.find((m) => m.id === drag.mate.id);
        const sign = drag.mate.reversed ? -1 : 1;
        if (mate.type === 'revolute') mate.value = Math.round((drag.start.value || 0) + sign * dx * 0.6);
        if (mate.type === 'slider') mate.value = Math.round(((drag.start.value || 0) + sign * dx * vp.worldPerPixel()) * 100) / 100;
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
