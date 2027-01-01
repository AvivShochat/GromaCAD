// Custom features in the window: the menu, the dialog made from a script's inputs, its build steps, and keeping the
// features of a document in step with the tab their code is in. The engine owns the language (engine/featlang.py).
import { activeTab, api, app, commit, contextMenu, el, icons, modal, openGuide, startFeature, tabById, toast, uid } from '/js/plugin-sdk.js';

export const TAB_TYPE = 'customFeatures';
const FORMAT = 'groma-feature/1', EXT = '.groma-feature';
const ROUTE = '/api/p/custom-features/';

export const STARTER = `# A rounded box. Change it into the feature you need: the guide under ? describes the language.

feature "Rounded box" icon part {
    width:  length "Width" = 40 mm, min 1
    depth:  length "Depth" = 30 mm, min 1
    height: length "Height" = 15 mm, min 1
    radius: length "Corner radius" = 4 mm, min 0.1

    build {
        check radius < min(width, depth) / 2, "The corner radius is too big for the box"
        let corners = [vec(width / 2 - radius, depth / 2 - radius), vec(radius - width / 2, depth / 2 - radius),
            vec(radius - width / 2, radius - depth / 2), vec(width / 2 - radius, radius - depth / 2)]
        step("Corner centres", corners)
        let posts = []
        for c in corners { posts.add(cylinder(c, Z, radius, height)) }
        step("Round corners", posts)
        let solid = unite([box(width - 2 * radius, depth, height), box(width, depth - 2 * radius, height)].join(posts))
        new_part(solid, "Rounded box")
        step("Box")
    }
}
`;

// ---- what the engine says about code, kept by its text
const described = new Map(), pending = new Map();
export const describeCached = (code) => described.get(code || '') || null;
export async function describeCode(code) {
  code = code || '';
  if (described.has(code)) return described.get(code);
  if (pending.has(code)) return pending.get(code);
  const p = api(ROUTE + 'describe', { code }).then((r) => {
    described.set(code, r);
    while (described.size > 60) described.delete(described.keys().next().value);
    return r;
  }, (e) => ({ ok: false, features: [], errors: [{ line: 0, message: 'Could not check the code: ' + e.message }] })).finally(() => pending.delete(code));
  pending.set(code, p);
  return p;
}

// ---- the features of a document made with a script
const scriptTabs = (doc) => doc.tabs.filter((t) => t.type === TAB_TYPE);
function customFeatures(doc) {
  const studios = doc.tabs.flatMap((t) => (t.features ? [t] : t.type === 'library' ? t.items || [] : []));
  return studios.flatMap((s) => (s.features || []).filter((f) => f.type === 'custom'));
}
/** new code of a tab: the features made with it get it too (only code without errors, so a model never breaks mid-edit) */
export function setCode(tab, code, good) {
  commit((d) => {
    const t = d.tabs.find((x) => x.id === tab.id);
    t.code = code;
    if (good) for (const f of customFeatures(d)) if (f.def?.tab === t.id) f.code = code;
  }, { regen: !!good && customFeatures(app.doc).some((f) => f.def?.tab === tab.id) });
}
export function newTab(doc, code = STARTER, name) {
  const n = scriptTabs(doc).length + 1;
  return { id: uid('T'), type: TAB_TYPE, name: name || `Custom Features ${n}`, code };
}
function openNewTab(code, name, linkTo) {
  let id;
  commit((d) => {
    const t = newTab(d, code, name);
    id = t.id;
    d.tabs.push(t);
    if (linkTo) for (const f of customFeatures(d)) if (f.code === code && f.fn === linkTo && !tabById(f.def?.tab)) f.def = { tab: id, fn: f.fn };
  }, { regen: false });
  app.switchTab(id);
}

// ---- using one
const SINGLE = ['face', 'edge', 'part', 'region', 'plane', 'axis'], MANY = ['faces', 'edges', 'parts', 'regions'];
const defaultOf = (p) => (SINGLE.includes(p.type) ? null : MANY.includes(p.type) ? [] : p.default);
export function useFeature(spec, code, tab, studio) {
  const names = new Set(studio.features.map((f) => f.name));
  let n = 1;
  while (names.has(`${spec.label} ${n}`)) n++;
  startFeature('custom', studio, { name: `${spec.label} ${n}`, def: { tab: tab || null, fn: spec.label }, fn: spec.label, code,
    ...Object.fromEntries(spec.params.map((p) => ['p_' + p.key, defaultOf(p)])) });
}

