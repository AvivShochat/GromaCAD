// Library tabs: standard parts (screws, nuts, washers, electronics...), imported models and your own
// models, each with parameters. Each item is a small Part Design; "Edit model" opens it with the normal tools.
import { app, commit, configId, displayResult, itemDefaults, itemValues, parseConfig, partName, regenStudio, tabById } from './state.js';
import { icons } from './icons.js';
import { api, contextMenu, el, ico, modal, prompt, toast, uid } from './util.js';

export let CATALOG = [];
export async function loadStandards() {
  try { CATALOG = (await api('/api/standards', {})).catalog || []; } catch { CATALOG = []; }
  return CATALOG;
}

const ui = { filter: '', closed: {} };
const refresh = () => app.emit('libchange');

export const selectedItem = (t) => {
  const items = t.items || [];
  const id = (app.libSel ||= {})[t.id];
  return items.find((i) => i.id === id) || items[0] || null;
};
// the id that is shown: the item with the parameter values picked in the panel
export function previewId(it) {
  const vals = (app.libValues ||= {})[it.id];
  if (!vals) return it.id;
  const def = itemDefaults(it);
  const diff = Object.fromEntries(Object.entries(vals).filter(([k, v]) => String(v) !== String(def[k])));
  return Object.keys(diff).length ? `${it.id}@${configId({ ...def, ...diff })}` : it.id;
}

export function libraryResult(t) {
  const it = selectedItem(t);
  if (!it) return { item: null, res: null };
  const id = previewId(it);
  const st = tabById(id);
  if (!app.results[id] && st) regenStudio(st);
  return { item: it, res: app.results[id] || (id !== it.id ? app.results[it.id] : null) };
}

const paramText = (it, vals) => (it.params || []).map((p) => `${vals[p.key]}${p.type === 'number' && p.unit ? ' ' + p.unit : ''}`).join(' · ');

// ------------------------------------------------------------ left panel
export function renderLibrary(t, p) {
  const items = t.items || [];
  const sel = selectedItem(t);
  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Library', el('span', { class: 'count' }, `(${items.length})`)),
    el('button', { class: 'icon-btn', title: 'Add to library', html: icons.plus, onclick: (e) => addMenu(e, t) })));
  if (items.length > 6) {
    p.append(el('input', { type: 'text', class: 'lib-filter', placeholder: 'Search the library', value: ui.filter,
      oninput: (e) => { ui.filter = e.target.value.toLowerCase(); refresh(); } }));
  }
  const list = el('div', { class: 'feature-list lib-list' });
  p.append(list);
  if (!items.length) {
    list.append(el('div', { class: 'lib-empty' },
      el('div', {}, 'A library keeps the standard parts and models you use again and again: screws, nuts, washers, electronics.'),
      el('button', { class: 'btn primary', onclick: (e) => addMenu(e, t) }, 'Add a standard part'),
      el('button', { class: 'btn', onclick: () => addImport(t) }, 'Import a model (STEP, STL…)'),
      el('button', { class: 'btn', onclick: () => addEmpty(t) }, 'Model your own')));
  }
  const cats = new Map();
  for (const it of items) {
    if (ui.filter && !(`${it.name} ${it.category}`.toLowerCase().includes(ui.filter))) continue;
    const c = it.category || 'Other';
    if (!cats.has(c)) cats.set(c, []);
    cats.get(c).push(it);
  }
  for (const [cat, its] of [...cats.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
    const key = t.id + cat;
    list.append(el('div', { class: 'row folder', onclick: () => { ui.closed[key] = !ui.closed[key]; refresh(); } },
      el('span', { class: 'twisty', html: icons.caret, style: { transform: ui.closed[key] ? 'rotate(-90deg)' : '', display: 'inline-flex' } }),
      ico('folder'), el('span', { class: 'name' }, cat), el('span', { class: 'count' }, String(its.length))));
    if (ui.closed[key]) continue;
    for (const it of its) {
      const row = el('div', { class: 'row indent lib-item' + (sel === it ? ' selected' : ''), title: 'Double-click to edit the model' },
        ico(it.features.some((f) => f.type === 'standard') ? 'library' : it.features.some((f) => f.type === 'import') ? 'importModel' : 'partStudio'),
        el('span', { class: 'name' }, it.name),
        el('span', { class: 'lib-sub' }, paramText(it, itemDefaults(it))));
      row.addEventListener('click', () => { (app.libSel ||= {})[t.id] = it.id; refresh(); });
      row.addEventListener('dblclick', () => editItem(t, it));
      row.addEventListener('contextmenu', (e) => { e.preventDefault(); (app.libSel ||= {})[t.id] = it.id; itemMenu(e, t, it); });
      list.append(row);
    }
  }
  if (sel) p.append(paramPanel(t, sel));
}

