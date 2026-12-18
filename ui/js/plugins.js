// Plugins in the window: load each enabled plugin's ui/main.js and give its activate(groma) a small API.
// The contract is in docs/PLUGINS.md. The engine decides which plugins are loaded (GET /api/plugins);
// a plugin's UI only runs when its engine side loaded.
import { app } from './state.js';
import { FEATURES } from './dialogs.js';
import { TOOLSETS } from './toolbar.js';
import { icons, pluginFeatureIcons } from './icons.js';
import { api, contextMenu, el, modal, toast } from './util.js';

export const PLUGIN_API_VERSION = '1.0.0';

// tab type -> { label, icon, toolset, create(doc) -> tab, refresh(tab), panel(tab, container), action(id, tab, event),
//               actionPrefix, refreshOn: ['results', ...], plugin }
export const TAB_KINDS = {};
// tab types the core draws itself; any other type needs a plugin's addTabKind
export const CORE_TAB_TYPES = ['partStudio', 'assembly', 'simulation', 'generative'];
// extra menu items: menu name ('engine' | 'newTab') -> [{ label, icon, action, plugin }]
export const MENU_ITEMS = { engine: [], newTab: [], part: [] };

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
  return state.official.find((c) => (kind === 'tab' ? c.tabs : c.features)?.includes(type))?.name || null;
}

function toolSpec(spec) {
  if (Array.isArray(spec) || spec === '|' || spec?.group) return spec;
  return [spec.id, spec.icon, spec.label, spec.shortcut];
}

function makeGroma(p) {
  const base = `/plugins/${p.id}/`;
  return {
    id: p.id, version: p.version, apiVersion: PLUGIN_API_VERSION, app,
    ui: { el, toast, modal, contextMenu, icons },
    url: (path) => base + path.replace(/^\/+/, ''),
    // the plugin's own engine routes (/api/p/<id>/<path>); api.core() reaches the core's
    api: Object.assign((path, body) => api(`/api/p/${p.id}/${path.replace(/^\/+/, '')}`, body), { core: api }),
    addIcon(name, svg) { icons[name] = svg; },
    // a stylesheet of the plugin's own: groma.addStyles('ui/drawing.css')
    addStyles(path) {
      const href = base + path.replace(/^\/+/, '');
      if (!document.querySelector(`link[href="${href}"]`)) document.head.append(el('link', { rel: 'stylesheet', href }));
    },
    // redraw parts of the window: panel, toolbar, viewport, all
    refresh: { panel: () => core.renderPanel?.(), toolbar: () => core.refreshToolbar?.(), viewport: () => core.refreshViewport?.(), all: () => core.refreshAll?.() },
    // a toolbar button: toolset is 'partStudio', 'sketch', 'assembly', ... or a plugin tab kind's own toolset
    addTool(toolset, spec, { after, before } = {}) {
      const list = (TOOLSETS[toolset] ||= []);
      const item = toolSpec(spec);
      const at = (id) => list.findIndex((t) => (Array.isArray(t) && t[0] === id) || (t.group && t.group.some((m) => m[0] === id)));
      const i = after ? at(after) : before ? at(before) : -1;
      if (i < 0) list.push(item); else list.splice(after ? i + 1 : i, 0, item);
    },
    // a Part Design feature dialog: { label, icon, defaults(), build(d) } like dialogs.js FEATURES
    registerFeatureDialog(type, def) {
      FEATURES[type] = def;
      if (def.icon) pluginFeatureIcons[type] = def.icon;
    },
    addTabKind(type, spec) { TAB_KINDS[type] = { ...spec, plugin: p.id }; },
    addMenuItem(menu, item) { (MENU_ITEMS[menu] ||= []).push({ ...item, plugin: p.id }); },
    on: (ev, fn) => app.on(ev, fn),
  };
}

// Called once at start, before the document opens, so plugin features and tabs show from the first paint.
export async function loadPlugins() {
  let r;
  try { r = await api('/api/plugins'); } catch { return []; }
  state.list = r.plugins || [];
  state.official = r.official || [];
  await Promise.all(state.list.filter((p) => p.loaded && p.ui).map(async (p) => {
    try {
      const mod = await import(p.ui);
      await mod.activate?.(makeGroma(p));
    } catch (e) {
      state.errors[p.id] = String(e?.message || e);
      console.error(`plugin ${p.id}:`, e);
    }
  }));
  return state.list;
}

// Engine menu > Plugins…: a read-only list of what is installed
export function showPlugins() {
  const rows = state.list.map((p) => {
    const err = state.errors[p.id] ? `window: ${state.errors[p.id]}` : p.error;
    const status = p.loaded && !err ? 'Loaded' : !p.enabled ? 'Turned off' : 'Not loaded';
    return el('tr', {},
      el('td', {}, el('b', {}, p.name), p.description ? el('div', { class: 'muted' }, p.description) : ''),
      el('td', {}, p.version),
      el('td', {}, p.official ? 'Official' : 'Third party'),
      el('td', { class: err ? 'err' : '' }, status, err ? el('div', { class: 'muted' }, err) : ''));
  });
  const body = el('div', { class: 'plugins-list' },
    el('p', { class: 'muted' }, `Plugin API ${PLUGIN_API_VERSION}. Features that come as plugins are listed here.`),
    state.list.length
      ? el('table', {}, el('tr', {}, el('th', {}, 'Plugin'), el('th', {}, 'Version'), el('th', {}, 'Source'), el('th', {}, 'Status')), ...rows)
      : el('p', {}, 'No plugins are installed.'));
  return modal('Plugins', body);
}
