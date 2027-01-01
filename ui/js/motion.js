// Part motion: joints in a Part Design / Library item (Joint dialog, Motion list) and the assembly Animate panel.
// The maths (joint poses, chains, whole instances) lives in assembly.js; nothing here reaches the engine.
import * as THREE from 'three';
import { app, commit, displayResult, partName, tabById } from './state.js';
import { clone, contextMenu, el, ico, parseAngle, parseLength, prompt, toast, uid } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { dofGet, dofKey, dofLabel, dofUnit, dofValue, drivingRelation, JOINT_TYPES, jointLimits, jointNum, jointValue, liveJoints, mateDofs, poseDrivers, solveAssembly, studioPoseMats } from './assembly.js';

const fmtV = (v, unit) => `${+(+v).toFixed(unit === 'deg' ? 1 : 2)} ${unit === 'deg' ? '°' : 'mm'}`;
const parseV = (txt, unit) => {
  const t = String(txt).trim();
  if (!t) return null;
  if (t.startsWith('=')) return t;                       // an expression over the Part Design's variables
  const v = unit === 'deg' ? parseAngle(t) : parseLength(t);
  return Number.isFinite(v) ? v : undefined;
};

// a mate connector-style axis from a pick on a part, in the Part Design's coordinates
export function axisFromHit(hit) {
  const d = hit?.data;
  if (!d || !d.part) return null;
  if (d.kind === 'edge' && d.curve === 'circle') return { o: d.center, z: d.axis, part: d.part, label: 'Circular edge' };
  if (d.kind === 'edge' && d.curve === 'line' && d.a && d.b) {
    const a = new THREE.Vector3(...d.a), b = new THREE.Vector3(...d.b);
    return { o: a.clone().add(b).multiplyScalar(0.5).toArray(), z: b.sub(a).normalize().toArray(), part: d.part, label: 'Straight edge' };
  }
  if (d.kind === 'face' && d.axis && d.axisPt) return { o: d.axisPt, z: d.axis, part: d.part, label: 'Cylinder axis' };
  if (d.kind === 'face' && d.c && d.n) return { o: d.c, z: d.n, part: d.part, label: d.planar ? 'Face normal' : 'Face' };
  return null;
}

function drawAxis(axis, M) {
  vp.clearGroup(vp.overlay);
  if (!axis) { vp.requestRender(); return; }
  const o = new THREE.Vector3(...axis.o), z = new THREE.Vector3(...axis.z).normalize();
  const L = vp.worldPerPixel() * 60;
  const pts = [o.clone().addScaledVector(z, -L * 0.6), o.clone().addScaledVector(z, L)];
  if (M) pts.forEach((p) => p.applyMatrix4(M));
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineDashedMaterial({ color: 0xf08c00, dashSize: L / 12, gapSize: L / 20, depthTest: false, transparent: true }));
  line.computeLineDistances();
  line.renderOrder = 30;
  const dir = pts[1].clone().sub(pts[0]).normalize();
  const arrow = new THREE.ArrowHelper(dir, pts[1].clone().addScaledVector(dir, -L * 0.25), L * 0.25, 0xf08c00, L * 0.12, L * 0.07);
  arrow.traverse((x) => { if (x.material) { x.material.depthTest = false; x.renderOrder = 31; } });
  vp.overlay.add(line, arrow);
  vp.requestRender();
}

// ------------------------------------------------------------ Joint dialog (Part Design / Library model)
let current = null;
export const activeJointDialog = () => current;

class JointDialog {
  constructor(st, joint, isNew) {
    this.st = st;
    this.j = joint;
    this.isNew = isNew;
    this.field = joint.axis ? (joint.parts?.length ? null : 'parts') : 'axis';
    this.pv = null;                     // value shown while previewing (slider), null = the joint's own value
  }

  unit() { return JOINT_TYPES[this.j.type].unit; }
  previewStudio() { return { ...this.st, joints: [...(this.st.joints || []).filter((x) => x.id !== this.j.id), this.j] }; }
  previewValues() { return this.pv == null ? null : { [this.j.id]: this.pv }; }

