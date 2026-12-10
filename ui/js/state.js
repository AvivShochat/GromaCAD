// Central app state, document model, undo/redo, regeneration and autosave.
import { api, clone, debounce, uid } from './util.js';
import { toEngineEntities } from './solver.js';

export const app = {
  doc: null,
  docName: 'Untitled document',
  activeTabId: null,
  results: {},           // studioId -> last committed regen result
  preview: null,         // { studioId, result } while a dialog previews
  selection: [],         // [{kind, ...ref, label}]
  engine: 'unknown',
  engineVersion: '',
  undoStack: [],
  redoStack: [],
  clientId: uid('w'),    // identifies this window to the engine (live sync with AI agents)
  rev: 0,                // server revision of the open document we last saw
  isEditing: () => false, // set by main.js: true while a dialog or sketch is open
  _ls: {},
  on(evt, fn) { (this._ls[evt] ||= []).push(fn); },
  emit(evt, ...a) { (this._ls[evt] || []).forEach((f) => f(...a)); },
};

export function newDoc(name = 'Untitled document') {
  const ps = { id: uid('T'), type: 'partStudio', name: 'Part Design 1', features: [], rollback: null,
    partNames: {}, partColors: {}, hidden: {} };
  const as = { id: uid('T'), type: 'assembly', name: 'Assembly 1', instances: [], mates: [] };
  return { format: 'groma/1', name, tabs: [ps, as], activeTab: ps.id, versions: [] };
}

// While a Library model is being edited, it acts as the active Part Design.
export const activeTab = () => {
  const t = app.doc.tabs.find((x) => x.id === app.activeTabId) || app.doc.tabs[0];
  if (t.type === 'library' && app.libEdit) {
    const it = (t.items || []).find((i) => i.id === app.libEdit);
    if (it) return it;
  }
  return t;
};
export const tabById = (id) => app.doc.tabs.find((t) => t.id === id) || (id ? libStudio(String(id)) : undefined);

// ---- Library tabs: each item is a small Part Design with parameters. An assembly instance of a configured
// item uses the studio id "<item id>@size=M3;length=12" (see engine/agent.py studio_by_id).
export const libItems = () => app.doc.tabs.filter((t) => t.type === 'library').flatMap((t) => t.items || []);
export const parseConfig = (c) => Object.fromEntries((c || '').split(';').filter((x) => x.includes('='))
  .map((x) => [x.slice(0, x.indexOf('=')), x.slice(x.indexOf('=') + 1)]));
export const configId = (vals) => Object.keys(vals).sort().map((k) => `${k}=${vals[k]}`).join(';');
export function configure(features, values) {
  return features.map((f) => {
    if (f.type === 'variable' && f.varName in values) return { ...f, expr: String(values[f.varName]) };
    if (f.type === 'standard') {
      const g = { ...f };
      for (const [k, v] of Object.entries(values)) {
        if (k in g && !['id', 'type', 'name', 'kind'].includes(k)) g[k] = typeof g[k] === 'number' && v !== '' && !Number.isNaN(+v) ? +v : v;
      }
      return g;
    }
    return f;
  });
}
const _virt = new Map();
function libStudio(id) {
  const at = id.indexOf('@');
  const base = at < 0 ? id : id.slice(0, at);
  const it = libItems().find((i) => i.id === base);
  if (!it) return undefined;
  if (at < 0) return it;
  const sig = JSON.stringify(it.features);
  const hit = _virt.get(id);
  if (hit && hit.sig === sig && hit.item === it) return hit.obj;
  const obj = { ...it, id, features: configure(it.features, parseConfig(id.slice(at + 1))), virtual: true };
  _virt.set(id, { sig, item: it, obj });
  return obj;
}
// parameter values of a configured id, filled with the item's defaults
export function itemDefaults(it) {
  const std = it.features.find((f) => f.type === 'standard');
  const vars = Object.fromEntries(it.features.filter((f) => f.type === 'variable').map((f) => [f.varName, f.expr]));
  return Object.fromEntries((it.params || []).map((p) => [p.key, std && p.key in std ? std[p.key] : p.key in vars ? vars[p.key] : p.default]));
}
export function itemValues(it, id) {
  const v = itemDefaults(it);
  return id && id.includes('@') ? { ...v, ...parseConfig(id.slice(id.indexOf('@') + 1)) } : v;
}
export const studios = () => app.doc.tabs.filter((t) => t.type === 'partStudio');