function paramPanel(t, it) {
  const box = el('div', { class: 'lib-params' });
  const vals = (app.libValues ||= {})[it.id] ||= { ...itemDefaults(it) };
  box.append(el('div', { class: 'panel-head' }, el('span', {}, it.name)));
  const body = el('div', { class: 'fd-body' });
  box.append(body);
  if (!(it.params || []).length) {
    body.append(el('div', { class: 'fd-note' }, it.features.some((f) => f.type === 'variable')
      ? 'No parameters yet. Right-click → Parameters… to let assemblies change its Variables.'
      : 'This model has no parameters. Add Variables while editing it, then right-click → Parameters….'));
  }
  for (const prm of it.params || []) body.append(paramField(prm, vals[prm.key], (v) => { vals[prm.key] = v; refresh(); app.emit('results', t.id); }));
  const res = app.results[previewId(it)];
  const err = res && Object.values(res.errors || {})[0];
  if (err) body.append(el('div', { class: 'fd-error' }, err));
  const def = itemDefaults(it);
  const changed = (it.params || []).some((q) => String(vals[q.key]) !== String(def[q.key]));
  const row = el('div', { class: 'lib-actions' },
    el('button', { class: 'btn', disabled: !changed, title: 'Use these values when the model is inserted',
      onclick: () => setDefaults(it, vals) }, 'Make default'),
    el('button', { class: 'btn', onclick: () => editItem(t, it) }, 'Edit model'),
    el('button', { class: 'btn primary', onclick: () => insertIntoAssembly(it, previewId(it)) }, 'Insert into assembly'));
  body.append(row);
  return box;
}

export function paramField(prm, value, onChange) {
  let input;
  if (prm.type === 'choice') {
    input = el('select', { onchange: (e) => onChange(e.target.value) },
      (prm.options || []).map((o) => el('option', { value: o, selected: String(value) === String(o) }, o)));
  } else {
    input = el('input', { type: 'text', value: `${value}${prm.unit ? ' ' + prm.unit : ''}` });
    const apply = () => {
      const n = parseFloat(input.value);
      if (!Number.isFinite(n) || (prm.min != null && n < prm.min)) { input.style.borderColor = 'var(--error)'; return; }
      input.style.borderColor = ''; onChange(n);
    };
    input.addEventListener('change', apply);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.preventDefault(); e.stopPropagation(); } });
  }
  return el('div', { class: 'field' }, el('label', {}, prm.label || prm.key), el('div', { class: 'grow' }, input));
}

function setDefaults(it, vals) {
  commit(() => {
    const x = tabById(it.id);
    for (const f of x.features) {
      if (f.type === 'variable' && f.varName in vals) f.expr = String(vals[f.varName]);
      if (f.type === 'standard') for (const [k, v] of Object.entries(vals)) if (k in f) f[k] = v;
    }
    for (const p of x.params || []) if (p.key in vals) p.default = vals[p.key];
  });
}