  open() {
    current?.cancel();
    app.miniDialog?.cancel?.();
    current = this;
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    this.root = el('div', { class: 'fdialog' },
      el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.joint }), el('div', { class: 'fd-title' }, this.j.name),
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
    const b = this.body, j = this.j, unit = this.unit();
    b.innerHTML = '';
    b.append(el('div', { class: 'seg' }, Object.entries(JOINT_TYPES).map(([k, t]) =>
      el('button', { class: j.type === k ? 'on' : '', onclick: () => {
        if (j.type === k) return;
        j.type = k;
        if (k === 'slider') { j.min = 0; j.max = 20; } else { j.min = -90; j.max = 90; }
        j.value = 0;
        if (this.isNew) j.name = `${t.label} ${j.name.split(' ').pop()}`;
        this.open();
      } }, t.label))));
    const res = displayResult(this.st.id);
    const pn = (pid) => partName(this.st, pid, res);
    const box = (key, label, items, ph) => {
      const bx = el('div', { class: 'selbox' + (this.field === key ? ' active' : '') },
        items.length ? items.map(([txt, onX]) => el('div', { class: 'item' }, txt,
          el('span', { class: 'x', html: icons.xs, onclick: (e) => { e.stopPropagation(); onX(); this.field = key; this.render(); this.preview(); } })))
          : el('div', { class: 'ph' }, ph));
      bx.addEventListener('mousedown', () => { this.field = key; this.render(); });
      return el('div', {}, el('div', { class: 'selbox-label' }, label), bx);
    };
    b.append(box('axis', j.type === 'slider' ? 'Slide direction' : 'Axis',
      j.axis ? [[`${j.axis.label} of ${pn(j.axis.part)}`, () => { j.axis = null; }]] : [],
      j.type === 'slider' ? 'Pick a straight edge or flat face…' : 'Pick a circular edge or round face…'));
    b.append(box('parts', 'Moving parts', (j.parts || []).map((pid) => [pn(pid), () => { j.parts = j.parts.filter((x) => x !== pid); }]),
      'Pick the parts that move (the rest stays still)…'));
    b.append(el('div', { class: 'field' },
      el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!j.flip, onchange: (e) => { j.flip = e.target.checked; if (j.axis) j.axis = { ...j.axis, z: j.axis.z.map((v) => -v) }; this.preview(); } }), 'Flip direction')));
    const num = (k, label) => {
      const inp = el('input', { type: 'text', placeholder: k === 'value' ? '0' : 'none', value: j[k] == null || j[k] === '' ? '' : typeof j[k] === 'string' ? j[k] : fmtV(j[k], unit) });
      const set = () => {
        const v = parseV(inp.value, unit);
        if (v === undefined) { toast('Not a number'); return; }
        if (v == null) delete j[k]; else j[k] = v;
        this.pv = null;
        this.render();
        this.preview();
      };
      inp.addEventListener('change', set);
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { set(); e.stopPropagation(); } });
      return el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp));
    };
    b.append(num('min', 'Minimum'), num('max', 'Maximum'), num('value', 'Home value'));
    const { min, max } = jointLimits(j, this.st);
    if (min != null && max != null && max > min) {
      const cur = this.pv ?? jointValue(j, this.st);
      const read = el('span', { class: 'motion-val' }, fmtV(cur, unit));
      const rng = el('input', { type: 'range', min, max, step: unit === 'deg' ? 0.5 : 0.05, value: cur, class: 'motion-range' });
      rng.addEventListener('input', () => { swingNow?.stop(); this.pv = +rng.value; read.textContent = fmtV(this.pv, unit); this.fastPreview(); });
      const play = swingButton(min, max, (v) => { this.pv = v; rng.value = v; read.textContent = fmtV(v, unit); this.fastPreview(); });
      b.append(el('div', { class: 'field' }, el('label', {}, 'Try it'), el('div', { class: 'grow motion-try' }, play, rng, read)));
    }
    b.append(el('div', { class: 'fd-note' }, 'Joints only move parts on screen; features keep using the pose as modelled. ' +
      'Inserted as a whole Part Design, the parts keep this motion in assemblies.'));
  }

  acceptPick(hit) {
    if (!this.field) this.field = this.j.axis ? 'parts' : 'axis';
    if (this.field === 'axis') {
      const ax = axisFromHit(hit);
      if (!ax) { toast(this.j.type === 'slider' ? 'Pick a straight edge or a face' : 'Pick a circular edge or a round face'); return true; }
      if (this.j.flip) ax.z = ax.z.map((v) => -v);
      this.j.axis = ax;
      this.field = 'parts';
    } else {
      const pid = hit?.data?.part;
      if (!pid) return true;
      const ps = this.j.parts || [];
      this.j.parts = ps.includes(pid) ? ps.filter((x) => x !== pid) : [...ps, pid];
    }
    this.render();
    this.preview();
    return true;
  }

  preview() { app.emit('results', this.st.id); drawAxis(this.j.axis, this.axisMatrix()); }
  fastPreview() {
    vp.moveParts(studioPoseMats(this.previewStudio(), displayResult(this.st.id)?.parts, this.previewValues()));
    drawAxis(this.j.axis, this.axisMatrix());
  }
  // the axis rides on its own part when another joint moves that part
  axisMatrix() {
    const ax = this.j.axis;
    if (!ax) return null;
    return studioPoseMats(this.previewStudio(), [{ id: ax.part }], this.previewValues()).get(ax.part) || null;
  }

  ok() {
    const j = this.j;
    if (!j.axis) { toast('Pick an axis for the joint'); return; }
    if (!(j.parts || []).length) { toast('Pick the parts that move'); return; }
    if (j.parts.includes(j.axis.part) && j.parts.length === (displayResult(this.st.id)?.parts || []).length) {
      toast('At least one part has to stay still'); return;
    }
    const out = clone(j);
    this.close();
    commit(() => {
      const s = tabById(this.st.id);
      s.joints ||= [];
      const i = s.joints.findIndex((x) => x.id === out.id);
      if (i >= 0) s.joints[i] = out; else s.joints.push(out);
    }, { regen: false });
  }

  cancel() { this.close(); app.emit('results', this.st.id); }

  close() {
    current = null;
    app.miniDialog = null;
    document.getElementById('dialogHost').innerHTML = '';
    vp.clearGroup(vp.overlay);
    vp.requestRender();
    app.emit('dialog', null);
  }
}

