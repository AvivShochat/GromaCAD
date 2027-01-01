// Plugins in the window: load each enabled plugin's ui/main.js and give its activate(groma) a small API.
// The contract is in docs/PLUGINS.md; the Plugins window (adding, on and off, the warning) is pluginmanager.js.
// The engine decides which plugins are loaded (GET /api/plugins); a plugin's UI only runs when its engine side loaded.
import { app } from './state.js';
import { FEATURES } from './dialogs.js';
import { KEYMAP, SHORTCUT_HELP } from './shortcuts.js';
import { TOOLSETS } from './toolbar.js';
import { icons, pluginFeatureIcons } from './icons.js';
import { api, contextMenu, el, modal, toast } from './util.js';

export const PLUGIN_API_VERSION = '1.1.0';

// tab type -> { label, icon, toolset, create(doc) -> tab, refresh(tab), panel(tab, container), action(id, tab, event),
//               actionPrefix, refreshOn: ['results', ...], plugin }
export const TAB_KINDS = {};
// tab types the core draws itself; any other type needs a plugin's addTabKind
export const CORE_TAB_TYPES = ['partStudio', 'assembly', 'simulation'];
// extra menu items: menu name ('engine' | 'newTab') -> [{ label, icon, action, plugin }]
export const MENU_ITEMS = { engine: [], newTab: [], part: [] };
// actions of plugins (groma.addAction): id -> fn(tab, event), run by toolbar buttons and shortcuts
export const PLUGIN_ACTIONS = {};
// guides of plugins for the Help panel: { id, group, title, summary, url, base }
export const PLUGIN_GUIDES = [];

const state = { list: [], official: [], api: null, errors: {} };
// the window's own redraw functions, set by main.js before plugins load (groma.refresh)
const core = {};
export function setCoreHooks(h) { Object.assign(core, h); }
export const installedPlugins = () => state.list;
export const pluginErrors = () => state.errors;

// "needs the X plugin" for a tab type or feature type the window has no code for
export function missingPluginName(kind, type) {
  for (const p of state.list) {
    const prov = p.provides || {};
    if ((kind === 'tab' ? prov.tabs : prov.features)?.includes(type)) return p.name;
  }
  // an official plugin that is not installed at all (its folder was removed)
  return state.official.find((c) => (kind === 'tab' ? c.tabs : c.features)?.includes(type))?.name
    || (String(type).includes('.') ? String(type).split('.')[0] : null);   // third-party types start with the plugin's id
}

function toolSpec(spec) {
  if (Array.isArray(spec) || spec === '|' || spec?.group) return spec;
  return [spec.id, spec.icon, spec.label, spec.shortcut];
}

// add obj[key] = value for a plugin: refuses to replace what is there, and undo takes it away again
function put(undo, what, obj, key, value) {
  if (Object.hasOwn(obj, key)) throw new Error(`${what} “${key}” is already there`);
  obj[key] = value;
  undo.push(() => { delete obj[key]; });
}
function append(undo, list, item, at = list.length) {
  list.splice(at, 0, item);
  undo.push(() => { const i = list.lastIndexOf(item); if (i >= 0) list.splice(i, 1); });
}

// A third-party plugin's own drawing code may not take the window down: a failure is noted in the Plugins list and the
// window goes on. Official plugins are part of the app, so theirs reach the error report as usual.
function guarded(p, fn) {
  if (p.official || typeof fn !== 'function') return fn;
  const failed = (e) => {
    if (!state.errors[p.id]) toast(`The ${p.name} plugin had a problem: ${e?.message || e}`, 5000);
    state.errors[p.id] = String(e?.message || e);
    console.warn(`plugin ${p.id}:`, e);
  };
  return function (...a) {
    try {
      const r = fn.apply(this, a);
      return typeof r?.then === 'function' ? r.catch(failed) : r;
    } catch (e) { failed(e); return undefined; }
  };
}

