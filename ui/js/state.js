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
  const ps = { id: uid('T'), type: 'partStudio', name: 'Part Studio 1', features: [], rollback: null,
    partNames: {}, partColors: {}, hidden: {} };
  const as = { id: uid('T'), type: 'assembly', name: 'Assembly 1', instances: [], mates: [] };
  return { format: 'strata/1', name, tabs: [ps, as], activeTab: ps.id, versions: [] };
}

export const activeTab = () => app.doc.tabs.find((t) => t.id === app.activeTabId) || app.doc.tabs[0];
export const tabById = (id) => app.doc.tabs.find((t) => t.id === id);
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

export async function regenStudio(st, { features, rollback, preview = false } = {}) {
  const my = ++seq;
  const lk = st.id + (preview ? ':p' : '');
  latest[lk] = my;
  const key = `${app.clientId}|${st.id}${preview ? ':p' : ''}`;
  const body = { features: engineFeatures(features || st.features), rollback: rollback ?? rollbackIndex(st), key, seq: my };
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
  await Promise.all(studios().map((s) => regenStudio(s)));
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
    localStorage.setItem('strata.lastDoc', app.docName);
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
  for (const t of d.tabs) for (const f of t.features || []) if (f.type === 'sketch') migrate(f);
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
  for (const t of d.tabs) for (const f of t.features || []) if (f.type === 'sketch') migrate(f);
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
