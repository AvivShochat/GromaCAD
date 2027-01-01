// Simulation tab: structural (CalculiX, 3D-print aware) and fluid (OpenFOAM) studies of a Part Design.
import { openGuide } from './help.js';
import { app, commit, displayResult, engineFeatures, partName, regenStudio, rollbackIndex, tabById } from './state.js';
import { flatInstances, solveAssembly } from './assembly.js';
import * as THREE from 'three';
import { clearFlow, drawFlow, flowAt, FLOW_FIELDS, flowGrid } from './flowviz.js';
import { refFromHit } from './dialogs.js';
import { icons } from './icons.js';
import { api, clone, contextMenu, el, toast, uid } from './util.js';
import { simColor, vp } from './viewport.js';

export const SIM_TOOLS = [
  ['sim.fixed', 'simFixed', 'Fixed support'],
  ['sim.force', 'simForce', 'Force'],
  ['sim.pressure', 'simPressure', 'Pressure'],
  ['sim.gravity', 'simGravity', 'Gravity'],
  '|',
  ['sim.run', 'simRun', 'Run simulation', 'Ctrl+Enter'],
];

const LOAD_META = {
  fixed: { label: 'Fixed', icon: 'simFixed', color: 0x3c9a5f },
  force: { label: 'Force', icon: 'simForce', color: 0xe07a1f, unit: 'N' },
  pressure: { label: 'Pressure', icon: 'simPressure', color: 0xc8463c, unit: 'MPa' },
  gravity: { label: 'Gravity', icon: 'simGravity', color: 0x7c5cd6, unit: 'g' },
  clear: { label: 'Clear face', icon: 'genClear', color: 0x2f7fd0 },
  flat: { label: 'Clear face', icon: 'genClear', color: 0x2f7fd0 },
};
const FIELDS = {
  stress: { label: 'Stress (von Mises)', unit: 'MPa', digits: 2, kind: 'structural' },
  disp: { label: 'Displacement', unit: 'mm', digits: 4, kind: 'structural' },
  fos: { label: 'Safety factor', unit: '', digits: 2, kind: 'structural' },
  pressure: { label: 'Surface pressure', unit: 'Pa', digits: 1, kind: 'fluid' },
  cp: { label: 'Pressure coefficient Cp', unit: '', digits: 2, kind: 'fluid' },
  shear: { label: 'Wall shear stress', unit: 'Pa', digits: 3, kind: 'fluid' },
  yplus: { label: 'y+ (wall cell size)', unit: '', digits: 1, kind: 'fluid' },
  speed: { label: 'Flow speed', unit: 'm/s', digits: 2, kind: 'fluid' },
};
const OPENING = { inlet: { color: 0x2f6fd6, label: 'Inlet' }, outlet: { color: 0x2e9e6a, label: 'Outlet' } };

let catalog = null;
const ui = { field: 'stress', scale: null, showResults: true, logOpen: false,
  // what the airflow result shows; beginners use the toggles, experts open "Adjust"
  flow: { surface: 'pressure',
    slice: { on: true, axis: null, pos: 0.5, field: 'speed', vectors: false, density: 3, scale: 1, opacity: 0.92, min: null, max: null },
    stream: { on: false, count: 250, seed: 'part', pos: 0, spread: 0.3, field: 'speed', animate: true, particles: 4, playback: 1 },
    iso: { on: false, field: 'speed', level: null, opacity: 0.45 } } };
const jobs = {};          // tabId -> job status while running
const results = {};       // tabId -> { result, sig }

export async function loadSimCatalog() {
  try { catalog = await api('/api/sim/catalog'); } catch { catalog = { materials: [], patterns: [], tools: {} }; }
  return catalog;
}

export function newSimTab(d, kind = 'structural') {
  const studio = d.tabs.find((t) => t.type === 'partStudio');
  const n = d.tabs.filter((t) => t.type === 'simulation').length + 1;
  return {
    id: uid('T'), type: 'simulation', name: `Simulation ${n}`, kind, studio: studio?.id, parts: null,
    material: 'PLA', mesh: 'medium',
    print: { enabled: true, infill: 15, pattern: 'gyroid', walls: 2, lineWidth: 0.42, shells: 4, layerHeight: 0.2, buildDir: 'z' },
    loads: [],
    fluid: { medium: 'air', speed: 10, direction: 'x', ground: false, quality: 'medium' },
  };
}

// ------------------------------------------------------------ inputs signature (results go stale when it changes)
function signature(t) {
  const st = tabById(t.studio);
  const as = simAssembly(t);
  const asm = as && [as.instances, as.mates, [...new Set(as.instances.map((i) => i.studio))].map((sid) => engineFeatures(tabById(sid)?.features || []))];
  return JSON.stringify([as ? asm : st && engineFeatures(st.features), t.parts, t.kind, t.material, t.print, t.loads, t.mesh, t.fluid,
    t.partMaterials, t.customMaterial, t.elementSize]);
}

// A simulation can study a Part Design or a whole Assembly (instances placed by their mates).
export const simAssembly = (t) => (t.assembly && tabById(t.assembly)?.type === 'assembly' ? tabById(t.assembly) : null);

function assemblyBodies(t, as) {
  const { mats } = solveAssembly(as);
  return flatInstances(as).filter((i) => !i.hidden && (!t.parts || t.parts.includes(i.id) || t.parts.includes(i.owner))).map((i) => {
    const st = tabById(i.studio);
    return { id: i.id, features: engineFeatures(st.features.slice(0, rollbackIndex(st))), part: i.part, name: i.name,
      matrix: mats.get(i.id).elements.slice(), material: t.partMaterials?.[i.id] || t.material };
  });
}

// face hit -> load face reference in world space (assembly hits carry part coordinates)
function worldFaceRef(hit, t) {
  const as = simAssembly(t);
  const d = hit.data;
  if (!as || !d.inst) return refFromHit(hit, tabById(t.studio));
  if (d.kind !== 'face') return null;
  const { mats } = solveAssembly(as);
  const M = mats.get(d.inst);
  if (!M) return null;
  const c = new THREE.Vector3(...d.c).applyMatrix4(M).toArray();
  const n = new THREE.Vector3(...d.n).transformDirection(M).toArray();
  const inst = as.instances.find((i) => i.id === d.inst);
  return { kind: 'face', part: d.part, inst: d.inst, c, n, planar: d.planar, key: d.key, label: `Face of ${inst?.name || 'instance'}` };
}
export const simResultFor = (t) => results[t.id];
export const simJobFor = (t) => jobs[t.id];

// ------------------------------------------------------------ viewport
export function refreshSimViewport(t) {
  const st = tabById(t.studio);
  const as = simAssembly(t);
  if (as) {
    const missing = [...new Set(as.instances.map((i) => i.studio))].filter((sid) => !app.results[sid] && tabById(sid));
    if (missing.length) { missing.forEach((sid) => regenStudio(tabById(sid), { unchanged: true })); return; }
    const { mats } = solveAssembly(as);
    vp.setAssembly(flatInstances(as).filter((i) => !t.parts || t.parts.includes(i.id) || t.parts.includes(i.owner)), (inst) => {
      const p = app.results[inst.studio]?.parts?.find((x) => x.id === inst.part);
      return p ? { data: p, color: null } : null;
    }, mats);
  } else {
  if (!st) { vp.setStudio(null); vp.setSimResult(null); return; }
  if (!app.results[st.id]) { regenStudio(st, { unchanged: true }); return; }
  vp.setStudio(displayResult(st.id), { colors: {}, hidden: Object.fromEntries((displayResult(st.id)?.parts || [])
    .filter((p) => t.parts && !t.parts.includes(p.id)).map((p) => [p.id, true])),
    datumNames: Object.fromEntries(st.features.filter((f) => f.type === 'plane').map((f) => [f.id, { name: f.name, hidden: true }])) });
  }
  vp.setPlanesVisible({ Top: false, Front: false, Right: false });
  const r = results[t.id];
  const showing = r && ui.showResults && !app.simDialog;
  if (showing) {
    const res = r.result;
    if (FIELDS[ui.field]?.kind !== res.kind) ui.field = res.kind === 'fluid' ? 'pressure' : 'stress';
    if (res.kind === 'fluid' && res.flow) {
      const F = ui.flow;
      if (!F.slice.axis) {    // first view: the slice along the flow, through the middle (like a wind-tunnel smoke sheet)
        const d = res.flow.dir || [1, 0, 0];
        const fa = [0, 1, 2].reduce((b, x) => (Math.abs(d[x]) > Math.abs(d[b]) ? x : b), 0);
        const up = fa === 2 ? 0 : 2;
        F.slice.axis = 'xyz'[[0, 1, 2].find((x) => x !== fa && x !== up)];
      }
      const sf = F.surface !== 'none' && res.fields[F.surface] ? F.surface : (F.surface === 'none' ? 'none' : 'pressure');
      const vals = sf === 'none' ? [0, 1] : res.fields[sf];
      const [min, max] = robustRange(vals);
      vp.setSimResult(res, { field: sf === 'none' ? 'pressure' : sf, scale: 0, colormap: 'rainbow', min, max, plain: sf === 'none', slice: null, partsGhost: !!res.internal,
        opacity: res.internal && (F.slice.on || F.stream.on || F.iso.on) ? 0.25 : 1 });
      vp.setSimGlyphs([]);
      if (sf !== 'none') ui.field = sf;
      const legends = drawFlow(res.flow, F);
      renderFluidLegend(t, sf, min, max, legends);
      return;
    }
    clearFlow();
    if (res.kind === 'fluid') {
      const onSlice = ui.field === 'speed' && res.slice;
      const vals = onSlice ? res.slice.fields.speed : res.fields.pressure;
      const min = Math.min(...vals), max = Math.max(...vals);
      vp.setSimResult(res, { field: 'pressure', scale: 0, colormap: 'rainbow', min, max, plain: onSlice, partsGhost: !!res.internal,
        slice: res.slice ? { ...res.slice, field: onSlice ? 'speed' : null, min, max } : null });
      renderLegend(t, min, max);
      vp.setSimGlyphs([]);
      return;
    }
    const f = res.fields;
    const isFos = ui.field === 'fos';
    const vals = f[ui.field];
    const max = isFos ? Math.min(5, Math.max(...vals)) : Math.max(...vals);
    const min = isFos ? 0 : Math.min(...vals);
    vp.setSimResult(res, { field: ui.field, scale: deformScale(res), min, max, colormap: isFos ? 'fos' : 'rainbow', ghost: true });
    renderLegend(t, min, max);
    vp.setSimGlyphs([]);
  } else {
    clearFlow();
    vp.setSimResult(null);
    renderLegend(null);
    vp.setSimGlyphs(glyphs(t));
  }
}

// an agent's screenshot asked for a particular view of the result
export const simView = () => ({ field: ui.field, ...ui.flow });
export function setSimView(v) {
  if (!v) return;
  if (v.field) ui.field = v.field;
  if (v.surface) ui.flow.surface = v.surface;
  for (const k of ['slice', 'stream', 'iso']) if (v[k]) Object.assign(ui.flow[k], v[k]);
  ui.showResults = true;
}

