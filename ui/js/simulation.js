// Simulation tab: structural (CalculiX, 3D-print aware) and fluid (OpenFOAM) studies of a Part Studio.
import { app, commit, displayResult, engineFeatures, partName, regenStudio, rollbackIndex, tabById } from './state.js';
import { solveAssembly } from './assembly.js';
import * as THREE from 'three';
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
};
const FIELDS = {
  stress: { label: 'Stress (von Mises)', unit: 'MPa', digits: 2, kind: 'structural' },
  disp: { label: 'Displacement', unit: 'mm', digits: 4, kind: 'structural' },
  fos: { label: 'Safety factor', unit: '', digits: 2, kind: 'structural' },
  pressure: { label: 'Surface pressure', unit: 'Pa', digits: 1, kind: 'fluid' },
  speed: { label: 'Flow speed (slice)', unit: 'm/s', digits: 2, kind: 'fluid' },
};

let catalog = null;
const ui = { field: 'stress', scale: null, showResults: true, logOpen: false };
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

// A simulation can study a Part Studio or a whole Assembly (instances placed by their mates).
export const simAssembly = (t) => (t.assembly && tabById(t.assembly)?.type === 'assembly' ? tabById(t.assembly) : null);

function assemblyBodies(t, as) {
  const { mats } = solveAssembly(as);
  return as.instances.filter((i) => !i.hidden && (!t.parts || t.parts.includes(i.id))).map((i) => {
    const st = tabById(i.studio);
    return { features: engineFeatures(st.features.slice(0, rollbackIndex(st))), part: i.part, name: i.name,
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
    if (missing.length) { missing.forEach((sid) => regenStudio(tabById(sid))); return; }
    const { mats } = solveAssembly(as);
    vp.setAssembly(as.instances.filter((i) => !t.parts || t.parts.includes(i.id)), (inst) => {
      const p = app.results[inst.studio]?.parts?.find((x) => x.id === inst.part);
      return p ? { data: p, color: null } : null;
    }, mats);
  } else {
  if (!st) { vp.setStudio(null); vp.setSimResult(null); return; }
  if (!app.results[st.id]) { regenStudio(st); return; }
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
    if (res.kind === 'fluid') {
      const onSlice = ui.field === 'speed' && res.slice;
      const vals = onSlice ? res.slice.fields.speed : res.fields.pressure;
      const min = Math.min(...vals), max = Math.max(...vals);
      vp.setSimResult(res, { field: 'pressure', scale: 0, colormap: 'rainbow', min, max, plain: onSlice,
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
    vp.setSimResult(null);
    renderLegend(null);
    vp.setSimGlyphs(glyphs(t));
  }
}

function deformScale(res) {
  if (ui.scale === 0) return 0;
  const maxU = res.summary.maxDisp || 0;
  if (!maxU) return 0;
  const size = vp.sceneSize() || 50;
  const auto = (size * 0.06) / maxU;                // largest deflection shown as ~6% of the model
  return ui.scale == null ? auto : ui.scale === 1 ? 1 : auto * ui.scale;
}

function glyphs(t) {
  const res = displayResult(t.studio);
  const center = () => {
    const bb = (res?.parts || []).reduce((a, p) => (p.bbox ? [Math.min(a[0], p.bbox[0]), Math.min(a[1], p.bbox[1]), Math.min(a[2], p.bbox[2]),
      Math.max(a[3], p.bbox[3]), Math.max(a[4], p.bbox[4]), Math.max(a[5], p.bbox[5])] : a), [1e9, 1e9, 1e9, -1e9, -1e9, -1e9]);
    return [(bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2];
  };
  return t.loads.filter((L) => !L.suppressed).map((L) => {
    const meta = LOAD_META[L.type];
    const g = { type: L.type, color: meta.color, keys: (L.faces || []).map((f) => f.key), arrows: [] };
    if (L.type === 'gravity') g.arrows.push({ o: center(), d: axisVec(L.direction || '-z') });
    else if (L.type !== 'fixed') {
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
    ...[['structural', 'Strength'], ['fluid', 'Airflow']].map(([k, l]) => el('button', { class: 'seg' + (t.kind === k ? ' on' : ''),
      onclick: () => { if (t.kind !== k) set((x) => { x.kind = k; }); } }, l)));
  body.append(seg);
  const asms = app.doc.tabs.filter((x) => x.type === 'assembly' && x.instances?.length);
  const as = simAssembly(t);
  if (studios.length > 1 || asms.length) {
    body.append(field('Model', select(as ? 'A:' + as.id : 'S:' + t.studio, [...studios.map((s) => ['S:' + s.id, s.name]), ...asms.map((a) => ['A:' + a.id, `${a.name} (assembly)`])],
      (v) => set((x) => { const [k, id] = v.split(':'); if (k === 'A') { x.assembly = id; } else { x.assembly = null; x.studio = id; } x.parts = null; x.loads = []; x.partMaterials = {}; })),
      'Simulate a Part Studio, or an Assembly: its parts are placed by their mates and bonded where they touch, so one part can pull on another'));
  }
  // the bodies in the study: parts of the Part Studio, or instances of the Assembly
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
    body.append(el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, '1'), 'Flow'),
      field('Fluid', select(fl.medium, (catalog?.fluids || []).map((f) => [f.id, f.name]), (v) => F((q) => { q.medium = v; }))),
      field('Speed', el('div', { class: 'sim-unit' }, num(fl.speed, (v) => F((q) => { q.speed = v; }), { min: 0, step: 1 }), el('span', {}, 'm/s'),
        el('span', { class: 'muted' }, `≈ ${Math.round(fl.speed * 3.6)} km/h`))),
      field('Flows toward', select(fl.direction, [['x', '+X'], ['-x', '−X'], ['y', '+Y'], ['-y', '−Y'], ['z', '+Z (upward)'], ['-z', '−Z (downward)']], (v) => F((q) => { q.direction = v; }))),
      advanced('advFluid',
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: fl.ground, onchange: (e) => F((q) => { q.ground = e.target.checked; }) }), 'Ground under the part (car on a road)'),
        field('Mesh', select(fl.quality, [['coarse', 'Coarse (fastest)'], ['medium', 'Medium'], ['fine', 'Fine (most accurate)']], (v) => F((q) => { q.quality = v; }))),
        // rotating parts: propellers, fans, rotors (moving reference frame)
        el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!fl.rotation, onchange: (e) => F((q) => { q.rotation = e.target.checked ? { rpm: 5000, axis: 'z' } : null; }) }), 'It spins (propeller, fan, rotor)'),
        fl.rotation ? el('div', { class: 'sim-sub' },
          field('Speed (rpm)', num(fl.rotation.rpm, (v) => F((q) => { q.rotation.rpm = v; }), { step: 100 }), 'Positive = counter-clockwise looking from +axis (right-hand rule)'),
          field('Spin axis', select(fl.rotation.axis || 'z', [['x', 'X'], ['y', 'Y'], ['z', 'Z']], (v) => F((q) => { q.rotation.axis = v; }))),
          field('Axis through (mm)', el('div', { class: 'sim-xyz' }, ...[0, 1, 2].map((k) => num(fl.rotation.origin?.[k] ?? 0, (v) => F((q) => { q.rotation.origin = [...(q.rotation.origin || [0, 0, 0])]; q.rotation.origin[k] = v; }))))),
          field('Rotor radius (mm)', num(fl.rotation.radius || '', (v) => F((q) => { q.rotation.radius = v > 0 ? v : null; }), { min: 0 }), 'Blank = just around the part')) : '',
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
          field('Reference area (mm²)', num(fl.ref_area || '', (v) => F((q) => { q.ref_area = v > 0 ? v : null; }), { min: 0 }), 'For Cd and Cl. Blank = frontal area estimate'))));
    if (!catalog?.tools?.openfoam) body.append(el('div', { class: 'sim-warn' }, catalog?.tools?.openfoamNote || 'OpenFOAM was not found on this computer, so airflow uses a rough preview.'));
  }

  // run + progress + results
  const job = jobs[t.id];
  const r = results[t.id];
  const stale = r && r.sig !== signature(t);
  body.append(el('div', { class: 'sim-sec' }, 'Run'));
  if (job && job.state === 'running') {
    const pct = Math.round(job.progress * 100);
    body.append(el('div', { class: 'sim-progress' },
      el('div', { class: 'sim-stage' }, el('span', {}, job.stage), el('b', {}, pct + '%')),
      el('div', { class: 'bar' }, el('div', { class: 'fill', style: { width: pct + '%' } })),
      el('div', { class: 'sim-live' }, ...liveRows(job)),
      job.series?.residuals ? residualChart(job.series) : '',
      el('button', { class: 'btn', onclick: () => cancelRun(t) }, 'Cancel')));
  } else {
    const need = t.kind === 'structural' && (!t.loads.some((L) => L.type === 'fixed' && !L.suppressed) ? 'Add a Fixed support'
      : !t.loads.some((L) => L.type !== 'fixed' && !L.suppressed) ? 'Add a Force, Pressure or Gravity' : null);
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
    body.append(el('div', { class: 'sim-sec' }, 'Results' + (stale ? ' (out of date — run again)' : '')));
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
        s.approximate ? el('div', { class: 'sim-warn' }, 'Preview engine: approximate picture only. Run Strata with FreeCAD for a real analysis.') : ''));
    } else {
      body.append(el('div', { class: 'sim-summary' },
        ...(s.rotor ? [statRow('Thrust', `${fmt(s.rotor.thrust, 3)} N`), statRow('Torque', `${fmt(s.rotor.torque * 1000, 1)} N·mm`),
          statRow('Shaft power', `${fmt(s.rotor.power, 2)} W`), s.rotor.efficiency != null ? statRow('Efficiency', `${fmt(s.rotor.efficiency * 100, 1)} %`) : '',
          s.rotor.figure_of_merit != null ? statRow('Figure of merit', fmt(s.rotor.figure_of_merit, 3)) : '', s.rotor.ct != null ? statRow('Ct / Cp', `${fmt(s.rotor.ct, 4)} / ${fmt(s.rotor.cp, 4)}`) : ''] : []),
        statRow('Drag', `${fmt(s.drag, 3)} N`), statRow('Lift', `${fmt(s.lift, 3)} N`), s.side != null ? statRow('Side force', `${fmt(s.side, 3)} N`) : '',
        s.cd != null ? statRow('Drag coefficient Cd', fmt(s.cd, 3)) : '', statRow('Frontal area (est.)', `${fmt(s.area, 1)} mm²`),
        s.cells ? statRow('Cells', s.cells.toLocaleString()) : '', s.iterations ? statRow('Iterations', String(s.iterations)) : '',
        statRow('Solve time', `${s.time} s`),
        s.approximate ? el('div', { class: 'sim-warn' }, 'Preview: approximate picture only. Install OpenFOAM for a real flow simulation.') : ''));
    }
    body.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: ui.showResults, onchange: (e) => { ui.showResults = e.target.checked; refreshSimViewport(t); } }), 'Show results on the model'));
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
  return rows.map(([k, v]) => statRow(k, v));
}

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
export async function runSim(t) {
  if (jobs[t.id]?.state === 'running') return;
  const st = tabById(t.studio);
  const as = simAssembly(t);
  if (!st && !as) { toast('Choose a Part Studio or an Assembly'); return; }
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
    if (adopted.has(jobId) || jobs[tabId]?.id === jobId || !tabById(tabId)) continue;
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
    if (!L.faces.length) box.append(el('div', { class: 'ph' }, type === 'fixed' ? 'Faces to hold fixed' : 'Faces the load acts on'));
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
  if (type !== 'fixed') {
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