export function rollbackIndex(st) {
  return st.rollback == null ? st.features.length : Math.min(st.rollback, st.features.length);
}

export function nextName(st, base) {
  let n = 1;
  const names = new Set(st.features.map((f) => f.name));
  while (names.has(`${base} ${n}`)) n++;
  return `${base} ${n}`;
}

export function partName(st, pid, result) {
  if (st.partNames[pid]) return st.partNames[pid];
  const p = (result || app.results[st.id])?.parts?.find((x) => x.id === pid);
  return p ? p.defaultName : pid;
}

// ---- undo / redo: whole-document snapshots (documents are small JSON)
export function commit(mutate, { regen = true } = {}) {
  app.undoStack.push(JSON.stringify(app.doc));
  if (app.undoStack.length > 200) app.undoStack.shift();
  app.redoStack = [];
  mutate(app.doc);
  afterChange(regen);
}

export function undo() {
  if (!app.undoStack.length) return;
  app.redoStack.push(JSON.stringify(app.doc));
  app.doc = JSON.parse(app.undoStack.pop());
  if (!tabById(app.activeTabId)) app.activeTabId = app.doc.tabs[0].id;
  afterChange(true);
}

export function redo() {
  if (!app.redoStack.length) return;
  app.undoStack.push(JSON.stringify(app.doc));
  app.doc = JSON.parse(app.redoStack.pop());
  afterChange(true);
}

function afterChange(regen) {
  app.emit('doc');
  scheduleSave();
  if (regen) regenAll();
}

// ---- regeneration
// Sketches are stored as constraint models; the engine wants plain curves.
export function engineFeatures(features) {
  return features.map((f) => {
    if (f.type !== 'sketch' || !f.sketch) return f;
    const { sketch, ...rest } = f;
    return { ...rest, entities: toEngineEntities(sketch) };
  });
}

let seq = 0;
const latest = {};
const requested = {};   // studio id -> the features + rollback its last rebuild was asked for

// unchanged: when the Part Design is exactly what was last sent, keep its result instead of rebuilding
// (an edit in one tab used to rebuild and redraw every tab). Parts derived from other documents are always re-read.
export async function regenStudio(st, { features, rollback, preview = false, unchanged = false } = {}) {
  const body = { features: engineFeatures(features || st.features), rollback: rollback ?? rollbackIndex(st) };
  const sig = preview ? null : JSON.stringify(body);
  if (unchanged && sig === requested[st.id] && app.results[st.id] && !body.features.some((f) => f.type === 'derived')) return app.results[st.id];
  const my = ++seq;
  const lk = st.id + (preview ? ':p' : '');
  latest[lk] = my;
  if (!preview) requested[st.id] = sig;
  body.key = `${app.clientId}|${st.id}${preview ? ':p' : ''}`;
  body.seq = my;
  const apply = (res) => {
    if (res.timings) Object.assign(app.featureTimes ||= {}, Object.fromEntries(Object.entries(res.timings).filter(([, v]) => v > 0)));
    if (preview) { app.preview = { studioId: st.id, result: res }; }
    else {
      app.results[st.id] = res;
      // a dialog just committed: swap its preview for the real result without a flicker
      if (app.preview?.studioId === st.id && !app.previewOwner) app.preview = null;
    }
    app.emit('results', st.id);
  };
  app.emit('busy', true);
  let res;
  try {
    // 1. fast: a light display mesh, so the model responds right away
    res = await api('/api/regen', { ...body, detail: 'coarse' });
    if (latest[lk] !== my || res.stale) return null; // a newer rebuild replaced this one
    apply(res);
    setEngineState(res.engine === 'mock' ? 'mock' : 'freecad');
  } catch (e) {
    if (!preview && requested[st.id] === sig) delete requested[st.id];
    setEngineState('down', e.message);
    return null;
  } finally {
    app.emit('busy', false);
  }
  // 2. then the full-detail mesh in the background (the model itself is already built and cached)
  if (res.engine !== 'mock' && (res.parts || []).length) {
    api('/api/regen', { ...body, seq: my + 0.5, detail: 'fine' }).then((fine) => {
      if (latest[lk] !== my || fine.stale) return;
      if (preview && app.preview?.studioId !== st.id) return;   // the dialog closed meanwhile
      apply(fine);
    }).catch(() => {});
  }
  return res;
}

