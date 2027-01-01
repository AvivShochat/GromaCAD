# Architecture

```
 App window (Chrome/Edge --app, or any browser   FreeCAD's Python
 in server mode)                                  ┌────────────────────────────────┐
 ┌──────────────────────────────┐   HTTP/JSON    │ engine/server.py  (HTTP, docs,  │
 │ ui/  web interface           │ ─────────────▶ │   locks, agent API, MCP)        │
 │  - document model (tabs,     │  /api/regen    │ engine/regen.py   (features →   │
 │    features, sketches)       │  /api/check    │   OpenCASCADE shapes → meshes)  │
 │  - sketch constraint solver  │  /api/sim/...  │ engine/sim.py, plugins/*,       │
 │  - three.js viewport         │ ◀───────────── │   motion.py ...                 │
 │  - undo, autosave, versions  │ meshes, edges, └────────────────────────────────┘
 └──────────────────────────────┘ regions, results          ▲
                                                             │ the same tools over MCP / HTTP
                                               AI agents ────┘ (engine/agent.py, mcp/groma_mcp.py)
```

## Why this split

The goal is a modern, streamlined interface, not FreeCAD's. FreeCAD's Qt UI can only be restyled so far,
so the UI is a separate web front end and FreeCAD is used purely as the geometry kernel and regeneration engine.
Anything the engine needs that FreeCAD's Python API can't do would need a FreeCAD fork; nothing so far has.

The UI owns the document. Geometry is rebuilt statelessly: the engine gets a Part Design's feature list, rebuilds
it and returns the result (it caches rebuilt prefixes for speed, and keeps finished results on disk in
`documents/_built/` so opening a document doesn't rebuild it, engine/savedmodels.py; the same list in always gives the
same result out). The engine also stores documents (JSON files in `documents/`) and runs the long jobs
(simulations, generative parts, motion checks).

## Document model (ui/js/state.js)

```js
doc = { format: 'groma/1', name, activeTab, versions: [...],
  tabs: [
    { id, type: 'partStudio', name, features: [...], rollback: null|index,
      partNames: {pid: name}, partColors: {pid: hex}, hidden: {pid: true}, hiddenPlanes },
    { id, type: 'assembly', name, instances: [{id, studio, part, name, placement:{t, r}}], mates: [] },
    // also: 'simulation', 'drawing', 'generative', 'library', 'customFeatures'
  ] }
```