function robustRange(vals) {
  const v = vals.filter((x) => Number.isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return [0, 1];
  const lo = v[Math.floor(v.length * 0.01)], hi = v[Math.floor(v.length * 0.99)];
  return [lo, hi > lo ? hi : lo + 1e-6];
}

// legend for airflow: the part's surface field (with a chooser) plus one bar per flow layer shown
function renderFluidLegend(t, sf, min, max, layers) {
  let box = document.getElementById('simLegend');
  if (!box) { box = el('div', { id: 'simLegend' }); document.getElementById('viewport').append(box); }
  box.innerHTML = '';
  const res = results[t.id]?.result;
  const bar = (lo, hi, unit, digits, title) => {
    const stops = [];
    for (let i = 0; i <= 10; i++) stops.push(`#${simColor(1 - i / 10).getHexString()} ${i * 10}%`);
    const ticks = [];
    for (let i = 0; i <= 4; i++) ticks.push(el('div', { class: 'tick' }, fmt(hi - (hi - lo) * (i / 4), digits)));
    return el('div', { class: 'legend-entry' }, title ? el('div', { class: 'legend-title' }, title) : '',
      el('div', { class: 'legend-body' }, el('div', { class: 'bar', style: { background: `linear-gradient(to bottom, ${stops.join(',')})` } }),
        el('div', { class: 'ticks' }, ...ticks)), el('div', { class: 'unit' }, unit));
  };
  const opts = [['pressure', res?.internal ? 'Pressure on the walls' : 'Surface pressure'], ['speed', 'Speed next to the walls'], ['cp', 'Pressure coefficient Cp'], ['shear', 'Wall shear stress'], ['yplus', 'y+ (wall cell size)'], ['none', res?.internal ? 'Plain air volume' : 'Plain part']]
    .filter(([k]) => k === 'none' || res?.fields?.[k]);
  const sel = el('select', { onchange: (e) => { ui.flow.surface = e.target.value; ui.field = e.target.value === 'none' ? 'pressure' : e.target.value; refreshSimViewport(t); } },
    ...opts.map(([k, l]) => el('option', { value: k, selected: k === sf }, l)));
  box.append(sel);
  if (sf !== 'none') box.append(bar(min, max, FIELDS[sf]?.unit || '', FIELDS[sf]?.digits ?? 2));
  for (const L of layers) {
    if (L.iso) box.append(el('div', { class: 'legend-title' }, L.label));
    else box.append(bar(L.min, L.max, L.unit, L.digits, L.label));
  }
  box.append(el('div', { class: 'probe', id: 'simProbe' }, 'Hover the part to probe'));
}

function deformScale(res) {
  if (ui.scale === 0) return 0;
  const maxU = res.summary.maxDisp || 0;
  if (!maxU) return 0;
  const size = vp.sceneSize() || 50;
  const auto = (size * 0.06) / maxU;                // largest deflection shown as ~6% of the model
  return ui.scale == null ? auto : ui.scale === 1 ? 1 : auto * ui.scale;
}

export function glyphs(t) {
  const res = displayResult(t.studio);
  const center = () => {
    const bb = (res?.parts || []).reduce((a, p) => (p.bbox ? [Math.min(a[0], p.bbox[0]), Math.min(a[1], p.bbox[1]), Math.min(a[2], p.bbox[2]),
      Math.max(a[3], p.bbox[3]), Math.max(a[4], p.bbox[4]), Math.max(a[5], p.bbox[5])] : a), [1e9, 1e9, 1e9, -1e9, -1e9, -1e9]);
    return [(bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2];
  };
  if (t.kind === 'fluid') {
    const ins = t.fluid?.internal;
    const rot = t.fluid?.rotation;
    if (!ins) return rot?.connector ? [{ type: 'outlet', color: 0x7c5cd6, keys: [], arrows: [{ o: rot.connector.o, d: rot.connector.z }] }] : [];
    return ['inlet', 'outlet'].map((role) => {
      const faces = ins[role + 's'] || [];
      return { type: role === 'inlet' ? 'pressure' : 'outlet', color: OPENING[role].color, keys: faces.map((f) => f.key),
        arrows: faces.map((f) => ({ o: f.c, d: (f.n || [0, 0, 1]).map((v) => (role === 'inlet' ? -v : v)) })) };
    });
  }
  return t.loads.filter((L) => !L.suppressed).map((L) => {
    const meta = LOAD_META[L.type];
    const g = { type: L.type, color: meta.color, keys: (L.faces || []).map((f) => f.key), arrows: [] };
    if (L.type === 'gravity') g.arrows.push({ o: center(), d: axisVec(L.direction || '-z') });
    else if (L.type !== 'fixed' && L.type !== 'clear' && L.type !== 'flat') {
      for (const f of L.faces || []) {
        const n = f.n || [0, 0, 1];
        const d = L.type === 'pressure' || !L.direction || L.direction === 'normal' ? n.map((v) => -v) : axisVec(L.direction);
        g.arrows.push({ o: f.c, d });
      }
    }
    return g;
  });
}
const axisVec = (a) => ({ x: [1, 0, 0], y: [0, 1, 0], z: [0, 0, 1], '-x': [-1, 0, 0], '-y': [0, -1, 0], '-z': [0, 0, -1] }[a] || [0, 0, -1]);

// ------------------------------------------------------------ legend + probe
function renderLegend(t, min, max) {
  let box = document.getElementById('simLegend');
  if (!t) { box?.remove(); return; }
  if (!box) {
    box = el('div', { id: 'simLegend' });
    document.getElementById('viewport').append(box);
  }
  const F = FIELDS[ui.field];
  const isFos = ui.field === 'fos';
  const stops = [];
  for (let i = 0; i <= 10; i++) {
    const c = simColor(isFos ? i / 10 : 1 - i / 10);
    stops.push(`#${c.getHexString()} ${i * 10}%`);
  }
  const ticks = [];
  for (let i = 0; i <= 5; i++) {
    const v = max - (max - min) * (i / 5);
    ticks.push(el('div', { class: 'tick' }, fmt(v, F.digits) + (isFos && i === 0 && max >= 5 ? '+' : '')));
  }
  const kind = results[t.id]?.result.kind || 'structural';
  const sel = el('select', { onchange: (e) => { ui.field = e.target.value; refreshSimViewport(t); } },
    ...Object.entries(FIELDS).filter(([, f]) => f.kind === kind).map(([k, f]) => el('option', { value: k, selected: k === ui.field }, f.label)));
  const scaleSel = el('select', { title: 'Deformation scale', onchange: (e) => { ui.scale = e.target.value === 'auto' ? null : Number(e.target.value); refreshSimViewport(t); } },
    el('option', { value: 'auto', selected: ui.scale == null }, 'Deformed (auto scale)'),
    el('option', { value: '1', selected: ui.scale === 1 }, 'Deformed (true scale)'),
    el('option', { value: '0', selected: ui.scale === 0 }, 'Undeformed'));
  box.innerHTML = '';
  const fos = results[t.id]?.result.summary?.minFos;
  if (kind === 'structural' && fos != null) box.append(el('div', { class: 'legend-fos ' + (fos < 1 ? 'bad' : fos < 2 ? 'warn' : 'good'), title: 'How many times the load could grow before the weakest spot fails' },
    el('span', {}, 'Safety factor'), el('b', {}, fmt(fos, 2))));
  box.append(sel, el('div', { class: 'legend-body' },
    el('div', { class: 'bar', style: { background: `linear-gradient(to bottom, ${stops.join(',')})` } }),
    el('div', { class: 'ticks' }, ...ticks)), el('div', { class: 'unit' }, F.unit), kind === 'structural' ? scaleSel : '',
    el('div', { class: 'probe', id: 'simProbe' }, 'Hover the model to probe'));
}

export function simHover(x, y) {
  const p = document.getElementById('simProbe');
  if (!p || !vp.simMesh) return;
  const h = vp.simProbe(x, y);
  const F = FIELDS[ui.field];
  p.textContent = h ? `${fmt(h.value, F.digits)} ${F.unit}` : 'Hover the model to probe';
}

const fmt = (v, d) => (Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) : v.toFixed(d));

// ------------------------------------------------------------ left panel
export function renderSimPanel(t, p) {
  const st = tabById(t.studio);
  const studios = app.doc.tabs.filter((x) => x.type === 'partStudio');
  const set = (fn, regen = false) => commit(() => fn(tabById(t.id)), { regen });
  const field = (label, ctrl, hint) => el('div', { class: 'sim-field', title: hint || '' }, el('label', {}, label), ctrl);
  const num = (val, onset, attrs = {}) => el('input', { type: 'number', value: val, step: attrs.step || 'any', min: attrs.min, max: attrs.max,
    onchange: (e) => { const v = Number(e.target.value); if (Number.isFinite(v)) onset(v); } });
  const select = (val, opts, onset) => el('select', { onchange: (e) => onset(e.target.value) },
    ...opts.map(([k, l]) => el('option', { value: k, selected: k === val }, l)));

  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Simulation')));
  const body = el('div', { class: 'sim-panel' });
  p.append(body);

  // study type: one click
  const seg = el('div', { class: 'sim-seg' },
    ...[['structural', 'Strength'], ['fluid', 'Flow']].map(([k, l]) => el('button', { class: 'seg' + (t.kind === k ? ' on' : ''),
      onclick: () => { if (t.kind !== k) set((x) => { x.kind = k; }); } }, l)));
  body.append(seg);
  const guide = t.kind === 'structural' ? 'strength' : t.fluid?.internal ? 'flow-inside' : 'airflow-around';
  body.append(el('button', { class: 'sim-howto', onclick: () => openGuide(guide) }, 'How to set this up →'));
  const asms = app.doc.tabs.filter((x) => x.type === 'assembly' && x.instances?.length);
  const as = simAssembly(t);
  if (studios.length > 1 || asms.length) {
    body.append(field('Model', select(as ? 'A:' + as.id : 'S:' + t.studio, [...studios.map((s) => ['S:' + s.id, s.name]), ...asms.map((a) => ['A:' + a.id, `${a.name} (assembly)`])],
      (v) => set((x) => { const [k, id] = v.split(':'); if (k === 'A') { x.assembly = id; } else { x.assembly = null; x.studio = id; } x.parts = null; x.loads = []; x.partMaterials = {}; })),
      'Simulate a Part Design, or an Assembly: its parts are placed by their mates and bonded where they touch, so one part can pull on another'));
  }
  // the bodies in the study: parts of the Part Design, or instances of the Assembly
  const items = as ? as.instances.map((i) => ({ id: i.id, name: i.name })) : (displayResult(t.studio)?.parts || []).map((pt) => ({ id: pt.id, name: partName(st, pt.id) }));
  if (items.length > 1) {
    const box = el('div', { class: 'sim-parts' });
    for (const it of items) {
      const on = !t.parts || t.parts.includes(it.id);
      box.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: on, onchange: (e) => set((x) => {
        const cur = x.parts || items.map((q) => q.id);
        x.parts = e.target.checked ? [...new Set([...cur, it.id])] : cur.filter((q) => q !== it.id);
        if (x.parts.length === items.length) x.parts = null;
      }) }), it.name));
    }
    body.append(field(as ? 'Instances' : 'Parts', box, 'Touching parts are bonded together'));
  }
  const inStudy = items.filter((it) => !t.parts || t.parts.includes(it.id));
  const advanced = (key, ...kids) => el('details', { class: 'sim-adv', open: !!ui[key], ontoggle: (e) => { ui[key] = e.target.open; } },
    el('summary', {}, 'More settings'), ...kids);

  if (t.kind === 'structural') {
    // 1. material
    const mats = catalog?.materials || [];
    const mat = t.material === 'CUSTOM' ? { printed: t.customMaterial?.printed ?? (mats.find((m) => m.id === (t.customMaterial?.base || 'PLA'))?.printed) }
      : mats.find((m) => m.id === t.material);
    const matSelect = (val, onset, withDefault) => el('select', { onchange: (e) => onset(e.target.value) },
      ...(withDefault ? [el('option', { value: '', selected: !val }, 'Same as above')] : []),
      ...[['3D printing', mats.filter((m) => m.printed)], ['Resin, metal, wood', mats.filter((m) => !m.printed)]].map(([g, list]) =>
        el('optgroup', { label: g }, ...list.map((m) => el('option', { value: m.id, selected: m.id === val }, m.name)))),
      el('option', { value: 'CUSTOM', selected: val === 'CUSTOM' }, 'Custom…'));
    const msel = matSelect(t.material, (v) => set((x) => { x.material = v; if (v === 'CUSTOM') x.customMaterial ||= { base: 'PLA' }; }));
    body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '1'), 'Material'), field('Material', msel));
    const usesCustom = t.material === 'CUSTOM' || Object.values(t.partMaterials || {}).includes('CUSTOM');
    const kids = [];
    if (inStudy.length > 1) {
      kids.push(el('div', { class: 'sim-note' }, 'Material per part'));
      for (const it of inStudy) kids.push(field(it.name, matSelect(t.partMaterials?.[it.id] || '', (v) => set((x) => {
        x.partMaterials ||= {};
        if (v) x.partMaterials[it.id] = v; else delete x.partMaterials[it.id];
        if (v === 'CUSTOM') x.customMaterial ||= { base: 'PLA' };
      }), true)));
    }
    if (usesCustom) {
      const cm = t.customMaterial || { base: 'PLA' };
      const base = mats.find((m) => m.id === cm.base) || mats[0] || {};
      const C = (k) => (v) => set((x) => { x.customMaterial = { ...(x.customMaterial || { base: 'PLA' }), [k]: v }; });
      kids.push(el('div', { class: 'sim-note' }, 'Custom material (blank = from the base material)'),
        field('Based on', select(cm.base || 'PLA', mats.map((m) => [m.id, m.name]), C('base'))),
        field('Name', el('input', { type: 'text', value: cm.name || '', placeholder: 'e.g. My CF-nylon', onchange: (e) => C('name')(e.target.value) })),
        field('Young\'s modulus (MPa)', num(cm.E ?? base.E, C('E'), { min: 1 })),
        field('Poisson ratio', num(cm.nu ?? base.nu, C('nu'), { min: 0, max: 0.49, step: 0.01 })),
        field('Density (g/cm³)', num(cm.rho ?? base.rho, C('rho'), { min: 0.01, step: 0.01 })),
        field('Strength (MPa)', num(cm.Sxy ?? base.Sxy, C('Sxy'), { min: 0.1 }), 'Tensile strength along the layers / of the bulk material'),
        field('Layer bond strength (MPa)', num(cm.Sz ?? base.Sz, C('Sz'), { min: 0.1 }), 'Strength across the layers (3D printing)'),
        field('Stiffness across layers', num(cm.Ez ?? base.Ez ?? 1, C('Ez'), { min: 0.1, max: 1, step: 0.05 }), 'Fraction of the modulus across the layers'),
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: cm.printed ?? base.printed, onchange: (e) => C('printed')(e.target.checked) }), '3D printed (walls, infill, layers)'));
    }
    if (kids.length) body.append(advanced('advMat', ...kids));

    // 2. how it's printed: presets + orientation, details tucked away
    if (mat?.printed) {
      const pr = t.print;
      const P = (fn) => set((x) => fn(x.print));
      const PRESETS = { light: { infill: 10, walls: 2, shells: 3 }, standard: { infill: 15, walls: 2, shells: 4 }, strong: { infill: 40, walls: 4, shells: 5 }, solid: { infill: 100, walls: 2, shells: 4 } };
      const cur = Object.entries(PRESETS).find(([, v]) => v.infill === pr.infill && v.walls === pr.walls && v.shells === pr.shells)?.[0] || 'custom';
      const ORIENT = [['z', 'Flat (as modelled)'], ['x', 'On its side (X up)'], ['y', 'On its side (Y up)'], ['-z', 'Upside down']];
      body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '2'), 'How it is printed'),
        field('Strength', select(pr.enabled ? cur : 'off', [['light', 'Light (10% infill, 2 walls)'], ['standard', 'Standard (15%, 2 walls)'],
          ['strong', 'Strong (40%, 4 walls)'], ['solid', 'Solid (100%)'], ...(cur === 'custom' ? [['custom', `Custom (${pr.infill}%, ${pr.walls} walls)`]] : []),
          ['off', 'Ignore print settings (solid material)']], (v) => P((q) => { if (v === 'off') q.enabled = false; else { q.enabled = true; Object.assign(q, PRESETS[v] || {}); } }))),
        pr.enabled ? field('Orientation', select(pr.buildDir, ORIENT.some(([k]) => k === pr.buildDir) ? ORIENT : [...ORIENT, [pr.buildDir, `${pr.buildDir.toUpperCase()} up`]],
          (v) => P((q) => { q.buildDir = v; })), 'Which way the part sits on the print bed. Layers are weakest when pulled apart.') : '',
        pr.enabled ? advanced('advPrint',
          field('Infill %', num(pr.infill, (v) => P((q) => { q.infill = Math.max(0, Math.min(100, v)); }), { min: 0, max: 100, step: 5 })),
          field('Infill pattern', select(pr.pattern, (catalog?.patterns || ['gyroid']).map((k) => [k, k[0].toUpperCase() + k.slice(1)]), (v) => P((q) => { q.pattern = v; }))),
          field('Walls', num(pr.walls, (v) => P((q) => { q.walls = Math.max(1, Math.round(v)); }), { min: 1, step: 1 })),
          field('Top/bottom layers', num(pr.shells, (v) => P((q) => { q.shells = Math.max(0, Math.round(v)); }), { min: 0, step: 1 })),
          field('Line width (mm)', num(pr.lineWidth, (v) => P((q) => { q.lineWidth = v; }), { min: 0.1, step: 0.02 })),
          field('Layer height (mm)', num(pr.layerHeight, (v) => P((q) => { q.layerHeight = v; }), { min: 0.04, step: 0.04 })),
          field('Up direction', select(pr.buildDir, [['z', '+Z'], ['-z', '−Z'], ['x', '+X'], ['-x', '−X'], ['y', '+Y'], ['-y', '−Y']], (v) => P((q) => { q.buildDir = v; })))) : '');
    }

    // 3. loads: buttons right here, faces picked in the model
    const n = mat?.printed ? '3' : '2';
    body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, n), 'Hold it and load it'));
    body.append(el('div', { class: 'sim-addloads' }, ...['fixed', 'force', 'pressure', 'gravity'].map((ty) =>
      el('button', { class: 'btn', title: ty === 'gravity' ? 'Weight of the part' : 'Select faces in the model, then click', onclick: () => openLoadDialog(t, ty) },
        el('span', { class: 'ico', html: icons[LOAD_META[ty].icon] }), LOAD_META[ty].label))));
    const list = el('div', { class: 'sim-loads' });
    if (!t.loads.length) list.append(el('div', { class: 'sim-note' }, 'Fix the faces that are bolted or held, then add a force where it is pushed.'));
    t.loads.forEach((L, i) => {
      const meta = LOAD_META[L.type];
      const desc = L.type === 'fixed' ? `${(L.faces || []).length} face(s)` : L.type === 'gravity' ? `${L.value} g, ${L.direction}`
        : `${L.value} ${meta.unit} on ${(L.faces || []).length} face(s)`;
      const row = el('div', { class: 'row' + (L.suppressed ? ' suppressed' : ''), ondblclick: () => openLoadDialog(t, L.type, i) },
        el('span', { class: 'ico', html: icons[meta.icon] }), el('span', { class: 'name' }, L.name || meta.label), el('span', { class: 'muted' }, desc),
        el('span', { class: 'x', title: 'Delete', html: icons.xs, onclick: (e) => { e.stopPropagation(); set((x) => { x.loads.splice(i, 1); }); } }));
      row.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        contextMenu(e.clientX, e.clientY, [
          { label: 'Edit…', icon: 'edit', action: () => openLoadDialog(t, L.type, i) },
          { label: L.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => set((x) => { x.loads[i].suppressed = !L.suppressed; }) },
          { label: 'Delete', icon: 'trash', action: () => set((x) => { x.loads.splice(i, 1); }) },
        ]);
      });
      list.append(row);
    });
    body.append(list, advanced('advMesh',
      field('Mesh', select(t.mesh, [['coarse', 'Coarse (fastest)'], ['medium', 'Medium'], ['fine', 'Fine (most accurate)']], (v) => set((x) => { x.mesh = v; }))),
      field('Element size (mm)', num(t.elementSize || '', (v) => set((x) => { x.elementSize = v > 0 ? v : null; }), { min: 0, step: 0.5 }), 'Blank or 0 = automatic from the mesh setting')));
  } else {
    const fl = t.fluid;
    const F = (fn) => set((x) => fn(x.fluid));
    const ins = fl.internal;
    body.append(el('div', { class: 'seg sim-mode' },
      el('button', { class: ins ? '' : 'on', title: 'Air flows around the part, like in a wind tunnel', onclick: () => F((q) => { q.internal = null; }) }, 'Around the part'),
      el('button', { class: ins ? 'on' : '', title: 'Air or water flows through the part: pipes, ducts, nozzles, manifolds', onclick: () => F((q) => { q.internal = q.internal || { inlets: [], outlets: [], inlet: 'speed', speed: 1, flow_rate: null, outlet_pressure: 0 }; }) }, 'Inside the part')));
  }
  if (t.kind === 'fluid' && t.fluid.internal) {
    // flow inside: pick the openings, say how much goes in; everything else is a wall
    const fl = t.fluid, ins = fl.internal;
    const F = (fn) => set((x) => fn(x.fluid));
    const I = (fn) => set((x) => fn(x.fluid.internal));
    const opening = (role) => {
      const faces = ins[role + 's'] || [];
      const meta = OPENING[role];
      return field(meta.label, el('div', { class: 'sim-open' },
        el('span', { class: 'dot', style: { background: '#' + meta.color.toString(16).padStart(6, '0') } }),
        el('span', { class: faces.length ? '' : 'muted' }, faces.length ? `${faces.length} face${faces.length > 1 ? 's' : ''}` : 'not picked'),
        el('button', { class: 'btn small', onclick: () => openOpeningDialog(t, role) }, faces.length ? 'Change' : 'Pick')),
        role === 'inlet' ? 'Where the fluid goes in: click the end face of the tube (a ring face is fine)' : 'Where the fluid comes out');
    };
    body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '1'), 'Openings'),
      opening('inlet'), opening('outlet'),
      el('div', { class: 'sim-note' }, 'Click the end faces of the tube or duct. For a hollow part Groma closes the openings and fills the inside with fluid; if your part is the fluid itself, pick its faces.'),
      el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '2'), 'Flow'),
      field('Fluid', select(fl.medium, (catalog?.fluids || []).map((f) => [f.id, f.name]), (v) => F((q) => { q.medium = v; }))),
      field('Set at the inlet', el('div', { class: 'seg mini' },
        el('button', { class: ins.inlet !== 'flow_rate' ? 'on' : '', onclick: () => I((q) => { q.inlet = 'speed'; }) }, 'Speed'),
        el('button', { class: ins.inlet === 'flow_rate' ? 'on' : '', onclick: () => I((q) => { q.inlet = 'flow_rate'; q.flow_rate = q.flow_rate || 10; }) }, 'Flow rate'))),
      ins.inlet === 'flow_rate'
        ? field('Flow rate', el('div', { class: 'sim-unit' }, num(ins.flow_rate ?? 10, (v) => I((q) => { q.flow_rate = v; }), { min: 0, step: 1 }), el('span', {}, 'L/min'),
          el('span', { class: 'muted' }, `≈ ${fmt((ins.flow_rate || 0) / 60, 3)} L/s`)))
        : field('Speed', el('div', { class: 'sim-unit' }, num(ins.speed ?? 1, (v) => I((q) => { q.speed = v; }), { min: 0, step: 0.5 }), el('span', {}, 'm/s'))),
      advanced('advFluid',
        field('Outlet pressure', el('div', { class: 'sim-unit' }, num(ins.outlet_pressure ?? 0, (v) => I((q) => { q.outlet_pressure = v; }), { step: 100 }), el('span', {}, 'Pa')),
          'Gauge pressure at the outlet. 0 = open to the air'),
        field('Mesh', select(fl.quality, [['coarse', 'Coarse (fastest)'], ['medium', 'Medium'], ['fine', 'Fine (most accurate)']], (v) => F((q) => { q.quality = v; }))),
        el('details', { class: 'sim-adv sim-expert', open: !!ui.advFluidExpert, ontoggle: (e) => { ui.advFluidExpert = e.target.open; } }, el('summary', {}, 'Expert'),
          field('Turbulence model', select(fl.turbulence || 'auto', [['auto', 'Automatic (laminar below Re 2300)'], ['kOmegaSST', 'k-ω SST'], ['kEpsilon', 'k-ε'], ['realizableKE', 'Realizable k-ε'], ['laminar', 'Laminar']],
            (v) => F((q) => { q.turbulence = v === 'auto' ? null : v; }))),
          field('Turbulence intensity (%)', num(fl.intensity ?? 5, (v) => F((q) => { q.intensity = v; }), { min: 0.01, step: 0.5 })),
          field('Iterations', num(fl.iterations || '', (v) => F((q) => { q.iterations = v > 0 ? Math.round(v) : null; }), { min: 0, step: 100 }), 'Blank = from the mesh setting'),
          field('Converged at residual', num(fl.convergence ?? 1e-4, (v) => F((q) => { q.convergence = v; }), { min: 1e-8, step: 1e-5 })),
          field('Wall refinement level', num(fl.surface_level?.[0] ?? 1, (v) => F((q) => { q.surface_level = [Math.max(0, Math.round(v)), Math.max(0, Math.round(v))]; }), { min: 0, max: 5, step: 1 }), 'Extra splitting of cells at the walls'),
          field('Boundary layers', num(fl.layers || 0, (v) => F((q) => { q.layers = Math.max(0, Math.round(v)); }), { min: 0, max: 10, step: 1 })),
          field('Density (kg/m³)', num(fl.rho || '', (v) => F((q) => { q.rho = v > 0 ? v : null; }), { min: 0 }), 'Blank = the chosen fluid'),
          field('Kinematic viscosity (m²/s)', num(fl.nu || '', (v) => F((q) => { q.nu = v > 0 ? v : null; }), { min: 0 }), 'Blank = the chosen fluid'),
          field('Time', select(fl.time || 'steady', [['steady', 'Steady (settled flow)'], ['transient', 'Over time (start-up, pulsing)']], (v) => F((q) => { q.time = v; }))),
          (fl.time === 'transient') ? field('Flow time (s)', num(fl.end_time || '', (v) => F((q) => { q.end_time = v > 0 ? v : null; }), { min: 0 }), 'Blank = long enough for the fluid to pass through about 5 times') : '',
          field('3D flow kept for viewing', select(fl.flow_detail || 'medium', [['low', 'Low (smallest file)'], ['medium', 'Medium'], ['high', 'High (sharpest streamlines)']], (v) => F((q) => { q.flow_detail = v; }))))));
    if (!catalog?.tools?.openfoam || foam.job) body.append(openfoamCard('flow inside uses a rough straight-pipe estimate'));
  } else if (t.kind === 'fluid') {
    const fl = t.fluid;
    const F = (fn) => set((x) => fn(x.fluid));
    body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '1'), 'Flow'),
      field('Fluid', select(fl.medium, (catalog?.fluids || []).map((f) => [f.id, f.name]), (v) => F((q) => { q.medium = v; }))),
      field('Speed', el('div', { class: 'sim-unit' }, num(fl.speed, (v) => F((q) => { q.speed = v; }), { min: 0, step: 1 }), el('span', {}, 'm/s'),
        el('span', { class: 'muted' }, `≈ ${Math.round(fl.speed * 3.6)} km/h`))),
      field('Flows toward', select(fl.direction, [['x', '+X'], ['-x', '−X'], ['y', '+Y'], ['-y', '−Y'], ['z', '+Z (upward)'], ['-z', '−Z (downward)']], (v) => F((q) => { q.direction = v; }))),
      advanced('advFluid',
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: fl.ground, onchange: (e) => F((q) => { q.ground = e.target.checked; }) }), 'Ground under the part (car on a road)'),
        field('Mesh', select(fl.quality, [['coarse', 'Coarse (fastest)'], ['medium', 'Medium'], ['fine', 'Fine (most accurate)']], (v) => F((q) => { q.quality = v; }))),
        // rotating parts: propellers, fans, rotors (moving reference frame)
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!fl.rotation, onchange: (e) => F((q) => {
          q.rotation = e.target.checked ? { rpm: 5000, axis: 'z', part: null } : null; }) }), 'Something spins (propeller, fan, rotor)'),
        fl.rotation ? el('div', { class: 'sim-sub' },
          field('Spinning part', select(fl.rotation.part || '', [['', items.length > 1 ? 'The whole model' : 'The part'], ...(items.length > 1 ? items.map((it) => [it.id, it.name]) : [])],
            (v) => F((q) => { q.rotation.part = v || null; })), 'Only this part spins (e.g. the propeller); the rest stays still and its lift and drag are reported apart'),
          field('Spin axis', el('div', { class: 'sim-open' },
            fl.rotation.connector
              ? el('span', {}, `Mate connector: ${fl.rotation.connector.label}`)
              : select(typeof fl.rotation.axis === 'string' ? fl.rotation.axis : 'z', [['x', 'X'], ['y', 'Y'], ['z', 'Z']], (v) => F((q) => { q.rotation.axis = v; })),
            el('button', { class: 'btn small', title: 'Click a circular edge (its centre and axis), a face (its centre and normal) or a straight edge', onclick: () => openAxisDialog(t) },
              fl.rotation.connector ? 'Change' : 'Pick mate connector'),
            fl.rotation.connector ? el('button', { class: 'btn small', title: 'Reverse the axis (spins the other way for the same rpm)', onclick: () => F((q) => {
              const r = q.rotation; r.axis = r.axis.map((v) => -v); r.connector = { ...r.connector, z: r.axis, flipped: !r.connector.flipped }; }) }, 'Flip') : '',
            fl.rotation.connector ? el('button', { class: 'btn small', title: 'Back to an X, Y or Z axis', onclick: () => F((q) => { q.rotation.connector = null; q.rotation.axis = 'z'; q.rotation.origin = null; }) }, '×') : ''),
            'The axis the part spins about. Pick a mate connector: click the hub hole edge or the spinner face of the propeller'),
          field('Speed (rpm)', num(fl.rotation.rpm, (v) => F((q) => { q.rotation.rpm = v; }), { step: 100 }), 'Positive = counter-clockwise looking from the tip of the axis arrow (right-hand rule)'),
          !fl.rotation.connector ? field('Axis through (mm)', el('div', { class: 'sim-xyz' }, ...[0, 1, 2].map((k) => num(fl.rotation.origin?.[k] ?? 0, (v) => F((q) => { q.rotation.origin = [...(q.rotation.origin || [0, 0, 0])]; q.rotation.origin[k] = v; }))))) : '',
          field('Spinning zone radius (mm)', num(fl.rotation.radius || '', (v) => F((q) => { q.rotation.radius = v > 0 ? v : null; }), { min: 0 }), 'Blank = just around the spinning part'),
          field('Spinning zone length (mm)', num(fl.rotation.length || '', (v) => F((q) => { q.rotation.length = v > 0 ? v : null; }), { min: 0 }), 'Along the axis. Blank = just around the spinning part')) : '',
        el('details', { class: 'sim-adv sim-expert', open: !!ui.advFluidExpert, ontoggle: (e) => { ui.advFluidExpert = e.target.open; } }, el('summary', {}, 'Expert'),
          field('Angle of attack (°)', num(fl.angle_of_attack || 0, (v) => F((q) => { q.angle_of_attack = v; }), { step: 1 })),
          field('Yaw (°)', num(fl.yaw || 0, (v) => F((q) => { q.yaw = v; }), { step: 1 })),
          field('Turbulence model', select(fl.turbulence || 'kOmegaSST', [['kOmegaSST', 'k-ω SST (default)'], ['kEpsilon', 'k-ε'], ['realizableKE', 'Realizable k-ε'], ['laminar', 'Laminar (no turbulence)']], (v) => F((q) => { q.turbulence = v; }))),
          field('Turbulence intensity (%)', num(fl.intensity ?? 1, (v) => F((q) => { q.intensity = v; }), { min: 0.01, step: 0.5 })),
          field('Iterations', num(fl.iterations || '', (v) => F((q) => { q.iterations = v > 0 ? Math.round(v) : null; }), { min: 0, step: 100 }), 'Blank = from the mesh setting'),
          field('Converged at residual', num(fl.convergence ?? 1e-4, (v) => F((q) => { q.convergence = v; }), { min: 1e-8, step: 1e-5 })),
          field('Tunnel upstream (× part)', num(fl.upstream ?? 3, (v) => F((q) => { q.upstream = v; }), { min: 1, step: 0.5 })),
          field('Tunnel downstream (× part)', num(fl.downstream ?? 8, (v) => F((q) => { q.downstream = v; }), { min: 2, step: 0.5 })),
          field('Tunnel sides (× part)', num(fl.sides ?? 2.5, (v) => F((q) => { q.sides = v; }), { min: 1, step: 0.5 })),
          field('Surface refinement', el('div', { class: 'sim-xyz' }, ...[0, 1].map((k) => num(fl.surface_level?.[k] ?? ({ coarse: [2, 3], medium: [3, 4], fine: [4, 5] }[fl.quality] || [3, 4])[k],
            (v) => F((q) => { const cur = q.surface_level || ({ coarse: [2, 3], medium: [3, 4], fine: [4, 5] }[q.quality] || [3, 4]); q.surface_level = [...cur]; q.surface_level[k] = Math.max(0, Math.round(v)); }), { min: 0, max: 8, step: 1 }))), 'Min and max refinement level at the part'),
          el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: fl.wake !== false, onchange: (e) => F((q) => { q.wake = e.target.checked; }) }), 'Refine the wake'),
          field('Boundary layers', num(fl.layers || 0, (v) => F((q) => { q.layers = Math.max(0, Math.round(v)); }), { min: 0, max: 10, step: 1 })),
          field('Density (kg/m³)', num(fl.rho || '', (v) => F((q) => { q.rho = v > 0 ? v : null; }), { min: 0 }), 'Blank = the chosen fluid'),
          field('Kinematic viscosity (m²/s)', num(fl.nu || '', (v) => F((q) => { q.nu = v > 0 ? v : null; }), { min: 0 }), 'Blank = the chosen fluid'),
          field('Reference area (mm²)', num(fl.ref_area || '', (v) => F((q) => { q.ref_area = v > 0 ? v : null; }), { min: 0 }), 'For Cd and Cl. Blank = frontal area estimate'),
          field('Time', select(fl.time || 'steady', [['steady', 'Steady (average flow)'], ['transient', 'Over time (vortex shedding, start-up)']], (v) => F((q) => { q.time = v; })),
            'Steady finds the settled flow (simpleFoam). Over time follows the flow moment by moment (pimpleFoam) and reports the shedding frequency.'),
          (fl.time === 'transient') ? field('Flow time (s)', num(fl.end_time || '', (v) => F((q) => { q.end_time = v > 0 ? v : null; }), { min: 0 }), 'Blank = long enough for the air to pass the part about 15 times') : '',
          (fl.time === 'transient') ? field('Max Courant number', num(fl.max_courant ?? 1, (v) => F((q) => { q.max_courant = v; }), { min: 0.1, step: 0.1 }), 'Time-step limit: lower is more stable and slower') : '',
          field('3D flow kept for viewing', select(fl.flow_detail || 'medium', [['low', 'Low (smallest file)'], ['medium', 'Medium'], ['high', 'High (sharpest streamlines)']], (v) => F((q) => { q.flow_detail = v; }))),
          el('details', { class: 'sim-adv sim-expert', open: !!ui.advFoamRaw, ontoggle: (e) => { ui.advFoamRaw = e.target.open; } }, el('summary', {}, 'OpenFOAM files (raw entries)'),
            el('div', { class: 'sim-note' }, 'Anything typed here is added to the end of that OpenFOAM file before the run, so it overrides what Groma wrote. Example for controlDict: a function object; for fvSchemes: different schemes.'),
            ...['controlDict', 'fvSchemes', 'fvSolution', 'snappyHexMeshDict', 'transportProperties'].map((k) => el('div', { class: 'raw-entry' }, el('label', {}, k),
              el('textarea', { rows: 3, spellcheck: 'false', placeholder: k === 'controlDict' ? 'e.g. endTime 2000;' : '',
                onchange: (e) => F((q) => { q.custom = { ...(q.custom || {}), [k]: e.target.value }; }) }, fl.custom?.[k] || '')))))));
    if (!catalog?.tools?.openfoam || foam.job) body.append(openfoamCard('airflow uses a rough preview'));
  }

  // run + progress + results
  const job = jobs[t.id];
  const r = results[t.id];
  const stale = r && r.sig !== signature(t);
  body.append(el('div', { class: 'sim-sec' }, 'Run'));
  if (job && job.state === 'running') {
    const pct = Math.round(job.progress * 100);
    body.append(el('div', { class: 'sim-progress', 'data-at': 'progress' },
      el('div', { class: 'sim-stage' }, el('span', {}, job.stage), el('b', {}, pct + '%')),
      el('div', { class: 'bar' }, el('div', { class: 'fill', style: { width: pct + '%' } })),
      el('div', { class: 'sim-live' }, ...liveRows(job)),
      job.series?.residuals ? residualChart(job.series) : '',
      job.series?.forces?.drag?.length > 2 ? historyChart({ x: job.series.forces.drag.map((q) => q[0]), drag: job.series.forces.drag.map((q) => q[1]), lift: job.series.forces.lift.map((q) => q[1]) }) : '',
      job.series?.flow?.pressure_drop?.length > 2 ? historyChart({ x: job.series.flow.pressure_drop.map((q) => q[0]), drag: job.series.flow.pressure_drop.map((q) => q[1]),
        lift: job.series.flow.flow_rate.map((q) => q[1]), labels: ['pressure drop (Pa)', 'flow rate (L/min)'] }) : '',
      el('button', { class: 'btn', onclick: () => cancelRun(t) }, 'Cancel')));
  } else {
    const ins = t.kind === 'fluid' && t.fluid.internal;
    const need = t.kind === 'structural' ? (!t.loads.some((L) => L.type === 'fixed' && !L.suppressed) ? 'Add a Fixed support'
      : !t.loads.some((L) => L.type !== 'fixed' && !L.suppressed) ? 'Add a Force, Pressure or Gravity' : null)
      : ins ? (!ins.inlets?.length ? 'Pick the inlet face' : !ins.outlets?.length ? 'Pick the outlet face' : null) : null;
    body.append(el('button', { class: 'btn primary sim-run', disabled: !!need, title: need || '', onclick: () => runSim(t) },
      el('span', { html: icons.simRun }), r ? 'Run again' : 'Run simulation'));
    if (need) body.append(el('div', { class: 'sim-note center' }, need + ' to run.'));
    if (job?.state === 'error') body.append(el('div', { class: 'sim-warn' }, job.error));
  }
  if (job) {
    const log = el('details', { class: 'sim-log', open: ui.logOpen, ontoggle: (e) => { ui.logOpen = e.target.open; } },
      el('summary', {}, 'Solver log'), el('pre', {}, (job.log || []).join('\n')));
    body.append(log);
  }
  if (r) {
    const s = r.result.summary;
    body.append(el('div', { class: 'sim-sec', 'data-at': 'results' }, 'Results' + (stale ? ' (out of date — run again)' : '')));
    if (r.result.kind === 'structural') {
      const fosClass = s.minFos == null ? '' : s.minFos < 1 ? 'bad' : s.minFos < 2 ? 'warn' : 'good';
      body.append(el('div', { class: 'sim-summary' },
        el('div', { class: 'fos ' + fosClass }, el('span', {}, 'Lowest safety factor'), el('b', {}, s.minFos == null ? '—' : fmt(s.minFos, 2))),
        el('div', { class: 'sim-note' }, s.minFos == null ? '' : s.minFos < 1 ? `Expected to fail (${s.fosMode}).` : `Governed by ${s.fosMode}.`),
        statRow('Max stress', `${fmt(s.maxStress, 2)} MPa`), statRow('Max displacement', `${fmt(s.maxDisp, 4)} mm`),
        s.printed ? statRow('Print model', s.split ? `${s.wall} mm walls + infill core` : 'averaged walls and infill') : '',
        ...(s.parts || []).map((q) => statRow(q.name, `FoS ${fmt(q.minFos, 2)} · ${fmt(q.maxStress, 1)} MPa`)),
        statRow('Mesh', `${(s.nodes || 0).toLocaleString()} nodes · ${(s.elements || 0).toLocaleString()} elements`),
        statRow('Solve time', `${s.time} s`),
        s.approximate ? el('div', { class: 'sim-warn' }, 'Preview engine: approximate picture only. Run Groma with FreeCAD for a real analysis.') : ''));
    } else if (s.internal) {
      const dp = s.pressure_drop;
      body.append(el('div', { class: 'sim-summary' },
        el('div', { class: 'fos good' }, el('span', {}, 'Pressure drop'), el('b', {}, dp == null ? '—' : `${fmt(dp, 3)} Pa`)),
        dp != null ? el('div', { class: 'sim-note' }, `${fmt(dp / 100, 3)} mbar · ${fmt(dp / 6894.76, 3)} psi from inlet to outlet`) : '',
        s.flow_rate_lpm != null ? statRow('Flow rate', `${fmt(s.flow_rate_lpm, 3)} L/min`) : statRow('Flow rate (set)', `${fmt(s.set_flow_rate_lpm, 3)} L/min`),
        statRow('Inlet speed', `${fmt(s.speed, 3)} m/s`),
        s.outlet_speed != null ? statRow('Outlet speed (mean)', `${fmt(s.outlet_speed, 3)} m/s`) : '',
        s.max_wall_speed != null ? statRow('Fastest near the walls', `${fmt(s.max_wall_speed, 3)} m/s`) : '',
        statRow('Reynolds number', `${fmt(s.reynolds, 0)} (${s.flow_regime})`),
        s.hydraulic_diameter_mm != null ? statRow('Passage size (hydraulic Ø)', `${fmt(s.hydraulic_diameter_mm, 2)} mm`) : '',
        s.loss_coefficient != null ? statRow('Loss coefficient K', fmt(s.loss_coefficient, 3)) : '',
        s.pumping_power != null ? statRow('Pumping power', `${fmt(s.pumping_power, 3)} W`) : '',
        s.mass_balance_error != null ? statRow('In/out mismatch', `${fmt(s.mass_balance_error * 100, 2)} %`) : '',
        s.cells ? statRow('Cells', s.cells.toLocaleString()) : '', s.iterations ? statRow('Iterations', String(s.iterations)) : '',
        statRow('Solve time', `${s.time} s`),
        s.approximate ? el('div', { class: 'sim-warn' }, r.result.note || 'Preview: approximate only.') : ''));
      if (r.result.history) body.append(historyChart(r.result.history));
      if (r.result.flow && ui.showResults) body.append(flowControls(t));
      if (r.result.case) body.append(el('div', { class: 'sim-row' },
        el('button', { class: 'btn', title: 'Open the OpenFOAM case folder (open case.foam in ParaView for any other view)', onclick: () => api(`/api/sim/open_folder?job=${encodeURIComponent(jobs[t.id]?.id || '')}&doc=${encodeURIComponent(app.docName)}&tab=${t.id}`, {}).catch((e) => toast(e.message)) }, 'Open case folder')));
    } else {
      body.append(el('div', { class: 'sim-summary' },
        ...(s.rotor ? [statRow('Thrust', `${fmt(s.rotor.thrust, 3)} N`), statRow('Torque', `${fmt(s.rotor.torque * 1000, 1)} N·mm`),
          statRow('Shaft power', `${fmt(s.rotor.power, 2)} W`), s.rotor.efficiency != null ? statRow('Efficiency', `${fmt(s.rotor.efficiency * 100, 1)} %`) : '',
          s.rotor.figure_of_merit != null ? statRow('Figure of merit', fmt(s.rotor.figure_of_merit, 3)) : '', s.rotor.ct != null ? statRow('Ct / Cp', `${fmt(s.rotor.ct, 4)} / ${fmt(s.rotor.cp, 4)}`) : ''] : []),
        ...(s.airframe ? [el('div', { class: 'sim-note' }, 'Still parts (airframe):'), statRow('Airframe lift', `${fmt(s.airframe.lift, 3)} N`), statRow('Airframe drag', `${fmt(s.airframe.drag, 3)} N`),
          el('div', { class: 'sim-note' }, 'Everything together (propeller included):')] : []),
        statRow(s.airframe ? 'Net drag (− = pulled forward)' : 'Drag', `${fmt(s.drag, 3)} N`), statRow(s.airframe ? 'Net lift' : 'Lift', `${fmt(s.lift, 3)} N`), s.side != null ? statRow('Side force', `${fmt(s.side, 3)} N`) : '',
        s.cd != null ? statRow('Drag coefficient Cd', fmt(s.cd, 3)) : '', statRow('Frontal area (est.)', `${fmt(s.area, 1)} mm²`),
        s.cl != null ? statRow('Lift coefficient Cl', fmt(s.cl, 3)) : '',
        s.meanDrag != null ? statRow('Mean drag (2nd half)', `${fmt(s.meanDrag, 3)} N`) : '',
        s.sheddingHz != null ? statRow('Vortex shedding', `${fmt(s.sheddingHz, 2)} Hz` + (s.strouhal != null ? ` (St ${fmt(s.strouhal, 3)})` : '')) : '',
        s.cells ? statRow('Cells', s.cells.toLocaleString()) : '', s.iterations ? statRow('Iterations', String(s.iterations)) : '',
        statRow('Solve time', `${s.time} s`),
        s.approximate ? el('div', { class: 'sim-warn' }, 'Preview: approximate picture only. Install OpenFOAM for a real flow simulation.') : ''));
      if (r.result.history) body.append(historyChart(r.result.history));
      if (r.result.flow && ui.showResults) body.append(flowControls(t));
      if (r.result.case) body.append(el('div', { class: 'sim-row' },
        el('button', { class: 'btn', title: 'Open the OpenFOAM case folder (open case.foam in ParaView for any other view)', onclick: () => api(`/api/sim/open_folder?job=${encodeURIComponent(jobs[t.id]?.id || '')}&doc=${encodeURIComponent(app.docName)}&tab=${t.id}`, {}).catch((e) => toast(e.message)) }, 'Open case folder')));
    }
    body.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: ui.showResults, onchange: (e) => { ui.showResults = e.target.checked; refreshSimViewport(t); renderNow(t); } }), 'Show results on the model'));
  }
  // Run was pressed, or the run finished: bring that part of the panel into view once
  if (bring?.tab === t.id) {
    const at = bring.to;
    setTimeout(() => { const e = document.querySelector(`#leftPanel .sim-panel [data-at="${at}"]`); if (e && bring?.to === at) { bring = null; e.scrollIntoView({ block: at === 'results' ? 'start' : 'nearest' }); } });
  }
}

