// Generative Part tab: mark what to keep, what to avoid and where it is held and loaded; the engine grows the
// lightest stiff shape in the design space (topology optimisation) and returns a smooth printable surface.
import { api, app, commit, contextMenu, displayResult, el, engineFeatures, ico, icons, openGuide, partName, refFromHit, regenStudio,
  rollbackIndex, startFeature, tabById, toast, uid, vp } from '/js/plugin-sdk.js';
import { closeSimDialog, glyphs, openLoadDialog } from '/js/simulation.js';
import { simColor } from '/js/viewport.js';

export const ROLES = {
  design: { label: 'Design space', color: 0x6f9be0, opacity: 0.28, tip: 'Material may grow anywhere inside it' },
  keep: { label: 'Keep', color: 0x3c9a5f, opacity: 1, tip: 'Kept exactly: mounting plates, bosses, interfaces' },
  avoid: { label: 'Avoid', color: 0xc8463c, opacity: 0.4, tip: 'No material here: clearance for bolts, cables, other parts' },
  off: { label: 'Off', color: 0x9aa1a9, opacity: 0.12, tip: 'Not part of the study' },
};
const LOADS = { fixed: ['simFixed', 'Fixed'], force: ['simForce', 'Force'], pressure: ['simPressure', 'Pressure'], gravity: ['simGravity', 'Gravity'], clear: ['genClear', 'Clear face'] };
const VIEWS = { shape: 'Shape', stress: 'Stress (von Mises)', fos: 'Safety factor' };
const UNITS = { stress: 'MPa', fos: '' };

const jobs = {};        // tabId -> job status while running
const results = {};     // tabId -> { result, sig }
const previews = {};    // tabId -> { rev, mesh }
const fetched = new Set();
const ui = { view: 'shape', showSpace: false, adv: false };
let catalog = null;
let fitFor = null;

export const isGen = (t) => t?.type === 'generative';
export const genOfStudio = (st) => (st?.genOf ? tabById(st.genOf) : null);

export function newGenTab(d) {
  const n = d.tabs.filter((t) => t.type === 'generative').length + 1;
  const name = `Generative Part ${n}`;
  const gid = uid('T');
  const st = { id: uid('T'), type: 'partStudio', name: `${name} (parts)`, features: [], rollback: null, partNames: {}, partColors: {}, hidden: {}, genOf: gid };
  const g = { id: gid, type: 'generative', name, studio: st.id, roles: {}, loads: [], material: 'PLA', targetMode: 'fill', fill: 30, targetMass: null,
    minThickness: 0, resolution: 'medium', keepHolesOpen: true, clearLoadFaces: true, level: 0.5 };
  return [g, st];
}

// get_view / set_view of an AI agent: which result is drawn
export function genView(t, spec) {
  const has = results[t.id]?.result?.check?.fields;
  const can = Object.keys(VIEWS).filter((k) => k === 'shape' || has?.[k]), want = spec?.result?.field;
  if (want) {
    if (!can.includes(want)) throw new Error(`The result shows ${can.join(', ')}${has ? '' : ' (run the part first)'}`);
    ui.view = want; ui.showSpace = false;
    refreshGenViewport(t); app.emit('simjob');
  }
  return { field: ui.view, can_show: can };
}

const roleOf = (t, pid) => t.roles?.[pid] || 'design';
const parts = (t) => displayResult(t.studio)?.parts || [];

function signature(t) {
  const st = tabById(t.studio);
  return JSON.stringify([st && engineFeatures(st.features.slice(0, rollbackIndex(st))), t.roles, t.loads, t.material, t.targetMode, t.fill, t.targetMass,
    t.minThickness, t.resolution, t.keepHolesOpen, t.clearLoadFaces, t.iterations]);
}

function request(t) {
  const st = tabById(t.studio);
  const ids = parts(t).map((p) => p.id);
  return { features: engineFeatures(st.features.slice(0, rollbackIndex(st))), roles: Object.fromEntries(ids.map((id) => [id, roleOf(t, id)])),
    partNames: Object.fromEntries(ids.map((id) => [id, partName(st, id)])), loads: t.loads.filter((L) => !L.suppressed),
    material: t.material, customMaterial: t.customMaterial || null, targetMode: t.targetMode, volumeFraction: t.fill, targetMass: t.targetMass,
    minThickness: t.minThickness || 0, resolution: t.resolution, keepHolesOpen: t.keepHolesOpen !== false, clearLoadFaces: t.clearLoadFaces !== false && t.flatLoadFaces !== false, iterations: t.iterations || null,
    level: t.level || 0.5, doc: app.docName, tab: t.id, sig: signature(t) };
}