export function startJoint(st, edit) {
  if (edit) { new JointDialog(st, clone(edit), false).open(); return; }
  const parts = displayResult(st.id)?.parts || [];
  if (parts.length < 2) { toast('A joint moves some parts of a Part Design against the others: make at least two parts first', 4000); return; }
  const n = (st.joints || []).length + 1;
  // parts picked before starting become the moving parts
  const pre = app.selection.filter((s) => s.kind === 'part').map((s) => s.part);
  new JointDialog(st, { id: uid('J'), type: 'revolute', name: `Revolute ${n}`, axis: null, parts: pre, min: -90, max: 90, value: 0 }, true).open();
}

// ------------------------------------------------------------ play one joint: start -> end -> start, until stopped
// One swing at a time. It stops by itself when its button leaves the page (panel redrawn, tab changed).
let swingNow = null;
function swingButton(min, max, onValue, onStop) {
  const btn = el('button', { class: 'icon-btn motion-play', title: 'Animate: move from start to end and back (click again to stop)', html: icons.animate });
  const stop = () => {
    if (swingNow?.btn !== btn) return;
    cancelAnimationFrame(swingNow.raf);
    swingNow = null;
    btn.innerHTML = icons.animate;
    btn.classList.remove('on');
    onStop?.();
  };
  const go = () => {
    swingNow?.stop();
    const dur = 1.6;                                   // seconds one way
    let t0 = 0;
    const tick = (now) => {
      if (!btn.isConnected) { stop(); return; }
      if (!t0) t0 = now;
      const p = ((now - t0) / 1000 / dur) % 2;
      const k = p <= 1 ? p : 2 - p;
      const e = 0.5 - 0.5 * Math.cos(Math.PI * k);     // ease in and out at both ends
      onValue(min + (max - min) * e);
      swingNow.raf = requestAnimationFrame(tick);
    };
    swingNow = { btn, stop, raf: requestAnimationFrame(tick) };
    btn.innerHTML = icons.pause;
    btn.classList.add('on');
  };
  btn.addEventListener('click', (e) => { e.stopPropagation(); if (swingNow?.btn === btn) stop(); else go(); });
  btn.addEventListener('dblclick', (e) => e.stopPropagation());
  return btn;
}