const statRow = (k, v) => el('div', { class: 'sim-stat' }, el('span', {}, k), el('b', {}, v));

function liveRows(job) {
  const L = job.live || {};
  const rows = [['Elapsed', `${job.elapsed.toFixed(0)} s`]];
  if (L.element_size) rows.push(['Element size', `${L.element_size} mm`]);
  if (L.nodes) rows.push(['Nodes', L.nodes.toLocaleString()]);
  if (L.elements) rows.push(['Elements', L.elements.toLocaleString()]);
  if (L.dof) rows.push(['Unknowns', L.dof.toLocaleString()]);
  if (L.cells) rows.push(['Cells', L.cells.toLocaleString()]);
  if (L.iteration) rows.push(['Iteration', `${L.iteration}`]);
  if (L.drag != null) rows.push(['Drag (live)', `${fmt(L.drag, 3)} N`]);
  if (L.pressure_drop != null) rows.push(['Pressure drop (live)', `${fmt(L.pressure_drop, 3)} Pa`]);
  if (L.flow_rate_lpm != null) rows.push(['Flow rate (live)', `${fmt(L.flow_rate_lpm, 3)} L/min`]);
  return rows.map(([k, v]) => statRow(k, v));
}

// drag and lift over iterations (or time, for transient runs)
function historyChart(h) {
  const W = 220, H = 80;
  const xs = h.x, series = [['drag', '#d9534f'], ['lift', '#2f6fd6']].filter(([k]) => h[k]?.length);
  if (!xs?.length || !series.length) return '';
  const all = series.flatMap(([k]) => h[k]);
  const lo = Math.min(...all), hi = Math.max(...all), x0 = xs[0], x1 = xs[xs.length - 1] || 1;
  const path = (vals) => vals.map((v, i) => `${i ? 'L' : 'M'}${((xs[i] - x0) / ((x1 - x0) || 1) * W).toFixed(1)},${(H - (v - lo) / ((hi - lo) || 1) * H).toFixed(1)}`).join('');
  const lines = series.map(([k, c]) => `<path d="${path(h[k])}" fill="none" stroke="${c}" stroke-width="1.3"/>`).join('');
  const name = (k) => (h.labels ? h.labels[k === 'drag' ? 0 : 1] : k);
  const legend = series.map(([k, c]) => `<span style="color:${c}">${name(k)} ${fmt(h[k][h[k].length - 1], 3)}${h.labels ? '' : ' N'}</span>`).join(' ');
  if (h.labels) {
    // two different units: scale each line on its own
    const own = (k) => { const v = h[k], a = Math.min(...v), b = Math.max(...v); return v.map((x, i) => `${i ? 'L' : 'M'}${((xs[i] - x0) / ((x1 - x0) || 1) * W).toFixed(1)},${(H - 4 - (x - a) / ((b - a) || 1) * (H - 8)).toFixed(1)}`).join(''); };
    const l2 = series.map(([k, c]) => `<path d="${own(k)}" fill="none" stroke="${c}" stroke-width="1.3"/>`).join('');
    return el('div', { class: 'sim-chart', html: `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${l2}</svg><div class="leg">Over ${h.unit === 's' ? 'time' : 'iterations'}: ${legend}</div>` });
  }
  return el('div', { class: 'sim-chart', html: `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${lines}</svg><div class="leg">Forces over ${h.unit === 's' ? 'time' : 'iterations'}: ${legend}</div>` });
}

