// Central app state, document model, undo/redo, regeneration and autosave.
import { api, clone, debounce, uid } from './util.js';
import { leaveBuilds } from './later.js';
import { log, setLogClient } from './log.js';
import { solve, toEngineEntities } from './solver.js';
import { beforeChange } from './areas.js';
import { expand, isAround, sourceOf } from './fitmath.js';
import { mergeComments } from './commentmath.js';
import { sourcesOf } from './sources.js';
import { configEnv, evaluateAny, refreshDimValues, variablesBefore } from './mathx.js';

// An AI agent's own view: this app in a hidden frame of the user's window (background.js). It shows, and saves nothing.
const BACKGROUND = typeof location === 'object' ? new URLSearchParams(location.search).get('background') : null;

export const app = {
  background: BACKGROUND,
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
  clientId: BACKGROUND || uid('w'),    // identifies this window to the engine (live sync with AI agents)
  rev: 0,                // server revision of the open document we last saw
  link: null,            // {path, exists, pending, error}: the .groma project file this document saves to
  isEditing: () => false, // set by main.js: true while a dialog or sketch is open
  _ls: {},
  on(evt, fn) { (this._ls[evt] ||= []).push(fn); },
  emit(evt, ...a) { (this._ls[evt] || []).forEach((f) => f(...a)); },
};
setLogClient(app.clientId);
const loggedErrors = {};   // studio id -> failed features last logged (log a change, not every rebuild)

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
    if (f.type === 'configuration') {   // a Part Design's configuration inputs
      const keys = new Set((f.inputs || []).map((q) => q.key));
      return { ...f, values: { ...(f.values || {}), ...Object.fromEntries(Object.entries(values).filter(([k]) => keys.has(k))) } };
    }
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
  const it = libItems().find((i) => i.id === base) || (at > 0 ? app.doc.tabs.find((t) => t.id === base && t.type === 'partStudio') : undefined);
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
// ---- configurations (see engine/agent.py): a Part Design keeps its inputs in a 'configuration' feature at
// index 0; an assembly keeps its own in as.config = {inputs, values}. Configured ids list every input.
export const cfgStr = (v) => (typeof v === 'boolean' ? (v ? 'true' : 'false') : String(v));
export const configFeature = (st) => (st?.features || []).find((f) => f.type === 'configuration') || null;
export const baseId = (sid) => String(sid).split('@')[0];
export function typedValue(q, v) {
  if (q.type === 'bool') return typeof v === 'boolean' ? v : ['1', 'true', 'yes', 'on'].includes(String(v).trim().toLowerCase());
  if (q.type === 'number' || (q.type !== 'list' && q.type !== 'choice' && v !== '' && !Number.isNaN(+v))) return v === '' || Number.isNaN(+v) ? v : +v;
  return String(v);
}
/** every input's value for a studio id: the tab's shown configuration, then the id's own values */
export function configValues(st, sid) {
  const cf = configFeature(st);
  if (!cf) return itemValues(st, sid);
  const vals = Object.fromEntries((cf.inputs || []).map((q) => [q.key, typedValue(q, (cf.values || {})[q.key] ?? q.default)]));
  if (sid && String(sid).includes('@')) {
    for (const [k, v] of Object.entries(parseConfig(String(sid).slice(String(sid).indexOf('@') + 1)))) {
      const q = cf.inputs.find((x) => x.key === k);
      if (q) vals[k] = typedValue(q, v);
    }
  }
  return vals;
}
/** the studio id for these values (all inputs written out; the plain id when it has none) */
export function configuredId(sid, values = {}) {
  const base = baseId(sid);
  const st = tabById(base);
  const cf = configFeature(st);
  if (!cf && st?.params?.length) {     // a Library item: its parameters
    const vals = itemValues(st, sid);
    for (const [k, v] of Object.entries(values)) if (st.params.some((p) => p.key === k)) vals[k] = v;
    return `${base}@${configId(vals)}`;
  }
  if (!cf || !(cf.inputs || []).length) return base;
  const vals = { ...configValues(st, sid) };
  for (const [k, v] of Object.entries(values)) { const q = cf.inputs.find((x) => x.key === k); if (q) vals[k] = typedValue(q, v); }
  return `${base}@${Object.keys(vals).sort().map((k) => `${k}=${cfgStr(vals[k])}`).join(';')}`;
}
/** rewrite what an assembly's inputs drive: instance configurations, suppressed instances and mates, mate values */
export function applyAsmConfig(as) {
  const cfg = as.config;
  if (!cfg?.inputs?.length) return [];
  const errs = [];
  let env;
  try { env = configEnv({ inputs: cfg.inputs, values: cfg.values || {} }); } catch (e) { return [`Assembly configuration: ${e.message}`]; }
  const ev = (x, what) => { try { return evaluateAny(x, env); } catch (e) { errs.push(`${what}: ${e.message}`); return undefined; } };
  for (const i of as.instances || []) {
    if (i.configExpr) {
      const vals = {};
      for (const [k, v] of Object.entries(i.configExpr)) {
        const x = typeof v === 'string' && v.startsWith('=') ? ev(v, i.name) : v;
        if (x !== undefined) vals[k] = x;
      }
      if (tabById(baseId(i.studio))) i.studio = configuredId(i.studio, vals);
    }
    if (i.suppressedWhen) { const v = ev(i.suppressedWhen, i.name); if (v !== undefined) i.suppressed = !!v; }
  }
  for (const m of as.mates || []) {
    if (m.suppressedWhen) { const v = ev(m.suppressedWhen, m.name || m.id); if (v !== undefined) m.suppressed = !!v; }
    if (m.valueExpr) { const v = ev(m.valueExpr, m.name || m.id); if (typeof v === 'number' && Number.isFinite(v)) m.value = v; }
  }
  return errs;
}

