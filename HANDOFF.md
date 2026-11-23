# Handoff: continuing Strata in Claude Code

Start a Claude Code session in this folder and say something like:
"Read HANDOFF.md and CLAUDE.md, then continue with the next roadmap item."
CLAUDE.md is loaded automatically; this file is the longer briefing.

## What Strata is

A free, local CAD app whose interface and workflow copy modern CAD (Part Studios, feature list with
rollback bar, constraint sketcher, floating feature dialogs, assemblies with mates, modern CAD mouse
and shortcuts), running on FreeCAD's geometry kernel. Built for Aviv, who knows modern CAD well.
Goal: an modern CAD user should feel at home immediately. "FreeCAD disguised as modern CAD" is a failure.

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

v0.8 (2026-11-23) added the AI agent API (engine/agent.py, MCP at /mcp, mcp/strata_mcp.py stdio
bridge, live sync into the window, docs/llms*.txt, docs/AGENT_API.md). Verified on real FreeCAD 1.1.4.
When adding a Part Studio feature, also add an agent tool for it in engine/agent.py and rerun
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
WSL Ubuntu (apt, dl.openfoam.com repo) and Strata runs it through `wsl -e bash -lc`.
Dev helpers (only with STRATA_DEV=1): POST /api/dev/reload (hot-reload sim/agent), GET /api/dev/call?fn=...

Known gaps / next steps (priority order):
1. Fillet radius drag handle (extrude already has one in dialogs.js `manipulators`).
2. Hole feature; thicken; draft; more plane types (3-point, midplane, angle).
3. Sketch: trim, extend, sketch fillet, text.
4. Mates: cylindrical, planar, ball, mate limits; mate connectors placed manually.
5. Variables table (#name usable in any number field); configurations later.
6. Persistent naming is geometric-signature based (nearest centroid/midpoint + area). It is
   robust for typical edits; big topology changes can re-bind to the wrong face. A FreeCAD fork
   exposing TNP element maps to Python is the long-term fix.
7. Performance for big models: tessellation is a Python loop in engine/regen.py
   (`tessellate_part`). If it gets slow, batch per shape or cache per feature.

## Running

- **On Aviv's PC:** double-click `Strata.vbs` once. It creates Desktop + Start menu shortcuts
  ("Strata"), starts the engine hidden with FreeCAD's Python, opens the app window (Chrome or
  Edge app mode). The engine logs to `engine.log` and exits ~75 s after the last window closes.
- **Dev server with real engine:** `"C:\Program Files\FreeCAD 1.1\bin\python.exe" engine\server.py`
  then open http://127.0.0.1:8765. (Set `FREECAD_DIR` if FreeCAD is elsewhere.)
- **Mock engine (no FreeCAD, approximate shapes):** `python engine/server.py --mock`.
- After changing engine/*.py restart the engine; UI changes just need a reload (Ctrl+R).

Windows note: Smart App Control blocks .bat/.vbs files that came from the internet (zip downloads).
Files created on the PC itself are fine. If a launcher is blocked: file Properties → Unblock.

## Tests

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
| ui/js/state.js | Document model, undo/redo, regen calls, autosave |
| ui/js/main.js | Wiring: toolbar actions, picking, context menus, tabs, versions, measure |
| ui/js/viewport.js | three.js scene, modern CAD mouse navigation, picking, highlight, drag arrows |
| ui/js/dialogs.js | Feature dialog framework + every Part Studio feature's dialog |
| ui/js/sketch.js | Sketch mode: tools, snapping/inference, drag, dimensions, glyphs |
| ui/js/solver.js | 2D constraint solver + DOF analysis + conversion to engine curves |
| ui/js/assembly.js | Mate connectors, mates, assembly solve, instance dragging |
| ui/js/featurePanel.js | Left panel: feature list, rollback bar, parts, instances, mates |
| ui/js/toolbar.js, shortcuts.js, icons.js, viewcube.js, actions.js, util.js | as named |

## Adding a Part Studio feature (the usual loop)

1. engine/regen.py: add `def f_<type>(self, f)`; raise `FeatureError("…")` for user-facing
   problems; use `self.resolve_face/resolve_edges/resolve_parts/resolve_direction/resolve_frame`.
2. engine/mock_engine.py: optional approximate version, or it reports "needs the FreeCAD engine".
3. ui/js/dialogs.js: `FEATURES.<type> = { label, icon, defaults(), build(d) }` using
   `d.seg / d.select / d.number / d.checkbox / d.selField`.
4. ui/js/toolbar.js: add `['tool.<type>', icon, 'Label', 'shortcut']`; icon in icons.js;
   `featureIcon` map in icons.js.
5. Test with the mock UI, then against real FreeCAD.

## Releases

Versions are git tags (v0.1 … v0.12) with notes in CHANGELOG.md. Builds are published on the
"Download Strata" page (a claude.ai artifact owned by Aviv). To release: tag, add a CHANGELOG entry,
zip a clean clone of the repo as StrataCAD-vX.Y.zip, upload it as an asset of that artifact, and add
an entry at the top of the page's versions.json (version, date, url, size, changes).

## Conventions

See CLAUDE.md (units mm, Z-up, modern CAD plane conventions, geometric references, no bundler,
original icons only — never modern CAD's artwork or name).