// ------------------------------------------------------------ viewport
function styleParts(t, { result = false } = {}) {
  wrapPick();
  const anyKeep = parts(t).some((p) => roleOf(t, p.id) === 'keep');
  vp.parts.traverse((o) => {
    const pid = o.userData?.part;
    if (!pid || !o.material) return;
    const r = roleOf(t, pid);
    o.userData.genSoft = anyKeep && r !== 'keep';
    if (result) { o.visible = r === 'keep'; return; }
    const R = ROLES[r];
    if (o.isMesh && !o.userData.keep) { o.material.color.setHex(R.color); o.userData.baseColor = R.color; }
    o.material.transparent = R.opacity < 1;
    o.material.opacity = o.isMesh ? R.opacity : Math.min(1, R.opacity + 0.3);
    o.material.depthWrite = R.opacity >= 1;
  });
}

// See-through parts (design space, avoid, off) must not catch clicks meant for the Keep parts inside them:
// a click first tries the solid parts, and only then the see-through ones.
let pickWrapped = false;
function wrapPick() {
  if (pickWrapped) return;
  pickWrapped = true;
  const base = vp.pick.bind(vp);
  vp.pick = (x, y, accept) => {
    const soft = vp.pickables.filter((o) => o.userData?.genSoft);
    if (!soft.length) return base(x, y, accept);
    const all = vp.pickables;
    vp.pickables = all.filter((o) => !o.userData?.genSoft);
    let h;
    try { h = base(x, y, accept); } finally { vp.pickables = all; }
    return h || base(x, y, accept);
  };
}

const range = (vals) => { let lo = Infinity, hi = -Infinity; for (const v of vals) { if (v < lo) lo = v; if (v > hi) hi = v; } return [lo, hi]; };

function showMesh(m) {
  const n = m.verts.length / 3;
  vp.setSimResult({ verts: m.verts, tris: m.tris, fields: { shape: new Float32Array(n) } }, { field: 'shape', plain: true, min: 0, max: 1, scale: 0 });
}

export function refreshGenViewport(t) {
  const st = tabById(t.studio);
  if (!st) { vp.setStudio(null); vp.setSimResult(null); return; }
  if (!app.results[st.id]) { regenStudio(st); return; }
  if (!fetched.has(t.id)) loadStored(t);
  vp.setStudio(displayResult(st.id), { colors: {}, hidden: {}, datumNames: Object.fromEntries(st.features.filter((f) => f.type === 'plane').map((f) => [f.id, { name: f.name, hidden: true }])) });
  vp.setPlanesVisible({ Top: false, Front: false, Right: false });
  if (fitFor !== t.id && parts(t).length) { fitFor = t.id; vp.fit(false); }
  const job = jobs[t.id], r = results[t.id];
  const editing = !!app.simDialog;
  let legend = false;
  if (!editing && job?.state === 'running' && previews[t.id]?.mesh) {
    showMesh(previews[t.id].mesh);
    vp.parts.visible = true;
    styleParts(t);
    vp.setSimGlyphs([]);
  } else if (!editing && r && !ui.showSpace) {
    const res = r.result;
    const check = res.check;
    if (ui.view !== 'shape' && check?.fields?.[ui.view]) {
      const vals = check.fields[ui.view];
      let [min, max] = range(vals);
      if (ui.view === 'fos') { min = 0; max = Math.min(5, max); }
      vp.setSimResult(check, { field: ui.view, scale: 0, min, max, colormap: ui.view === 'fos' ? 'fos' : 'rainbow' });
      renderLegend(t, min, max);
      legend = true;
    } else showMesh(res.mesh);
    vp.parts.visible = true;
    styleParts(t, { result: true });
    vp.setSimGlyphs([]);
  } else {
    vp.setSimResult(null);
    styleParts(t);
    vp.setSimGlyphs(glyphs(t));
  }
  if (!legend) document.getElementById('simLegend')?.remove();
  vp.requestRender();
}