export const studios = () => app.doc.tabs.filter((t) => t.type === 'partStudio');

export function rollbackIndex(st) {
  return st.rollback == null ? st.features.length : Math.min(st.rollback, st.features.length);
}

// What the eye shows when the user has not decided: a sketch or 3D curve steps aside once a feature is built from it (f.showUsed:
// the user wants it shown all the same), and the three planes once there is a part (hiddenPlanes[name] not set).
export function usedSketches(st, errors = {}) {
  const can = st.features.filter((f) => !f.showUsed && (f.type === 'sketch' || CURVE_FEATURES.has(f.type)));
  const out = new Set();
  if (!can.length) return out;
  const rb = rollbackIndex(st);
  st.features.forEach((f, i) => {
    if (i >= rb || f.suppressed || errors?.[f.id] || ['sketch', 'plane', 'variable', 'configuration'].includes(f.type)) return;
    const js = JSON.stringify(f);
    for (const s of can) if (s !== f && js.includes(`"${s.id}"`)) out.add(s.id);
  });
  return out;
}
export const sketchShown = (f, used) => f.visible !== false && !used.has(f.id);
export function showSketch(f, on) { f.visible = on; if (on) f.showUsed = true; else delete f.showUsed; }
export const planeShown = (st, name, res) => (st.hiddenPlanes?.[name] == null ? !res?.parts?.length : !st.hiddenPlanes[name]);

export function nextName(st, base) {
  let n = 1;
  const names = new Set(st.features.map((f) => f.name));
  while (names.has(`${base} ${n}`)) n++;
  return `${base} ${n}`;
}

export function partName(st, pid, result) {
  if (isAround(pid)) return sourceOf(app.doc, pid, app.inPlace?.fit)?.name || 'a part of the assembly';
  if (st.partNames[pid]) return st.partNames[pid];
  const p = (result || app.results[st.id])?.parts?.find((x) => x.id === pid);
  return p ? p.defaultName : pid;
}

// ---- comments (ui/js/comments.js, engine/comments.py) are kept in the document but are not steps of its history: undoing a
// change an AI agent made for a comment must not take the comment or the answer with it.
const unsaved = new Map();       // comment id -> count of the changes made here; until they are saved they win over the saved ones
export function commentsChanged(...ids) {
  for (const id of ids) unsaved.set(id, (unsaved.get(id) || 0) + 1);
  scheduleSave();
  app.emit('comments');
}
function withComments(d) {
  if (app.doc.comments) d.comments = app.doc.comments; else delete d.comments;
  return d;
}

// ---- undo / redo: whole-document snapshots (documents are small JSON)
// Tabs an AI agent changed while the user worked in another one are no steps of the user's history: Ctrl+Z takes back what
// the user did and leaves the agent's tab as it is now. tab id -> how many of the steps are older than that change.
const theirs = new Map();
function addStep(json) {
  app.undoStack.push(json);
  for (const [id, n] of theirs) if (n >= app.undoStack.length) theirs.set(id, app.undoStack.length - 1);
  if (app.undoStack.length > 200) { app.undoStack.shift(); for (const [id, n] of theirs) theirs.set(id, n - 1); }
}
/** an older version of the document, with the agents' tabs as they are now */
function stepBack(json, index) {
  const d = withComments(JSON.parse(json));
  for (const [id, n] of theirs) {
    if (index >= n) continue;
    const now = app.doc.tabs.find((t) => t.id === id), i = d.tabs.findIndex((t) => t.id === id);
    if (now && i >= 0) d.tabs[i] = now; else if (now) d.tabs.push(now); else if (i >= 0 && d.tabs.length > 1) d.tabs.splice(i, 1);
  }
  return d;
}
/** another version of the open document takes its place (an AI agent saved one): one step of the history when it changes the
 *  tab the user is in, or something that belongs to no tab */
