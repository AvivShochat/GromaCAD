# Strata: complete guide for AI agents

You are connected to Strata, a parametric CAD application running on the user's own computer.
It works like modern CAD: a document has Part Studios; a Part Studio is an ordered list of features
(sketch, extrude, fillet, ...) that is regenerated top to bottom into solid parts. The geometry
kernel is FreeCAD/OpenCASCADE. You build models by adding features through the tools below.

Everything you create is stored exactly like features a person makes in the Strata window:
sketches have real constraints (horizontal, vertical, tangent, equal...) and real driving
dimensions (lengths, diameters, offsets from the origin), features have the same fields and
names ("Extrude 1"), and the user can double-click any of it and edit it. Each tool call is one
step on the user's undo stack. Work like a careful engineer: build a clean feature tree the user
would be happy to maintain.

## Connecting

The engine listens on http://127.0.0.1:8765 (local machine only).

- MCP (streamable HTTP): POST JSON-RPC to http://127.0.0.1:8765/mcp
  (methods: initialize, tools/list, tools/call, ping). Responses are plain JSON.
- MCP (stdio): `<FreeCAD>/bin/python.exe <Strata>/mcp/strata_mcp.py` (starts the engine if needed).
- Plain HTTP: `GET /api/agent/tools` lists tools with JSON Schemas.
  `POST /api/agent/call` with `{"tool": "extrude", "arguments": {...}}` returns
  `{"ok": true, "result": {...}}` or HTTP 400 `{"ok": false, "error": "message"}`.
  The screenshot tool returns `{"image_png_base64": "..."}` over plain HTTP.
- `GET /api/status` -> `{"engine": "freecad"}` (or "mock": approximate preview engine where
  remove/fillet/chamfer/revolve/shell/sweep/loft are unavailable).

If the connection is refused, Strata is not running: ask the user to open Strata (desktop
shortcut "Strata"), or use the stdio bridge which starts it.

## Coordinates and units

- Millimetres and degrees everywhere. World is Z-up (Z is vertical).
- Default planes (modern CAD conventions), with each plane's 2D sketch axes:
  - "Top"   = XY plane. sketch x -> world +X, sketch y -> world +Y, normal +Z.
  - "Front" = XZ plane. sketch x -> world +X, sketch y -> world +Z, normal -Y.
  - "Right" = YZ plane. sketch x -> world +Y, sketch y -> world +Z, normal +X.
- Sketches on a part face: the sketch origin is the world origin projected onto the face, sketch
  x is world X projected onto the face (world Y if the face is perpendicular to X), sketch y =
  normal x sketch x. Examples: top face (+Z): x=+X, y=+Y. Front face (-Y): x=+X, y=+Z.
  Right face (+X): x=+Y, y=+Z. Every create_sketch result includes `sketch_frame`
  {o, x, y, n}; convert a world point P to sketch coordinates with ((P-o)·x, (P-o)·y).
- Construction planes (create_plane) keep the axes of the plane they are offset from.
- Extrude goes along the sketch normal (+Z for Top, -Y for Front, +X for Right, outward for a
  face). `reverse: true` goes the other way; `end: "symmetric"` goes half each way.

## Selecting things (no clicking needed)

- Documents and Part Studios: by name. Omit `document` to use the one the agent last created,
  else the one open in the Strata window. Omit `part_studio` for the active one.
- Features: by name ("Sketch 1", "Extrude 2") or id. Name sketches meaningfully with `name`.
- Sketch regions: a point inside the region in sketch coordinates, e.g. `[[0, 0]]`
  (the smallest region containing the point wins, so a point inside a hole selects the hole),
  or "all", "largest", an index from the create_sketch result's `regions` list.
- Parts: id, name ("Part 1"), index, or "last" (default). Lists or "all" where several are allowed.
- Faces: "top" | "bottom" | "front" | "back" | "left" | "right" (the outermost planar face facing
  +Z / -Z / -Y / +Y / -X / +X), "largest", a world point [x, y, z] (nearest face centre),
  or {"index": n} from get_part_geometry.
- Edges: "all", "vertical", "horizontal", "circular", a face word ("top" = all edges of the top
  face), a world point [x, y, z] (nearest edge midpoint), {"index": n}, or a list of these.
- Directions / axes: "x" | "y" | "z" | "-x" | "-y" | "-z", {"origin": [..], "direction": [..]},
  or {"part": ..., "edge": selector} (a straight edge's direction or a circular edge's axis).
- Planes: "Top" | "Front" | "Right", a plane feature's name, or {"part": ..., "face": selector}.

## Sketch shapes (create_sketch / update_sketch `entities`)

All in sketch coordinates (mm). Add `"construction": true` for construction geometry (not part
of regions).

| type | fields | what you get |
|---|---|---|
| rect | x, y, w, h (corner) or cx, cy, w, h (centred) | 4 lines, H/V constraints, width and height dimensions, located from the origin |
| circle | cx, cy, r (or d) | diameter dimension, centre located |
| line | x1, y1, x2, y2 | open line (useful for sweep paths or construction) |
| polyline | points [[x,y],...], closed | connected lines with H/V where aligned, positions dimensioned |
| arc | cx, cy, r, start, end (degrees, counter-clockwise from +x) | radius dimension, end angles fixed |
| polygon | cx, cy, r (circumradius), sides, rotation | regular polygon on a construction circle, equal sides, diameter dimension |
| slot | x1, y1, x2, y2 (arc centres), width | straight slot, tangent arcs, radius + centre distance dimensions |
| ellipse | cx, cy, rx, ry, angle | major/minor dimensions |
| spline | points [[x,y],...], closed | interpolating spline through the points |

