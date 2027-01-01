// Assembly helpers on whole parts: duplicate, linear and circular patterns, exploded view.
//
// A pattern is { id, name, type: 'linear' | 'circular', seed (instance id), axis: { o, z } (in the seed's frame),
// count, step (mm or deg), label, skip: [positions left out] }. Its copies are ordinary instances (inst.pattern = id,
// inst.nth), each held to the seed by a fastened mate (mate.pattern = id), so they follow it and need nothing
// special anywhere else, the engine included. Twin of pattern_mates in engine/agent.py.
import * as THREE from 'three';
import { app, commit, tabById } from './state.js';
import { clone, el, parseAngle, parseLength, toast, uid } from './util.js';
import { icons } from './icons.js';
import { bakePlacements, connectorFromHit, connectorMatrix, matrixToPlacement, nodeOf, setAsmDialog, solveAssembly } from './assembly.js';
import { vp } from './viewport.js';

const V = (a) => new THREE.Vector3(...a);
const bboxOf = (inst) => {
  const ps = (app.results[inst.studio]?.parts || []).filter((p) => inst.whole || p.id === inst.part);
  const b = new THREE.Box3();
  for (const p of ps) {
    if (p.bbox) b.union(new THREE.Box3(V(p.bbox.slice(0, 3)), V(p.bbox.slice(3))));
    else if (p.verts) b.union(new THREE.Box3().setFromArray(p.verts));         // the mock engine sends no bbox
  }
  return b;
};
function copyName(as, name) {
  const base = name.replace(/ <\d+>$/, ''), used = new Set(as.instances.map((i) => i.name));
  let n = 2;
  while (used.has(`${base} <${n}>`)) n++;
  return `${base} <${n}>`;
}
function copyOf(as, seed, extra) {
  const c = { ...clone(seed), id: uid('I'), name: copyName(as, seed.name), ...extra };
  delete c.fixed;
  if (!extra?.pattern) { delete c.pattern; delete c.nth; }
  return c;
}

/** a free copy of an instance, beside it */
export function duplicateInstance(as, instId) {
  commit(() => {
    const a = tabById(as.id), seed = a.instances.find((i) => i.id === instId), M = solveAssembly(a).mats.get(instId);
    const b = bboxOf(seed).applyMatrix4(M), pl = matrixToPlacement(M);
    pl.t[0] += (b.isEmpty() ? 20 : b.max.x - b.min.x) + 10;
    const c = copyOf(a, seed, { placement: pl });
    a.instances.push(c);
    app.selection = [{ kind: 'instance', inst: c.id, key: 'I|' + c.id, label: c.name }];
  }, { regen: false });
  app.emit('selection');
}