// ------------------------------------------------------------ Motion list in the left panel
export function motionSection(st) {
  const joints = st.joints || [];
  const sec = el('div', { class: 'parts-section motion-section' },
    el('div', { class: 'panel-head' }, el('span', {}, 'Motion', el('span', { class: 'count' }, `(${joints.length})`)),
      el('button', { class: 'icon-btn', title: 'Add a joint', html: icons.plus || '+', onclick: () => startJoint(st) })));
  const list = el('div', { class: 'parts-list' });
  for (const j of joints) {
    const unit = JOINT_TYPES[j.type]?.unit || 'deg';
    const { min, max } = jointLimits(j, st);
    const v = jointValue(j, st);
    const read = el('span', { class: 'lib-sub' }, fmtV(v, unit));
    const row = el('div', { class: 'row' + (j.suppressed ? ' suppressed' : ''), title: `${JOINT_TYPES[j.type]?.label} joint` +
      (min != null || max != null ? `, ${min ?? '−∞'} … ${max ?? '∞'} ${unit === 'deg' ? '°' : 'mm'}` : '') + '. Drag the slider to try it.' },
      ico(JOINT_TYPES[j.type]?.icon || 'joint'), el('span', { class: 'name' }, j.name), read);
    if (min != null && max != null && max > min && !j.suppressed) {
      const rng = el('input', { type: 'range', class: 'motion-range mini', min, max, step: unit === 'deg' ? 0.5 : 0.05, value: v,
        onclick: (e) => e.stopPropagation(), onpointerdown: (e) => e.stopPropagation() });
      const show = (val) => {
        read.textContent = fmtV(val, unit);
        vp.moveParts(studioPoseMats({ ...st, joints: joints.map((x) => (x.id === j.id ? { ...x, value: val } : x)) }, displayResult(st.id)?.parts));
      };
      rng.addEventListener('input', () => { swingNow?.stop(); show(+rng.value); });
      // play: back and forth through the whole range, then back to the joint's own value when stopped
      row.append(swingButton(min, max, (val) => { rng.value = val; show(val); }, () => { rng.value = v; show(v); }));
      // letting go keeps the slider's value as the joint's home value (one undo step)
      rng.addEventListener('change', () => commit(() => { tabById(st.id).joints.find((x) => x.id === j.id).value = +rng.value; }, { regen: false }));
      row.append(rng);
    }
    row.addEventListener('dblclick', () => startJoint(st, j));
    row.addEventListener('contextmenu', (e) => { e.preventDefault(); jointMenu(e, st, j); });
    list.append(row);
  }
  if (!joints.length) list.append(el('div', { class: 'empty-hint' }, 'Let parts turn or slide: Joint in the toolbar'));
  sec.append(list);
  return sec;
}

function jointMenu(e, st, j) {
  const edit = (fn) => commit(() => fn(tabById(st.id).joints.find((x) => x.id === j.id)), { regen: false });
  contextMenu(e.clientX, e.clientY, [
    { header: j.name },
    { label: 'Edit…', icon: 'edit', action: () => startJoint(st, j) },
    { label: 'Rename', icon: 'rename', action: async () => { const n = await prompt('Rename joint', j.name); if (n) edit((x) => { x.name = n; }); } },
    { label: 'Back to home (0)', icon: 'rollhere', action: () => edit((x) => { x.value = 0; }) },
    { label: j.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => edit((x) => { x.suppressed = !j.suppressed; }) },
    '-',
    { label: 'Delete', icon: 'trash', action: () => commit(() => { const s = tabById(st.id); s.joints = s.joints.filter((x) => x.id !== j.id); }, { regen: false }) },
  ]);
}

