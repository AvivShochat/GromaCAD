# GromaCAD Agent API: letting AI build CAD

Any AI tool (Claude, Cursor, Gemini, Grok, ChatGPT, local models...) can create and edit models in
Groma: sketches, extrudes, revolves, fillets, shells, patterns, sweeps, lofts, booleans, exports.

What the AI makes is indistinguishable from hand-made work:
- sketches are constraint sketches with real dimensions (double-click a sketch: everything is black
  and every value is an editable dimension, exactly as if you had drawn it);
- features are ordinary features ("Extrude 1", "Fillet 2") with the usual dialogs;
- each AI step appears live in the open Groma window and is one Ctrl+Z.

## Connect your AI tool

Easiest: in Groma open the document menu (top left) > **Connect an AI agent…**. It shows these
configs with the paths on your computer already filled in, each with a Copy button.

The stdio bridge `mcp/groma_mcp.py` needs only the Python that ships with FreeCAD, and starts the
Groma engine in the background if it isn't running. Replace the paths below with yours
(`FREECAD` = e.g. `C:\Program Files\FreeCAD 1.1`, `GROMA` = the Groma folder).

**Claude Desktop** — Settings > Developer > Edit Config, add, restart Claude:
```json
{ "mcpServers": { "groma": { "command": "FREECAD\\bin\\python.exe", "args": ["GROMA\\mcp\\groma_mcp.py"] } } }
```

**Claude Code**
```
claude mcp add groma --scope user -- "FREECAD\bin\python.exe" "GROMA\mcp\groma_mcp.py"
```

**Cursor** — Settings > MCP > Add new MCP server (`~/.cursor/mcp.json`): same JSON as Claude Desktop.
Or, while Groma is running: `{ "mcpServers": { "groma": { "url": "http://127.0.0.1:8765/mcp" } } }`

**Gemini CLI** — `~/.gemini/settings.json`: same JSON as Claude Desktop
(or `"httpUrl": "http://127.0.0.1:8765/mcp"` while Groma is running).

**Grok, ChatGPT, or any agent that can run commands or fetch URLs** — no setup; paste:
> You can control my CAD app Groma at http://127.0.0.1:8765. Read http://127.0.0.1:8765/llms-full.txt
> first, then call tools with `curl -s http://127.0.0.1:8765/api/agent/call -H "Content-Type: application/json" -d '{"tool": "get_document", "arguments": {}}'`

(Cloud-only chatbots cannot reach `127.0.0.1` on your PC; they need a local agent/CLI.)

## Endpoints

| | |
|---|---|
| `POST /mcp` | Model Context Protocol, streamable HTTP transport (JSON responses). initialize, tools/list, tools/call, ping |
| `GET /api/agent/tools` | tool list with JSON Schemas |
| `POST /api/agent/call` | `{"tool": name, "arguments": {...}}` → `{"ok": true, "result": ...}` / HTTP 400 `{"ok": false, "error": ...}` |
| `GET /llms.txt`, `/llms-full.txt` | documentation written for language models (index / complete guide) |
| `GET /api/agent/setup` | the configs shown in the "Connect an AI agent" dialog |

The engine only listens on 127.0.0.1 and rejects MCP requests from web pages on other origins.

## Tools

Modelling: list_documents, create_document, get_document, get_part_geometry, get_feature,
create_sketch, update_sketch, extrude, revolve, fillet, chamfer, shell, create_plane (6 types),
linear_pattern, circular_pattern, mirror, boolean, split, sweep, loft, update_feature,
delete_feature, move_feature, set_rollback, set_part_properties, export_part, screenshot (any tab).

Math: compute (sandboxed calculations), set_variable (#variables usable as "=expr" in any number
field), math sketch curves (airfoil, parametric, function), design_propeller (Adkins-Liebeck
minimum-induced-loss design), build_propeller, build_blade.

Configurations: set_configuration_inputs (List / Number / Checkbox inputs of a Part Design or an
assembly), set_configuration (pick the values), get_configurations. Features, instances and mates
take a "Suppress when" expression; instances pick a configuration or bind it to the assembly's inputs.

Assemblies and document: get_assembly, add_instance, transform_instance, add_mate, edit_assembly,
create_tab, edit_tab, versions, open_in_slicer.

Project files (docs/PROJECT_FORMAT.md): project_file_status, save_project_file, open_project_file,
export_simulation_results, import_simulation_results. Paths only as the user gave them; without a path the user
picks the file in the system's dialog.

Simulation: create_simulation, get_simulation, update_simulation, add_simulation_load,
edit_simulation_load, run_simulation, simulation_status, cancel_simulation,
get_simulation_results (stats, hotspots, probes), list_materials.

Arguments and conventions: `docs/llms-full.txt`.

## How it works (for developers)

- `engine/agent.py` — the tools. `SketchBuilder` turns simple shapes (rect, circle, slot, polygon...)
  into the same constraint model the sketcher uses (`points`/`curves`/`cons`), adding the
  constraints and dimensions a person would (H/V, equal, tangent, sizes, positions from the
  origin) so every sketch is fully defined. Region/face/edge/plane references use the same
  geometric-signature format as the UI. Each tool regenerates to validate; a failing feature is
  not added and its error is returned.
- `engine/mathx.py` — the expression language (also `ui/js/mathx.js`), Variable features (resolved
  before every rebuild, so `=expr` fields work for the app, agents, exports and simulations alike),
  NACA airfoils and the propeller design method.
- `engine/server.py` — threaded HTTP server; all geometry and agent edits run under one lock
  (OpenCASCADE is not thread-safe). Document saves carry a revision number and writer id.
- UI (`ui/js/main.js` `pollEngine`, `ui/js/state.js` `pullExternal`): the window polls
  `/api/ui/poll` every second; when an agent wrote the open document it loads the new version as
  one undo step (deferred while a dialog or sketch is open), follows the agent to a document it
  created, and answers screenshot requests by rendering the canvas. Saves from a window holding
  an older revision get HTTP 409 and the window pulls the agent's version instead of overwriting it.
- `mcp/groma_mcp.py` — stdlib stdio↔HTTP bridge that starts the engine on demand.
- Docs: edit `docs/llms-guide.md`, then `python scripts/gen_llms.py` regenerates `docs/llms-full.txt`
  with the tool reference taken from the live schemas.
- Test: `python tests/agent_smoke.py` (mock server + Playwright).