// what to show in the 3D flow: simple toggles, every setting under "Adjust"
let flowRaf = 0;
function flowControls(t) {
  const F = ui.flow;
  const redraw = () => { cancelAnimationFrame(flowRaf); flowRaf = requestAnimationFrame(() => refreshSimViewport(t)); };
  const rerender = () => { redraw(); renderNow(t); };
  const box = el('div', { class: 'flow-ctl' });
  const chip = (label, on, toggle, title) => el('button', { class: 'chip' + (on ? ' on' : ''), title, onclick: () => { toggle(); rerender(); } }, label);
  box.append(el('div', { class: 'sim-sec' }, 'Show'),
    el('div', { class: 'chips' },
      chip('Slice', F.slice.on, () => { F.slice.on = !F.slice.on; }, 'A flat cut through the air, coloured by speed or pressure'),
      chip('Arrows', F.slice.on && F.slice.vectors, () => { F.slice.vectors = !(F.slice.on && F.slice.vectors); F.slice.on = F.slice.on || F.slice.vectors; }, 'Which way the air moves on the slice'),
      chip('Streamlines', F.stream.on, () => { F.stream.on = !F.stream.on; }, 'Paths the air takes around the part'),
      chip('Wake shape', F.iso.on, () => { F.iso.on = !F.iso.on; }, 'A 3D surface where the air has a chosen speed: shows the wake and vortices')));
  const fieldSel = (obj, keys) => el('select', { onchange: (e) => { obj.field = e.target.value; obj.min = obj.max = null; if (obj === F.iso) obj.level = null; rerender(); } },
    ...keys.map((k) => el('option', { value: k, selected: obj.field === k }, FLOW_FIELDS[k].label)));
  const slider = (val, onset, min = 0, max = 1, step = 0.01) => el('input', { type: 'range', min, max, step, value: val, oninput: (e) => { onset(Number(e.target.value)); redraw(); } });
  const numIn = (val, onset, attrs = {}) => el('input', { type: 'number', value: val ?? '', step: attrs.step || 'any', min: attrs.min, placeholder: attrs.placeholder || '',
    onchange: (e) => { const v = e.target.value === '' ? null : Number(e.target.value); onset(v); rerender(); } });
  const row = (label, ctrl, hint) => el('div', { class: 'sim-field', title: hint || '' }, el('label', {}, label), ctrl);
  const adjust = (key, ...kids) => el('details', { class: 'sim-adv', open: !!ui['adj_' + key], ontoggle: (e) => { ui['adj_' + key] = e.target.open; } }, el('summary', {}, 'Adjust'), ...kids);
  const ALL = Object.keys(FLOW_FIELDS);
  if (F.slice.on) {
    box.append(el('div', { class: 'flow-sub' }, el('b', {}, 'Slice'),
      row('Cut across', el('div', { class: 'seg mini' }, ...['x', 'y', 'z'].map((a) => el('button', { class: F.slice.axis === a ? 'on' : '', onclick: () => { F.slice.axis = a; rerender(); } }, a.toUpperCase())))),
      row('Position', slider(F.slice.pos, (v) => { F.slice.pos = v; })),
      row('Colour by', fieldSel(F.slice, ALL)),
      adjust('slice',
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: F.slice.vectors, onchange: (e) => { F.slice.vectors = e.target.checked; rerender(); } }), 'Arrows'),
        row('Arrow spacing', slider(F.slice.density, (v) => { F.slice.density = v; }, 1, 10, 1), 'Grid steps between arrows'),
        row('Arrow length', slider(F.slice.scale, (v) => { F.slice.scale = v; }, 0.2, 4, 0.1)),
        row('Opacity', slider(F.slice.opacity, (v) => { F.slice.opacity = v; }, 0.1, 1, 0.05)),
        row('Colour range', el('div', { class: 'sim-xyz two' }, numIn(F.slice.min, (v) => { F.slice.min = v; }, { placeholder: 'auto min' }), numIn(F.slice.max, (v) => { F.slice.max = v; }, { placeholder: 'auto max' }))))));
  }
  if (F.stream.on) {
    box.append(el('div', { class: 'flow-sub' }, el('b', {}, 'Streamlines'),
      row('How many', slider(F.stream.count, (v) => { F.stream.count = v; }, 20, 1200, 10)),
      el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: F.stream.animate, onchange: (e) => { F.stream.animate = e.target.checked; rerender(); } }), 'Moving particles'),
      adjust('stream',
        row('Start from', el('select', { onchange: (e) => { F.stream.seed = e.target.value; rerender(); } },
          el('option', { value: 'part', selected: F.stream.seed === 'part' }, 'Around the part'),
          el('option', { value: 'upstream', selected: F.stream.seed === 'upstream' }, 'A rake upstream of the part'),
          el('option', { value: 'slice', selected: F.stream.seed === 'slice' }, 'The slice'))),
        row('Rake position', slider(F.stream.pos, (v) => { F.stream.pos = v; }, 0, 0.6, 0.01), 'How far downstream the seeds start'),
        row('Rake width', slider(F.stream.spread, (v) => { F.stream.spread = v; }, 0, 2, 0.05), 'Extra width around the part (0 = just the part)'),
        row('Colour by', fieldSel(F.stream, ALL)),
        row('Particles per line', slider(F.stream.particles, (v) => { F.stream.particles = v; }, 1, 12, 1)),
        row('Playback speed', slider(F.stream.playback, (v) => { F.stream.playback = v; }, 0.1, 4, 0.1)))));
  }
  if (F.iso.on) {
    const g = flowGrid(results[t.id].result.flow);
    box.append(el('div', { class: 'flow-sub' }, el('b', {}, 'Wake shape (iso-surface)'),
      row('Of', fieldSel(F.iso, ['speed', 'p', 'vorticity', 'q', 'k'])),
      row('Level', slider(F.iso.level ?? 0.5, (v) => { F.iso.level = v; }, 0, 1, 0.01), 'Position within the range of values'),
      adjust('iso', row('Opacity', slider(F.iso.opacity, (v) => { F.iso.opacity = v; }, 0.1, 1, 0.05)))));
    void g;
  }
  return box;
}

