# Handoff: continuing GromaCAD in Claude Code

(GromaCAD was called Strata until 2026-11-27; older notes below still use that name.)
For contributors, README.md and docs/ARCHITECTURE.md are the place to start; this file is the running log of
work sessions and the owner's rules for them.

Start a Claude Code session in this folder and say something like:
"Read HANDOFF.md and CLAUDE.md, then continue with the next roadmap item."
CLAUDE.md is loaded automatically; this file is the longer briefing.

## >>> Current state 2026-11-27 (read this first) <<<

### Packaging and self-update (2026-11-29)
scripts/packaging/: build_runtime.py (trimmed FreeCAD from runtime-files.txt + scipy, ~340 MB, verified with
PATH stripped to System32), make_package.py (app zip from git-tracked + untracked non-ignored files, i.e. the
working copy; runtime zip; full "-windows" zip with install.ps1 + "Install GromaCAD.cmd"), publish.ps1
(%APPDATA%\GromaCAD\publish.json = {"repo"} for GitHub releases or {"folder"}; skips when the content hash is
unchanged; -Install adds an hourly scheduled task; runtime zip uploaded only when it changes).
scripts/update.ps1 runs from Groma.vbs before the engine starts when update.json exists, but then only swaps in a
runtime staged by an accepted update (it downloads only with -Apply/-Force, as install.ps1 uses it); never in a
checkout with .git. Groma.vbs prefers <root>\freecad. Test engines: pick a port nobody uses (8766 is often taken by other
threads' dev engines; two servers can bind it on Windows and requests go to either).

### Collision check through motion (2026-11-28, committed)
engine/motion.py (new): every limited joint / revolute-slider mate / whole-instance joint is moved through its range
(unlimited revolute: one turn; unlimited slider: skipped with a motion_unbounded info flag). Only pairs whose
relative pose changes are tested, after a swept-box prefilter. Each pair is followed by conservative advancement:
exact distance at a pose (analysis.pose_job "dist" in the overlap workers), path bound = largest chord of a
tessellation-hull vertex x arc factor (+ 2 sin(phi/2) x deflection); an interval is safe when d0 + d1 > 1.05 x
(P_a + P_b), else it is split (k from reach / (d0 + d1)) down to res = max(0.05 mm, 1% of the smaller part). Where
d = 0 the common volume decides collision vs touching. Flags: motion_collision {a, b, ranges, worst, worst_t,
volume_mm3, motion_key...}; meshes at the worst pose. Endpoints: POST /api/check/motion (UI), check_design
motion=true (agents; whole-motion collisions already listed as static overlaps are dropped).
UI: checks.js second pass after the static check ("Collisions while moving", click poses the mechanism, display
only); motion.js Animate "Check collisions" (ticked rows as one motion, key "anim", unit %).
Timing: Pan unit 14 s (body vs Turntable distToShape is 0.43 s and already uses all cores inside OCC, so more
worker processes don't help; a point-cloud KD-tree bound was tried and dropped: too loose or too slow).
analysis.common_result: seam fix (empty clipped result + touching -> intersect whole shape with the other's clip)
and SLIVER = 1e-3 mm films between touching faces are not overlaps. Aircraft Assembly 1: same 37 overlaps, same time.
Test scripts: a thin 0.4 mm arm turning past a 0.4 mm post at 45 deg (samples at 40/50) is found at 44.1-45.9 deg.

Last release: v0.26 (commit 22f6995, engine restarted 2026-11-27). v0.21–v0.25 added: 3D model import (STEP/IGES/STL/OBJ/BREP,
`import_model` tool incl. `url` downloads, bodies auto/one/separate), tab folders, scrollable tab
bar, STEP colours (custom STYLED_ITEM parser in regen.step_colours; FreeCAD headless loses them),
merged drawing for big parts (>400 faces → one mesh + face/edge proxies in ui/js/viewport.js).

### v0.26 — committed and live; UI not yet tested by hand
User asks: (1) "Library" tab type for standard parts (screws, nuts, washers, electronics) with
parametric options; (2) intersection flags in Part Designs/assemblies + other analysis for LLMs.
New files: engine/standards.py (15 kinds, ISO tables M2–M12, `build(f)`), engine/analysis.py
(overlaps via bbox prefilter + common volume, shape_flags), ui/js/library.js, ui/js/checks.js,
ui/guides/library.md, ui/guides/check-design.md. Modified: regen.py (f_standard), server.py
(/api/check, /api/standards, host.check_*/measure), agent.py (library helpers, studio_by_id with
configured ids "<itemId>@k=v;k=v", tools list_library, create_library_item,
set_library_parameters, check_design, measure, list_tools, call_tool; add_instance accepts
library_item+parameters; edits/get_assembly return `flags`), mcp/strata_mcp.py (tools/list_changed
notifications), state.js, main.js, featurePanel.js, actions.js, dialogs.js, icons.js, toolbar.js,
app.css, docs/llms-guide.md, docs/llms-full.txt (61 tools).
Verified at agent level on a dev engine: all 15 kinds build, 63 size variants insert, overlap
flags (e.g. 500 mm³) and touching detection work, check_design on assembly ≈36 ms.

### Next step
UI-test v0.26 (create a new test doc, move it to `_to_delete/` afterwards): library tab renders,
catalogue "+" menu, param panel previews another size, Edit model / Done, Insert dialog lists
library items, instance "Change parameters…", Check design button (Part Design + assembly),
FEATURES.standard dialog. Fix bugs, release as v0.26.1 (CHANGELOG + commit + engine restart).

### Aviv's standing rules
- Restart the engine every time you change something (engine code changes need a restart).
- Test without taking over his PC: use a separate dev engine, not the window he uses.
  Dev engine: POST http://127.0.0.1:8765/api/dev/spawn?port=8766 (or run server.py with
  GROMA_DEV=1 --port 8766). On it: POST /api/agent/call {tool, arguments}, POST /api/dev/reload,
  /api/dev/call?fn=exit. Restart main engine: POST /api/dev/restart on 8765.
- Move test docs to `_to_delete/` (deleting is not allowed); add a CHANGELOG entry per release.
- Don't touch the "fixed wing aircraft" document; another chat's scheduled task edits it.

### Known issue reported by the user
"Another chat can't import models": Claude Desktop caches an MCP server's tool list at startup,
so old sessions lack import_model. Fix for the user: fully quit + reopen Claude Desktop. v0.26
added list_changed notifications and list_tools/call_tool so this shouldn't recur.

### Open ideas offered to the user, not yet answered
GitHub releases + auto-update; OpenMPI multi-core sims; desktop packaging; renaming the app.

## What GromaCAD is

A free, local parametric CAD app (Part Designs, feature list with rollback bar, constraint sketcher,
floating feature dialogs, assemblies with mates, right-drag rotate / middle-drag pan), running on
FreeCAD's geometry kernel. Goal: anyone who knows a modern parametric CAD tool feels at home quickly,
without it feeling like FreeCAD reskinned. All text, icons and artwork are our own.

## State on 2026-11-23

Works and verified against real FreeCAD 1.1.4 on Aviv's Windows PC:
- Engine features: sketch (Top/Front/Right, construction planes, planar faces), extrude
  (new/add/remove/intersect, blind/symmetric/through all), revolve, fillet, chamfer, offset plane,
  shell, mirror, linear + circular pattern, boolean. Regen ≈ 0.1 s for small parts. STEP/STL export.
- UI (tested headless against the mock engine, see Tests): everything in docs/ROADMAP.md "Done".
- Sketcher: constraint solver in the browser (ui/js/solver.js), blue/black DOF colouring,
  inference (H/V, midpoint, on-curve, intersections), one-click dimensions, Use (project edges).
- Assemblies: insert, fix, transform, fastened/revolute/slider mates, drag along free motion.

v0.7 (2026-11-23) added: sketch offset/mirror/linear+circular pattern, slot, polygon, ellipse,
spline, tangent + centre-point arcs, symmetric/normal/pierce constraints, sweep, loft, split,
derived parts. All verified on real FreeCAD 1.1.4.

v0.8 (2026-11-23) added the AI agent API (engine/agent.py, MCP at /mcp, mcp/groma_mcp.py stdio
bridge, live sync into the window, docs/llms*.txt, docs/AGENT_API.md). Verified on real FreeCAD 1.1.4.
When adding a Part Design feature, also add an agent tool for it in engine/agent.py and rerun
`python scripts/gen_llms.py`.

v0.12 (2026-11-23): sim.build_bodies (assembly bodies with matrices, per-part materials) + generalFuse pieces labelled per body/wall/core, write_inp_groups/post_groups; fluid_case FLUID_DEFAULTS expert keys and MRF rotor; fluid() retries in WSL on FoamBlocked; viewport.pick tiers include skline/skcurve.
v0.11 (2026-11-23): math + agent parity. engine/mathx.py (expression interpreter, Variable features resolved in regen.Studio and mock regenerate, NACA airfoils, Adkins-Liebeck design_propeller) with a JS twin ui/js/mathx.js for fields/manipulators; ~25 new agent tools (assemblies via a Python port of solveAssembly, versions, tabs, order, sim access); sim results persisted in sim-results/ (server.start_sim wraps the job). tests/math_smoke.py.
v0.10 (2026-11-23): sketch dimension preview (sketch.js dimCandidate/dimensionClick), drag manipulators in dialogs.js (linearManip/angleManip), plane types in regen.py f_plane (edge_of/point_of).
v0.9 (2026-11-23) added the Simulation tab (engine/sim.py, ui/js/simulation.js) and Open in slicer.
Structural: FreeCAD shape -> (print model: offset core + generalFuse) -> BREP -> gmsh.exe (tet10, msh 2.2)
-> CalculiX .inp (orthotropic skin with *ORIENTATION, homogenized core) -> ccx.exe -> .frd -> surface
fields. Verified on FreeCAD 1.1.4 (cantilever matches beam theory within ~2%).
Fluid: OpenFOAM case writer + runner (native ESI Windows build, or WSL). On Aviv's PC Smart App
Control blocks the unsigned Windows OpenFOAM build (exit 0xC0E90002), so OpenFOAM v2606 was installed in
WSL Ubuntu (apt, dl.openfoam.com repo) and GromaCAD runs it through `wsl -e bash -lc`.
Dev helpers (only with GROMA_DEV=1): POST /api/dev/reload (hot-reload sim/agent), GET /api/dev/call?fn=...

Known gaps / next steps (priority order):
1. Fillet radius drag handle (extrude already has one in dialogs.js `manipulators`).
2. Hole feature; thicken; draft; more plane types (3-point, midplane, angle).
3. Sketch: trim, extend, sketch fillet, text.
4. Mates: tangent (needs contact solving), closed loops (the mate solver is a tree); mate connectors placed manually.
   (Cylindrical, pin slot, planar, ball, parallel, screw mates, limits on every motion, gear / rack relations: done 2026-11-28.)
5. Variables table (#name usable in any number field); configurations later.
6. Persistent naming is geometric-signature based (nearest centroid/midpoint + area). It is
   robust for typical edits; big topology changes can re-bind to the wrong face. A FreeCAD fork
   exposing TNP element maps to Python is the long-term fix.
7. Performance for big models: tessellation is a Python loop in engine/regen.py
   (`tessellate_part`). If it gets slow, batch per shape or cache per feature.

## Logs (2026-12-13)
`logs/engine.log` (test engines: `logs/engine-<port>.log`) has every line with a time stamp: START/STOP markers
(a START after a missing STOP = the previous engine crashed, froze and was killed, or the PC shut down), API
requests with status and time, agent tool calls, simulation jobs, tracebacks, slow/stuck ENGINE_LOCK reports
with thread stacks, and the window's own reports ("window <id>: ..." from ui/js/log.js: Engine offline, failed
or slow rebuilds, uncaught JS errors). Native crashes: `logs/crash.log` (faulthandler). MCP bridge: `logs/mcp.log`.
Agents read it with the `read_log` tool; `GET /api/log?n=200&level=warn`. Code: engine/logs.py.
Restart engine button (ui/js/enginectl.js): click the engine pill, or the button on a "Rebuilding..." over 20 s or
on the "Engine offline" banner. POST /api/engine/restart stops simulations, spawns a fresh engine on the same port
and exits; no engine lock needed, so it works when the engine is stuck. GET /api/status shows what holds the lock.
Error reports (ui/js/report.js, engine/report.py): uncaught window errors, 5xx engine answers, engine errors (count
and newest in /api/ui/poll) and a previous engine's native crash (/api/status "crashed") open a dialog that shows the
scrubbed report (POST /api/report), copies it and opens a pre-filled issue on AvivShochat/GromaCAD in the system
browser (POST /api/report/open, local requests and that URL only). URL capped at 7000 chars; the rest is on the
clipboard. scrub() removes the access code (saved one too), tokens, home folder, user and computer names, addresses,
e-mails. Auto-opens at most once a minute, once per error; red "Error" pill reopens; engine menu › Report a problem.
Stress tests: tests/stress_engine.py, tests/stress_sim_race.py (run against a dev engine with its own GROMA_ROOT).

## Running

- **Windows:** double-click `Groma.vbs` once. It creates Desktop + Start menu shortcuts
  ("Groma"), starts the engine hidden with FreeCAD's Python, opens the app window (Chrome or
  Edge app mode). The engine logs to `logs/engine.log` and exits ~75 s after the last window closes.
  (`Strata.vbs` only forwards to `Groma.vbs` for old shortcuts.)
- **Linux / macOS:** `scripts/gromacad` does the same (`--server` for server mode).
- **Dev server with real engine:** `"C:\Program Files\FreeCAD 1.1\bin\python.exe" engine\server.py`
  then open http://127.0.0.1:8765. (Set `FREECAD_DIR` if FreeCAD is elsewhere.)
- **Mock engine (no FreeCAD, approximate shapes):** `python engine/server.py --mock`.
- After changing engine/*.py restart the engine; UI changes just need a reload (Ctrl+R).

Windows note: Smart App Control blocks .bat/.vbs files that came from the internet (zip downloads).
Files created on the PC itself are fine. If a launcher is blocked: file Properties → Unblock.

## Tests

The full list, including the tests that need no FreeCAD, is in README.md > Tests.
- `node tests/solver.test.mjs` — sketch solver (fast, no browser).
- `python tests/agent_smoke.py` — agent API + live sync + MCP (mock server on 8765).
- `python tests/sim_smoke.py` — simulation tab, loads, run, results, airflow (mock server).
- UI smoke tests need a mock server running and Python Playwright + Chrome:
  `python tests/ui_smoke.py <outdir>` then `tests/asm_smoke.py`, `tests/features_smoke.py`.
  They drive the real UI with the mouse and save screenshots; look at them.
  (On Windows set `CHROME` to your chrome.exe path.)
- Engine check against real FreeCAD: open http://127.0.0.1:8765, then in the browser console
  POST feature lists to `/api/regen` (see docs/ARCHITECTURE.md for the format). Every feature
  type was validated this way on 2026-11-22.

## Code map

| File | What |
|------|------|
| engine/server.py | HTTP server, document save/load, export, idle exit |
| engine/regen.py | Feature list → OpenCASCADE shapes → tessellation. One `f_<type>` per feature |
| engine/mock_engine.py | Stand-in engine for UI work without FreeCAD |
| engine/projectfile.py, filedialog.py, fileassoc.py | .groma project files + .gromaresults (docs/PROJECT_FORMAT.md), native Open/Save dialogs, double-click file association; linking in server.py |
| ui/js/state.js | Document model, undo/redo, regen calls, autosave |
| ui/js/main.js | Wiring: toolbar actions, picking, context menus, tabs, versions, measure |
| ui/js/viewport.js | three.js scene, mouse navigation, picking, highlight, drag arrows |
| ui/js/dialogs.js | Feature dialog framework + every Part Design feature's dialog |
| ui/js/sketch.js | Sketch mode: tools, snapping/inference, drag, dimensions, glyphs |
| ui/js/solver.js | 2D constraint solver + DOF analysis + conversion to engine curves |
| ui/js/assembly.js | Mate connectors, mates, assembly solve, instance dragging |
| ui/js/featurePanel.js | Left panel: feature list, rollback bar, parts, instances, mates |
| ui/js/toolbar.js, shortcuts.js, icons.js, viewcube.js, actions.js, util.js | as named |

Newer files (simulation, drawings, generative parts, library, motion, custom features, server mode, updates,
logs) are listed with what they do in docs/ARCHITECTURE.md.

## Adding a Part Design feature (the usual loop)

1. engine/regen.py: add `def f_<type>(self, f)`; raise `FeatureError("…")` for user-facing
   problems; use `self.resolve_face/resolve_edges/resolve_parts/resolve_direction/resolve_frame`.
2. engine/mock_engine.py: optional approximate version, or it reports "needs the FreeCAD engine".
3. ui/js/dialogs.js: `FEATURES.<type> = { label, icon, defaults(), build(d) }` using
   `d.seg / d.select / d.number / d.checkbox / d.selField`.
4. ui/js/toolbar.js: add `['tool.<type>', icon, 'Label', 'shortcut']`; icon in icons.js;
   `featureIcon` map in icons.js.
5. Test with the mock UI, then against real FreeCAD.

## Releases

Versions are git tags with notes in CHANGELOG.md. Since v0.27 releases are GitHub pre-releases on
AvivShochat/GromaCAD, built with scripts/packaging/make_package.py (publish.ps1 builds and uploads one on
Windows; Mac packages are built on GitHub's macOS runners); each carries the app zip, the trimmed FreeCAD runtime per platform, full packages and the
installers. Installed copies offer the newest newer release in the window and install it only when the user accepts
(engine/updater.py); experimental versions built from develop (tags ending -dev, like v0.36-dev = "0.36 Experimental"; up to 0.35 they were called "Preview") are never offered or picked by the one-line installers. Before v0.27,
zips were posted on a "Download Strata" claude.ai page.

Every release gets the next number, experimental or stable (Aviv, 2026-12-31): 0.36 Experimental, then 0.37, and so on. To publish
one, write .github/releases/<tag>.md and push the commit as branch release/<tag> (v0.30-dev from develop, v0.31 from
master, only what Aviv approved); .github/workflows/release.yml builds and tests all systems, then publishes.

## Conventions

See CLAUDE.md (units mm, Z-up, plane conventions, geometric references, no bundler,
original icons and text only — never another CAD vendor's artwork, wording or name).