function renderLegend(t, min, max) {
  let box = document.getElementById('simLegend');
  if (!box) { box = el('div', { id: 'simLegend' }); document.getElementById('viewport').append(box); }
  const isFos = ui.view === 'fos';
  const stops = [];
  for (let i = 0; i <= 10; i++) stops.push(`#${simColor(isFos ? i / 10 : 1 - i / 10).getHexString()} ${i * 10}%`);
  const ticks = [];
  for (let i = 0; i <= 5; i++) ticks.push(el('div', { class: 'tick' }, fmt(max - (max - min) * (i / 5), 2) + (isFos && i === 0 && max >= 5 ? '+' : '')));
  box.innerHTML = '';
  box.append(viewSelect(t), el('div', { class: 'legend-body' },
    el('div', { class: 'bar', style: { background: `linear-gradient(to bottom, ${stops.join(',')})` } }),
    el('div', { class: 'ticks' }, ...ticks)), el('div', { class: 'unit' }, UNITS[ui.view]),
    el('div', { class: 'probe', id: 'simProbe' }, 'Hover the shape to probe'));
}

export function genHover(x, y) {
  const p = document.getElementById('simProbe');
  if (!p || !vp.simMesh || ui.view === 'shape') return;
  const h = vp.simProbe(x, y);
  p.textContent = h ? `${fmt(h.value, 2)} ${UNITS[ui.view]}` : 'Hover the shape to probe';
}

const fmt = (v, d) => (Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) : v.toFixed(d));

function viewSelect(t) {
  const has = results[t.id]?.result?.check?.fields;
  return el('select', { onchange: (e) => { ui.view = e.target.value; ui.showSpace = false; refreshGenViewport(t); app.emit('simjob'); } },
    ...Object.entries(VIEWS).filter(([k]) => k === 'shape' || has?.[k]).map(([k, l]) => el('option', { value: k, selected: k === ui.view }, l)));
}

// ------------------------------------------------------------ stored result (survives a reload)
async function loadStored(t) {
  fetched.add(t.id);
  try {
    const r = await api(`/api/gen/result?doc=${encodeURIComponent(app.docName)}&tab=${encodeURIComponent(t.id)}`);
    if (r.result && !results[t.id]) { results[t.id] = { result: r.result, sig: r.result.sig || null }; app.emit('simjob'); }
  } catch { /* none */ }
}

// ------------------------------------------------------------ panel
export async function loadGenCatalog() {
  if (!catalog) { try { catalog = await api('/api/sim/catalog'); } catch { catalog = { materials: [] }; } }
  return catalog;
}

