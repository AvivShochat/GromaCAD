# GromaCAD (Groma) — an modern CAD-style CAD app on a FreeCAD engine

Owner: Aviv. Goal: a free, local CAD app that feels like **modern CAD itself** — not FreeCAD
reskinned. Someone fluent in modern CAD should be productive with zero relearning.

## Architecture (read docs/ARCHITECTURE.md for detail)

```
ui/       Web front end (vanilla ES modules + three.js, no build step).
          Owns the document model: Part Studios (feature lists) and Assemblies.
engine/   Python HTTP server that runs inside FreeCAD's Python. Stateless:
          receives a Part Studio's feature list, rebuilds it with OpenCASCADE
          (FreeCAD's Part module) and returns tessellated parts, edges, sketch regions.
freecad/  (later) Our fork of FreeCAD's source, for engine changes Python can't reach.
scripts/  Windows setup/run helpers.
documents/ Saved documents (JSON).
```

The UI never uses FreeCAD's Qt interface. FreeCAD is the geometry/regeneration engine only.

## Rules

- **modern CAD fidelity is the product.** When in doubt, match modern CAD's behaviour, layout,
  wording, shortcuts and mouse mapping. Never copy modern CAD's logo, name, or icon artwork:
  icons are our own SVGs in a similar line style (ui/js/icons.js).
- Units are millimetres everywhere. World is Z-up. Planes: Top = XY (+Z),
  Front = XZ (normal −Y), Right = YZ (+X) — same as modern CAD.
- References between features use **geometric signatures** (centroid / midpoint + normal),
  matched to the nearest entity on each regen. Never reference by face/edge index.
- Engine is stateless and deterministic: same feature list in → same result out.
  Part ids derive from the creating feature id (`<featureId>.<n>`).
- A failing feature must not break the studio: engine reports it in `errors`, skips it,
  and the UI shows it red in the feature list (like modern CAD).
- Keep `ui/` dependency-free apart from vendored three.js. No bundler.
- Shortcuts live in one table: ui/js/shortcuts.js. Theme colours live in ui/css/app.css `:root`
  (3D colours in ui/js/viewport.js THEME, sketch colours in ui/js/sketch.js SK_COLORS).
- Sketches are constraint models ({points, curves, cons}) solved in the browser by ui/js/solver.js;
  the engine only receives plain curves via toEngineEntities(). Keep the solver fast: drags solve every frame.

## Running

Read HANDOFF.md first when picking this project up.

- Windows: double-click `Groma.vbs` (creates Desktop/Start menu shortcuts, starts the engine hidden,
  opens the app window). `scripts\run.bat` is the older console-window launcher.
- Dev without FreeCAD: `python engine/server.py --mock` uses engine/mock_engine.py
  (boxes/prisms only, no booleans) so the UI can be worked on anywhere.
- UI smoke test: `python tests/ui_smoke.py` (headless Chrome screenshots, needs --mock server).
- Solver tests: `node tests/solver.test.mjs`.

## Status

See docs/ROADMAP.md and HANDOFF.md. Every engine feature was verified against real FreeCAD 1.1.4
on Windows (2026-11-22). Owner's preference: work autonomously, check in only when blocked.