function replaceDoc(d, before = app.doc) {
  const was = new Map(before.tabs.map((t) => [t.id, JSON.stringify(t)])), now = new Map(d.tabs.map((t) => [t.id, JSON.stringify(t)]));
  const ids = [...new Set([...was.keys(), ...now.keys()])].filter((id) => was.get(id) !== now.get(id));
  const rest = ({ tabs, comments, activeTab, ...r }) => JSON.stringify(r);
  if (ids.includes(app.activeTabId) || ids.some((id) => neededIds().has(id)) || rest(before) !== rest(d)) addStep(JSON.stringify(before));
  else for (const id of ids) theirs.set(id, app.undoStack.length);
  app.redoStack = [];
  app.doc = d;
}

// {sketch id: its curves as the engine gets them}, to see which sketches a change touches, by a variable too
const sketchCurves = (features) => Object.fromEntries(engineFeatures(features).filter((f) => f.type === 'sketch').map((f) => [f.id, JSON.stringify(f.entities)]));

export function commit(mutate, { regen = true } = {}) {
  addStep(JSON.stringify(app.doc));
  app.redoStack = [];
  const keep = beforeChange(app.doc, app.results, sketchCurves);
  mutate(app.doc);
  keep?.(app.doc);
  app.keepFit?.();        // a part edited in place (fits.js)
  for (const t of app.doc.tabs) if (t.type === 'assembly') applyAsmConfig(t);
  afterChange(regen);
}

export function undo() {
  if (!app.undoStack.length) return;
  app.redoStack.push(JSON.stringify(app.doc));
  app.doc = stepBack(app.undoStack.pop(), app.undoStack.length);
  if (!tabById(app.activeTabId)) app.activeTabId = app.doc.tabs[0].id;
  afterChange(true);
}

export function redo() {
  if (!app.redoStack.length) return;
  app.undoStack.push(JSON.stringify(app.doc));
  app.doc = withComments(JSON.parse(app.redoStack.pop()));
  afterChange(true);
}

function afterChange(regen) {
  app.emit('doc');
  scheduleSave();
  if (regen) regenAll();
}

// ---- regeneration
// Sketches are stored as constraint models; the engine wants plain curves.
// A sketch whose dimensions are formulas over variables (k.expr) is solved again with the variables'
// current values (a configuration change moves it); a formula that fails or can't be solved shows on the sketch.
// features that make a curve in space (drawn and picked like sketch curves)
export const CURVE_FEATURES = new Set(['helix', 'curvePoints', 'projectCurve', 'intersectCurve']);

export function engineFeatures(features) {
  return expand(features.map((f, i) => {
    if (f.type !== 'sketch' || !f.sketch) return f;
    const { sketch, ...rest } = f;
    if (!(sketch.cons || []).some((k) => k.expr)) return { ...rest, entities: toEngineEntities(sketch) };
    const sk = JSON.parse(JSON.stringify(sketch));
    const env = variablesBefore(features, i);
    const err = refreshDimValues(sk, env);
    const changed = sk.cons.some((k, n) => k.expr && Math.abs(k.value - sketch.cons[n].value) > 1e-9);
    if (changed && !solve(sk).ok) return { ...rest, entities: toEngineEntities(sketch), __exprError: 'The sketch can\'t be solved with the variables\' values' };
    return { ...rest, entities: toEngineEntities(changed ? sk : sketch), ...(err ? { __exprError: `Sketch dimension ${err}` } : {}) };
  }), { doc: app.doc, pending: app.inPlace?.fit, studio: tabById, engine: engineFeatures });      // with the parts they are fitted to
}

const sources = (features) => sourcesOf(features, { name: app.docName, doc: app.doc,
  features: (t) => engineFeatures(t.rollback == null ? t.features : t.features.slice(0, t.rollback)) });

let seq = 0;
const latest = {};
const requested = {};   // studio id -> the features + rollback its last rebuild was asked for
const inFlight = {};    // studio id -> { sig, promise } of the rebuild that is still on its way