export function renderGenPanel(t, p) {
  if (!catalog) loadGenCatalog().then(() => app.emit('simjob'));
  const st = tabById(t.studio);
  const set = (fn) => commit(() => fn(tabById(t.id)), { regen: false });
  const field = (label, ctrl, hint) => el('div', { class: 'sim-field', title: hint || '' }, el('label', {}, label), ctrl);
  const num = (val, onset, attrs = {}) => el('input', { type: 'number', value: val ?? '', step: attrs.step || 'any', min: attrs.min, max: attrs.max, placeholder: attrs.placeholder || '',
    onchange: (e) => { const v = e.target.value === '' ? null : Number(e.target.value); if (v === null || Number.isFinite(v)) onset(v); } });
  const select = (val, opts, onset) => el('select', { onchange: (e) => onset(e.target.value) }, ...opts.map(([k, l]) => el('option', { value: k, selected: k === val }, l)));
  const sec = (n, txt) => el('div', { class: 'sim-sec' }, el('span', { class: 'step' }, String(n)), txt);

  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Generative Part')));
  const body = el('div', { class: 'sim-panel gen-panel' });
  p.append(body);
  body.append(el('button', { class: 'sim-howto', onclick: () => openGuide('generative') }, 'How to set this up →'));

  // 1. parts and their roles
  body.append(sec(1, 'Parts'));
  body.append(el('div', { class: 'sim-addloads' },
    el('button', { class: 'btn', title: 'Sketch, extrude or import parts in this tab', onclick: () => editParts(t) }, ico('partStudio'), 'Edit parts'),
    el('button', { class: 'btn', title: 'Link parts from another Part Design (they stay up to date)', onclick: () => editParts(t, 'derived') }, ico('derived'), 'From another tab')));
  const ps = parts(t);
  if (!st) body.append(el('div', { class: 'sim-warn' }, 'The parts of this tab are missing.'));
  else if (!ps.length) body.append(el('div', { class: 'sim-note' }, 'Make a block for the space the part may fill (the design space), and the bits it must keep, such as mounting plates and bolt bosses. Or bring parts in from another tab.'));
  const box = el('div', { class: 'gen-roles' });
  for (const pt of ps) {
    const r = roleOf(t, pt.id);
    box.append(el('div', { class: 'gen-role' },
      el('span', { class: 'swatch', style: { background: '#' + ROLES[r].color.toString(16).padStart(6, '0'), opacity: Math.max(0.45, ROLES[r].opacity) } }),
      el('span', { class: 'name', title: partName(st, pt.id) }, partName(st, pt.id)),
      select(r, Object.entries(ROLES).map(([k, R]) => [k, R.label]), (v) => set((x) => { (x.roles ||= {})[pt.id] = v; }))));
  }
  if (ps.length) body.append(box);
  if (ps.length && !ps.some((pt) => roleOf(t, pt.id) === 'design')) body.append(el('div', { class: 'sim-warn' }, 'Mark at least one part as the design space.'));

  // 2. supports and loads
  body.append(sec(2, 'Hold it and load it'));
  body.append(el('div', { class: 'sim-addloads' }, ...Object.entries(LOADS).map(([ty, [icon, label]]) =>
    el('button', { class: 'btn', title: ty === 'gravity' ? 'Weight of the part' : ty === 'clear' ? 'Faces of Keep parts that must stay bare: a flat face stays flat, a round one stays round' : 'Select faces in the model, then click', onclick: () => openLoadDialog(t, ty) },
      el('span', { class: 'ico', html: icons[icon] }), label))));
  const list = el('div', { class: 'sim-loads' });
  t.loads.forEach((L, i) => {
    const [icon, label] = LOADS[L.type] || LOADS.clear;
    const val = L.type === 'fixed' || L.type === 'clear' || L.type === 'flat' ? `${L.faces.length} face${L.faces.length === 1 ? '' : 's'}` : `${L.value} ${{ force: 'N', pressure: 'MPa', gravity: 'g' }[L.type]}`;
    list.append(el('div', { class: 'row' + (L.suppressed ? ' suppressed' : ''), title: 'Double-click to edit', ondblclick: () => openLoadDialog(t, L.type, i) },
      el('span', { class: 'ico', html: icons[icon] }), el('span', { class: 'name' }, L.name || label), el('span', { class: 'val' }, val),
      el('button', { class: 'icon-btn', title: 'Edit', html: icons.edit, onclick: () => openLoadDialog(t, L.type, i) }),
      el('button', { class: 'icon-btn', title: 'Delete', html: icons.trash, onclick: () => set((x) => { x.loads.splice(i, 1); }) })));
  });
  if (t.loads.length) body.append(list);
  else body.append(el('div', { class: 'sim-note' }, 'Faces of Keep parts make good supports and load points: the shape grows to join them.'));

  // 3. goal
  body.append(sec(3, 'Goal'));
  const mats = catalog?.materials || [];
  body.append(field('Material', el('select', { onchange: (e) => set((x) => { x.material = e.target.value; }) },
    ...[['3D printing', mats.filter((m) => m.printed)], ['Resin, metal, wood', mats.filter((m) => !m.printed)]].map(([g, ms]) =>
      el('optgroup', { label: g }, ...ms.map((m) => el('option', { value: m.id, selected: m.id === t.material }, m.name))))),
  'The shape is solid material; the strength check uses this material'));
  body.append(el('div', { class: 'sim-seg' }, ...[['fill', 'Fill %'], ['mass', 'Target mass']].map(([k, l]) =>
    el('button', { class: 'seg' + ((t.targetMode || 'fill') === k ? ' on' : ''), onclick: () => set((x) => { x.targetMode = k; }) }, l))));
  if ((t.targetMode || 'fill') === 'fill') {
    body.append(field('Fill of design space', el('div', { class: 'gen-slider' },
      el('input', { type: 'range', min: 5, max: 70, step: 1, value: t.fill ?? 30, oninput: (e) => { e.target.nextSibling.textContent = e.target.value + ' %'; },
        onchange: (e) => set((x) => { x.fill = Number(e.target.value); }) }), el('span', {}, `${t.fill ?? 30} %`)),
    'How much of the design space the result may fill. Less is lighter but bends more.'));
  } else body.append(field('Target mass (g)', num(t.targetMass, (v) => set((x) => { x.targetMass = v; }), { min: 0.1, placeholder: 'e.g. 40' }), 'Mass of the whole result, Keep parts included'));
  body.append(field('Thinnest member (mm)', num(t.minThickness || null, (v) => set((x) => { x.minThickness = v || 0; }), { min: 0, step: 0.5, placeholder: 'auto' }),
    'Keeps struts at least this thick, e.g. 3 walls of your nozzle. Blank: about two cells of the grid.'));
  body.append(field('Resolution', select(t.resolution || 'medium', [['coarse', 'Coarse (fast, about a minute)'], ['medium', 'Medium'], ['fine', 'Fine (slow, most detail)']],
    (v) => set((x) => { x.resolution = v; }))));
  body.append(el('details', { class: 'sim-adv', open: ui.adv, ontoggle: (e) => { ui.adv = e.target.open; } }, el('summary', {}, 'More settings'),
    el('label', { class: 'check', title: 'Round holes in Keep parts stay open, so bolts still fit' }, el('input', { type: 'checkbox', checked: t.keepHolesOpen !== false,
      onchange: (e) => set((x) => { x.keepHolesOpen = e.target.checked; }) }), 'Keep holes in Keep parts open'),
    el('label', { class: 'check', title: 'No material grows over the faces of Keep parts that carry a support or a load, so they stay bare (flat faces flat, round faces round)' },
      el('input', { type: 'checkbox', checked: t.clearLoadFaces !== false && t.flatLoadFaces !== false, onchange: (e) => set((x) => { x.clearLoadFaces = e.target.checked; delete x.flatLoadFaces; }) }),
      'Keep support and load faces clear'),
    field('Iterations', num(t.iterations || null, (v) => set((x) => { x.iterations = v ? Math.max(5, Math.round(v)) : null; }), { min: 5, step: 5, placeholder: '80' }))));

  // 4. run
  const job = jobs[t.id];
  const running = job?.state === 'running';
  body.append(sec(4, 'Generate'));
  body.append(el('button', { class: 'btn primary sim-run', disabled: running, onclick: () => runGen(t) }, el('span', { class: 'ico', html: icons.simRun }), running ? 'Generating…' : 'Generate'));
  if (job) {
    if (running) {
      body.append(el('div', { class: 'sim-progress' },
        el('div', { class: 'sim-stage' }, el('span', {}, job.stage || ''), el('b', {}, `${Math.round((job.progress || 0) * 100)}%`)),
        el('div', { class: 'bar' }, el('div', { class: 'fill', style: { width: `${Math.round((job.progress || 0) * 100)}%` } })),
        el('button', { class: 'btn', onclick: () => api(`/api/sim/cancel?id=${job.id}`, {}).catch(() => {}) }, 'Cancel')));
      const L = job.live || {};
      const rows = [['Elapsed', `${(job.elapsed || 0).toFixed(0)} s`]];
      if (L.iteration) rows.push(['Step', String(L.iteration)]);
      if (L.volume != null) rows.push(['Fill now', `${(L.volume * 100).toFixed(0)} %`]);
      body.append(...rows.map(([k, v]) => statRow(k, v)));
      const s = job.series?.compliance;
      if (s?.length > 2) body.append(chart(s));
    } else if (job.state === 'error') body.append(el('div', { class: 'sim-warn' }, job.error || 'Failed'));
    else if (job.state === 'cancelled') body.append(el('div', { class: 'sim-note' }, 'Cancelled.'));
  }

  // 5. result
  const r = results[t.id];
  if (r && !running) {
    const res = r.result, s = res.summary || {};
    body.append(sec(5, 'Result'));
    if (r.sig && r.sig !== signature(t)) body.append(el('div', { class: 'sim-warn' }, 'The setup changed since this result. Generate again to update it.'));
    body.append(statRow('Mass', `${fmt(s.mass, 1)} g`), statRow('Volume', `${fmt(s.volume / 1000, 2)} cm³`), statRow('Material', s.material || ''));
    if (s.minFos != null) {
      body.append(statRow('Lowest safety factor', fmt(s.minFos, 2)), statRow('Highest stress', `${fmt(s.maxStress, 1)} MPa`), statRow('Largest deflection', `${fmt(s.maxDisp, 3)} mm`));
      if (s.minFos < 1) body.append(el('div', { class: 'sim-warn' }, 'It would break under this load: raise the fill or the target mass.'));
      if (res.check && Math.abs((res.checkLevel ?? s.level) - s.level) > 1e-6) body.append(el('div', { class: 'sim-note' }, 'The strength check is for the threshold the study ran with. Generate again to check this one.'));
    } else if (s.checkError) body.append(el('div', { class: 'sim-note' }, 'Strength check skipped: ' + s.checkError));
    body.append(field('Show', viewSelect(t)));
    const lvl = el('span', {}, (s.level ?? 0.5).toFixed(2));
    body.append(field('Threshold', el('div', { class: 'gen-slider' },
      el('input', { type: 'range', min: 0.2, max: 0.8, step: 0.02, value: s.level ?? 0.5, oninput: (e) => { lvl.textContent = Number(e.target.value).toFixed(2); },
        onchange: (e) => resurface(t, Number(e.target.value)) }), lvl),
    'Lower keeps thinner members (heavier), higher trims them (lighter). Re-extracts the surface without solving again.'));
    body.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: ui.showSpace, onchange: (e) => { ui.showSpace = e.target.checked; refreshGenViewport(t); } }), 'Show the setup instead of the result'));
    body.append(el('div', { class: 'sim-addloads gen-out' },
      el('button', { class: 'btn primary', title: 'Add the shape to a Part Design as an imported body (then insert it into an Assembly)', onclick: (e) => toPartMenu(e, t) }, ico('partStudio'), 'To Part Design'),
      el('button', { class: 'btn', onclick: (e) => exportMenu(e, t) }, ico('print'), 'Export / print')));
  }
}