// the seed's motion to the nth copy, in the seed's frame
function stepMatrix(p, n) {
  const o = V(p.axis.o), z = V(p.axis.z).normalize(), T = (v, s = 1) => new THREE.Matrix4().makeTranslation(v.x * s, v.y * s, v.z * s);
  return p.type === 'linear' ? T(z, p.step * n) : T(o).multiply(new THREE.Matrix4().makeRotationAxis(z, p.step * n * Math.PI / 180)).multiply(T(o, -1));
}
/** make an assembly's instances and mates match a pattern (new, changed, or after count / spacing edits) */
export function applyPattern(as, p) {
  const seed = as.instances.find((i) => i.id === p.seed);
  as.patterns ||= [];
  const at = as.patterns.findIndex((x) => x.id === p.id);
  if (at >= 0) as.patterns[at] = p; else as.patterns.push(p);
  const old = new Map(as.instances.filter((i) => i.pattern === p.id).map((i) => [i.nth, i]));
  const S = solveAssembly(as).mats.get(p.seed);
  const keep = new Set();
  as.mates = (as.mates || []).filter((m) => m.pattern !== p.id);
  for (let n = 1; n < p.count; n++) {
    if (p.skip?.includes(n)) continue;
    const M = stepMatrix(p, n), e = M.elements;
    let c = old.get(n);
    if (!c) as.instances.push(c = copyOf(as, seed, { pattern: p.id, nth: n }));
    c.placement = matrixToPlacement(S.clone().multiply(M));
    keep.add(c.id);
    as.mates.push({ id: uid('M'), type: 'fastened', name: `${p.name} ${n + 1}`, pattern: p.id, value: 0, flip: true,
      a: { inst: p.seed, o: [e[12], e[13], e[14]], x: [e[0], e[1], e[2]], z: [e[8], e[9], e[10]], label: 'Pattern' },
      b: { inst: c.id, o: [0, 0, 0], x: [1, 0, 0], z: [0, 0, 1], label: 'Pattern' } });
  }
  removeInstances(as, as.instances.filter((i) => i.pattern === p.id && !keep.has(i.id)).map((i) => i.id), true);
}
/** delete instances with their mates; a pattern whose seed goes lets its copies go free, a deleted copy stays out */
export function removeInstances(as, ids, rebuilding = false) {
  if (!ids.length) return;
  if (!rebuilding) {
    bakePlacements(as);
    for (const p of as.patterns || []) {
      const gone = as.instances.filter((i) => i.pattern === p.id && ids.includes(i.id)).map((i) => i.nth);
      if (gone.length) p.skip = [...new Set([...(p.skip || []), ...gone])];
      if (ids.includes(p.seed)) dissolve(as, p.id);
    }
    if (as.patterns) as.patterns = as.patterns.filter((p) => !ids.includes(p.seed));
  }
  as.instances = as.instances.filter((i) => !ids.includes(i.id));
  as.mates = (as.mates || []).filter((m) => !ids.includes(nodeOf(m.a?.inst)) && !ids.includes(nodeOf(m.b?.inst)));
}
function dissolve(as, id) {
  for (const i of as.instances) if (i.pattern === id) { delete i.pattern; delete i.nth; }
  as.mates = (as.mates || []).filter((m) => m.pattern !== id);
}
export function deletePattern(as, id) {
  commit(() => {
    const a = tabById(as.id);
    removeInstances(a, a.instances.filter((i) => i.pattern === id).map((i) => i.id));
    a.patterns = (a.patterns || []).filter((p) => p.id !== id);
  }, { regen: false });
}

// ------------------------------------------------------------ pattern dialog
class PatternDialog {
  constructor(as, p, isNew) { this.as = as; this.p = p; this.isNew = isNew; this.m = {}; }   // m: the picked axis is drawn like a connector