// ------------------------------------------------------------ Animate panel (assemblies)
// Every revolute / slider mate and every joint of a whole instance can be driven. Playing changes values in
// memory only and moves the drawn parts; closing puts everything back, "Keep this pose" saves it as one undo step.
let anim = null;
export const animating = () => !!anim;
/** the open Animate panel, for an AI agent: its state with play / seek / setup / close */
export const motionNow = () => anim && { ...anim, ...anim.state() };

function drivers(as) {
  const out = [];
  // every free motion of every mate (a motion a gear / rack relation drives follows its driver instead)
  for (const m of as.mates || []) {
    if (m.suppressed) continue;
    for (const [k] of mateDofs(m)) {
      if (drivingRelation(as, m.id, k)) continue;
      const d = dofGet(m, k), unit = dofUnit(m, k);
      const lim = d.min != null && d.min !== '' && d.max != null && d.max !== '';
      const v = dofValue(m, k);
      out.push({ key: dofKey(m, k), kind: 'mate', id: m.id, dof: k, label: dofLabel(m, k), unit, on: lim,
        from: lim ? +d.min : v, to: lim ? +d.max : v + (unit === 'deg' ? 360 : 20) });
    }
  }
  for (const inst of as.instances) {
    if (!inst.whole) continue;
    const st = tabById(inst.studio);
    for (const j of liveJoints(st)) {
      const { min, max } = jointLimits(j, st);
      const v = jointValue(j, st, inst.joints);
      out.push({ key: `J|${inst.id}|${j.id}`, kind: 'joint', inst: inst.id, id: j.id, label: `${j.name} · ${inst.name}`,
        unit: JOINT_TYPES[j.type].unit, on: !inst.locked?.[j.id], from: min ?? v, to: max ?? v + (j.type === 'revolute' ? 360 : 20) });
    }
  }
  return out;
}

export function startAnimate(as, only) {
  if (anim) { anim.close(); if (!only) return; }
  const list = drivers(as);
  // in a closed loop one motion drives the others: tick only the first
  const { linked } = solveAssembly(as);
  let first = false;
  for (const d of list) if (d.kind === 'mate' && linked.has(d.id) && d.on) { if (first) d.on = false; first = true; }
  if (only) for (const d of list) d.on = d.key === only;     // play just this joint (the others can be ticked back on)
  if (!list.length) { toast('Nothing to animate: add a mate that moves (revolute, slider, cylindrical, planar…), or insert a whole Part Design that has joints', 4500); return; }
  const saved = clone({ mates: as.mates || [], joints: as.instances.map((i) => [i.id, i.joints || null]), at: as.instances.map((i) => i.placement) });
  const pose = () => ({ mates: clone(as.mates || []), joints: as.instances.map((i) => [i.id, i.joints ? clone(i.joints) : null]), at: as.instances.map((i) => clone(i.placement)) });
  player(as.id, list, {
    move(vals) {
      const { mats, blocked } = poseDrivers(as, vals);     // closed loops follow; stops where the mechanism cannot go on
      app.asmMats = mats;
      vp.moveAssembly(mats);
      return blocked;
    },
    pose,
    restore() {
      as.mates = clone(saved.mates);
      as.instances.forEach((i, n) => { i.placement = clone(saved.at[n]); });
      for (const [id, j] of saved.joints) { const i = as.instances.find((x) => x.id === id); if (i) { if (j) i.joints = j; else delete i.joints; } }
    },
    keep(p) {
      const a = tabById(as.id);
      a.mates = p.mates;
      a.instances.forEach((i, n) => { i.placement = p.at[n]; });
      for (const [id, j] of p.joints) { const i = a.instances.find((x) => x.id === id); if (i) { if (j) i.joints = j; else delete i.joints; } }
    },
  });
}