// unchanged: when the Part Design is exactly what was last sent, keep its result instead of rebuilding
// (an edit in one tab used to rebuild and redraw every tab). Parts derived from Part Designs of this document are part of what was
// sent (sources.js); parts from other documents are always asked for, and the engine knows whether they changed.
// Part Design id (+ ':p' for a dialog's preview) -> what was being built when the user pressed Stop and nothing came of it.
// It isn't built again by itself: rebuildline.js shows that it was stopped, with Build again; a change builds it too.
app.stopped = {};
const built = {};          // Part Design id -> the request its shown result answers
// The same goes for one that was asked for and hasn't answered yet: a big assembly asks for its missing Part Designs
// every time one of them arrives, which used to replace (and so restart) the rebuilds that were already waiting.
// now: someone waits for this one, whatever tab is open (see "what is built when").
export function regenStudio(st, { features, rollback, preview = false, unchanged = false, now = !unchanged } = {}) {
  const body = { features: engineFeatures(features || st.features), rollback: rollback ?? rollbackIndex(st) };
  const from = sources(body.features), sig = preview ? null : JSON.stringify(body) + from.sig;
  if (unchanged && sig && app.stopped[st.id] === sig) return Promise.resolve(null);
  if (unchanged && sig === requested[st.id]) {
    const fl = inFlight[st.id];
    // on its way already, unless a helper builds it at low priority and its tab was just opened: then the engine
    // builds it right away (and has its shapes for the first edit)
    if (fl?.sig === sig && !(fl.job.helper && st.id === activeTab().id)) {
      if (now && !fl.job.now) { fl.job.now = true; pump(); }
      return fl.promise;
    }
    if (app.results[st.id] && !from.elsewhere) return Promise.resolve(app.results[st.id]);
  }
  const job = { id: st.id, now, cost: preview ? 0 : costOf(body.features) };
  const promise = runRegen(st, body, sig, preview, job, from.here);
  if (!preview) {
    const mine = inFlight[st.id] = { sig, promise, job };
    const done = () => { if (inFlight[st.id] === mine) delete inFlight[st.id]; };
    promise.then(done, done);
  }
  return promise;
}

// ---- what is built when
// The open tab comes first: its Part Design, or the parts of its assembly. Every other Part Design is built after that,
// quietly: few at a time, in helper processes that give way to the window and the engine (engine/buildpool.py).
// Opening a tab moves what it shows to the front. Previews and the open Part Design never wait in this line.
// A browser sends about 6 requests at a time to one address: the line keeps some of them free for edits and saving.
// The parts of an open assembly are built quickest first, so most of it is there soon.
app.slots = { front: 3, back: 1 };      // helpers, from /api/status; back 0: none, then only while the user pauses
const line = [];                        // jobs that wait for their turn: { id, now, cost, go }
const running = { engine: 0, front: 0, back: 0, big: 0 };
let sweep = [];                         // ids of the other Part Designs still to look at
let lastInput = 0, pumpTimer = 0;
if (typeof addEventListener === 'function') {
  for (const e of ['pointerdown', 'pointermove', 'wheel', 'keydown']) addEventListener(e, () => { lastInput = performance.now(); }, { capture: true, passive: true });
}

/** ids of the Part Designs the open tab shows */
export function neededIds() {
  const t = activeTab(), as = t.type === 'assembly' ? t : t.assembly ? tabById(t.assembly) : app.inPlace?.tab === t.id && tabById(app.inPlace.asm);
  return new Set([t.id, ...(as ? (as.instances || []).map((i) => i.studio) : t.studio ? [t.studio] : [])]);
}
let pumpDue = false;       // once all jobs of this moment are in the line, so it can be put in order
function pumpSoon() { if (!pumpDue) { pumpDue = true; queueMicrotask(() => { pumpDue = false; pump(); }); } }
function turn(job) {
  if (job.id === activeTab().id) return Promise.resolve(() => {});
  return new Promise((go) => { job.go = go; line.push(job); pumpSoon(); });
}
/** a guess at how long a Part Design takes (100 is about a second), only to put them in order. Booleans, fillets and
 *  shells on curved shapes (lofts, sweeps, imports) take many times longer than on flat ones. */