Closed shapes form regions. Shapes that overlap are split into separate regions like in any CAD
sketcher, and a shape fully inside another makes a hole region. A point exactly at (0, 0) is the
sketch origin, so geometry through the origin is attached to it.

Every sketch you make is fully defined: all geometry is black in the sketcher and every driving
value is a dimension the user can double-click. Prefer round numbers and symmetric layouts
centred on the origin; the user will edit these dimensions.

## Tools

The full list with JSON Schemas comes from `tools/list` (MCP) or `GET /api/agent/tools`.
Summary (arguments marked * are required). Every tool also accepts `document` and `part_studio`.

{{TOOL_REFERENCE}}

Results: most tools return `{document, part_studio, feature: {id, name, type}, parts: [{id, name,
volume_mm3, bbox_min, bbox_max}], feature_errors?}`. Check `parts` (volume, bounding box) to
confirm the result is what you intended. If an operation fails, nothing is added and you get an
error message explaining why (for example "Select sketch regions to extrude", or an OpenCASCADE
failure such as a fillet radius that is too large).

## Recipes

Plate with four corner holes and rounded vertical edges:
1. create_sketch plane "Top", name "Plate": rect cx 0 cy 0 w 100 h 60; circles r 4 at (±40, ±20).
2. extrude sketch "Plate", regions [[0, 0]], depth 8  (the point is in the plate, not in a hole).
3. fillet edges "vertical", radius 5.

Hole into an existing part: create_sketch plane {"part": "Part 1", "face": "top"} with a circle;
extrude that sketch with operation "remove" and a depth or end "through_all". From a face sketch,
"remove" cuts into the part automatically and "add" (the default there) builds outward.

Boss on top: sketch on the top face, extrude depth 10 (operation defaults to "add").

Revolved part (shaft, knob, bottle): create_sketch on "Front" with a closed polyline profile on
one side of the axis, e.g. points [[0,0],[20,0],[20,5],[8,5],[8,40],[0,40]]; revolve with axis
[[0,0],[0,10]] (the sketch y axis = world Z). A construction line is added to the sketch for the
axis, as a person would draw it.

Hollow box: extrude a rect, then shell faces "top" thickness 2.

Hole patterns (bolt circles, grids): draw all the circles in one sketch (compute the centres,
e.g. cx = R·cos(θ), cy = R·sin(θ)) and cut once. linear_pattern / circular_pattern / mirror copy
whole parts (as in modern CAD's part patterns): use them for pegs, spokes, blades, repeated bodies;
with operation "add" the copies are merged into the parts they touch.

Sweep: profile sketch on one plane (e.g. a circle on "Right"), path sketch on another (lines and
arcs that start at the profile), then sweep profile_sketch / path_sketch.

Loft: two or more sketches on parallel planes (create_plane offsets), then loft profiles in order.

Changing a design: update_feature "Extrude 1" {"depth": 12}; update_feature "Fillet 1"
{"radius": 2}; update_sketch "Plate" with new entities (downstream features follow);
update_feature X {"suppressed": true}; delete_feature X.

## Simulation

Structural (CalculiX, runs on the user's PC in seconds): create_simulation kind "structural" with a
material ("PLA", "PETG", ... or "AL6061"/"STEEL") and, for 3D-printed parts, print settings
(infill %, pattern, walls, buildDir = the model axis that points up on the print bed). Then
add_simulation_load: at least one "fixed" (faces held in place) and a "force" (N, shared over the
faces), "pressure" (MPa) or "gravity" (g). run_simulation returns the lowest safety factor and what
governs it ("material strength" or "layer adhesion": printed layers are weakest when pulled apart
across the build direction), max stress (MPa) and max displacement (mm). Below 1 means it breaks;
aim for 2 or more. To improve a weak printed part, try more walls/infill, a different build
direction, fillets at the stress hot spot, or a thicker section, then run again.

Fluid (OpenFOAM, minutes): create_simulation kind "fluid" with fluid {medium, speed m/s,
direction of the flow, ground}. run_simulation returns drag, lift and side force (N) and Cd.

Example: a printed cantilever bracket
1. create_simulation {"kind": "structural", "material": "PETG", "print": {"infill": 25, "walls": 3}}
2. add_simulation_load {"type": "fixed", "faces": "left"}
3. add_simulation_load {"type": "force", "faces": "right", "value": 50, "direction": "-z"}
4. run_simulation -> {"summary": {"minFos": 1.4, "fosMode": "layer adhesion", ...}}

## Good habits

- Call get_document first; respect what is already there and continue the user's tree.
- Name important sketches and features ("Base plate", "Mounting holes").
- One idea per feature, in a sensible order: base shape, bosses and cuts, then patterns,
  then fillets and chamfers last (they are the most fragile).
- Keep sketches simple; prefer several features over one giant sketch.
- After each step read `parts` in the result (volume, bbox); take a `screenshot` at milestones.
- Fix mistakes with update_feature / update_sketch / delete_feature, not by starting over.
- Fillets: start with small radii; if a fillet fails, try fewer edges or a smaller radius.
- Do not assume face/edge indices are stable after upstream edits; reselect with words or points.