| Tab type | UI | Engine |
|----------|----|--------|
| partStudio (Part Design) | dialogs.js, featurePanel.js, sketch.js | regen.py |
| assembly | assembly.js, matesolver.js, connectors.js, motion.js | agent.py + matesolver.py + connectors.py (Python ports: keep both sides the same), outline.py, motion.py, analysis.py |
| simulation (stress, airflow) | simulation.js, flowviz.js | sim.py (Gmsh + CalculiX, OpenFOAM) |
| drawing | Drawings plugin: plugins/drawings/ui (drawing.js, drawing.css) | plugins/drawings/engine (drawing.py: TechDraw hidden-line views → SVG / PDF / DXF; agent_tools.py) |
| generative | Generative plugin: plugins/generative/ui (generative.js) | plugins/generative/engine (generative.py, topopt.py; run and stored as a job by server.py start_gen, /api/gen/*) |
| library (standard parts) | Libraries plugin: plugins/libraries/ui (library items in the model: libitems.js) | plugins/libraries/engine (standards.py) |
| customFeatures (Groma Script) | Custom features plugin: plugins/custom-features/ui (editor.js, features.js) | engine/featlang.py (a small sandboxed language, not Python), plugins/custom-features/engine (saved features, agent tools, the check that a new feature is general). A `custom` feature carries its `code`, so it rebuilds anywhere; the tab in `def.tab` is where the code is edited |

Part Design feature types (one `f_<type>` method each in engine/regen.py, and a `FEATURES.<type>` dialog in
ui/js/dialogs.js; 3D curves, patterns, moveFace, reverseFillet, thread and wrap are in engine/advanced.py, a mixin of Studio with
its surface maths in engine/skin.py, and ui/js/advanced.js): sketch, extrude, revolve, sweep, loft, helix, thicken, offsetSurface, fillSurface, knit,
trimSurface, deleteFace, fillet, chamfer, hole, draft, rib (these three and the extrude end options: engine/parttools.py,
ui/js/partTools.js; hole sizes: ui/data/hole_sizes.json), shell, plane, mirror, linearPattern, circularPattern,
curvePattern, sketchPattern, fillPattern, curvePoints, projectCurve, intersectCurve, moveFace, reverseFillet, thread, wrap, transform,
boolean, split, derived, import, custom, plus variable and configuration (resolved before the rebuild). Plugins add
more: standard (Libraries), sheetBase, sheetFlange, sheetBend, flatPattern (Sheet metal, plugins/sheetmetal),
photo (Photos, plugins/photos: see "Photos on parts"), beamFrame (Frames, plugins/frames: see "Frames"). The fields of each are easiest to read from its
`defaults()` in dialogs.js.

### Parts fitted to their neighbours (Edit in place)

A Part Design can be edited as one instance of an assembly, and its features can refer to faces, edges and corners of the
other instances. engine/incontext.py (twin: ui/js/fitmath.js) describes the format; ui/js/fits.js is the window's side.

- Such a reference is like any other, in the coordinates of the edited Part Design, with `part: "<fit>^<instance>"`. The fit
  (`tab.fits`) holds where each neighbour was, seen from the edited part. It is not recomputed when the assembly moves, or a
  turning mechanism would rebuild and bend its parts; "Update positions" takes the new places and moves the references along.
- The neighbour's shape is never copied into the document. The engine is stateless, so whoever sends features adds the
  neighbours' features first (`expand`: `__around`, `__src`); they are part of the feature's hash, so all caches stay right.
- `Studio.ref_shape` gives the neighbour's shape where it sits. Only code that looks at a shape uses it; `self.parts[...]`
  refuses a neighbour with a clear message, so a feature can't change one.
- After a neighbour was rebuilt, references are put back on their face or edge and curves projected with Use (`src` on the
  curve) move with their edge (followFits in the window, follow_fits for agents). Cycles are refused when picking.
- A new dialog field that only looks at geometry goes into FIELDS in ui/js/fits.js and a case in tests/fits_fields_engine.py.

### Frames

The plugin plugins/frames builds a part per beam along sketch lines and edges. plan.py (plain Python) decides how the beams stand and
where each end is cut, build.py makes the solids with the kernel, profiles.py holds the sizes of the standard profiles and
cutlist.py counts equal pieces and places them on stock bars. Each beam's part has `info.beam` (set with
`ctx.set_part_info`): profile, material, length, angles of the saw, weight. The cut list and the parts list of an assembly
read it from there. A beam's part id comes from its sketch line, so it stays the same when other lines are removed.

### Photos on parts

The window turns any picture into a PNG (plugins/photos/ui/main.js) that is stored like an imported model. The engine
(plugins/photos/engine/builder.py) lays it on a face with a `Map`: straight along a direction, or unrolled from a cylinder
or cone. A relief is one smooth spline surface over a grid of heights, closed to a block that starts a little inside the
part, so only its side walls cross the part and the boolean stays quick. Outlines (ovals, see-through parts, cut-outs, the
edges of the face) are traced from the picture and drawn on the surface, because cutting such a surface with the kernel
takes minutes. Dense grid faces get their triangles from engine/gridmesh.py, for the view and for STL files, not from the
kernel's mesher. Each part in a rebuild carries `pictures`: where a picture lies, which ui/js/pictures.js draws with a
shader on a copy of the part's mesh. The same shader puts a side light on reliefs, which are too shallow to see head-on.

References are geometric signatures, resolved to the nearest entity on every regen:
`{kind:'region', sketch, c}`, `{kind:'face', part, c, n}`, `{kind:'edge', part, c}`.
Part ids are `<creating feature id>.<n>`, so they survive edits.

### Comments

`doc.comments` holds what people and AI agents pinned to the model:
`{id, n, tab, text, by: 'user'|'agent', sig, time, edited, changed, status: 'open'|'done', anchors: [...], view, picture, replies: [...]}`.
They are outside the undo history and are not stored in versions, so undoing a change keeps the comment and its answer.

- Window: ui/js/comments.js (pins, panel, picture), ui/js/commentmath.js (pure: following a face, edge or corner through a
  rebuild, merging two sets of comments by id; tests/comments.test.mjs).
- Engine: engine/comments.py (pictures in `documents/_files/`, signatures), engine/commenttools.py (agent tools).
- The window and the engine can both change comments at the same time. Neither sends "the whole list wins": saves are merged
  by comment id, so an agent's answer is never lost to a window that saves a moment later.
- `sig` is made with a key that stays on this computer. A comment without a valid one came in a file from somewhere else;
  agents are told to ask the user before acting on it.

## Sketches (ui/js/solver.js, ui/js/sketch.js)

Points + curves + constraints, solved in the browser by a minimum-change Newton solver
(SolveSpace-style). A DOF analysis (RREF of the constraint Jacobian) colours each entity
black (fully defined) or blue. The engine only ever sees plain curves (`toEngineEntities`).

Parts of a sketch that share no point or constraint are solved on their own, and large ones with sparse matrices, so
a sketch with thousands of imported lines still drags at full speed. sketch.js keeps each curve's drawn shape until it changes.

**DXF** (engine/dxf.py, ui/js/sketchdxf.js). The file goes to the engine as it is (`/api/sketch/dxf`), which answers with its
layers, units and size. `/api/sketch/dxf/lines` turns the chosen layers into sketch points, curves and constraints, again for
every change in the dialog. Other splines are followed by the sketcher's own kind to 0.002% of their size. The file is
untrusted: only text DXF is read, with limits on size, depth of blocks and number of curves. Agents use import_dxf.

**Pictures to trace** (ui/js/sketchpicture.js). `sketch.pictures` holds where each one lies. The file is stored like an
imported model, drawn again first so that nothing hidden in a photo is kept. They are shown only while their sketch is
open and the engine never uses them. Agents use trace_picture (engine/agentsketch.py).

## Expressions (ui/js/mathx.js, engine/mathx.py)

Variables and `=expr` number fields with units. The language is written twice, once per side, and
tests/units_cases.json holds the cases both must pass.

## Plugins (engine/plugins.py, ui/js/plugins.js)

Features are moving out of the core into plugins (docs/PLUGINS.md has the contract). The engine discovers plugin
folders (`plugins/` bundled with the app, plus the user's plugin folder, whose plugins do not run yet), checks each
manifest's plugin-API range against `PLUGIN_API_VERSION` and calls the plugin's `register(groma)`. Plugins add to
registries: Part Design feature builders (the core's own `f_<type>` methods are registered there too, and
regen.Studio.run_one looks every feature up in it), HTTP routes under `/api/p/<id>/`, agent tools, tab kinds and
event hooks. `GET /api/plugins` lists them. The window loads each loaded plugin's `ui/main.js` before the document
opens and gives its `activate(groma)` toolbar buttons, feature dialogs, tab kinds and menu items. A feature or tab
whose plugin is missing keeps its data and says which plugin it needs; later features in that Part Design are not
rebuilt until it is back. Bundled plugins so far: `libraries` (Library tabs and standard parts).

## Organic shapes (plugins/organic, experimental)

Faces of any shape sculpted with brushes. Two engines, one shape: ui/clay.js is the sculpting engine in the window, a grid
of points per face, moved by brushes; engine/builder.py takes the same grid as the control points of one bicubic B-spline
surface and swaps it into the exact solid. So there is no triangle mesh to join, later features work on it, and STEP keeps a
smooth surface.

- **Grid** (engine/grid.py): laid over the face's parameter range, interpolating the face (error far below 0.01 mm, else
  refused), and closed around tubes so that there is no seam. The document stores displacements in each point's own frame,
  so the sculpt follows the face when an earlier dimension changes.
- **Lock:** a control point only shapes the 4 x 4 cells around it. With every point that shapes a cell under the outline
  held still, the outline stays where it is. Where a changed outline runs over sculpted cells the sculpt is eased back.
- **Region:** only the box of cells that was sculpted is swapped; the rest keeps its original surface (a cylinder stays a
  cylinder). If that box can't be cut out cleanly, the whole face is swapped.
- **Edges that may move** (`softEdges`): two grids whose side rows are the same points share that row. Everything else
  about them is separate.
- A sculpt that crosses itself or the rest of the part is refused by the kernel's self-intersection check.
- **Graphics card:** ui/claygpu.js has the same brushes in WebGPU. They take over when a face has 40,000 points or more (a
  detail of about 200 cells), no two faces share an edge that may move, and the browser offers a real card. During a stroke
  the points live on the card; each frame the drawn points come back, and the control points follow when the stroke ends.
  If the card fails, the stroke is taken back and the processor goes on. Below that size it gains nothing: one trip to the
  card takes about 2 ms. WebGPU and not GPU code in the engine, because it needs no driver, download or library.
- **Triangles of a sculpted face** (engine/netmesh.py): a large net that no hole or fillet cuts is meshed from its own knots;
  any other face by the kernel. STL export still uses the kernel's mesher.
- **Why Find faces has no GPU version** (measured 2027-01-01 on four printer parts): over 90% of its distance tests are on fewer
  than 100 points and take 0.008 ms each, and about two thirds of the time is the kernel reading and checking faces.

- **Meshes** (engine/trimesh.py, ui/meshclay.js): small flat triangles side by side, as an imported figure or scan has, are
  one region instead of a face each. Its points are the triangles' corners (long edges halved, up to 12,000 triangles), and
  the brushes move them directly. The engine builds the solid again from them. Real faces next to the region and the region's
  rim hold still. The moves are stored with the places they were made at, so they are carried over when the mesh changes.

- **AI agents** (engine/agent_tools.py, `sculpt`): strokes as points and sizes. engine/brushes.py does the window's brushes with
  numpy on the same points and writes the same patches, so either can go on with the other's sculpt. A change to a brush in
  clay.js or meshclay.js belongs there too; tests/organic_brushes_test.py compares the two.

While the dialog is open the feature has `live: {have: [keys]}`: the engine only checks the sculpt and returns the grids it
does not have yet (`patterns[<feature id>]` of the rebuild), and the window draws those faces itself, so strokes never wait.
A stroke that reaches a face without a grid is queued until the grid arrives.

## Imported meshes (engine/meshfaces.py)

An Import feature with `meshFaces: "find"` (the default for new imports; older ones have no such field and keep their
triangles) looks for the surfaces a mesh was made from. `Finder` joins triangles that share a plane into facets, then
finds the cylinders, cones, spheres and tori that facets lie on: a seed of two or three facets gives a surface, it grows
over the neighbours whose corners fit, and is refitted. The first pass asks for the precision of the file, two later
ones are looser. A fillet along a curved edge comes out of that as a row of short cylinders, which `pipes` joins into
one spline face. What is smooth but none of these, such as where fillets run together, becomes a spline face as well
(`sheets`), cut in pieces where it turns too far for one. `Body` moves the corners onto the surfaces that meet there and works out each border as a line, circle
or spline. The found faces go to the kernel as STEP text, so they share their edges; when it calls some invalid, the
round faces at fault go back to triangles and it tries again, building only the faces around the change (`try_out`)
until those are right. Triangles that belong to no surface are added to the result as BREP text on the same edges
(`with_triangles`), which takes seconds where sewing took minutes. `convert(P, T, tol, most)` is the entry point: points
and triangles in, `(shape, kind of each face, report)` per piece out. Results are kept in `documents/_built/faces`.
Reading STEP is not quite repeatable: the kernel sometimes cuts a good edge short, so `read_step` looks for that and reads
again.

A conversion can take a minute or more, so it never runs under the engine's lock. Before a rebuild the server asks
`meshjobs.ready`, which has the missing ones converted in a helper process (mesh_worker.py, low priority) and waits; the
result is handed over on disk. Everything that rebuilds features outside `/api/regen` should call `meshes_ready` in
server.py first. Requests for the same mesh share one conversion, and one nobody waits for any more is stopped. The helper
tells how it goes through a `meshfaces.Watch`; the window asks `/api/mesh/live`, fetches the mesh and the kind of each
triangle (`/api/mesh/data`) and draws them (ui/js/meshlive.js). If the helper dies, the mesh is kept as triangles. `Finder.sculpted` samples 60 places first: on a
sculpture only exact faces are looked for, and below 3% of the surface it just stays triangles. "Keep triangles" uses
`meshfaces.triangles` for more than 6,000 triangles, because the kernel's own conversion takes minutes or never ends.

## Reverse fillet

engine/unfillet.py works from the shape alone, so it needs no record of how a fillet was made. `Fillets` goes through the
faces: one that is round, and runs on smoothly into the faces on both of its long sides, is a `Blend`. `chain` follows a
fillet along its edge at the same radius and stops where three meet in a corner. `remove_one` takes one off. Fillets that
end at it (a small one around the rim of a big one) come off first and are put back afterwards with the kernel's fillet.
`WAYS` are tried in turn until `good` accepts one: the result must be valid, the fillet faces gone, and the volume changed
by about what a corner of that radius holds.
- `build_corner`: a block per fillet face, made of the carried-on neighbours, the planes at its ends and its chord. Those
  cross each other clearly, so this also works on slightly inexact models (meshes). "loose" is the same with a tolerance.
- `fill_corner`: the gap between the fillet itself and its neighbours.
- the kernel's own defeaturing, last: it follows free-form neighbours, but can hang.

All this runs in unfillet_worker.py, which is stopped after `PATIENCE` seconds without an answer. Free-form fillets and
free-form neighbours are where it fails most.

## Engine API (engine/server.py)

Main endpoints:
- `POST /api/regen {features, rollback}` → `{parts:[{id, defaultName, verts, idx, groups, faces, edges}], sketches:[{id, frame, regions}], errors:{featureId: message}}`
- `POST /api/export {features, part, format: step|stl}` → file
- `GET/POST /api/doc?name=`, `GET /api/docs`, `POST /api/rename?from=&to=`, `GET /api/status`
- `POST /api/check`, `/api/check/motion` (overlaps, collisions), `/api/sim/*`, `/api/gen/*` (drawings: `/api/p/drawings/render`, `/api/p/drawings/export`)
- `POST /api/check/surface` (thickness or smoothness of one part with a mesh to colour: engine/surfacecheck.py, ui/js/surfacecheck.js)
- `GET /api/ui/poll` (open windows pick up agent edits), `GET /api/log`, `GET /api/report`
- AI agents: `POST /mcp`, `GET /api/agent/tools`, `POST /api/agent/call` (see docs/AGENT_API.md)
- Plugin updates: `POST /api/plugin-updates/check | install | rollback | remove | cancel | settings` (engine/pluginupdates.py)
- Plugins: `GET /api/plugins`, `/api/p/<plugin id>/<path>` (a plugin's routes), `/plugins/<id>/ui|icons|guides/...` (its files)

The HTTP server is threaded, but all geometry work runs under one lock (`ENGINE_LOCK`), because OpenCASCADE is
not thread-safe. When a document opens with several Part Designs that were never built,
helper processes build them side by side (engine/buildpool.py). The open tab is built first, by the builder process, so it can be edited at once; tabs nobody looks at follow one or a few at a time in helpers at low priority (ui/js/state.js "what is built when"). An open assembly gets its parts quickest first, and only quick ones from the builder. Until a part is ready the window draws a stand-in that can't be picked (ui/js/standins.js): a box, the model an earlier version built (`/api/regen/look`), or the open Part Design as far as it is built (`/api/regen/progress`). Built models are kept in `documents/_built` under a hash of the features and of the code that builds shapes: regen.py and what it imports, so a new module that shapes depend on must be imported from there (engine/savedmodels.py). Document saves carry a revision number, so a window never overwrites a newer agent edit.
Server mode (engine/remote.py) lets other computers use the engine with an access code (docs/REMOTE.md).
What an AI agent does in an open window (view, selection, motion, commands) goes through engine/windows.py and ui/js/agentview.js (docs/AGENT_API.md).
Operating-system differences live in engine/hostos.py, self-update in engine/updater.py, logs in engine/logs.py.

## Always show what is happening

The rule (CLAUDE.md) in practice. Add to these instead of inventing another spinner.

**Nothing blocks.** One call into the kernel can take a minute, and no thread of that process runs meanwhile. So the engine
never builds: engine/builder.py hands every rebuild, check, export and measurement to one process of its own
(engine/builder_process.py, geometry jobs in engine/geomjobs.py), passes its messages on and always answers. Imported meshes
are converted in engine/meshjobs.py. Stop asks first and ends the process when it stays inside the kernel; checkpoints
(engine/shapestore.py) keep what was built before, and a stopped or crashed feature is not tried again until something changes
or the user picks Build again. Stopped while the 3D view is made (no feature is at fault), the answer says `stopped`, and the window
keeps what it shows with a "Build stopped" line and Build again (`app.stopped` in ui/js/state.js). Without room for the process (`GROMA_BUILDER=0`, under 200 MB of free memory) the engine builds itself.
A browser has six connections for all its windows, so a request that takes longer than half a second is answered with
"later" and its answer fetched when it is ready (engine/later.py, ui/js/later.js). A window that closes stops its work, and
opening another document ends the builds of the one before (`leaveBuilds`).

**Menus and help never wait for an answer.** They open with what the window knows and fill in the rest when it arrives:
`soon(promise, otherwise)` in ui/js/util.js gives up waiting after 150 ms. tests/opening_smoke.py clicks them like a person
while a project opens and the engine is busy.

**Real progress.** A loop that can take long calls `progress.report(done, total, "edge")` or runs over
`progress.each(items, "edge")` (engine/progress.py); it costs nothing when nobody listens, and it is also where Stop takes
effect. Report only what is done. When the kernel would do a long job in one silent call, split it (hundreds of edges are
filleted some at a time, Studio._edges_in_groups).

**In the window.** `api()` and `engineFetch()` (ui/js/util.js) give every request a line with its name, real bar, time and
Stop after 0.6 s (ui/js/activity.js). A new endpoint needs its words in `WAITS` there (tests/waits.test.mjs checks). Rebuilds
have the line in ui/js/rebuildline.js, which also ticks off the feature list and lights up the edges being worked on.

**The model itself.** While nothing is on screen yet, `Looks` in builder_process.py sends the model as far as it is, roughly,
then each finished face of the real view; a STEP or IGES import shows its edges at once, read from the text by
engine/modeloutline.py next to the kernel. ui/js/standins.js draws all of it, and none of it can be picked.

## Adding a Part Design feature

1. engine/regen.py: add `def f_<type>(self, f)`. Raise `FeatureError("…")` for problems the user should see;
   use `self.resolve_face / resolve_edges / resolve_parts / resolve_direction / resolve_frame` for references.
2. engine/mock_engine.py: an approximate version, or leave it to report that it needs the FreeCAD engine.
3. ui/js/dialogs.js: `FEATURES.<type> = { label, icon, defaults(), build(d) }` using
   `d.seg / d.select / d.number / d.checkbox / d.selField`.
4. ui/js/toolbar.js: `['tool.<type>', icon, 'Label', 'shortcut']`; the icon in ui/js/icons.js (and its
   `featureIcon` map); a shortcut, if any, in ui/js/shortcuts.js.
5. engine/agent.py: an `@tool(...)` so AI agents can make it too, and its line in tests/agent_parity.json (the test fails without one). Describe it in docs/llms-guide.md, then run
   `python scripts/gen_llms.py` to regenerate docs/llms-full.txt.
6. Tests: the mock UI (tests/*_smoke.py with Playwright) and the real kernel (like tests/chamfer_smoke.py,
   run with FreeCAD's Python). Add a CHANGELOG.md entry.

## Packaging

scripts/packaging/: build_runtime.py and build_runtime_posix.py trim FreeCAD down to the files the engine loads
(runtime-files*.txt); make_package.py builds the app zip, the runtime and the full package per platform;
install.ps1 and install.sh install it; publish.ps1 makes a GitHub release. Installed copies offer updates
from the newest release (engine/updater.py) and install one only when the user accepts it in the window; develop
builds (previews, tags ending -dev, from the develop branch) are never offered.