const WEIGHT = { sketch: 0.2, plane: 0, variable: 0, configuration: 0, extrude: 1, revolve: 1, fillet: 3, chamfer: 3, shell: 5, thicken: 5, loft: 2, sweep: 4, helix: 4, import: 30 };
const CURVED = new Set(['loft', 'sweep', 'helix', 'import', 'fillSurface', 'offsetSurface']);
const QUICK = 30;
export function featureCosts(features) {
  let hard = 1;
  return features.map((f, i) => {
    if (f.suppressed) return 0;
    const c = (WEIGHT[f.type] ?? 3) * (1 + i / 60) * (f.type === 'sketch' ? 1 : hard) + (f.entities?.length || 0) / 10;
    if (CURVED.has(f.type)) hard = 20;
    return c;
  });
}
const costOf = (features) => featureCosts(features).reduce((s, c) => s + c, 0);
function start(job, kind, big = false) {
  line.splice(line.indexOf(job), 1);
  running[kind]++;
  if (big) running.big++;
  job.back = kind === 'back';
  job.helper = kind === 'front' || (job.back && app.slots.back > 0);
  let open = true;
  job.go(() => { if (open) { open = false; running[kind]--; if (big) running.big--; pump(); } });
}
const resting = () => !app.isEditing() && performance.now() - lastInput > 1500;
function pump() {
  if (!app.doc) return;
  const need = neededIds(), wanted = (j) => j.now || need.has(j.id);
  for (const j of line.filter((x) => x.id === activeTab().id)) start(j, 'engine');
  const todo = line.filter(wanted).sort((a, b) => a.cost - b.cost);
  // only quick ones for the engine: while it is inside one long operation it answers nobody
  if (todo.length && !running.engine && (todo[0].cost < QUICK || !app.slots.front)) start(todo.shift(), 'engine');
  while (todo.length && running.front < app.slots.front && running.front + running.back < 3) {
    // one that takes longer than an even share of all the work left would hold up the end: it starts now
    const left = todo.reduce((s, j) => s + j.cost, 0), big = !running.big && todo[todo.length - 1].cost * (app.slots.front + 1) > left;
    start(big ? todo.pop() : todo.shift(), 'front', big);
  }
  if ((line.length || sweep.length) && !running.front && !running.engine && !line.some(wanted) && running.back < Math.max(app.slots.back, 1)) {
    if (app.slots.back < 1 && !resting()) later(500);
    else if (line.length) { start(line[0], 'back'); pump(); }
    else if (sweep.length) later(0);
  }
  const left = new Set([...line.filter((j) => !wanted(j)).map((j) => j.id), ...sweep].filter((id) => !app.results[id])).size + running.back;
  if (left !== app.backLeft) { app.backLeft = left; app.emit('background', left); }
}
// one at a time and never in one go: comparing sixty Part Designs with their last rebuild takes a moment too
function later(ms) {
  if (pumpTimer) return;
  pumpTimer = setTimeout(() => {
    pumpTimer = 0;
    if (!ms && !line.length && !running.front && !running.engine) {
      const st = tabById(sweep.shift());
      if (st) regenStudio(st, { unchanged: true }).catch(() => {});
    }
    pump();
  }, ms);
}
/** another tab was opened: what it shows moves to the front */
export function buildOpenTab() {
  const all = Promise.all([...neededIds()].map((id) => tabById(id)).filter((s) => s?.features).map((s) => regenStudio(s, { unchanged: true })));
  pump();
  return all;
}

// A model that came from disk has no shapes in the engine yet. Build them once the user looks at that Part Design
// (not for every part of an assembly), so the first edit only rebuilds what it changes.
const cold = {};        // studio id -> the rebuild to do when its tab is opened
function warm(st, body) {
  cold[st.id] = { features: body.features, rollback: body.rollback };
  warmActive();
}
export function warmActive() {
  const id = app.activeTabId, b = cold[id];
  if (!b) return;
  delete cold[id];
  // skipped when another tab is opened before its turn: that one's shapes are wanted then
  api('/api/regen/warm', { ...b, key: `${app.clientId}|warm`, seq: ++seq }).then((r) => { if (r.stale) cold[id] ||= b; }).catch(() => {});
}