  open() {
    setAsmDialog(this);
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    host.append(el('div', { class: 'fdialog' },
      el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: this.p.type === 'linear' ? icons.pattern : icons.circularPattern }), el('div', { class: 'fd-title' }, this.p.name),
        el('button', { class: 'fd-btn ok', html: icons.check, title: 'Accept (Enter)', onclick: () => this.ok() }),
        el('button', { class: 'fd-btn cancel', html: icons.x, title: 'Cancel (Esc)', onclick: () => this.cancel() })),
      this.body = el('div', { class: 'fd-body' })));
    app.miniDialog = { ok: () => this.ok(), cancel: () => this.cancel() };
    app.emit('dialog', this);
    this.render();
    this.preview();
  }

  setAxis(M, label) {      // a world frame: kept in the seed's own coordinates, so the pattern moves with it
    const S = solveAssembly(this.as).mats.get(this.p.seed), L = S.clone().invert().multiply(M);
    this.p.axis = { o: new THREE.Vector3().setFromMatrixPosition(L).toArray(), z: new THREE.Vector3().setFromMatrixColumn(L, 2).toArray() };
    this.p.label = label;
  }

  setType(k) {
    if (this.p.type === k) return;
    Object.assign(this.p, { type: k, axis: null, label: null, count: k === 'linear' ? 3 : 6, step: k === 'linear' ? this.spacing() : 60 });
    if (this.isNew) this.p.name = `${k === 'linear' ? 'Linear' : 'Circular'} pattern ${this.p.name.split(' ').pop()}`;
    if (k === 'linear') this.world(0);
    this.open();
  }
  spacing() { const b = bboxOf(this.as.instances.find((i) => i.id === this.p.seed)); return b.isEmpty() ? 20 : Math.round((b.max.x - b.min.x) + 5); }
  world(i) {
    const z = [0, 0, 0]; z[i] = 1;
    this.setAxis(connectorMatrix({ o: [0, 0, 0], z }), 'XYZ'[i] + ' axis');
  }

  render() {
    const b = this.body, p = this.p, lin = p.type === 'linear', seed = this.as.instances.find((i) => i.id === p.seed);
    b.innerHTML = '';
    b.append(el('div', { class: 'seg' }, [['linear', 'Linear'], ['circular', 'Circular']].map(([k, t]) => el('button', { class: p.type === k ? 'on' : '', onclick: () => this.setType(k) }, t))),
      el('div', { class: 'selbox-label' }, `Copies of ${seed?.name}`),
      el('div', { class: 'selbox active' }, p.label ? el('div', { class: 'item' }, p.label) : el('div', { class: 'ph' }, lin ? 'Pick an edge or face for the direction…' : 'Pick a round edge or face for the axis…')),
      el('div', { class: 'field' }, el('label', {}, 'Or along'), el('div', { class: 'grow seg' }, [0, 1, 2].map((i) =>
        el('button', { class: p.label === 'XYZ'[i] + ' axis' ? 'on' : '', onclick: () => { this.world(i); this.render(); this.preview(); } }, 'XYZ'[i])))));
    const num = (label, val, set) => {
      const inp = el('input', { type: 'text', value: val });
      const apply = () => { if (set(inp.value) !== false) this.preview(); };
      inp.addEventListener('change', apply);
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.stopPropagation(); } });
      return el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp));
    };
    b.append(num('Total count', p.count, (t) => { const n = parseInt(t, 10); if (!(n >= 2 && n <= 200)) { toast('Give a count from 2 to 200'); return false; } const full = !lin && Math.abs(p.step * p.count - 360) < 1e-6; p.count = n; if (full) { p.step = 360 / n; this.render(); } return true; }),
      num(lin ? 'Spacing' : 'Angle between', `${+(+p.step).toFixed(4)} ${lin ? 'mm' : 'deg'}`, (t) => { const v = lin ? parseLength(t) : parseAngle(t); if (!Number.isFinite(v) || !v) return false; p.step = v; return true; }),
      el('div', { class: 'field' }, el('button', { class: 'btn', onclick: () => { p.step = -p.step; this.render(); this.preview(); } }, 'Other direction'),
        lin ? null : el('button', { class: 'btn', onclick: () => { p.step = 360 / p.count; this.render(); this.preview(); } }, 'Full circle')),
      el('div', { class: 'fd-note' }, 'The copies are held to the first part and move with it.'));
  }

  acceptPick(hit) {
    const c = connectorFromHit(hit);
    if (!c) return false;
    const M = solveAssembly(this.as).mats.get(c.inst);
    if (M) { this.setAxis(M.clone().multiply(connectorMatrix(c)), c.label); this.render(); this.preview(); }
    return true;
  }

  preview() {
    app.asmPreview = null;
    if (this.p.axis) {
      const a = { ...this.as, instances: clone(this.as.instances), mates: clone(this.as.mates || []), patterns: clone(this.as.patterns || []) };
      applyPattern(a, clone(this.p));
      app.asmPreview = a;
    }
    app.emit('results', this.as.id);
  }
  ok() {
    if (!this.p.axis) { toast(this.p.type === 'linear' ? 'Pick a direction' : 'Pick the axis to go round'); return; }
    this.close();
    commit(() => applyPattern(tabById(this.as.id), this.p), { regen: false });
  }
  cancel() { this.close(); app.emit('results', this.as.id); }
  close() {
    setAsmDialog(null);
    app.asmPreview = null;
    app.miniDialog = null;
    document.getElementById('dialogHost').innerHTML = '';
    vp.clearGroup(vp.overlay);
    app.emit('dialog', null);
  }
}
export function startPattern(as, seed, edit, type = 'linear') {
  if (edit) { new PatternDialog(as, clone(edit), false).open(); return; }
  if (!seed) { toast('Select the part to repeat first'); return; }
  const n = (as.patterns || []).length + 1;
  const d = new PatternDialog(as, { id: uid('P'), name: `${type === 'linear' ? 'Linear' : 'Circular'} pattern ${n}`, type, seed, axis: null, count: type === 'linear' ? 3 : 6, step: 60 }, true);
  if (type === 'linear') { d.p.step = d.spacing(); d.world(0); }
  d.open();
}

// ------------------------------------------------------------ exploded view
/** where every part is drawn with the assembly pulled apart by k (0 = together): along the axis of the mate that holds
 *  it, away from the part it is mated to, each on top of what its own carrier moved */