const statRow = (k, v) => el('div', { class: 'sim-stat' }, el('span', {}, k), el('b', {}, v));

function chart(series) {
  const W = 220, H = 70;
  const ys = series.map((q) => q[1]), xs = series.map((q) => q[0]);
  const lo = Math.min(...ys), hi = Math.max(...ys), x1 = Math.max(...xs);
  const d = series.map(([x, y], i) => `${i ? 'L' : 'M'}${(x / x1 * W).toFixed(1)},${(H - 3 - (y - lo) / ((hi - lo) || 1) * (H - 6)).toFixed(1)}`).join('');
  return el('div', { class: 'sim-chart', html: `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}"><path d="${d}" fill="none" stroke="#2f6fd6" stroke-width="1.4"/></svg><div class="leg">Flexibility (lower is stiffer) over the steps</div>` });
}

// ------------------------------------------------------------ editing the parts (the tab's own Part Design)
export function editParts(t, feature) {
  const st = tabById(t.studio);
  if (!st) return;
  closeSimDialog();
  app.switchTab(st.id);
  if (feature) setTimeout(() => startFeature(feature, tabById(st.id), feature === 'derived' ? { doc: app.docName } : {}), 50);
}

// ------------------------------------------------------------ running
const timers = {};
export async function runGen(t) {
  if (jobs[t.id]?.state === 'running') return;
  const st = tabById(t.studio);
  if (!st) return;
  if (!parts(t).some((p) => roleOf(t, p.id) === 'design')) { toast('Mark a part as the design space'); return; }
  if (!t.loads.some((L) => L.type === 'fixed' && !L.suppressed)) { toast('Add a Fixed support first'); return; }
  if (!t.loads.some((L) => L.type !== 'fixed' && L.type !== 'clear' && L.type !== 'flat' && !L.suppressed)) { toast('Add a Force, Pressure or Gravity load'); return; }
  if (t.targetMode === 'mass' && !(t.targetMass > 0)) { toast('Enter a target mass'); return; }
  closeSimDialog();
  try {
    const j = await api('/api/gen/run', request(t));
    jobs[t.id] = { ...j, sig: signature(t) };
    previews[t.id] = { rev: 0, mesh: null };
    ui.showSpace = false;
    app.emit('simjob');
    poll(t.id);
  } catch (e) { toast(e.message, 5000); }
}