async function runRegen(st, body, sig, preview, job, fromHere) {
  const my = ++seq, doc = docSeq;
  const lk = st.id + (preview ? ':p' : '');
  latest[lk] = my;
  delete app.stopped[lk];
  if (!preview) requested[st.id] = sig;
  body.key = `${app.clientId}|${st.id}${preview ? ':p' : ''}`;
  body.seq = my;
  const apply = (res) => {
    if (res.timings) Object.assign(app.featureTimes ||= {}, Object.fromEntries(Object.entries(res.timings).filter(([, v]) => v > 0)));
    if (preview) { app.preview = { studioId: st.id, result: res }; }
    else {
      app.results[st.id] = res;
      built[st.id] = sig;
      // a dialog just committed: swap its preview for the real result without a flicker
      if (app.preview?.studioId === st.id && !app.previewOwner) app.preview = null;
    }
    app.emit('results', st.id);
  };
  const free = preview ? () => {} : await turn(job);
  if (fromHere) await savedFirst();       // the engine reads the Part Designs it derives from in the saved document
  if (latest[lk] !== my || doc !== docSeq) { free(); return null; }      // replaced while it waited
  const quiet = job?.back, whole = !preview && st.id !== activeTab().id;      // not the open Part Design: full detail at once
  if (job?.helper) body.helper = true;
  const first = !preview && !whole && !app.results[st.id];
  if (first || (!whole && !displayResult(st.id)?.parts?.length)) body.grow = true;      // nothing to look at yet: show it while it is built
  if (!quiet) app.emit('busy', true);
  let res;
  const seen = whole ? null : app.watchBuild?.(st.id, body.key, first, body.features);
  const mesh = app.watchMesh?.(st.id, body);
  try {
    // 1. fast: a light display mesh, so the model responds right away
    const t0 = performance.now();
    res = await api('/api/regen', { ...body, detail: whole ? 'fine' : 'coarse' });
    const dt = (performance.now() - t0) / 1000;
    if (dt > 10) log('warn', `rebuild of "${st.name}" took ${dt.toFixed(1)} s${res.stale ? ' (replaced by a newer one)' : ''}`);
    if (!res.stale && !preview) {
      const errs = JSON.stringify(res.errors || {});
      if (errs !== (loggedErrors[st.id] ?? '{}')) {
        const n = Object.keys(res.errors || {}).length;
        log('info', n ? `"${st.name}": ${n} feature(s) failed: ${Object.values(res.errors).slice(0, 3).join(' | ')}` : `"${st.name}": all features build again`);
      }
      loggedErrors[st.id] = errs;
    }
    // a newer rebuild replaced this one (a helper's answer still counts while the engine works on the same model)
    if (res.stopped && doc === docSeq && latest[lk] === my) app.stopped[lk] = sig || true;
    if (res.stale || doc !== docSeq || (latest[lk] !== my && !(job?.helper && requested[st.id] === sig && !app.results[st.id]))) return null;
    apply(res);
    setEngineState(res.engine === 'mock' ? 'mock' : 'freecad');
  } catch (e) {
    if (!preview && requested[st.id] === sig) delete requested[st.id];
    setEngineState('down', e.message);
    return null;
  } finally {
    seen?.();
    mesh?.();
    if (!quiet) app.emit('busy', false);
    free();
  }
  if (res.saved) { warm(st, body); return res; }     // built before: this already is the full detail
  delete cold[st.id];
  if (whole) return res;
  // 2. then the full-detail mesh in the background (the model itself is already built and cached)
  if (res.engine !== 'mock' && (res.parts || []).length) {
    api('/api/regen', { ...body, seq: my + 0.5, detail: 'fine' }).then((fine) => {
      if (latest[lk] !== my || fine.stale || doc !== docSeq) return;
      if (preview && app.preview?.studioId !== st.id) return;   // the dialog closed meanwhile
      apply(fine);
    }).catch(() => {});
  }
  return res;
}

/** is the shown result of a Part Design (or Library size) the document's present state, whole and without errors? */
export function resultCurrent(id) {
  const st = tabById(id), res = app.results[id];
  return !!st && !!res && !Object.keys(res.errors || {}).length && rollbackIndex(st) >= st.features.length && resultLatest(id);
}
/** is it at least what the document builds now, maybe rolled back or with failed features? */
export function resultLatest(id) {
  const st = tabById(id);
  if (!st || !app.results[id]) return false;
  const features = engineFeatures(st.features);
  return built[id] === JSON.stringify({ features, rollback: rollbackIndex(st) }) + sources(features).sig;
}

export async function regenAll() {
  const items = libItems();
  // configured Library models already shown somewhere are rebuilt too
  const configured = Object.keys(app.results).filter((k) => k.includes('@')).map((k) => tabById(k)).filter(Boolean);
  // the open tab now, the rest one by one after it (unchanged ones cost a comparison)
  const need = neededIds();
  sweep = [...studios(), ...items, ...configured].map((s) => s.id).filter((id) => !need.has(id));
  await buildOpenTab();
}