// undo: filled with functions that take back what the plugin added (used when its activate() fails)
function makeGroma(p, undo) {
  const base = `/plugins/${p.id}/`;
  // names saved in documents or shared by all plugins: other than official plugins start theirs with their id
  const own = (what, name) => {
    if (!p.official && !(name.startsWith(p.id + '.') && name.length > p.id.length + 1)) throw new Error(`${what} “${name}” must start with “${p.id}.”`);
  };
  return {
    id: p.id, version: p.version, apiVersion: PLUGIN_API_VERSION, app,
    ui: { el, toast, modal, contextMenu, icons },
    url: (path) => base + path.replace(/^\/+/, ''),
    // the plugin's own engine routes (/api/p/<id>/<path>); api.core() reaches the core's
    api: Object.assign((path, body) => api(`/api/p/${p.id}/${path.replace(/^\/+/, '')}`, body), { core: api }),
    addIcon(name, svg) { put(undo, 'Icon', icons, name, svg); },
    // a stylesheet of the plugin's own: groma.addStyles('ui/drawing.css')
    addStyles(path) {
      const href = base + path.replace(/^\/+/, '');
      if (document.querySelector(`link[href="${href}"]`)) return;
      const link = el('link', { rel: 'stylesheet', href });
      document.head.append(link);
      undo.push(() => link.remove());
    },
    // redraw parts of the window: panel, toolbar, viewport, all
    refresh: { panel: () => core.renderPanel?.(), toolbar: () => core.refreshToolbar?.(), viewport: () => core.refreshViewport?.(), all: () => core.refreshAll?.() },
    // a toolbar button: toolset is 'partStudio', 'sketch', 'assembly', ... or a plugin tab kind's own toolset
    addTool(toolset, spec, { after, before } = {}) {
      const list = (TOOLSETS[toolset] ||= []);
      const item = toolSpec(spec);
      const at = (id) => list.findIndex((t) => (Array.isArray(t) && t[0] === id) || (t.group && t.group.some((m) => m[0] === id)));
      const i = after ? at(after) : before ? at(before) : -1;
      append(undo, list, item, i < 0 ? list.length : after ? i + 1 : i);
    },
    // a Part Design feature dialog: { label, icon, defaults(), build(d) } like dialogs.js FEATURES
    registerFeatureDialog(type, def) {
      own('Feature type', type);
      put(undo, 'Feature type', FEATURES, type, def);
      if (def.icon) put(undo, 'Feature icon', pluginFeatureIcons, type, def.icon);
    },
    // what a toolbar button or shortcut of the plugin does: fn(tab, event); return false when it does not apply
    addAction(id, fn) {
      own('Action', id);
      put(undo, 'Action', PLUGIN_ACTIONS, id, guarded(p, fn));
    },
    // keys: { 'ctrl+enter': 'gears.run' }, active in the given toolset; help: [['Run', 'Ctrl+Enter']] for the shortcut list
    addShortcuts(toolset, keys, help) {
      const map = (KEYMAP[toolset] ||= {});
      for (const [k, action] of Object.entries(keys)) put(undo, 'Shortcut', map, k, action);
      if (help) append(undo, SHORTCUT_HELP, [p.name, help]);
    },
    // a page in the Help panel, from the plugin's guides folder: { id, title, summary, group, file: 'guides/x.md' }
    addGuide(g) {
      own('Guide', g.id);
      append(undo, PLUGIN_GUIDES, { group: 'Plugins', summary: '', ...g, url: base + (g.file || `guides/${g.id}.md`), base: base + 'guides/' });
    },
    addTabKind(type, spec) {
      own('Tab type', type);
      if (CORE_TAB_TYPES.includes(type)) throw new Error(`Tab type “${type}” belongs to the core`);
      const s = { ...spec, plugin: p.id };
      for (const k of ['refresh', 'hide', 'panel', 'activeTools', 'handle', 'action', 'pickRef', 'contextMenu', 'hover', 'adoptJob']) {
        if (s[k]) s[k] = guarded(p, s[k]);
      }
      put(undo, 'Tab type', TAB_KINDS, type, s);
    },
    addMenuItem(menu, item) {
      append(undo, (MENU_ITEMS[menu] ||= []), { ...item, action: guarded(p, item.action), when: guarded(p, item.when), plugin: p.id });
    },
    // follow a background job (engine side: groma.start_job) to its end: resolves with the result, null when cancelled.
    // onStatus gets { state, stage, progress (0..1), elapsed, log, live } about twice a second
    async job(id, onStatus) {
      for (;;) {
        const s = await api(`/api/sim/job?id=${encodeURIComponent(id)}`);
        onStatus?.(s);
        if (s.state === 'done') return s.result;
        if (s.state === 'cancelled') return null;
        if (s.state === 'error') throw new Error(s.error || 'It failed');
        await new Promise((r) => setTimeout(r, 500));
      }
    },
    cancelJob: (id) => api(`/api/sim/cancel?id=${encodeURIComponent(id)}`, {}),
    on(ev, fn) {
      const f = guarded(p, fn);
      app.on(ev, f);
      undo.push(() => { app._ls[ev] = app._ls[ev].filter((x) => x !== f); });
    },
  };
}