async function poll(tabId) {
  clearTimeout(timers[tabId]);
  const j = jobs[tabId];
  if (!j || j.state !== 'running') return;
  try {
    const s = await api(`/api/sim/job?id=${j.id}`);
    jobs[tabId] = { ...s, sig: j.sig };
    if (s.state === 'running' && (s.live?.preview || 0) !== (previews[tabId]?.rev || 0)) {
      const pv = await api(`/api/gen/preview?id=${j.id}&have=${previews[tabId]?.rev || 0}`);
      if (pv.mesh) previews[tabId] = { rev: pv.rev, mesh: pv.mesh };
    }
    if (s.state === 'done') {
      results[tabId] = { result: s.result, sig: j.sig };
      s.result.checkLevel ??= s.result.summary?.level;
      delete jobs[tabId].result;
      delete previews[tabId];
      ui.view = 'shape';
      toast('Generative Part finished');
    } else if (s.state !== 'running') delete previews[tabId];
    app.emit('simjob');
  } catch (e) {
    if (/unknown job/.test(e.message)) { delete jobs[tabId]; app.emit('simjob'); return; }
  }
  if (jobs[tabId]?.state === 'running') timers[tabId] = setTimeout(() => poll(tabId), 700);
}

// a run started by an AI agent: follow it
const adopted = new Set();
export function adoptGenJob(tabId, jobId) {
  if (adopted.has(jobId) || jobs[tabId]?.id === jobId) return;
  adopted.add(jobId);
  jobs[tabId] = { id: jobId, state: 'running', progress: 0, stage: 'Starting', elapsed: 0, log: [], live: {}, sig: signature(tabById(tabId)) };
  previews[tabId] = { rev: 0, mesh: null };
  app.emit('simjob');
  poll(tabId);
}