export function dropPendingPreviews() {
  for (const k of Object.keys(latest)) if (k.endsWith(':p')) { latest[k] = -1; delete app.stopped[k]; }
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
  if (app.engine !== state) {
    if (state === 'down') log('error', `window shows "Engine offline": ${msg || 'no answer'}`);
    else if (app.engine === 'down') log('info', `engine back (${state}); offline banner cleared`);
    app.engine = state; app.emit('engine', msg);
  }
}

// ---- persistence
// Revisions belong to one document. The window can switch documents while a save or a read is on its way (it
// opens another project): an answer for the old document must not touch the new one, or the
// window keeps the old document's revision, skips the agent's newer edits and its next save overwrites them.
let docSeq = 0;           // bumped whenever another document is opened in this window
const sameDoc = (name, seq) => name === app.docName && seq === docSeq;

/** the project to open first next time */
export const remember = (name) => { if (!app.background) localStorage.setItem('groma.lastDoc', name); };

let saving = null;        // the save that is on its way to the engine
/** once the changes made here are in the saved document (or could not be saved) */
async function savedFirst() {
  if (app.background) return;
  if (scheduleSave.waiting()) scheduleSave.flush();
  await saving?.catch(() => {});
}

export const scheduleSave = debounce(async () => {
  if (app.background) return;
  app.emit('save', 'saving');
  const name = app.docName, seq = docSeq, sent = [...unsaved], text = JSON.stringify(app.doc);
  try {
    const r = await (saving = api(`/api/doc?name=${encodeURIComponent(name)}&client=${app.clientId}&base=${app.rev}`, app.doc));
    if (!sameDoc(name, seq)) { log('info', `save of "${name}" finished after another document was opened; its revision is not used`); app.emit('save', 'saved'); return; }
    if (r.merged) adoptMerged(r, text);        // an AI agent had saved meanwhile: this is both
    else if (r.rev) app.rev = r.rev;
    for (const [id, n] of sent) if (unsaved.get(id) === n) unsaved.delete(id);
    setLink(r.link);
    remember(name);
    app.emit('save', 'saved');
  } catch (e) {
    if (!sameDoc(name, seq)) return;
    if (e.message === 'conflict') { log('info', `"${name}" changed on the engine since this window's copy: loading it instead of saving`); await pullExternal(); app.emit('save', 'saved'); return; }
    app.emit('save', 'error');
  }
}, 800);

/** The engine put this window's changes together with an AI agent's. If something changed here since they were sent, or a dialog
 *  is open, the old revision stays: the next save or poll gets it. */
function adoptMerged(r, sent) {
  if (app.isEditing() || JSON.stringify(app.doc) !== sent) { log('info', `changes to "${app.docName}" joined with an AI agent's (rev ${r.rev}); taken over later`); return; }
  takeIn(r.merged, r.rev);
}
function prepare(d) {
  for (const t of d.tabs) for (const f of [...(t.features || []), ...(t.items || []).flatMap((i) => i.features || [])]) if (f.type === 'sketch') migrate(f);
  return d;
}
/** a newer version of the open document, from an AI agent or another window */
function takeIn(d, rev) {
  prepare(d);
  const mine = app.doc.comments;
  if (d.comments || mine) d.comments = mergeComments(d.comments, mine, unsaved);
  const model = ({ comments, activeTab: _, ...rest }) => JSON.stringify(rest);
  app.rev = rev;
  if (model(d) === model(app.doc)) {        // only comments: nothing to rebuild, no step to undo
    if (JSON.stringify(d.comments) !== JSON.stringify(mine)) { app.doc.comments = d.comments; app.emit('comments', true); }
    return null;
  }
  app.emit('external:before');
  const tab = app.activeTabId, here = JSON.stringify(d.tabs.find((t) => t.id === tab)) !== JSON.stringify(app.doc.tabs.find((t) => t.id === tab));
  replaceDoc(d);
  app.activeTabId = d.activeTab = d.tabs.some((t) => t.id === tab) ? tab : d.tabs[0].id;
  if (here) app.selection = [];
  app.emit('doc');
  app.emit('external', here);
  log('info', `loaded an AI agent's changes to "${app.docName}" (rev ${rev})`);
  return regenAll();
}

let loadSeq = 0;
/** wanted(): asked again just before the window changes. True when the document was opened. */
export async function loadDoc(name, { wanted = null } = {}) {
  const my = ++loadSeq;
  const d = await api(`/api/doc?name=${encodeURIComponent(name)}`);
  if (my !== loadSeq || (wanted && !wanted())) return false;          // a newer loadDoc call won, or the user stays
  const rev = d._rev || 0;
  const link = d._link;
  delete d._rev; delete d._link;
  setDoc(d, name);
  app.rev = rev;
  log('info', `opened document "${name}" (${d.tabs.length} tabs, rev ${rev})`);
  setLink(link);
  return true;
}