export function explodedMats(as, k) {
  const { mats, driven } = solveAssembly(as);
  const live = as.instances.filter((i) => !i.suppressed), box = new Map(live.map((i) => [i.id, bboxOf(i).applyMatrix4(mats.get(i.id))]));
  const whole = new THREE.Box3();
  for (const b of box.values()) whole.union(b);
  const mid = whole.getCenter(new THREE.Vector3()), size = whole.isEmpty() ? 0 : whole.getSize(new THREE.Vector3()).length();
  const shift = new Map();
  const of = (id, depth = 0) => {
    if (shift.has(id)) return shift.get(id);
    const m = driven.get(id), b = box.get(id), out = new THREE.Vector3();
    shift.set(id, out);
    if (!b || b.isEmpty() || depth > 500) return out;
    const c = b.getCenter(new THREE.Vector3());
    if (!m) { if (as.instances.some((i) => i.fixed) ? !as.instances.find((i) => i.id === id).fixed : id !== as.instances[0].id) out.copy(c).sub(mid).normalize().multiplyScalar(k * size * 0.4); return out; }
    const carrier = nodeOf(m.reversed ? m.b.inst : m.a.inst);
    out.copy(of(carrier, depth + 1));
    if (m.pattern) return out;                                   // copies stay in step with the part they repeat
    const M = (mats.get(m.a.inst) || mats.get(nodeOf(m.a.inst))).clone().multiply(connectorMatrix(m.a));
    const z = new THREE.Vector3().setFromMatrixColumn(M, 2).normalize(), pc = box.get(carrier)?.getCenter(new THREE.Vector3()) || mid;
    if (c.clone().sub(pc).dot(z) < 0) z.negate();
    const s = b.getSize(new THREE.Vector3());
    return out.addScaledVector(z, k * (Math.abs(s.x * z.x) + Math.abs(s.y * z.y) + Math.abs(s.z * z.z) + size * 0.25));
  };
  const res = new Map();
  for (const [id, M] of mats) { const v = of(nodeOf(id)); res.set(id, new THREE.Matrix4().makeTranslation(v.x, v.y, v.z).multiply(M)); }
  return res;
}
let exploded = null;        // while the panel is open: {id, k, set(k), close()}
export const explodeNow = () => (exploded ? Math.round(exploded.k * 100) : null);
/** pull an assembly apart by k (0 puts it back together), with its panel open for the user */
export function setExplode(as, k) {
  if (exploded?.id !== as.id) { if (k > 0) startExplode(as, k); } else if (k > 0) exploded.set(k); else exploded.close();
}
/** the parts were drawn again (one finished building, the document changed): keep them apart */
export function keepExploded(as) { if (exploded?.id === as.id) vp.moveAssembly(explodedMats(as, exploded.k)); }

export function startExplode(as, k0 = 0.6) {
  if (as.instances.length < 2) { toast('Insert at least two parts first'); return; }
  app.miniDialog?.cancel?.();
  const host = document.getElementById('dialogHost'), pct = el('span', { class: 'motion-val' }, '60%');
  const show = (k) => { exploded.k = k; pct.textContent = Math.round(k * 100) + '%'; vp.moveAssembly(explodedMats(as, k)); };
  const rng = el('input', { type: 'range', class: 'motion-range', min: 0, max: 150, value: k0 * 100, oninput: (e) => show(+e.target.value / 100) });
  const close = () => { exploded = null; app.miniDialog = null; host.innerHTML = ''; app.emit('dialog', null); app.emit('results', as.id); };
  exploded = { id: as.id, k: k0, close, set: (k) => { rng.value = k * 100; show(k); } };
  host.innerHTML = '';
  host.append(el('div', { class: 'fdialog explode-dialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.explode }), el('div', { class: 'fd-title' }, 'Exploded view'),
      el('button', { class: 'fd-btn cancel', html: icons.x, title: 'Close (Esc)', onclick: close })),
    el('div', { class: 'fd-body' }, el('div', { class: 'field' }, el('label', {}, 'Apart'), el('div', { class: 'grow motion-try' }, rng, pct)),
      el('div', { class: 'fd-note' }, 'Parts move apart along the mates that hold them. Only the picture changes; closing puts everything back.'))));
  app.miniDialog = { ok: close, cancel: close, viewOnly: true };
  app.emit('dialog', app.miniDialog);
  show(k0);
  vp.fit?.();
}