// ------------------------------------------------------------ threshold
let surfSeq = 0;
async function resurface(t, level) {
  const r = results[t.id];
  if (!r?.result?.field) { toast('Generate again to use the threshold'); return; }
  const seq = ++surfSeq;
  commit(() => { tabById(t.id).level = level; }, { regen: false });
  const req = { ...request(t), field: r.result.field, level };
  try {
    const out = await api('/api/gen/surface', req);
    if (seq !== surfSeq) return;
    r.result.mesh = out.mesh;
    Object.assign(r.result.summary, { level: out.level, volume: out.volume, mass: out.mass, triangles: out.triangles });
    if (ui.view !== 'shape' && Math.abs((r.result.checkLevel ?? level) - level) > 1e-6) ui.view = 'shape';
    app.emit('simjob');
  } catch (e) { toast(e.message, 4000); }
}

// ------------------------------------------------------------ output
const fileName = (t) => (t.name || 'Generative part').replace(/[^\w\- ]/g, '_');

async function genFile(t, body) {
  const mesh = results[t.id]?.result?.mesh;
  const r = await fetch('/api/gen/file', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mesh, name: fileName(t), ...body }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r;
}

async function exportMenu(e, t) {
  const rect = e.currentTarget.getBoundingClientRect();
  let slicers = [];
  try { slicers = await api('/api/slicers'); } catch { /* none */ }
  const download = (format) => async () => {
    try {
      const blob = await (await genFile(t, { format })).blob();
      const a = el('a', { href: URL.createObjectURL(blob), download: `${fileName(t)}.${format}` });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    } catch (err) { toast(err.message); }
  };
  contextMenu(rect.left, rect.bottom + 2, [
    { label: 'Download STL', icon: 'export', action: download('stl') },
    { label: 'Download 3MF', icon: 'export', action: download('3mf') },
    ...(slicers.length ? ['-', { header: 'Open in a slicer' }, ...slicers.map((s) => ({ label: s.name, icon: 'print', action: async () => {
      toast(`Opening in ${s.name}…`, 4000);
      try { await (await genFile(t, { format: '3mf', action: 'slicer', slicer: s.id })).json(); } catch (err) { toast(err.message); }
    } }))] : []),
  ]);
}