// ------------------------------------------------------------ adding items
function addMenu(e, t) {
  const r = e.currentTarget?.getBoundingClientRect?.() || { left: e.clientX, bottom: e.clientY };
  const groups = new Map();
  for (const c of CATALOG) { if (!groups.has(c.category)) groups.set(c.category, []); groups.get(c.category).push(c); }
  const items = [];
  for (const [cat, cs] of groups) {
    items.push({ header: cat });
    for (const c of cs) items.push({ label: c.label + (c.standard ? `  (${c.standard})` : ''), icon: 'library', action: () => addStandard(t, c) });
  }
  if (!CATALOG.length) items.push({ header: 'Standard parts need the FreeCAD engine' });
  items.push('-', { label: 'Import a model (STEP, STL…)…', icon: 'importModel', action: () => addImport(t) },
    { label: 'Model your own…', icon: 'partStudio', action: () => addEmpty(t) });
  contextMenu(r.left, Math.max(8, (r.bottom || 0) + 2), items);
}

export function runLibraryAction(action, t, e) {
  if (action === 'lib.standard') addMenu(e || { clientX: 200, clientY: 80 }, t);
  else if (action === 'lib.import') addImport(t);
  else if (action === 'lib.new') addEmpty(t);
  else return false;
  return true;
}

const newItem = (name, category, features, params) => ({ id: uid('L'), type: 'partStudio', lib: true, name, category: category || 'Other',
  features, rollback: null, partNames: {}, partColors: {}, hidden: {}, params });

function addStandard(t, spec) {
  const vals = Object.fromEntries(spec.params.map((p) => [p.key, p.default]));
  const f = { id: uid('F'), type: 'standard', kind: spec.kind, name: spec.label, ...vals };
  const it = newItem(spec.label, spec.category, [f], spec.params.map((p) => ({ ...p })));
  commit(() => { tabById(t.id).items.push(it); });
  (app.libSel ||= {})[t.id] = it.id;
  toast(`Added ${spec.label}. Pick a size on the left`);
}

function addImport(t) {
  const pick = el('input', { type: 'file', accept: '.step,.stp,.iges,.igs,.brep,.brp,.stl,.obj,.3mf,.ply,.off,.amf', style: { display: 'none' } });
  document.body.append(pick);
  pick.addEventListener('change', async () => {
    const file = pick.files[0];
    pick.remove();
    if (!file) return;
    toast(`Uploading ${file.name}…`, 6000);
    try {
      const { uploadModel } = await import('./dialogs.js');
      const up = await uploadModel(file);
      const stem = up.name.replace(/\.[^.]+$/, '');
      const f = { id: uid('F'), type: 'import', name: stem, file: up.file, label: up.name, units: 'mm', placement: 'floor', bodies: 'one',
        position: [0, 0, 0], rotation: [0, 0, 0], maxTriangles: 60000 };
      const it = newItem(stem, 'Imported', [f], []);
      commit(() => { tabById(t.id).items.push(it); });
      (app.libSel ||= {})[t.id] = it.id;
      toast(`Added ${up.name}. Double-click it to change units or placement`);
    } catch (err) { toast('Could not import: ' + err.message, 5000); }
  });
  pick.click();
}

export async function addImportFile(t, up) {
  const stem = up.name.replace(/\.[^.]+$/, '');
  const f = { id: uid('F'), type: 'import', name: stem, file: up.file, label: up.name, units: 'mm', placement: 'floor', bodies: 'one',
    position: [0, 0, 0], rotation: [0, 0, 0], maxTriangles: 60000 };
  const it = newItem(stem, 'Imported', [f], []);
  commit(() => { tabById(t.id).items.push(it); });
  (app.libSel ||= {})[t.id] = it.id;
}

async function addEmpty(t) {
  const n = await prompt('New model name', 'Model');
  if (!n) return;
  const it = newItem(n, 'My models', [], []);
  commit(() => { tabById(t.id).items.push(it); }, { regen: false });
  (app.libSel ||= {})[t.id] = it.id;
  editItem(t, it);
}