function renderNow(t) { app.emit('simjob'); void t; }

// tiny live residual plot (log scale) for CFD runs
function residualChart(series) {
  const W = 220, H = 90;
  const names = Object.keys(series.residuals || {});
  const all = names.flatMap((n) => series.residuals[n].map((p) => p[1])).filter((v) => v > 0);
  if (!all.length) return '';
  const lo = Math.log10(Math.min(...all)), hi = Math.log10(Math.max(...all));
  const maxX = Math.max(...names.flatMap((n) => series.residuals[n].map((p) => p[0])), 1);
  const colors = ['#2f6fd6', '#d9534f', '#3c9a5f', '#e0a21f', '#7c5cd6', '#555'];
  const paths = names.map((n, k) => {
    const d = series.residuals[n].map(([x, y], i) => `${i ? 'L' : 'M'}${(x / maxX * W).toFixed(1)},${(H - (Math.log10(Math.max(y, 1e-12)) - lo) / Math.max(hi - lo, 1e-6) * H).toFixed(1)}`).join('');
    return `<path d="${d}" fill="none" stroke="${colors[k % colors.length]}" stroke-width="1.3"/>`;
  }).join('');
  const legend = names.map((n, k) => `<span style="color:${colors[k % colors.length]}">${n}</span>`).join(' ');
  return el('div', { class: 'sim-chart', html: `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${paths}</svg><div class="leg">Residuals: ${legend}</div>` });
}

