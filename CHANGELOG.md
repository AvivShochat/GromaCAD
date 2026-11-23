# Changelog

## v0.8 — 2026-11-23
- AI agents can build and edit models: MCP server (HTTP at /mcp, plus a stdio bridge in
  mcp/strata_mcp.py) and a plain HTTP tool API, for Claude, Cursor, Gemini, Grok or any agent.
- 25 tools: documents, sketches (rect, circle, line, polyline, arc, polygon, slot, ellipse, spline),
  extrude, revolve, fillet, chamfer, shell, planes, patterns, mirror, boolean, split, sweep, loft,
  edit/delete features, part names and colours, STEP/STL export, screenshots.
- What agents make is identical to hand-made work: fully defined sketches with real dimensions,
  normal features; changes appear live in the open window, one Ctrl+Z per step; the window
  follows an agent into a new document.
- Docs for LLMs at /llms.txt and /llms-full.txt; docs/AGENT_API.md; menu > "Connect an AI agent".
- Sketcher: tangent line+arc sharing an endpoint is now fully defined (slots no longer stay blue);
  ellipse minor-radius dimension.
- Engine server is threaded (geometry serialised), so screenshots and polling never block.

## v0.7 — 2026-11-23
- Sketch: offset (with distance dimension), mirror about a line, linear and circular patterns.
- Sketch shapes: slot, polygon (3–9 sides), ellipse, spline, tangent arc, centre-point arc.
- Constraints: symmetric, normal, pierce. Grouped sketch toolbar with flyouts.
- Features: sweep (along sketch curves or edges), loft, split (by plane or face),
  derived parts (linked parts from another document).
- Verified on real FreeCAD 1.1.4.

## v0.6 — 2026-11-23
- Sketch snaps to curve intersections and constrains the point to both curves.
- One-click dimensions (Shift+click for between two items). Esc no longer discards a sketch.
- Desktop app launcher (Strata.vbs): Desktop/Start menu shortcuts, hidden engine, idle shutdown.
- HANDOFF.md for continuing in Claude Code.

## v0.5 — 2026-11-22
- Every engine feature verified on real FreeCAD 1.1.4 (Windows).
- Fix: sketch regions sharing a centre (plate and hole) now also match on area.

## v0.4 — 2026-11-22
- Plane, shell, mirror, linear and circular pattern, boolean.
- Sketch Use tool (project part edges). Measurements of the selection.

## v0.3 — 2026-11-22
- Assemblies: mate connectors, fastened / revolute / slider mates, drag parts along free motion.

## v0.2 — 2026-11-22
- Constraint sketcher (solver, blue/black definition, inference, dimensions that drive geometry).
- Extrude drag arrow.

## v0.1 — 2026-11-22
- First build: modern CAD-style interface, sketch, extrude, revolve, fillet, chamfer, assemblies (insert).
