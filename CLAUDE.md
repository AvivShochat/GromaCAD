# GromaCAD (Groma) — a parametric CAD app on a FreeCAD engine

Owner: Aviv. Goal: a free, local CAD app with a clean, modern, browser-style workflow — not FreeCAD
reskinned. Someone fluent in any modern parametric CAD tool should be productive with little relearning.

## Architecture (read docs/ARCHITECTURE.md for detail)

```
ui/       Web front end (vanilla ES modules + three.js, no build step).
          Owns the document model: Part Designs (feature lists) and Assemblies.
engine/   Python HTTP server that runs inside FreeCAD's Python. Stateless:
          receives a Part Design's feature list, rebuilds it with OpenCASCADE
          (FreeCAD's Part module) and returns tessellated parts, edges, sketch regions.
mcp/      stdio bridge for AI tools (groma_mcp.py; strata_mcp.py is the old name, kept for old configs).
scripts/  Launchers (Groma.vbs at the top level on Windows, scripts/gromacad on Linux/macOS) and
          scripts/packaging/ (trimmed FreeCAD runtime, packages, installers, releases).
freecad/  Only in installed copies: the bundled, trimmed FreeCAD (not in git).
documents/ Saved documents (JSON).
```

The UI never uses FreeCAD's Qt interface. FreeCAD is the geometry/regeneration engine only.

## Rules

- **A familiar, fast workflow is the product.** Follow common parametric-CAD conventions (feature list,
  rollback bar, constraint sketcher, mates) but write all text, icons and artwork ourselves.
  Never use another CAD vendor's name, logo, icons, screenshots, help text or wording, and never
  study a commercial CAD service to copy it. Icons are our own SVGs (ui/js/icons.js).
- Units are millimetres everywhere. World is Z-up. Planes: Top = XY (+Z),
  Front = XZ (normal −Y), Right = YZ (+X).
- References between features use **geometric signatures** (centroid / midpoint + normal),
  matched to the nearest entity on each regen. Never reference by face/edge index.
- Engine is stateless and deterministic: same feature list in → same result out.
  Part ids derive from the creating feature id (`<featureId>.<n>`).
- **Always show what is happening.** The user must never wonder whether the app is stuck. Anything that can take longer than
  a moment shows real progress: best the model itself appearing and getting finer, else a bar that counts work that is done,
  with Stop. Never a bare spinner, an empty view, or a bar that is only a timer. And nothing may block the rest: menus, help,
  tabs and saving answer at once whatever is being built. How: docs/ARCHITECTURE.md, "Always show what is happening".
- A failing feature must not break the studio: engine reports it in `errors`, skips it,
  and the UI shows it red in the feature list.
- Keep `ui/` dependency-free apart from vendored three.js. No bundler.
- Shortcuts live in one table: ui/js/shortcuts.js. Theme colours live in ui/css/app.css `:root`
  (3D colours in ui/js/viewport.js THEME, sketch colours in ui/js/sketch.js SK_COLORS).
- Sketches are constraint models ({points, curves, cons}) solved in the browser by ui/js/solver.js;
  the engine only receives plain curves via toEngineEntities(). Keep the solver fast: drags solve every frame.

## Running

Read HANDOFF.md first when picking this project up.

- Windows: double-click `Groma.vbs` (creates Desktop/Start menu shortcuts, starts the engine hidden,
  opens the app window). `scripts\run.bat` is the older console-window launcher.
- Linux / macOS: `scripts/gromacad` (`--server` for server mode, docs/REMOTE.md).
- Dev without FreeCAD: `python engine/server.py --mock` uses engine/mock_engine.py
  (boxes/prisms only, no booleans) so the UI can be worked on anywhere.
- UI smoke test: `python tests/ui_smoke.py` (headless Chrome screenshots, needs --mock server).
- Solver tests: `node tests/solver.test.mjs`. The full list of tests is in README.md > Tests.

## Status

See docs/ROADMAP.md, CHANGELOG.md and HANDOFF.md. The first engine features were verified against real
FreeCAD 1.1.4 on Windows (2026-11-22); later ones have their own tests in tests/. Owner's preference: work autonomously, check in only when blocked.