// ------------------------------------------------------------ running
const pollTimers = {};
let bring = null;      // { tab, to: 'progress' | 'results' }
export async function runSim(t) {
  if (jobs[t.id]?.state === 'running') return;
  const st = tabById(t.studio);
  const as = simAssembly(t);
  if (!st && !as) { toast('Choose a Part Design or an Assembly'); return; }
  const req = { kind: t.kind, parts: t.parts, material: t.material, print: t.print,
    loads: t.loads.filter((L) => !L.suppressed), mesh: t.mesh, fluid: t.fluid, doc: app.docName, tab: t.id,
    partMaterials: t.partMaterials || null, customMaterial: t.customMaterial || null, elementSize: t.elementSize || null };
  if (as) req.bodies = assemblyBodies(t, as);
  else {
    req.features = engineFeatures(st.features.slice(0, rollbackIndex(st)));
    req.partNames = Object.fromEntries((displayResult(st.id)?.parts || []).map((p) => [p.id, partName(st, p.id)]));
  }
  if (t.kind === 'structural') {
    if (!req.loads.some((L) => L.type === 'fixed')) { toast('Add a Fixed support first'); return; }
    if (!req.loads.some((L) => L.type !== 'fixed')) { toast('Add a Force, Pressure or Gravity load'); return; }
  }
  const sig = signature(t);
  try {
    const j = await api('/api/sim/run', req);
    jobs[t.id] = { ...j, sig };
    bring = { tab: t.id, to: 'progress' };
    app.emit('simjob');
    poll(t.id);
  } catch (e) { toast(e.message); }
}