const iconOf = (name) => (name && Object.hasOwn(icons, name) ? name : 'sparkle');
export async function featureMenu(studio) {
  const b = document.querySelector('[data-tool="custom.menu"]')?.getBoundingClientRect();
  const [x, y] = b ? [b.left, b.bottom + 2] : [innerWidth / 2, 80];
  let saved = [];
  try { saved = (await api(ROUTE + 'saved')).features; } catch (e) { toast('Could not read the saved features: ' + e.message, 5000); }
  const items = [], seen = new Set();
  const add = (spec, code, tab, from) => {
    if (seen.has(spec.label)) return;
    seen.add(spec.label);
    items.push({ label: spec.label, kbd: from, icon: iconOf(spec.icon), action: () => useFeature(spec, code, tab, studio) });
  };
  for (const t of scriptTabs(app.doc)) for (const f of (await describeCode(t.code)).features) add(f, t.code, t.id, 'this document');
  for (const e of saved) if (!e.example) for (const f of e.features) add(f, e.code, null, 'saved');
  for (const e of saved) if (e.example) for (const f of e.features) add(f, e.code, null, 'example');
  const mine = saved.filter((e) => !e.example);
  contextMenu(x, y, [...items, '-',
    { label: 'Write a new feature…', icon: 'edit', action: () => openNewTab(STARTER) },
    { label: 'Import a feature file…', icon: 'importModel', action: importFile },
    ...(mine.length ? [{ label: 'Saved features…', icon: 'list', action: () => manage(mine) }] : []),
    { label: 'How custom features work', icon: 'help', action: () => openGuide('custom-features.start') }]);
}

function manage(mine) {
  const body = el('div', { class: 'gs-saved' });
  for (const e of mine) {
    const row = el('div', { class: 'gs-saved-row' },
      el('div', {}, el('b', {}, e.name), el('div', { class: 'muted' }, [e.description, e.author && `By ${e.author}.`, e.error && `It has an error: ${e.error}`].filter(Boolean).join(' '))),
      el('button', { class: 'btn', onclick: () => download(e.name, e.code, e) }, 'Export'),
      el('button', { class: 'btn', onclick: async (ev) => {
        if (ev.target.textContent === 'Remove') { ev.target.textContent = 'Really remove?'; return; }
        try { await api(ROUTE + 'remove', { id: e.id }); row.remove(); } catch (err) { toast(err.message, 5000); }
      } }, 'Remove'));
    body.append(row);
  }
  modal('Saved features', el('div', {}, el('p', { class: 'muted' }, 'These are in the toolbar of every document. Documents that use one keep their own copy of it.'), body));
}

// ---- the dialog, made from the script's inputs
const planar = (r) => r.kind !== 'face' || r.planar !== false;
const SEL = {
  face: { kinds: ['face'], ph: 'Select a face…' }, faces: { kinds: ['face'], ph: 'Select faces…' },
  edge: { kinds: ['edge'], ph: 'Select an edge…' }, edges: { kinds: ['edge', 'face'], ph: 'Select edges (or faces for all their edges)…' },
  part: { kinds: ['part', 'face', 'edge'], asPart: true, ph: 'Select a part…' }, parts: { kinds: ['part', 'face', 'edge'], asPart: true, ph: 'Select parts…' },
  region: { kinds: ['region', 'face'], filter: planar, ph: 'Select a sketch region or flat face…' }, regions: { kinds: ['region', 'face'], filter: planar, ph: 'Select sketch regions…' },
  plane: { kinds: ['plane', 'face'], filter: planar, ph: 'Select a plane or flat face…' }, axis: { kinds: ['edge', 'face', 'skline'], ph: 'Select a straight or round edge…' },
};
const shown = (p, f) => !p.shownIf || (f['p_' + p.shownIf.key] === p.shownIf.value) === (p.shownIf.op === '==');

