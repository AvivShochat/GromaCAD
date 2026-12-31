# Plugins

GromaCAD is moving to a small core (documents, Part Designs, sketches, assemblies, the viewport) with every other
feature delivered as a plugin, so that most updates are plugin updates. This page is the contract between the core
and a plugin: what a plugin folder holds, what the engine and the window give it, and how versions work.

Status: the plugin host is in place (plugin API **1.0.0**). Bundled plugins: `libraries` (Library tabs and standard
parts: the first feature moved out of the core; a good example to copy). Only plugins bundled with the app (its `plugins/` folder)
run. Plugins in the user's plugin folder are listed but do not run yet: running a plugin that did not come from the
official source will need the user's OK, after a warning, and that prompt is still to come.

## A plugin folder

```
plugins/<id>/
  plugin.json       the manifest (below)
  engine/           optional Python package: __init__.py defines register(groma)
  ui/main.js        optional ES module: exports activate(groma)
  icons/ guides/    optional files, served at /plugins/<id>/icons/... and /plugins/<id>/guides/...
```

Where plugins are found:

| Folder | Source | Runs |
|--------|--------|------|
| `plugins/` next to `engine/` and `ui/` (bundled with GromaCAD) | official | yes |
| `<config dir>/plugins` (`~/.config/gromacad/plugins`, `%APPDATA%\GromaCAD\plugins`, `~/Library/Application Support/GromaCAD/plugins`) | third party | not yet (listed as "needs your OK to run") |

`official` is decided by where a plugin was found, never by its manifest. Turn a plugin off by listing its id in
`<config dir>/plugins.json` as `{"disabled": ["<id>"]}` (or `GROMA_DISABLE_PLUGINS=a,b` for tests).
Tests can point the loader elsewhere with `GROMA_BUNDLED_PLUGINS`, `GROMA_PLUGIN_DIR` and `GROMA_PLUGIN_HOME`.

## plugin.json

```json
{
  "id": "libraries",
  "name": "Libraries",
  "version": "1.0.0",
  "api": "^1.0",
  "description": "Standard parts (screws, nuts, washers, bearings, electronics) and the Library tab.",
  "requires": { "other-plugin": "^1.2" },
  "provides": { "features": ["standard"], "tabs": ["library"], "toolbar": ["library"], "routes": ["catalog"],
                "agent_tools": ["list_library"] },
  "permissions": []
}
```

| Field | Meaning |
|-------|---------|
| `id` | lowercase letters, digits and `-`, 2-40 characters; must equal the folder name |
| `name`, `description` | shown in the Plugins list and in "needs the … plugin" messages |
| `version` | the plugin's own semantic version |
| `api` | the range of the **plugin API** it was written for (`^1.0`, `~1.2`, `>=1.1 <2`, `1.x`). A plugin whose range does not include the running API is not loaded, with the reason in the log and the Plugins list |
| `requires` | other plugins it needs, id → version range. It loads after them, and not at all if one is missing |
| `provides` | what it adds. The core reads `features` and `tabs` to tell the user which plugin a document needs when that plugin is missing or off; the rest is for people and the Plugins list |
| `permissions` | `network`, `files`, `processes`: what it will do outside the app. Declared now; shown in the warning when third-party plugins can be allowed |

## Engine side: `register(groma)`

`engine/__init__.py` is imported as its own package (`groma_plugin_<id>`), so relative imports work. It runs inside the
engine process, also in mock mode (`server.py --mock`) where FreeCAD is missing: import `FreeCAD` / `Part` inside the
functions that build geometry, not at the top of the module.

```python
def register(groma):
    @groma.feature("gear", mock=None)
    def build(ctx, f):                 # ctx: the rebuild (regen.Studio), f: the feature dict from the document
        if f.get("teeth", 0) < 6:
            raise groma.FeatureError("At least 6 teeth")
        import Part
        ctx.add_part(f["id"] + ".0", Part.makeCylinder(10, 5))

    @groma.route("catalog")            # GET/POST /api/p/<id>/catalog
    def catalog(req):                  # req.method, req.path, req.arg("name"), req.json()
        return {"items": []}           # dict/list -> JSON; (obj, status); or groma.Response(bytes, content_type)

    @groma.agent_tool("make_gear", "Add a gear to a Part Design.", {"teeth": {"type": "integer"}}, required=["teeth"])
    def make_gear(host, args):         # same as the core's tools in engine/agent.py
        ...

    groma.tab_kind("gearbox", "Gearbox")
    groma.on("doc_saved", lambda name, doc: None)    # also "engine_started" (port)
```

What `groma` offers in API 1.0:

