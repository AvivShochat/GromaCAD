# Architecture

```
 Browser window (Edge/Chrome --app)              FreeCAD's Python
 ┌──────────────────────────────┐   HTTP/JSON   ┌───────────────────────────┐
 │ ui/  modern CAD-style interface │ ────────────▶ │ engine/server.py          │
 │  - document model (tabs,     │  /api/regen   │ engine/regen.py           │
 │    features, sketches)       │ ◀──────────── │  OpenCASCADE via Part     │
 │  - sketch constraint solver  │   meshes,     │  stateless rebuild of a   │
 │  - three.js viewport         │   edges,      │  Part Studio feature list │
 │  - undo, autosave, versions  │   regions     └───────────────────────────┘
 └──────────────────────────────┘
```

## Why this split

The goal is modern CAD's interface, not FreeCAD's. FreeCAD's Qt UI can only be restyled so far,
so the UI is a separate web front end (modern CAD itself is a web app, which makes matching it
far easier) and FreeCAD is used purely as the geometry kernel and regeneration engine.
Anything the engine needs that FreeCAD's Python API can't do is where the FreeCAD source fork
comes in (see ROADMAP).

## Document model (ui/js/state.js)

```js
doc = { format: 'strata/1', name, activeTab, versions: [...],
  tabs: [
    { id, type: 'partStudio', name, features: [...], rollback: null|index,
      partNames: {pid: name}, partColors: {pid: hex}, hidden: {pid: true}, hiddenPlanes },
    { id, type: 'assembly', name, instances: [{id, studio, part, name, placement:{t, r}}], mates: [] },
  ] }
```

Features:

| type    | fields |
|---------|--------|
| sketch  | plane: 'Top'/'Front'/'Right' or {kind:'face', part, c, n}; sketch: {points, curves, cons}; visible |
| extrude | regions: [ref]; op: new/add/remove/intersect; endType: blind/symmetric/throughAll; depth; flip; mergeAll; targets |
| revolve | regions; axis: {sketch, a, b}; revType; angle; op |
| fillet  | edges: [ref]; radius |
| chamfer | edges: [ref]; distance |

References are geometric signatures, resolved to the nearest entity on every regen:
`{kind:'region', sketch, c}`, `{kind:'face', part, c, n}`, `{kind:'edge', part, c}`.
Part ids are `<creating feature id>.<n>`, so they survive edits.

## Sketches (ui/js/solver.js, ui/js/sketch.js)

Points + curves + constraints, solved in the browser by a minimum-change Newton solver
(SolveSpace-style). A DOF analysis (RREF of the constraint Jacobian) colours each entity
black (fully defined) or blue. The engine only ever sees plain curves (`toEngineEntities`).

## Engine API (engine/server.py)

- `POST /api/regen {features, rollback}` → `{parts:[{id, defaultName, verts, idx, groups, faces, edges}], sketches:[{id, frame, regions}], errors:{featureId: message}}`
- `POST /api/export {features, part, format: step|stl}` → file
- `GET/POST /api/doc?name=`, `GET /api/docs`, `POST /api/rename?from=&to=`, `GET /api/status`

The server is single-threaded on purpose: OpenCASCADE is not thread-safe.
