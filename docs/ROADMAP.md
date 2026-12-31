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
- Measurements of the selection in Part Designs and assemblies: length, radius / diameter, area, volume,
  min / max distance with ΔX ΔY ΔZ (exact from the engine), parallel / axis / center distance, angle.
- Assemblies: insert linked instances, fix, transform, mate connectors inferred from faces and
  edges, fastened / revolute / slider / cylindrical / pin slot / planar / ball / parallel / screw / tangent mates, closed loops,
  gear and rack-and-pinion relations, drag parts along their free motion, linear / circular part patterns, exploded view.
  Studio edits flow into assemblies.
- Export STEP / STL per part.
- AI agent API (v0.8): MCP + HTTP tools, fully dimensioned sketches, live sync, LLM docs.
- Since then (see CHANGELOG.md for details): sweep, loft, split, transform, helix, thicken, surfaces (offset,
  fill, knit, trim, delete face), sheet metal and foam board (base flange, edge flange, fold, flat pattern),
  derived parts, 3D model import (STEP, IGES, STL, OBJ, 3MF...), chamfer types, more plane types.
- Sketch: slot, polygon, ellipse, spline, tangent and centre-point arcs, offset, mirror, patterns, trim, extend,
  split, symmetric / normal / pierce constraints.
- Variables and `=expr` fields with units, configurations, custom features (Groma Script).
- Assemblies: joints, motion and animation, collision checks while moving, standard parts library.
- Simulation tab (stress with Gmsh + CalculiX, airflow with OpenFOAM), generative parts (topology optimisation),
  technical drawings (PDF, SVG, DXF), section views, open in slicer.
- Installers for Windows, Linux and macOS with a bundled trimmed FreeCAD, self-update from GitHub releases,
  server mode for other computers on the network, error reports that open a GitHub issue.

## Verified
- 2026-11-22: every engine feature (sketch regions, extrude new/remove/through-all, sketch on face,
  fillet, chamfer, plane, sketch on plane, mirror, linear/circular pattern, shell, revolve, boolean),
  regen timing (~0.1 s) and STEP/STL export checked against real FreeCAD 1.1.4 on Windows.

- 2026-11-23: agent API on real FreeCAD 1.1.4: plate + holes, face-sketch pocket cut, fillet,
  chamfer, offset plane, revolve, circular pattern, parametric edit, STEP export, screenshot.

## Next
Part Design gaps, roughly cheapest first:
1. Extrude end options: up to face / next, two-sided, start offset, draft angle.
2. Sketch corner fillet and chamfer, sketch point, sketch text.
3. Hole feature (simple, counterbore, countersink, tapped, standard sizes); draft; rib.
4. Variable-radius fillet; 3D curves; loft guide curves, sweep twist and scale; more pattern types.
5. Fillet radius drag handle.
6. Mates: outline on outline contact (two cams, gear teeth); contact that respects the ends of a face.

## FreeCAD fork
Not needed yet: everything so far is plain FreeCAD Python API. The fork starts when the
engine needs something the API lacks (likely candidates: persistent topological naming
exposed to Python, faster tessellation with face/edge maps, fillet robustness tweaks).