// A plugin other people made may not keep the window from opening. One that takes too long is left out, and one that hangs
// the whole window (the user closes it) is found by the note it left and skipped the next time.
const START_SECONDS = 8;
const STARTING = 'groma.pluginStarting';
function takeStuck() {
  const id = localStorage.getItem(STARTING);
  localStorage.removeItem(STARTING);
  addEventListener('pagehide', () => localStorage.removeItem(STARTING));     // an ordinary reload in the middle of it
  return id;
}

// what the opening screen waits for, when a plugin takes its time
function splashNote(text) {
  const s = document.getElementById('splash');
  let n = s?.querySelector('.splash-plugin');
  if (!s || (!n && !text)) return;
  if (!n) { n = el('div', { class: 'splash-plugin', role: 'status' }); s.append(n); }
  n.textContent = text;
}

// Called once at start, before the document opens, so plugin features and tabs show from the first paint.
export async function loadPlugins() {
  let r;
  try { r = await api('/api/plugins'); } catch { return []; }
  state.list = r.plugins || [];
  state.official = r.official || [];
  // fetched side by side, started one by one in the engine's load order: a plugin comes after the ones it requires, and
  // toolbar buttons are always in the same order
  const list = state.list.filter((p) => p.loaded && p.ui).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const fetchUi = (p) => import(p.ui).then((mod) => ({ mod }), (error) => ({ error }));
  const mods = list.map((p) => (p.official ? fetchUi(p) : null));
  const stuck = takeStuck();
  for (const [i, p] of list.entries()) {
    const undo = [];
    let waiting = 0;
    let given = false;     // its time is up: nothing it adds after that stays
    try {
      const dep = Object.keys(p.requires || {}).find((d) => state.errors[d]);
      if (dep) throw new Error(`needs the ${dep} plugin, which did not start`);
      if (p.official) {
        const { mod, error } = await mods[i];
        if (error) throw error;
        await mod.activate?.(makeGroma(p, undo));
      } else {
        if (stuck === p.id) throw new Error('the window did not get past it the last time it opened. Reload the window to try it again, or turn it off');
        localStorage.setItem(STARTING, p.id);
        waiting = setTimeout(() => splashNote(`Starting the ${p.name} plugin…`), 800);
        const start = fetchUi(p).then(({ mod, error }) => {
          if (error) throw error;
          if (!given) return mod.activate?.(makeGroma(p, undo));
        });
        start.catch(() => {});
        await Promise.race([start, new Promise((_, no) => { setTimeout(() => no(new Error(`it was not ready after ${START_SECONDS} seconds`)), START_SECONDS * 1000); })]);
        localStorage.removeItem(STARTING);
      }
    } catch (e) {
      given = true;
      undo.push = (f) => { f(); return 0; };      // what it still adds later goes away at once
      if (localStorage.getItem(STARTING) === p.id) localStorage.removeItem(STARTING);
      for (const f of undo.reverse()) f();
      state.errors[p.id] = String(e?.message || e);
      console[p.official ? 'error' : 'warn'](`plugin ${p.id}:`, e);     // someone else's plugin failing is no GromaCAD error report
    }
    clearTimeout(waiting);
    splashNote('');
  }
  return state.list;
}