| Member | |
|--------|--|
| `feature(type, build, mock=None)` | a Part Design feature builder `build(ctx, f)`. `ctx` is the rebuild: `add_part`, `remove_part`, `set_part_result`, `parts`, `resolve_face/edges/parts/direction/frame`, `sketches`. `mock(ctx, f)` is an optional stand-in for the mock engine, where `ctx` has `add_part(pid, mesh)` and `add_box(pid, lo, hi)` |
| `FeatureError` | raise it for problems the user should see; the feature turns red with the message |
| `route(path, fn, methods=("GET","POST"))` | an HTTP route at `/api/p/<id>/<path>`, behind the same server-mode access check as the rest of the API |
| `agent_tool(name, description, props, required=())` | a tool for AI agents (MCP and `/api/agent/call`); `document` and `part_studio` are added to its parameters like the core's tools |
| `tab_kind(kind, label)` | announces a tab type (its UI comes from `ui/main.js`) |
| `on(event, fn)` | `engine_started(port)`, `doc_saved(name, doc)`. A failing hook is logged and ignored |
| `provide(name, obj)` | offer an object to the core and other plugins, which get it with `plugins.service(name)` (None when no loaded plugin offers it). The Libraries plugin provides `standards` (the catalogue the core's agent tools use); Drawings provides `drawings` (what the core's agent host calls to render and export); Sheet metal provides `sheetmetal` (Extrude remove cuts holes into a sheet through it, and /api/export draws flat patterns with it) |
| `service(name)` | an object another plugin or the core offers: the core offers `geometry` (model shapes and parts lists for a document's tabs, used by Drawings) |
| `mock` | True when the engine runs with `--mock` (no FreeCAD) |
| `engine_lock` | hold it for geometry work outside a feature build (OpenCASCADE is not thread-safe) |
| `data_dir` | a folder of the plugin's own for settings and caches |
| `log(msg, *args, level="info")` | a line in the engine log, prefixed with the plugin id |
| `api_version`, `plugin` | the running plugin API version and this plugin's manifest data |

A plugin may not take a feature type or agent tool name the core or another plugin already has; if `register()`
raises, everything it registered is removed again and the error shows in the Plugins list.

## Window side: `activate(groma)`

`ui/main.js` is loaded with `import()` when the window starts, before the document opens, only for plugins the engine
loaded. It is plain ES (no bundler), like the rest of `ui/`; import the core's modules with absolute paths
(`import { app } from '/js/state.js'`) when the API below is not enough.

```js
export async function activate(groma) {
  groma.addIcon('gear', '<svg viewBox="0 0 24 24">…</svg>');
  groma.registerFeatureDialog('gear', { label: 'Gear', icon: groma.ui.icons.gear,
    defaults: () => ({ teeth: 20 }), build(d) { d.number('Teeth', 'teeth'); } });
  groma.addTool('partStudio', ['tool.gear', 'gear', 'Gear'], { after: 'tool.plane' });
  groma.addTabKind('gearbox', { label: 'Gearbox', icon: 'gear', toolset: 'gearbox',
    create: (doc) => ({ id: 'T' + Date.now(), type: 'gearbox', name: 'Gearbox', items: [] }),
    refresh(tab) { /* draw the 3D view */ }, panel(tab, el) { /* fill the left panel */ },
    actionPrefix: 'gb.', action(id, tab, event) { return true; }, refreshOn: ['results'] });
  groma.addMenuItem('engine', { label: 'Gear settings…', action: () => {} });
  const r = await groma.api('catalog');            // this plugin's routes; groma.api.core('/api/docs') for the core's
}
```

| Member | |
|--------|--|
| `addTool(toolset, spec, {after, before})` | a toolbar button. `toolset`: `partStudio`, `sketch`, `assembly`, … or a plugin tab's own (`drawing` comes from the Drawings plugin). `spec`: `[id, icon, tooltip, shortcut]` or `{id, icon, label, shortcut}`. A `tool.<type>` id opens the feature dialog of `<type>` |
| `registerFeatureDialog(type, def)` | the dialog of a feature type: `{ label, icon, defaults(), build(d) }` as in ui/js/dialogs.js |
| `addIcon(name, svg)` | an icon usable by name in tools, menus and tabs |
| `addTabKind(type, spec)` | a tab type: label, icon, toolset, `create(doc)` (+ `createAfter: 'assembly'` to place it in the + menu; `afterCreate()` runs once the new tab is open), `refresh(tab)`, `panel(tab, container)`, `actionPrefix` + `action(id, tab, event)`, `refreshOn`, `dropFile(tab, file, uploadModel)` for model files dropped on the window. A tab that draws its own view instead of the 3D viewport sets `ownsView: true` and `hide()` (called when another tab is shown). `handle(action, tab, event)` sees every action first while the tab is active (return true/false to take it, undefined to pass it on); `activeTools()` names the toolbar buttons to show pressed. `create(doc)` may return `[tab, ...tabs]`: tabs the new one owns (a Part Design with `genOf: <owner id>` has no chip of its own and goes when its owner is closed); `createRegen: true` rebuilds after creating; `createAfter` is `'assembly'`, `'simulation'` or null (the end). In the 3D view: `simView: true` (drawn like a simulation, with its legend), `pickRef(hit, tab)` (what a click selects), `contextMenu(e, hit, tab)`, `hover(x, y, tab)`; `adoptJob(tabId, jobId)` picks up a running engine job after a reload; `refreshOn: ['results', 'simjob']` |
| `addStyles(path)` | add one of the plugin's CSS files (`groma.addStyles('ui/drawing.css')`) |
| `refresh` | `panel()`, `toolbar()`, `viewport()`, `all()`: redraw parts of the window after the plugin changed something |
| `addMenuItem(menu, item)` | `engine` (the engine pill's menu), `newTab` (the + menu) or `part` (a Part Design part's right-click menu: `{label, icon, when(studio, partId, part), action(studio, partId)}`) |
| `api(path, body)` / `api.core(path, body)` | fetch JSON from this plugin's routes / the core's |
| `url(path)` | the address of one of the plugin's files (`groma.url('icons/gear.svg')`) |
| `on(event, fn)`, `app` | the window's events and state (`doc`, `tab`, `results`, `selection`, …) |
| `ui` | `el`, `toast`, `modal`, `contextMenu`, `icons` |

### On the phone viewer: `ui/phone.js`

Optional. The phone viewer (view only) doesn't load `ui/main.js`; it loads `ui/phone.js` and calls its
`activate(groma)`, where `groma` has just `id` and `addTabKind(type, spec)`. A tab kind added there is listed next to the
Part Designs and assemblies and shown as a flat sheet to move and zoom. `spec`: `{ label, icon, paper(tab, doc) }`, and
`paper` returns (or resolves to) `{ svg, W, H, notes }`: the sheet, its size and lines of text to show under it. When
it throws, the message is shown. Example: plugins/drawings/ui/phone.js.

## When a plugin is missing

Documents keep everything. A feature whose type no loaded plugin builds is left as it is in the document, turns red
with "Needs the <name> plugin (…)" and the features after it show "Not rebuilt: … above needs …" instead of being
rebuilt on a model that is not what the user made. Its dialog does not open. A tab whose type no plugin draws shows
"This tab needs the <name> plugin" and keeps its contents. Nothing is deleted or rewritten when the window saves.

## Versioning

- The plugin API has its own version (`PLUGIN_API_VERSION` in engine/plugins.py and ui/js/plugins.js), separate from
  the app's version.
- **Minor** (1.0 → 1.1): additive only. New members, new optional fields. Plugins written for 1.0 keep working.
- **Major** (1.x → 2.0): something was removed or changed. The old API is kept alongside the new one for one more
  major version (2.x still accepts `^1.0` plugins, through an adapter), and is dropped in 3.0.
- A plugin's own `version` follows the same rule for other plugins that `require` it.
- The rebuild caches note which plugin version built each feature, so a plugin update never reuses an old result.

## Updates

Official plugins update on their own, without a GromaCAD release (engine/pluginupdates.py, engine menu › **Updates…**).

- Every release carries a plugin index, `plugins.json`, next to one zip per official plugin. CI makes it
  (scripts/packaging/make_plugin_index.py in .github/workflows/windows-build.yml) and signs each entry with Ed25519:
  the signature covers the plugin id, version, plugin API range, file name and the zip's sha256. The public key is
  `OFFICIAL_KEY` in engine/pluginupdates.py; the private key is the repository secret `GROMA_PLUGIN_SIGNING_KEY` and
  never leaves CI. An entry with a bad signature is refused and shown as such.
- The Updates page lists GromaCAD and each official plugin with its changelog (the newest section of the plugin's
  `CHANGELOG.md`). **Nothing installs without a click.** Development builds (`1.2.0-dev.3`) are hidden unless "Show
  development builds of plugins" is ticked, like the app's own `-dev` builds.
- Update downloads the zip to a staging folder and checks its sha256, the signature, the plugin API range and that
  the zip holds the plugin the index describes. The new version replaces the old one when the engine restarts; the
  version before is kept (**Back to …**), and **Use bundled** goes back to the copy that came with GromaCAD.
- Installed updates live in `<config dir>/plugin-updates/<id>/` and count as official. One that does not fit this
  GromaCAD's plugin API (after a core update) gives way to the bundled copy.
- When a GromaCAD update would turn off an installed plugin (its API range does not include the new plugin API), the
  update prompt says so and names it.
- Testing: `GROMA_PLUGIN_FEED=<folder>` reads plugins.json and the zips from a folder; in a development engine
  (`GROMA_DEV=1`) `GROMA_PLUGIN_TEST_KEY=<hex public key>` replaces the official key so tests can sign their own feed.

## Tests

`tests/fixtures/plugins/` holds test plugins: `hello` (a feature, a route, an agent tool, a toolbar button and a dialog),
`future` (needs API 2.0, refused) and `broken` (fails in `register()`).

- `python tests/plugins_test.py`: versions, manifests, loading, refusing, turning off, unknown features (no FreeCAD).
- `python tests/plugin_updates_test.py`: Ed25519 (RFC 8032 vectors), the signed index, refusing changed entries and
  zips, install / rollback / back to bundled, development builds, the core update check naming plugins it breaks.
- `python tests/plugin_updates_ui_smoke.py`: the Updates page, a plugin update through an engine restart, and back.
- `python tests/plugins_ui_smoke.py`: the window with the fixtures (starts its own mock engine on port 8779).
- `<FreeCAD python> tests/plugins_engine.py`: plugin features in the real rebuild.