export const dialog = {
  label: 'Custom feature',
  defaults: () => ({}),
  build(d) {
    const r = describeCached(d.f.code);
    if (!r) { d.note('Reading the feature…'); describeCode(d.f.code).then(() => { if (d.root?.isConnected) d.rebuild(); }); return; }
    const spec = r.features.find((x) => x.label === d.f.fn);
    if (!spec) { d.note(r.ok ? `Its code has no feature called “${d.f.fn}” any more.` : `Its code has an error: ${r.errors[0]?.message}`); }
    for (const p of spec?.params || []) {
      const key = 'p_' + p.key;
      if (!(key in d.f)) d.f[key] = defaultOf(p);
      if (!shown(p, d.f)) continue;
      const sel = SEL[p.type];
      if (sel) d.selField(p.label + (p.optional ? ' (optional)' : ''), key, sel.kinds, { single: SINGLE.includes(p.type), asPart: !!sel.asPart, filter: sel.filter || null, placeholder: sel.ph });
      else if (p.type === 'choice') d.select(p.label, key, p.options.map((o) => [o, o]));
      else if (p.type === 'boolean') d.checkbox(p.label, key);
      else if (p.type === 'text') d.text(p.label, key);
      else d.number(p.label, key, { unit: p.type === 'length' ? 'mm' : p.type === 'angle' ? 'deg' : '', min: p.min ?? -1e9 });
      if (p.help) d.note(p.help);
    }
    d.stepBox = el('div', { class: 'gs-steps' });
    d.body.append(d.stepBox);
    paintSteps(d);
    d.body.append(el('button', { class: 'gs-link', type: 'button', onclick: () => showCode(d) }, 'Show the code'));
  },
  onChange(d, key) { if (key.startsWith('p_') && d.f.showStep) { delete d.f.showStep; paintSteps(d); } },     // a new value: show the whole result again
  onResult(d, res) {
    const log = res.logs?.[d.f.id];
    if (!log || res.errors?.[d.f.id]) return;
    if (!d.f.showStep) d.steps = log.steps;
    paintSteps(d);
  },
  beforeOk(d) { delete d.f.showStep; },       // looking at a step never becomes part of the model
};

function paintSteps(d) {
  const box = d.stepBox, steps = d.steps || [];
  if (!box) return;
  box.innerHTML = '';
  if (!steps.length) return;
  const look = (n) => { if (n) d.f.showStep = n; else delete d.f.showStep; paintSteps(d); d.preview(); };
  const at = d.f.showStep || 0;
  box.append(el('div', { class: 'selbox-label' }, 'How it is built'),
    ...steps.map((name, i) => el('button', { type: 'button', class: 'gs-step' + (at === i + 1 ? ' on' : ''), onclick: () => look(i + 1) }, el('span', {}, i + 1), name)),
    el('button', { type: 'button', class: 'gs-step' + (at ? '' : ' on'), onclick: () => look(0) }, el('span', { html: icons.check }), 'Finished'));
}

function showCode(d) {
  const { code, fn, def } = d.f;
  const isNew = d.isNew;
  d.cancel();
  if (tabById(def?.tab)) { app.switchTab(def.tab); return; }
  openNewTab(code, fn, isNew ? null : fn);
}

// ---- files and the user's own collection
export async function saveForAll(tab) {
  const body = { code: tab.code, name: describeCached(tab.code)?.features.length > 1 ? tab.name : '' };
  let r = await api(ROUTE + 'save', body);
  if (r.exists) {
    if (await modal('Save for all documents', `You already have a saved feature called “${r.name}”. Replace it with this one?`, [{ label: 'Cancel', value: null }, { label: 'Replace', primary: true, value: 'ok' }]) !== 'ok') return;
    r = await api(ROUTE + 'save', { ...body, replace: true });
  }
  toast(`“${r.name}” is now under Custom features in every document`);
}

export function download(name, code, { description = '', author = '' } = {}) {
  const d = { format: FORMAT, name, version: '1.0', author, description, features: (describeCached(code)?.features || []).map((f) => ({ fn: f.label, label: f.label, icon: f.icon })), code };
  const a = el('a', { href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 1)], { type: 'application/json' })), download: name.replace(/[^\w .-]+/g, '_') + EXT });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

function importFile() {
  const inp = el('input', { type: 'file', accept: EXT + ',.json', hidden: true });
  inp.addEventListener('change', async () => {
    const file = inp.files[0];
    inp.remove();
    if (!file) return;
    try {
      let p = null;
      try { p = JSON.parse(await file.text()); } catch { /* said below */ }
      if (p?.format !== FORMAT || typeof p.code !== 'string') throw new Error('This is not a Groma feature file');
      const body = { code: p.code, name: p.name, description: p.description, author: p.author };
      let r = await api(ROUTE + 'save', body);
      if (r.exists) {
        if (await modal('Import a feature', `You already have a saved feature called “${r.name}”. Replace it with the one in the file?`, [{ label: 'Cancel', value: null }, { label: 'Replace', primary: true, value: 'ok' }]) !== 'ok') return;
        r = await api(ROUTE + 'save', { ...body, replace: true });
      }
      toast(`Added “${r.name}”. It is under Custom features in the toolbar.`);
    } catch (e) { toast(e.message, 6000); }
  });
  document.body.append(inp);
  inp.click();
}

export const studioToUse = () => (activeTab().type === 'partStudio' ? activeTab() : app.doc.tabs.find((t) => t.type === 'partStudio' && !t.genOf));
