# Roadmap

## Done
- modern CAD-style shell: top bar, feature toolbar, feature list + rollback bar, parts list,
  floating feature dialogs with live preview, bottom tabs, view cube, S-key toolbar,
  context menus, versions panel, autosave, undo/redo, keyboard shortcuts.
- modern CAD mouse mapping, orthographic view, standard views, normal-to, zoom to fit.
- Constraint sketcher: line, corner/center rectangle, circle, 3-point arc, construction;
  coincident, horizontal, vertical, parallel, perpendicular, equal, midpoint, concentric,
  tangent, fix; dimensions (length, distance H/V/aligned, point-line, line-line, angle,
  diameter, radius); inference while drawing; drag solving; DOF colouring; box select.
- Features: sketch (planes or planar faces), extrude (new/add/remove/intersect,
  blind/symmetric/through all), revolve, fillet, chamfer.
- Assemblies: insert linked instances, transform. Studio edits flow into assemblies.
- Export STEP / STL per part.

## Next
1. First real run against FreeCAD 1.1 on Windows; fix API mismatches in engine/regen.py.
2. Extrude/fillet direct-manipulation arrows in the viewport (drag to set depth).
3. Mates: fastened, revolute, slider; mate connectors on faces/edges.
4. More features: shell, hole, linear/circular pattern, mirror, plane, sweep, loft, boolean.
5. Sketch: trim, extend, offset, fillet, slot, polygon, spline, use/convert edges.
6. Variables table, configurations-lite.
7. Measure tool, mass properties.
8. Native window (FreeCAD's Qt WebEngine) so no browser is involved.

## FreeCAD fork
Not needed yet: everything so far is plain FreeCAD Python API. The fork starts when the
engine needs something the API lacks (likely candidates: persistent topological naming
exposed to Python, faster tessellation with face/edge maps, fillet robustness tweaks).