// ------------------------------------------------------------ editing
export function editItem(t, it) {
  (app.libSel ||= {})[t.id] = it.id;
  app.libEdit = it.id;
  app.selection = [];
  app.emit('tab');
}

export function doneEditing() {
  if (app.libEdit && app.libValues) delete app.libValues[app.libEdit];   // the model's own values may have changed: show them again
  app.libEdit = null;
  app.selection = [];
  app.emit('tab');
}

function itemMenu(e, t, it) {
  contextMenu(e.clientX, e.clientY, [
    { label: 'Edit model', icon: 'partStudio', action: () => editItem(t, it) },
    { label: 'Parameters…', icon: 'variable', action: () => paramsDialog(it) },
    { label: 'Rename', icon: 'rename', action: async () => { const n = await prompt('Rename', it.name); if (n) commit(() => { tabById(it.id).name = n; }, { regen: false }); } },
    { label: 'Category…', icon: 'folder', action: async () => { const n = await prompt('Category', it.category || 'Other'); if (n) commit(() => { tabById(it.id).category = n; }, { regen: false }); } },
    { label: 'Duplicate', icon: 'insert', action: () => commit(() => {
      const lib = tabById(t.id);
      const c = JSON.parse(JSON.stringify(it)); c.id = uid('L'); c.name = it.name + ' (copy)';
      lib.items.splice(lib.items.indexOf(lib.items.find((x) => x.id === it.id)) + 1, 0, c);
    }) },
    { label: 'Insert into assembly', icon: 'assembly', action: () => insertIntoAssembly(it, previewId(it)) },
    '-',
    { label: 'Delete', icon: 'trash', action: () => {
      const used = app.doc.tabs.filter((x) => x.type === 'assembly' && x.instances.some((i) => i.studio.split('@')[0] === it.id));
      if (used.length) { toast(`${it.name} is used in ${used.map((x) => x.name).join(', ')}. Delete those instances first`, 4000); return; }
      commit(() => { const lib = tabById(t.id); lib.items = lib.items.filter((x) => x.id !== it.id); }, { regen: false });
    } },
  ]);
}

// Which Variables an assembly may change, and their choices
async function paramsDialog(it) {
  const std = it.features.find((f) => f.type === 'standard');
  if (std) { toast('Standard parts come with their parameters'); return; }
  const vars = it.features.filter((f) => f.type === 'variable');
  if (!vars.length) { toast('Add Variables to the model first (Edit model → Variable), then make them parameters', 4000); return; }
  const rows = vars.map((v) => {
    const cur = (it.params || []).find((p) => p.key === v.varName);
    const on = el('input', { type: 'checkbox', checked: !!cur });
    const label = el('input', { type: 'text', value: cur?.label || v.varName, style: { width: '110px' } });
    const opts = el('input', { type: 'text', value: (cur?.options || []).join(', '), placeholder: 'any value', style: { width: '150px' } });
    return { v, on, label, opts, node: el('tr', {}, el('td', {}, on), el('td', {}, v.varName), el('td', {}, label), el('td', {}, opts)) };
  });
  const body = el('div', {},
    el('div', { class: 'fd-note', style: { marginBottom: '8px' } }, 'Ticked Variables become parameters: each assembly instance of this model can use its own values. Give a list of choices (e.g. 10, 12, 16) or leave it empty for any number.'),
    el('table', { class: 'lib-ptable' }, el('tr', {}, el('th', {}), el('th', {}, 'Variable'), el('th', {}, 'Label'), el('th', {}, 'Choices')), rows.map((r) => r.node)));
  const ok = await modal('Parameters of ' + it.name, body, [{ label: 'Cancel', value: false }, { label: 'Save', primary: true, value: true }]);
  if (!ok) return;
  commit(() => {
    tabById(it.id).params = rows.filter((r) => r.on.checked).map((r) => {
      const options = r.opts.value.split(',').map((x) => x.trim()).filter(Boolean);
      return options.length ? { key: r.v.varName, label: r.label.value || r.v.varName, type: 'choice', options, default: String(r.v.expr) }
        : { key: r.v.varName, label: r.label.value || r.v.varName, type: 'number', unit: 'mm', default: r.v.expr };
    });
  }, { regen: false });
}