export async function regenAll() {
  const items = libItems();
  // configured Library models already shown somewhere are rebuilt too
  const configured = Object.keys(app.results).filter((k) => k.includes('@')).map((k) => tabById(k)).filter(Boolean);
  await Promise.all([...studios(), ...items, ...configured].map((s) => regenStudio(s, { unchanged: true })));
}

export function dropPendingPreviews() {
  for (const k of Object.keys(latest)) if (k.endsWith(':p')) latest[k] = -1;
}

export function clearPreview() {
  dropPendingPreviews();
  app.preview = null;
  app.emit('results', app.activeTabId);
}

export function displayResult(stId) {
  if (app.preview && app.preview.studioId === stId) return app.preview.result;
  return app.results[stId];
}

function setEngineState(state, msg) {
  if (app.engine !== state) { app.engine = state; app.emit('engine', msg); }
}

// ---- persistence
export const scheduleSave = debounce(async () => {
  app.emit('save', 'saving');
  try {
    const r = await api(`/api/doc?name=${encodeURIComponent(app.docName)}&client=${app.clientId}&base=${app.rev}`, app.doc);
    if (r.rev) app.rev = r.rev;
    localStorage.setItem('groma.lastDoc', app.docName);
    app.emit('save', 'saved');
  } catch (e) {
    if (e.message === 'conflict') { await pullExternal(); app.emit('save', 'saved'); return; }
    app.emit('save', 'error');
  }
}, 800);

export async function loadDoc(name) {
  const d = await api(`/api/doc?name=${encodeURIComponent(name)}`);
  const rev = d._rev || 0;
  delete d._rev;
  setDoc(d, name);
  app.rev = rev;
}

// An AI agent (or another window) changed the open document: take its version as one undoable step,
// keeping the camera, the active tab and everything else about the session.
export async function pullExternal() {
  const d = await api(`/api/doc?name=${encodeURIComponent(app.docName)}`);
  const rev = d._rev || 0;
  delete d._rev;
  for (const t of d.tabs) for (const f of [...(t.features || []), ...(t.items || []).flatMap((i) => i.features || [])]) if (f.type === 'sketch') migrate(f);
  if (JSON.stringify(d) !== JSON.stringify(app.doc)) {
    app.undoStack.push(JSON.stringify(app.doc));
    if (app.undoStack.length > 200) app.undoStack.shift();
    app.redoStack = [];
    const tab = app.activeTabId;
    app.doc = d;
    app.activeTabId = d.tabs.some((t) => t.id === tab) ? tab : d.tabs[0].id;
    app.selection = [];
    app.emit('doc');
    app.rev = rev;
    app.emit('external');
    await regenAll();
  }
  app.rev = rev;
}

export function setDoc(d, name) {
  for (const t of d.tabs) for (const f of [...(t.features || []), ...(t.items || []).flatMap((i) => i.features || [])]) if (f.type === 'sketch') migrate(f);
  app.doc = d;
  app.docName = name;
  app.rev = 0;
  app.activeTabId = d.activeTab && d.tabs.some((t) => t.id === d.activeTab) ? d.activeTab : d.tabs[0].id;
  app.undoStack = []; app.redoStack = [];
  app.results = {}; app.preview = null; app.selection = [];
  app.emit('doc');
  app.emit('tab');
  regenAll();
}

export function snapshot() { return clone(app.doc); }

let migrate = () => {};
export function setMigrator(fn) { migrate = fn; }