function toPartMenu(e, t) {
  const rect = e.currentTarget.getBoundingClientRect();
  const targets = app.doc.tabs.filter((x) => x.type === 'partStudio' && !x.genOf);
  contextMenu(rect.left, rect.bottom + 2, [
    { label: 'New Part Design', icon: 'plus', action: () => toPart(t, null) },
    ...(targets.length ? ['-', { header: 'Add to' }, ...targets.map((x) => ({ label: x.name, icon: 'partStudio', action: () => toPart(t, x.id) }))] : []),
  ]);
}

async function toPart(t, studioId) {
  toast('Saving the shape…', 4000);
  let up;
  try { up = await (await genFile(t, { format: 'stl', action: 'store' })).json(); } catch (err) { toast(err.message); return; }
  const f = { id: uid('F'), type: 'import', name: t.name, file: up.file, label: up.name, units: 'mm', placement: 'file', bodies: 'one',
    position: [0, 0, 0], rotation: [0, 0, 0], maxTriangles: 60000 };
  commit((d) => {
    let st = studioId && d.tabs.find((x) => x.id === studioId);
    if (!st) {
      const n = d.tabs.filter((x) => x.type === 'partStudio' && !x.genOf).length + 1;
      st = { id: uid('T'), type: 'partStudio', name: `Part Design ${n}`, features: [], rollback: null, partNames: {}, partColors: {}, hidden: {} };
      d.tabs.splice(d.tabs.findIndex((x) => x.id === t.id) + 1, 0, st);
    }
    st.features.splice(rollbackIndex(st), 0, f);
    app.activeTabId = st.id;
    d.activeTab = st.id;
  });
  toast(`Added "${t.name}" as an imported body. Insert it into an Assembly from there.`, 5000);
}

// ------------------------------------------------------------ picking, menus, actions
export function genPickRef(hit, t) {
  const st = tabById(t.studio);
  return hit && st ? refFromHit(hit, st) : null;
}

export function genContextMenu(e, hit, t) {
  const ref = genPickRef(hit, t);
  const faces = ref?.kind === 'face' ? (app.selection.some((s) => s.key === ref.key) ? app.selection : [ref]) : app.selection;
  const pick = (type) => () => { app.selection = faces.filter((s) => s.kind === 'face'); openLoadDialog(t, type); };
  const items = [];
  if (ref?.part) {
    items.push({ header: partName(tabById(t.studio), ref.part) });
    for (const [k, R] of Object.entries(ROLES)) items.push({ label: R.label, icon: roleOf(t, ref.part) === k ? 'check' : 'part', action: () => commit(() => { (tabById(t.id).roles ||= {})[ref.part] = k; }, { regen: false }) });
    items.push('-');
  }
  items.push({ label: 'Fixed support', icon: 'simFixed', action: pick('fixed') }, { label: 'Force', icon: 'simForce', action: pick('force') },
    { label: 'Pressure', icon: 'simPressure', action: pick('pressure') }, { label: 'Clear face', icon: 'genClear', action: pick('clear') }, '-',
    { label: 'Edit parts', icon: 'partStudio', action: () => editParts(t) },
    { label: 'Generate', icon: 'simRun', action: () => runGen(t) },
    { label: 'Zoom to fit', icon: 'fit', kbd: 'F', action: () => vp.fit() });
  contextMenu(e.clientX, e.clientY, items);
}

export function genAction(id, t) {
  switch (id) {
    case 'gen.parts': editParts(t); return true;
    case 'gen.derive': editParts(t, 'derived'); return true;
    case 'gen.fixed': openLoadDialog(t, 'fixed'); return true;
    case 'gen.force': openLoadDialog(t, 'force'); return true;
    case 'gen.pressure': openLoadDialog(t, 'pressure'); return true;
    case 'gen.gravity': openLoadDialog(t, 'gravity'); return true;
    case 'gen.clear': openLoadDialog(t, 'clear'); return true;
    case 'gen.run': runGen(t); return true;
    default: return false;
  }
}