async function poll(tabId) {
  clearTimeout(pollTimers[tabId]);
  const j = jobs[tabId];
  if (!j || j.state !== 'running') return;
  try {
    const s = await api(`/api/sim/job?id=${j.id}`);
    jobs[tabId] = { ...s, sig: j.sig };
    if (s.state === 'done') {
      results[tabId] = { result: s.result, sig: j.sig };
      delete jobs[tabId].result;
      ui.showResults = true;
      bring = { tab: tabId, to: 'results' };
      ui.field = s.result.kind === 'fluid' ? 'pressure' : 'stress';
      toast('Simulation finished');
    }
    app.emit('simjob');
  } catch (e) {
    if (/unknown job/.test(e.message)) { delete jobs[tabId]; app.emit('simjob'); return; }   // engine restarted
  }
  if (jobs[tabId]?.state === 'running') pollTimers[tabId] = setTimeout(() => poll(tabId), 500);
}

// a run started elsewhere (an AI agent): follow it like our own
const adopted = new Set();
export function adoptSimJobs(map) {
  for (const [tabId, jobId] of Object.entries(map || {})) {
    if (adopted.has(jobId) || jobs[tabId]?.id === jobId || tabById(tabId)?.type !== 'simulation') continue;
    adopted.add(jobId);
    jobs[tabId] = { id: jobId, state: 'running', progress: 0, stage: 'Starting', elapsed: 0, log: [], live: {}, sig: signature(tabById(tabId)) };
    app.emit('simjob');
    poll(tabId);
  }
}

async function cancelRun(t) {
  const j = jobs[t.id];
  if (j) await api(`/api/sim/cancel?id=${j.id}`, {}).catch(() => {});
}

// ------------------------------------------------------------ OpenFOAM setup (one click: WSL, apt or the Mac app)
// The fluid settings show this card while OpenFOAM is missing: it says what setup will do, runs it as a
// background job on the engine and follows its progress. The card updates in place while it runs.
const foam = { status: null, loading: false, job: null, timer: 0, el: null };

async function loadFoamStatus() {
  if (foam.loading) return;
  foam.loading = true;
  try {
    foam.status = await api('/api/sim/openfoam');
    const j = foam.status.setup;
    if (j && j.state === 'running' && !foam.job) { foam.job = j; pollFoamSetup(); }
  } catch (e) { foam.status = { error: e.message }; }
  foam.loading = false;
  fillFoamCard();
}

async function startFoamSetup() {
  try {
    foam.job = await api('/api/sim/openfoam/setup', {});
    fillFoamCard();
    pollFoamSetup();
  } catch (e) { toast(e.message); }
}

async function pollFoamSetup() {
  clearTimeout(foam.timer);
  if (!foam.job || foam.job.state !== 'running') return;
  try {
    foam.job = await api(`/api/sim/job?id=${foam.job.id}`);
  } catch (e) {
    if (/unknown job/.test(e.message)) { foam.job = null; foam.status = null; app.emit('simjob'); return; }
  }
  if (foam.job.state === 'done' && foam.job.result?.ok && !foam.job.result.simulated) {
    toast(`${foamName(foam.job.result.version)} is ready`);
    await loadSimCatalog();
    foam.status = null;
    app.emit('simjob');
  }
  fillFoamCard();
  if (foam.job?.state === 'running') foam.timer = setTimeout(pollFoamSetup, 1000);
}

// 'OpenFOAM-v2612', 'openfoam2606' (the folder it is in) -> 'OpenFOAM v2612'
const foamName = (v) => `OpenFOAM ${/\d{4}/.test(v || '') ? 'v' + v.match(/\d{4}/)[0] : v || ''}`.trim();

function openfoamCard(fallback) {
  foam.el = el('div', { class: 'sim-warn foam-setup' });
  foam.el.dataset.fallback = fallback;
  if (!foam.status && !foam.job) loadFoamStatus();
  fillFoamCard();
  return foam.el;
}

function fillFoamCard() {
  const box = foam.el;
  if (!box) return;
  const st = foam.status, j = foam.job;
  const res = j?.state === 'done' ? j.result || {} : null;
  const kids = [];
  const setupBtn = (label) => el('button', { class: 'btn primary', onclick: startFoamSetup }, label);
  if (j && j.state === 'running') {
    const pct = Math.round((j.progress || 0) * 100);
    kids.push(el('b', {}, 'Setting up OpenFOAM'),
      el('div', { class: 'sim-progress' },
        el('div', { class: 'sim-stage' }, el('span', {}, j.stage), el('b', {}, pct + '%')),
        el('div', { class: 'bar' }, el('div', { class: 'fill', style: { width: pct + '%' } })),
        el('div', { class: 'foam-line' }, (j.log || []).slice(-1)[0]?.replace(/^\s*[\d.]+s\s+/, '') || '')),
      el('div', {}, 'You can keep working while this runs. Closing Groma stops it.'),
      el('button', { class: 'btn', onclick: () => api(`/api/sim/cancel?id=${j.id}`, {}).catch(() => {}) }, 'Cancel'));
  } else if (res?.restart) {
    kids.push(el('b', {}, 'Restart Windows to finish'), el('div', {}, res.message), setupBtn('Set up OpenFOAM'));
  } else if (res?.ok) {
    kids.push(el('b', {}, res.simulated ? 'Setup test finished (nothing was installed)' : `${foamName(res.version)} is ready`),
      el('div', {}, res.distro ? `Installed in WSL (${res.distro}). Run the simulation again for real results.`
        : 'Run the simulation again for real results.'));
  } else {
    const plan = st?.plan;
    kids.push(el('div', {}, `OpenFOAM, the free flow solver Groma uses, was not found on this computer, so ${box.dataset.fallback}.`));
    if (j && (j.state === 'error' || j.state === 'cancelled')) kids.push(el('div', { class: 'foam-err' }, j.state === 'cancelled' ? 'Setup was cancelled.' : j.error));
    if (!st) kids.push(el('div', { class: 'sim-note' }, 'Checking this computer…'));
    else if (st.error) kids.push(el('div', { class: 'foam-err' }, st.error));
    else if (plan === 'manual') kids.push(el('div', {}, st.platform === 'nt'
      ? 'Install OpenFOAM from openfoam.com with your package manager, then restart Groma.'
      : 'Install OpenFOAM from openfoam.com for your system (or its Docker image), then restart Groma.'));
    else if (plan === 'unsupported') kids.push(el('div', {}, st.why));
    else if (plan === 'macapp') kids.push(el('div', {}, `Setup downloads the free OpenFOAM app (${st.download_mb} MB, 1.2 GB once installed) into your Applications folder. It needs no password. While a simulation runs, an OpenFOAM disk shows up in the Finder.`),
      setupBtn(j ? 'Try again' : 'Set up OpenFOAM'));
    else if (plan === 'apt') kids.push(el('div', {}, `Setup adds the openfoam.com package source to ${st.os || 'this Linux'} and installs OpenFOAM: about 400 MB to download, 5 to 15 minutes. It asks for your password.`),
      setupBtn(j ? 'Try again' : 'Set up OpenFOAM'));
    else {
      const what = plan === 'wsl'
        ? 'Setup installs Windows Subsystem for Linux with Ubuntu, then OpenFOAM inside it (about 1 GB to download). Windows asks for permission, and the first time it may need a restart.'
        : `Setup installs OpenFOAM inside WSL (${(st.wsl?.distros || []).find((d) => d.default)?.name || 'Ubuntu'}): about 400 MB to download, 5 to 15 minutes.`;
      kids.push(el('div', {}, what), setupBtn(j ? 'Try again' : 'Set up OpenFOAM'));
      if (st.blocked?.length) kids.push(el('div', { class: 'sim-note' }, `The Windows build of OpenFOAM can't be used here: ${st.blocked[0]}.`));
    }
  }
  box.replaceChildren(...kids);
}