/** the same panel for the joints of a Part Design */
export function startStudioMotion(st) {
  const list = liveJoints(st).map((j) => {
    const { min, max } = jointLimits(j, st), v = jointValue(j, st);
    return { key: j.id, kind: 'joint', id: j.id, label: j.name, unit: JOINT_TYPES[j.type].unit, on: true, from: min ?? v, to: max ?? v + (j.type === 'revolute' ? 360 : 20) };
  });
  if (!list.length) { toast('Nothing to animate: add a joint first', 3000); return; }
  swingNow?.stop();
  let now = [];
  player(st.id, list, {
    move(vals) {
      now = vals;
      const at = new Map(vals);
      vp.moveParts(studioPoseMats({ ...st, joints: st.joints.map((x) => (at.has(x.id) ? { ...x, value: at.get(x.id) } : x)) }, displayResult(st.id)?.parts));
      return false;
    },
    pose: () => now,
    restore() {},
    keep(vals) { for (const [id, v] of vals) tabById(st.id).joints.find((x) => x.id === id).value = v; },
  });
}

// The Animate panel. rig: move([[key, value]]) draws the parts there and says whether they got stuck, pose() is what to
// keep, restore() puts the values back, keep(pose) writes them into the document.
function player(tabId, list, rig) {
  app.miniDialog?.cancel?.();
  import('./checks.js').then((c) => c.closeCheck());     // its red volumes and pose belong to the parts at rest
  const st = { t: 0, playing: false, dur: 2, mode: 'bounce', last: 0, phase: 0, raf: 0 };
  const apply = (t) => {
    st.t = t;
    const vals = [];
    for (const d of list) {
      if (!d.on) continue;
      const v = d.from + (d.to - d.from) * t;
      vals.push([d.key, v]);
    }
    stuck.hidden = !rig.move(vals);
    scrub.value = Math.round(t * 1000);
    pct.textContent = Math.round(t * 100) + '%';
  };
  const tick = (now) => {
    if (!st.playing) return;
    const dt = st.last ? (now - st.last) / 1000 : 0;
    st.last = now;
    st.phase += dt / Math.max(0.1, st.dur);
    let t;
    if (st.mode === 'loop') t = st.phase % 1;
    else if (st.mode === 'once') { t = Math.min(1, st.phase); if (t >= 1) setPlaying(false); }
    else { const p = st.phase % 2; t = p <= 1 ? p : 2 - p; }
    apply(t);
    if (st.playing) st.raf = requestAnimationFrame(tick);
  };
  const playBtn = el('button', { class: 'btn anim-play', html: icons.animate, title: 'Play / pause (Space)' });
  const setPlaying = (on) => {
    st.playing = on;
    playBtn.innerHTML = on ? icons.pause : icons.animate;
    cancelAnimationFrame(st.raf);
    if (on) {
      st.last = 0;
      if (st.mode === 'once' && st.t >= 1) st.phase = 0;
      else st.phase = st.mode === 'bounce' && st.phase % 2 > 1 ? 2 - st.t : st.t;
      st.raf = requestAnimationFrame(tick);
    }
  };
  playBtn.addEventListener('click', () => setPlaying(!st.playing));
  const scrub = el('input', { type: 'range', min: 0, max: 1000, value: 0, class: 'motion-range anim-scrub' });
  const stuck = el('div', { class: 'fd-note mate-warn', hidden: true }, 'The mechanism cannot go further: these values are outside what its closed loop allows.');
  const pct = el('span', { class: 'motion-val' }, '0%');
  scrub.addEventListener('input', () => { setPlaying(false); st.phase = +scrub.value / 1000; apply(st.phase); });

  const rows = el('div', { class: 'anim-list' });
  const renderRows = () => {
    rows.innerHTML = '';
    for (const d of list) {
      const n = (k) => {
        const inp = el('input', { type: 'text', value: fmtV(d[k], d.unit), class: 'anim-num' });
        inp.addEventListener('change', () => { const v = parseV(inp.value, d.unit); if (typeof v === 'number') { d[k] = v; apply(st.t); } inp.value = fmtV(d[k], d.unit); });
        inp.addEventListener('keydown', (e) => e.stopPropagation());
        return inp;
      };
      rows.append(el('div', { class: 'anim-row' },
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: d.on, onchange: (e) => { d.on = e.target.checked; apply(st.t); } }), d.label),
        el('div', { class: 'anim-range' }, n('from'), el('span', {}, '→'), n('to'))));
    }
  };
  renderRows();
  const durInp = el('input', { type: 'text', value: '2 s', class: 'anim-num' });
  durInp.addEventListener('change', () => { const v = parseFloat(durInp.value); if (v > 0) st.dur = v; durInp.value = `${st.dur} s`; });
  durInp.addEventListener('keydown', (e) => e.stopPropagation());
  const modeSel = el('select', { onchange: (e) => { st.mode = e.target.value; } },
    el('option', { value: 'bounce', selected: true }, 'Back and forth'), el('option', { value: 'loop' }, 'Loop'), el('option', { value: 'once' }, 'Once'));

  const host = document.getElementById('dialogHost');
  host.innerHTML = '';
  const close = (keep) => {
    setPlaying(false);
    const pose = keep && rig.pose();
    rig.restore();
    anim = null;
    app.miniDialog = null;
    host.innerHTML = '';
    removeEventListener('keydown', onKey, true);
    if (pose) commit(() => rig.keep(pose), { regen: false });
    app.emit('dialog', null);
    app.emit('results', tabId);
  };
  const onKey = (e) => {
    if (e.key === ' ' && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || '')) { e.preventDefault(); e.stopPropagation(); setPlaying(!st.playing); }
  };
  addEventListener('keydown', onKey, true);
  host.append(el('div', { class: 'fdialog anim-dialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.animate }), el('div', { class: 'fd-title' }, 'Animate'),
      el('button', { class: 'fd-btn ok', html: icons.check, title: 'Keep this pose', onclick: () => close(true) }),
      el('button', { class: 'fd-btn cancel', html: icons.x, title: 'Close and go back (Esc)', onclick: () => close(false) })),
    el('div', { class: 'fd-body' },
      el('div', { class: 'selbox-label' }, 'Move these together'),
      rows,
      el('div', { class: 'field' }, el('label', {}, 'Time'), el('div', { class: 'grow' }, durInp)),
      el('div', { class: 'field' }, el('label', {}, 'Repeat'), el('div', { class: 'grow' }, modeSel)),
      el('div', { class: 'anim-bar' }, playBtn, scrub, pct),
      stuck,
      tabById(tabId).type === 'assembly' && el('button', { class: 'btn anim-check', title: 'Run this motion from start to end and list every pair of parts that collide on the way',
        onclick: () => checkCollisions() }, 'Check collisions'),
      el('div', { class: 'fd-note' }, 'Space plays and pauses. Closing puts every part back; ✓ keeps the pose shown.'))));
  // the ticked rows, run together from their start to their end values (the Check panel then shows the results)
  const checkCollisions = async () => {
    const on = list.filter((d) => d.on);
    if (!on.length) { toast('Tick at least one row to check', 2500); return; }
    const motions = [{ label: on.length === 1 ? on[0].label : 'the animation', drivers: on.map((d) => ({ key: d.key, from: d.from, to: d.to })) }];
    close(false);
    const { runCheck } = await import('./checks.js');
    runCheck(tabById(tabId), { motions });
  };
  anim = {
    close: (keep = false) => close(keep),
    play: (on, from) => { if (from != null) { st.t = st.phase = from; } if (on !== st.playing || from != null) setPlaying(on); },
    seek: (t) => { setPlaying(false); st.phase = t; apply(t); },
    // drivers: [{key, from, to}], the ones that move (the others keep still)
    setup({ drivers: on, seconds, repeat }) {
      if (on) for (const d of list) {
        const o = on.find((x) => x.key === d.key);
        d.on = !!o;
        if (o?.from != null) d.from = +o.from;
        if (o?.to != null) d.to = +o.to;
      }
      if (seconds > 0) { st.dur = seconds; durInp.value = `${seconds} s`; }
      if (repeat) st.mode = modeSel.value = repeat;
      renderRows();
    },
    state: () => ({ playing: st.playing, position: st.t, blocked: !stuck.hidden,
      moving: list.filter((d) => d.on).map((d) => ({ name: d.label, from: d.from, to: d.to, now: +(d.from + (d.to - d.from) * st.t).toFixed(3) })) }),
  };
  app.miniDialog = { ok: () => close(true), cancel: () => close(false), viewOnly: true };
  app.emit('dialog', anim);
  apply(0);
  setPlaying(true);
}
