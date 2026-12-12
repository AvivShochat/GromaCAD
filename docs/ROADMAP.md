# Roadmap

## Done
- App shell: top bar, feature toolbar, feature list + rollback bar, parts list,
  floating feature dialogs with live preview, bottom tabs, view cube, S-key toolbar,
  context menus, versions panel, autosave, undo/redo, keyboard shortcuts.
- Mouse mapping (right-drag rotate, middle-drag pan), orthographic view, standard views, normal-to, zoom to fit.
- Constraint sketcher: line, corner/center rectangle, circle, 3-point arc, construction;
  coincident, horizontal, vertical, parallel, perpendicular, equal, midpoint, concentric,
  tangent, fix; dimensions (length, distance H/V/aligned, point-line, line-line, angle,
  diameter, radius); inference while drawing; drag solving; DOF colouring; box select.
- Features: sketch (planes, construction planes or planar faces), extrude (new/add/remove/intersect,
  blind/symmetric/through all, drag arrow), revolve, fillet, chamfer, plane (offset), shell,
  mirror, linear pattern, circular pattern, boolean (union/subtract/intersect).
- Sketch inference snaps to curve intersections (constrains the point to both curves);
  one-click dimensions (Shift+click for between two items).
- Desktop app launcher (Groma.vbs): shortcuts with icon, hidden engine, idle shutdown.
- Sketch "Use" tool: project part edges (lines, circles, arcs, others as polylines).
- Measurements of the selection (length, diameter, area, volume, approximate distance).
- Assemblies: insert linked instances, fix, transform, mate connectors inferred from faces and
  edges, fastened / revolute / slider / cylindrical / pin slot / planar / ball / parallel / screw mates,
  gear and rack-and-pinion relations, drag parts along their free motion.
  Studio edits flow into assemblies.
- Export STEP / STL per part.
- AI agent API (v0.8): MCP + HTTP tools, fully dimensioned sketches, live sync, LLM docs.

## Verified
- 2026-11-22: every engine feature (sketch regions, extrude new/remove/through-all, sketch on face,
  fillet, chamfer, plane, sketch on plane, mirror, linear/circular pattern, shell, revolve, boolean),
  regen timing (~0.1 s) and STEP/STL export checked against real FreeCAD 1.1.4 on Windows.

- 2026-11-23: agent API on real FreeCAD 1.1.4: plate + holes, face-sketch pocket cut, fillet,
  chamfer, offset plane, revolve, circular pattern, parametric edit, STEP export, screenshot.

## Next
- (v0.7 added sketch offset/mirror/pattern, slot/polygon/ellipse/spline/arcs, symmetric/normal/pierce,
  sweep, loft, split, derived.)
2. Fillet radius drag handle; more mates (cylindrical, planar, ball); mate limits.
3. More features: hole, sweep, loft, draft, split, transform, more plane types.
4. Sketch: trim, extend, offset, sketch fillet, slot, polygon, spline.
6. Variables table, configurations-lite.
7. Measure tool, mass properties.
8. Native window (FreeCAD's Qt WebEngine) so no browser is involved.

## FreeCAD fork
Not needed yet: everything so far is plain FreeCAD Python API. The fork starts when the
engine needs something the API lacks (likely candidates: persistent topological naming
exposed to Python, faster tessellation with face/edge maps, fillet robustness tweaks).