// ------------------------------------------------------------ load dialog
export function openLoadDialog(t, type, index = -1) {
  closeSimDialog();
  const meta = LOAD_META[type];
  const existing = index >= 0 ? t.loads[index] : null;
  const L = existing ? clone(existing) : { id: uid('L'), type, name: '', faces: [], value: type === 'gravity' ? 1 : type === 'pressure' ? 0.1 : 100,
    direction: type === 'gravity' ? '-z' : 'normal' };
  if (!existing && type !== 'gravity') L.faces = app.selection.filter((s) => s.kind === 'face').map(stripRef);
  const host = document.getElementById('dialogHost');
  host.innerHTML = '';
  const box = el('div', { class: 'selbox active' });
  const paint = () => {
    box.innerHTML = '';
    if (!L.faces.length) box.append(el('div', { class: 'ph' }, type === 'fixed' ? 'Faces to hold fixed' : type === 'clear' ? 'Faces of Keep parts to keep clear' : 'Faces the load acts on'));
    L.faces.forEach((f, i) => box.append(el('div', { class: 'item' }, f.label || 'Face',
      el('span', { class: 'x', html: icons.xs, onclick: (e) => { e.stopPropagation(); L.faces.splice(i, 1); paint(); highlight(); } }))));
  };
  const highlight = () => {
    vp.hoverFilter = type === 'gravity' ? [] : ['face'];
    vp.extraHighlight = new Set(L.faces.map((f) => f.key));
    vp.applyHighlight();
  };
  const body = el('div', { class: 'fd-body' });
  if (type !== 'gravity') body.append(el('div', {}, el('div', { class: 'selbox-label' }, 'Faces'), box));
  if (type !== 'fixed' && type !== 'clear') {
    const unit = meta.unit;
    body.append(el('div', { class: 'field' }, el('label', {}, type === 'force' ? 'Force' : type === 'pressure' ? 'Pressure' : 'Acceleration'),
      el('div', { class: 'grow' }, el('input', { type: 'number', value: L.value, step: 'any', oninput: (e) => { L.value = Number(e.target.value); } })), el('span', { class: 'unit' }, unit)));
  }
  if (type === 'force' || type === 'gravity') {
    const opts = type === 'force' ? [['normal', 'Normal to face (push)'], ['-normal', 'Normal to face (pull)']] : [];
    opts.push(['-z', '−Z (down)'], ['z', '+Z'], ['x', '+X'], ['-x', '−X'], ['y', '+Y'], ['-y', '−Y']);
    body.append(el('div', { class: 'field' }, el('label', {}, 'Direction'), el('div', { class: 'grow' },
      el('select', { onchange: (e) => { L.direction = e.target.value; } }, ...opts.map(([k, l]) => el('option', { value: k, selected: k === L.direction }, l))))));
  }
  if (type === 'force') body.append(el('div', { class: 'fd-note' }, 'The total force is shared over the selected faces by area.'));
  if (type === 'pressure') body.append(el('div', { class: 'fd-note' }, '1 MPa = 10 bar. Positive pressure pushes on the faces.'));
  if (type === 'clear') body.append(el('div', { class: 'fd-note' }, 'No material grows over these faces. A flat face stays flat, e.g. where a motor or servo sits; a round face stays round, e.g. a boss or a shaft seat. Faces with a support or load stay clear already.'));
  if (type === 'gravity') body.append(el('div', { class: 'fd-note' }, '1 g = 9.81 m/s². Use more g for shocks, e.g. 10 g for a hard landing.'));
  const ok = () => {
    if (type !== 'gravity' && !L.faces.length) { toast('Select at least one face'); return; }
    commit(() => {
      const x = tabById(t.id);
      if (index >= 0) x.loads[index] = L; else x.loads.push(L);
    }, { regen: false });
    closeSimDialog();
  };
  const root = el('div', { class: 'fdialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons[meta.icon] }), el('div', { class: 'fd-title' }, L.name || meta.label),
      el('button', { class: 'fd-btn ok', title: 'Accept (Enter)', html: icons.check, onclick: ok }),
      el('button', { class: 'fd-btn cancel', title: 'Cancel (Esc)', html: icons.x, onclick: () => closeSimDialog() })),
    body);
  host.append(root);
  paint();
  app.simDialog = {
    ok, cancel: () => closeSimDialog(),
    acceptPick(hit) {
      if (type === 'gravity' || !hit) return;
      const ref = worldFaceRef(hit, t);
      if (ref?.kind !== 'face') return;
      const i = L.faces.findIndex((f) => f.key === ref.key);
      if (i >= 0) L.faces.splice(i, 1); else L.faces.push(stripRef(ref));
      paint(); highlight();
    },
  };
  app.selection = [];
  app.emit('selection');
  if (t.type === 'generative') app.emit('simjob'); else refreshSimViewport(t);
  highlight();
}

// mate connector from a click, in world coordinates (the spin axis)
function connectorWorld(hit, t) {
  const d = hit?.data;
  if (!d) return null;
  let c = null;
  if (d.kind === 'edge' && d.curve === 'circle' && d.center && d.axis) c = { o: d.center, z: d.axis, label: 'circular edge' };
  else if (d.kind === 'edge' && d.curve === 'line' && d.a && d.b) {
    const a = new THREE.Vector3(...d.a), b = new THREE.Vector3(...d.b);
    c = { o: a.clone().add(b).multiplyScalar(0.5).toArray(), z: b.sub(a).normalize().toArray(), label: 'straight edge' };
  } else if (d.kind === 'face' && d.axis && d.axisPt && d.c) {
    // round face (hub, spinner): its own axis, at the face's middle
    const ax = new THREE.Vector3(...d.axis).normalize(), p0 = new THREE.Vector3(...d.axisPt);
    const t = new THREE.Vector3(...d.c).sub(p0).dot(ax);
    c = { o: p0.clone().addScaledVector(ax, t).toArray(), z: ax.toArray(), label: 'round face axis' };
  } else if (d.kind === 'face' && d.c && d.n) c = { o: d.c, z: d.n, label: d.planar ? 'face centre' : 'face' };
  if (!c) return null;
  const as = simAssembly(t);
  if (as && d.inst) {
    const M = solveAssembly(as).mats.get(d.inst);
    if (M) {
      c.o = new THREE.Vector3(...c.o).applyMatrix4(M).toArray();
      c.z = new THREE.Vector3(...c.z).transformDirection(M).toArray();
    }
  }
  c.key = d.key || null;
  return c;
}

export function openAxisDialog(t) {
  closeSimDialog();
  let conn = t.fluid.rotation?.connector ? clone(t.fluid.rotation.connector) : null;
  const host = document.getElementById('dialogHost');
  host.innerHTML = '';
  const box = el('div', { class: 'selbox active' });
  const paint = () => {
    box.innerHTML = '';
    box.append(conn ? el('div', { class: 'item' }, 'Mate connector: ' + conn.label) : el('div', { class: 'ph' }, 'Click a circular edge, a face or a straight edge'));
    vp.setSimGlyphs(conn ? [{ type: 'outlet', color: 0x7c5cd6, keys: conn.key ? [conn.key] : [], arrows: [{ o: conn.o, d: conn.z }] }] : []);
  };
  const ok = () => {
    if (!conn) { toast('Click an edge or face for the axis'); return; }
    commit(() => { const r = tabById(t.id).fluid.rotation; r.connector = conn; r.axis = conn.z; r.origin = conn.o; }, { regen: false });
    closeSimDialog();
  };
  host.append(el('div', { class: 'fdialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.mate || icons.simForce }), el('div', { class: 'fd-title' }, 'Spin axis'),
      el('button', { class: 'fd-btn ok', title: 'Accept (Enter)', html: icons.check, onclick: ok }),
      el('button', { class: 'fd-btn cancel', title: 'Cancel (Esc)', html: icons.x, onclick: () => closeSimDialog() })),
    el('div', { class: 'fd-body' }, el('div', {}, el('div', { class: 'selbox-label' }, 'Mate connector'), box),
      el('div', { class: 'fd-note' }, 'A circular edge (like the propeller hub hole) gives its centre and axis. A face gives its centre and normal. The purple arrow is the axis; positive rpm turns counter-clockwise looking from its tip. Use Flip to reverse it.'))));
  app.simDialog = {
    ok, cancel: () => closeSimDialog(),
    acceptPick(hit) {
      const c = connectorWorld(hit, t);
      if (!c) return;
      conn = c;
      paint();
    },
  };
  app.selection = [];
  app.emit('selection');
  refreshSimViewport(t);
  vp.hoverFilter = ['face', 'edge'];
  paint();
}

// pick the inlet or outlet faces for flow inside
export function openOpeningDialog(t, role) {
  closeSimDialog();
  const meta = OPENING[role];
  const faces = clone(t.fluid.internal?.[role + 's'] || []);
  const host = document.getElementById('dialogHost');
  host.innerHTML = '';
  const box = el('div', { class: 'selbox active' });
  const paint = () => {
    box.innerHTML = '';
    if (!faces.length) box.append(el('div', { class: 'ph' }, role === 'inlet' ? 'Click the face where the fluid goes in' : 'Click the face where the fluid comes out'));
    faces.forEach((f, i) => box.append(el('div', { class: 'item' }, f.label || 'Face',
      el('span', { class: 'x', html: icons.xs, onclick: (e) => { e.stopPropagation(); faces.splice(i, 1); paint(); highlight(); } }))));
  };
  const highlight = () => {
    vp.hoverFilter = ['face'];
    vp.extraHighlight = new Set(faces.map((f) => f.key));
    vp.applyHighlight();
  };
  const ok = () => {
    commit(() => { const x = tabById(t.id); x.fluid.internal[role + 's'] = faces; }, { regen: false });
    closeSimDialog();
  };
  const root = el('div', { class: 'fdialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.simPressure }), el('div', { class: 'fd-title' }, meta.label),
      el('button', { class: 'fd-btn ok', title: 'Accept (Enter)', html: icons.check, onclick: ok }),
      el('button', { class: 'fd-btn cancel', title: 'Cancel (Esc)', html: icons.x, onclick: () => closeSimDialog() })),
    el('div', { class: 'fd-body' }, el('div', {}, el('div', { class: 'selbox-label' }, 'Faces'), box),
      el('div', { class: 'fd-note' }, role === 'inlet'
        ? 'For a tube, click its end face (the ring). Several faces are fine if fluid goes in at several places.'
        : 'Click the end face where the fluid leaves. Every opening of the part must be an inlet or an outlet.')));
  host.append(root);
  paint();
  app.simDialog = {
    ok, cancel: () => closeSimDialog(),
    acceptPick(hit) {
      if (!hit) return;
      const ref = worldFaceRef(hit, t);
      if (ref?.kind !== 'face') return;
      const i = faces.findIndex((f) => f.key === ref.key);
      if (i >= 0) faces.splice(i, 1); else faces.push(stripRef(ref));
      paint(); highlight();
    },
  };
  app.selection = [];
  app.emit('selection');
  refreshSimViewport(t);
  highlight();
}

const stripRef = (r) => ({ kind: 'face', part: r.part, inst: r.inst, c: r.c, n: r.n, planar: r.planar, key: r.key, label: r.label });

export function closeSimDialog() {
  if (!app.simDialog) return;
  app.simDialog = null;
  document.getElementById('dialogHost').innerHTML = '';
  vp.hoverFilter = null;
  vp.extraHighlight = new Set();
  vp.applyHighlight();
  app.emit('simjob');
}

export function simAction(id, t) {
  switch (id) {
    case 'sim.fixed': openLoadDialog(t, 'fixed'); return true;
    case 'sim.force': openLoadDialog(t, 'force'); return true;
    case 'sim.pressure': openLoadDialog(t, 'pressure'); return true;
    case 'sim.gravity': openLoadDialog(t, 'gravity'); return true;
    case 'sim.run': runSim(t); return true;
    default: return false;
  }
}