// The project file this document is linked to changed state (newly linked, unlinked, a write-back problem).
export function setLink(link) {
  const was = JSON.stringify(app.link);
  app.link = link || null;
  if (JSON.stringify(app.link) !== was) app.emit('link', app.link);
}

// An AI agent (or another window) changed the open document: take its version as one undoable step,
// keeping the camera, the active tab and everything else about the session.
export async function pullExternal() {
  const name = app.docName, seq = docSeq;
  if (scheduleSave.waiting()) {          // changes made here go first: the engine joins the two
    await scheduleSave.flush();
    return;
  }
  const before = JSON.stringify(app.doc);
  const d = await api(`/api/doc?name=${encodeURIComponent(name)}`);
  if (!sameDoc(name, seq)) return;     // another document was opened meanwhile
  const rev = d._rev || 0;
  setLink(d._link);
  delete d._rev; delete d._link;
  if (app.isEditing() || JSON.stringify(app.doc) !== before) return;      // something changed here while it was read: the next poll does it
  await takeIn(d, rev);
  if (unsaved.size) scheduleSave();
}

// ---- the projects that are open in tabs (projects.js): what is kept of one while another is on screen, so that going back is
// quick and everything is as it was: undo, the tab, the view, and the built models of the last few.
const kept = new Map();       // name -> { doc, tab, view, undo, redo, theirs, results, built }
const KEEP_MODELS = 3;
function keep() {
  const name = app.docName, models = Object.keys(app.results).filter((id) => built[id] && app.results[id].detail !== 'coarse');
  kept.delete(name);
  kept.set(name, { doc: app.doc, tab: app.activeTabId, view: app.viewNow?.(), undo: app.undoStack, redo: app.redoStack, theirs: [...theirs],
    results: Object.fromEntries(models.map((id) => [id, app.results[id]])), built: Object.fromEntries(models.map((id) => [id, built[id]])) });
  [...kept.values()].slice(0, -KEEP_MODELS).forEach((k) => { k.results = {}; k.built = {}; });
}
export const forgetProject = (name) => kept.delete(name);
export const isKept = (name) => kept.has(name);
export function keptRenamed(from, to) { const k = kept.get(from); if (k) { kept.delete(from); kept.set(to, k); } }

export function setDoc(d, name, { fresh = false } = {}) {
  prepare(d);
  if (app.doc && app.docName !== name && !app.background) keep();
  const k = fresh || app.docName === name ? null : kept.get(name);
  kept.delete(name);
  docSeq++;
  leaveBuilds();
  for (const k of Object.keys(inFlight)) delete inFlight[k];      // answers for the document that was open are dropped
  for (const k of Object.keys(requested)) delete requested[k];
  for (const k of Object.keys(cold)) delete cold[k];
  sweep = [];
  unsaved.clear();
  app.emit('newdoc');
  app.doc = d;
  app.docName = name;
  app.rev = 0;
  app.activeTabId = d.activeTab && d.tabs.some((t) => t.id === d.activeTab) ? d.activeTab : d.tabs[0].id;
  app.undoStack = []; app.redoStack = [];
  theirs.clear();
  for (const id of Object.keys(built)) delete built[id];
  app.results = {}; app.stopped = {}; app.preview = null; app.selection = [];
  let at = k;
  if (!at) { const p = app.placeOf?.(name); if (p && (app.background || p.tab === app.activeTabId)) at = p; }      // where the user was before a restart
  if (at?.tab && d.tabs.some((t) => t.id === at.tab)) app.activeTabId = at.tab;
  if (k) {
    app.undoStack = k.undo; app.redoStack = k.redo;
    for (const [id, n] of k.theirs) theirs.set(id, n);
    Object.assign(app.results, k.results); Object.assign(built, k.built); Object.assign(requested, k.built);
    if (JSON.stringify(k.doc.tabs) !== JSON.stringify(d.tabs)) replaceDoc(d, k.doc);       // an AI agent worked in it meanwhile
  }
  app.emit('doc');
  app.emit('tab');
  if (at?.view) app.emit('view:back', at.view);
  regenAll();
}

export function snapshot() { return clone(app.doc); }

let migrate = () => {};
export function setMigrator(fn) { migrate = fn; }