// ------------------------------------------------------------ assemblies
export function insertIntoAssembly(it, sid) {
  const asms = app.doc.tabs.filter((x) => x.type === 'assembly');
  if (!asms.length) { toast('Create an Assembly first'); return; }
  const go = (as) => {
    const st = tabById(sid);
    const res = app.results[sid];
    const p = res?.parts?.[0];
    if (!p) { toast('The model has no part yet'); return; }
    commit(() => {
      const a = tabById(as.id);
      const count = a.instances.filter((i) => i.studio.split('@')[0] === it.id).length + 1;
      a.instances.push({ id: uid('I'), studio: sid, part: p.id, name: `${partName(st, p.id, res)} <${count}>`,
        placement: { t: [0, 0, 0], r: [0, 0, 0] }, fixed: a.instances.length === 0 || undefined });
    }, { regen: false });
    app.activeTabId = as.id; app.doc.activeTab = as.id; app.emit('tab');
    toast('Inserted. Add a mate to place it');
  };
  if (asms.length === 1) go(asms[0]);
  else contextMenu(innerWidth / 2 - 80, innerHeight / 2 - 60, [{ header: 'Insert into' }, ...asms.map((a) => ({ label: a.name, icon: 'assembly', action: () => go(a) }))]);
}

// change the parameters of a Library instance in an assembly
export async function instanceParams(as, inst) {
  const base = inst.studio.split('@')[0];
  const it = tabById(base);
  if (!it?.lib) return;
  const vals = itemValues(it, inst.studio);
  const body = el('div', {}, (it.params || []).map((p) => paramField(p, vals[p.key], (v) => { vals[p.key] = v; })));
  if (!(it.params || []).length) body.append(el('div', { class: 'fd-note' }, 'This model has no parameters.'));
  const ok = await modal(`${inst.name}: ${it.name}`, body, [{ label: 'Cancel', value: false }, { label: 'Apply', primary: true, value: true }]);
  if (!ok) return;
  const def = itemDefaults(it);
  const same = Object.keys(vals).every((k) => String(vals[k]) === String(def[k]));
  const sid = same ? it.id : `${it.id}@${configId(vals)}`;
  const st = tabById(sid);
  await regenStudio(st);
  const res = app.results[sid];
  if (Object.keys(res?.errors || {}).length) { toast('That combination fails: ' + Object.values(res.errors)[0], 5000); return; }
  commit(() => {
    const i = tabById(as.id).instances.find((x) => x.id === inst.id);
    const oldName = partName(tabById(i.studio), i.part);
    i.studio = sid;
    const p = res.parts.find((x) => x.id === i.part) || res.parts[0];
    i.part = p.id;
    const nn = partName(st, p.id, res);
    if (i.name.startsWith(oldName)) i.name = nn + i.name.slice(oldName.length);
  }, { regen: false });
}

export const isLibraryInstance = (inst) => !!tabById(inst.studio.split('@')[0])?.lib;
export const libraryConfigLabel = (inst) => {
  const at = inst.studio.indexOf('@');
  if (at < 0) return '';
  const it = tabById(inst.studio.slice(0, at));
  const cfg = parseConfig(inst.studio.slice(at + 1));
  return it?.params?.length ? paramText(it, { ...itemDefaults(it), ...cfg }) : Object.values(cfg).join(' · ');   // in the panel's order, e.g. "M8 · 16 mm"
};
export { displayResult };
