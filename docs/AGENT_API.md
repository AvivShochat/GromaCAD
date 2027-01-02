# GromaCAD Agent API: letting AI build CAD

Any AI tool (Claude, Cursor, Gemini, Grok, ChatGPT, local models...) can create and edit models in
Groma: sketches, extrudes, revolves, fillets, shells, patterns, sweeps, lofts, booleans, exports.

What the AI makes is indistinguishable from hand-made work:
- sketches are constraint sketches with real dimensions (double-click a sketch: everything is black
  and every value is an editable dimension, exactly as if you had drawn it);
- features are ordinary features ("Extrude 1", "Fillet 2") with the usual dialogs;
- each AI step appears live in the open Groma window and is one Ctrl+Z.

## Connect your AI tool

Easiest: in Groma open the document menu (top left) > **Connect an AI agent…** and click **Add** next to your AI app,
then restart that app. The same window shows the configs below with the paths on your computer already filled in, each with a Copy button.

The stdio bridge `mcp/groma_mcp.py` needs only the Python that ships with FreeCAD, and starts the
Groma engine in the background if it isn't running. Replace the paths below with yours
(`GROMA` = the GromaCAD folder, `FREECAD` = its `freecad` subfolder in an installed copy, or your FreeCAD
install such as `C:\Program Files\FreeCAD 1.1` when running from source; on Linux and macOS `bin/python3` or `bin/python`).

**Claude Desktop** — Settings > Developer > Edit Config, add, restart Claude:
```json
{ "mcpServers": { "groma": { "command": "FREECAD\\bin\\python.exe", "args": ["GROMA\\mcp\\groma_mcp.py"] } } }
```

**Claude Code**
```
claude mcp add groma --scope user -- "FREECAD\bin\python.exe" "GROMA\mcp\groma_mcp.py"
```

**ChatGPT desktop app, Codex CLI, Codex IDE extension** — they share `~/.codex/config.toml`, so adding Groma once covers all three.
Add this, then restart the app (single quotes keep Windows backslashes as they are):
```toml
[mcp_servers.groma]
command = 'FREECAD\bin\python.exe'
args = ['GROMA\mcp\groma_mcp.py']
startup_timeout_sec = 120
tool_timeout_sec = 600
```
Codex runs Groma's ordinary modelling and reading tools without asking each time, and asks before the ones that delete,
restore a version, write files, download, or start another program. Change that per tool in Codex's own settings.

**What an agent may change.** The window asks about each new app once, and about the kinds of change the user chose under
menu > AI agent permissions (`engine/permissions.py`, kept in `agents.json` in the settings folder): `edit` (designs),
`new` (new and renamed projects), `remove` (deleting tabs, versions, comments, saved features, restoring), `files` (files by
path, downloads by url, the slicer). Until the user chooses, only `files` asks. No answer is a no; what has to be asked is refused when no window is open. A new
tool counts as `edit` unless `annotations()` in `engine/agent.py` calls it read-only or `kind_of()` says otherwise: give a
tool that takes a `path`, deletes for good or starts a program its kind there. In server mode nothing is asked until the
user chooses a setting on the server's computer. For automated tests against an engine with a window open, put
`{"ask_new": false}` in `agents.json` first.

**Cursor** — Settings > MCP > Add new MCP server (`~/.cursor/mcp.json`): same JSON as Claude Desktop.
Or, while Groma is running: `{ "mcpServers": { "groma": { "url": "http://127.0.0.1:8765/mcp" } } }`

**Antigravity** — `~/.gemini/config/mcp_config.json` (the app, the editor and the CLI share it): same JSON as Claude Desktop
(or `"serverUrl": "http://127.0.0.1:8765/mcp"` while Groma is running).

**Gemini CLI** — `~/.gemini/settings.json`: same JSON as Claude Desktop
(or `"httpUrl": "http://127.0.0.1:8765/mcp"` while Groma is running).

**Grok, or any agent that can run commands or fetch URLs** — no setup; paste:
> You can control my CAD app Groma at http://127.0.0.1:8765. Read http://127.0.0.1:8765/llms-full.txt
> first, then call tools with `curl -s http://127.0.0.1:8765/api/agent/call -H "Content-Type: application/json" -d '{"tool": "get_document", "arguments": {}}'`

(Cloud-only chatbots, such as ChatGPT in the browser, cannot reach `127.0.0.1` on your PC; they need a local agent/CLI.)

## Endpoints

| | |
|---|---|
| `POST /mcp` | Model Context Protocol, streamable HTTP transport (JSON responses). initialize, tools/list, tools/call, ping |
| `GET /api/agent/tools` | tool list with JSON Schemas and MCP annotations (read-only / ordinary edit) |
| `POST /api/agent/call` | `{"tool": name, "arguments": {...}}` → `{"ok": true, "result": ...}` / HTTP 400 `{"ok": false, "error": ...}` |
| `GET /llms.txt`, `/llms-full.txt` | documentation written for language models (index / complete guide) |
| `GET /api/agent/setup` | the configs shown in the "Connect an AI agent" dialog |

The engine only listens on 127.0.0.1 (unless you start server mode, see docs/REMOTE.md, where everything but
local requests needs the access code) and refuses requests from web pages other than its own. AI apps, scripts and
command-line tools send no `Origin` header and are not affected. Call it as `127.0.0.1` or `localhost`.

## Tools

Modelling: list_documents, create_document, get_document, get_part_geometry, get_feature,
create_sketch, update_sketch, import_dxf, trace_picture, extrude, revolve, hole, draft, rib, fillet, chamfer, max_edge_size, shell, transform, import_model, derive_parts, create_plane (6 types),
curve_through_points, project_curve, intersection_curve, linear_pattern, circular_pattern, curve_pattern,
sketch_pattern, fill_pattern, mirror (parts or features), move_face, reverse_fillet, thread, wrap, add_photo, add_frame, get_cut_list, list_beam_profiles, boolean, split, sweep, loft, helix, thicken, offset_surface,
fill_surface, knit, delete_face, trim_surface (extrude/revolve/sweep/loft also take body "surface"),
sheet_metal_base, edge_flange, fold, flat_pattern, export_flat_pattern (sheet metal and foam board), update_feature,
delete_feature, move_feature, set_rollback, set_part_properties, export_part, screenshot (any tab).

Checks: check_design (with `overlaps: true` also overlaps and collisions while moving), check_surfaces (thin walls, draft,
smoothness), measure, read_log.

Comments the user pinned to the model (and yours): list_comments, get_comment_picture, answer_comment, add_comment,
edit_comment, delete_comment, show_comment. Comments are not part of Undo.

The window the user looks at: get_view (what is on screen and what they have selected), set_view (tab, camera, exploded view,
section, result shown), select, set_visibility, play_motion, run_window_command and list_window_commands (toolbar buttons, menus,
undo). These need an open window, except set_visibility.

Library (standard parts): list_library, create_library_item, set_library_parameters, edit_library_item.

Missing features: get_feature_language, list_custom_features, create_custom_feature (write one in Groma Script; it is
checked and lands in the user's toolbar), add_custom_feature, get_custom_feature (code, inputs, build steps),
remove_saved_feature.

Math: compute (sandboxed calculations), set_variable (#variables usable as "=expr" in the number
fields of features, new ones too, and in sketches), math sketch curves (airfoil, parametric, function), design_propeller (Adkins-Liebeck
minimum-induced-loss design), build_propeller, build_blade.

Configurations: set_configuration_inputs (List / Number / Checkbox inputs of a Part Design or an
assembly), set_configuration (pick the values), get_configurations. Features, instances and mates
take a "Suppress when" expression; instances pick a configuration or bind it to the assembly's inputs.

Assemblies and document: get_assembly, edit_in_place, add_instance, pattern_instance, transform_instance, add_mate, add_mate_relation,
edit_assembly, add_joint, edit_joint, set_joint_value, create_tab, edit_tab, rename_document, versions, open_in_slicer.

Project files (docs/PROJECT_FORMAT.md): project_file_status, save_project_file, open_project_file, stop_project_file,
export_simulation_results, import_simulation_results. Paths only as the user gave them; without a path the user
picks the file in the system's dialog.

Simulation: create_simulation, get_simulation, update_simulation, add_simulation_load,
edit_simulation_load, run_simulation, simulation_status, cancel_simulation,
get_simulation_results (stats, hotspots, probes), list_materials, set_flow_openings, set_spinning_part.

Generative parts: create_generative_part, set_generative_part, add_generative_load, run_generative_part,
get_generative_part, export_generative_part.

Parts lists: get_parts_list, set_part_details, set_parts_list, export_parts_list.

Drawings: create_drawing, get_drawing, set_drawing_sheet, add_drawing_view, add_drawing_dimension,
add_drawing_note, add_balloons, delete_drawing_item, move_drawing_item, export_drawing.

The guide, by topic: get_guide (the sections of docs/llms-guide.md, grouped in `engine/guide.py`). Many apps don't show an agent the
server's instructions, and most agents can't open /llms-full.txt, so this is how they learn which tool is made for what. The
first answer a new agent gets, whatever it called, says in `new_agent` to read it (`needs_guide` in `engine/agentdesk.py`); without a topic it
is a short list of all tools by kind of work. Give a new tool a
topic there, or tests/guide_test.py fails.

After an update: an app that used an older version gets `whats_new` with the first answer of each conversation, for three days
(`engine/agentnews.py`). Every version needs an entry in its `NEWS`: what agents can do differently now, a line each, or `[]`.

For clients that cache the tool list: list_tools, call_tool.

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
- `engine/server.py` — threaded HTTP server; geometry inside the engine process and agent edits run under one lock
  (OpenCASCADE is not thread-safe). An agent gives it away while its model is built in a builder process, so agents in different
  documents work side by side; in one document they take turns. Document saves carry a revision number and writer id.
- UI (`ui/js/main.js` `pollEngine`, `ui/js/state.js` `pullExternal`): the window polls
  `/api/ui/poll` every second; when an agent wrote the open document it loads the new version as
  one undo step (deferred while a dialog or sketch is open) and answers screenshot requests by rendering the canvas. It never goes
  to another document or tab for an agent, unless a tool says `show_user: true` or the user chose to follow that agent. A save from a window holding
  an older revision is merged with what the agent saved (`engine/docmerge.py`, three ways, item by item); where both changed the
  same value the user's stays. Only when the revision it started from is no longer known does it get HTTP 409 and load the newer one.
- Several agents at once: `engine/agentdesk.py` keeps one `Agent` per conversation (default document and tab, where it works). A
  conversation is named by `Mcp-Session-Id` (given out at initialize), `X-Groma-Session` (the bridge), or else the calling program,
  so an app that runs all its chats through one bridge counts as one agent. What an agent looks at
  where the user isn't is shown in a background view, a hidden frame in the window (`ui/js/background.js`).
- The window tools are in `engine/agentview.py`. Each call waits in `engine/windows.py` until a window takes it with its
  next poll (`ask` in the poll's answer), does it in `ui/js/agentview.js` through the same functions as the user's clicks, and
  posts the new state to `/api/ui/answer`. With several windows open, the one that shows the document answers; of those, one on
  screen before a minimized one, then the one the user touched last; `window` (an id from get_view) names one. A dialog or
  sketch the user has open is never closed: the call fails and says what is open.
- `mcp/groma_mcp.py` — stdlib stdio↔HTTP bridge that starts the engine on demand.
- Docs: edit `docs/llms-guide.md`, then `python scripts/gen_llms.py` regenerates `docs/llms-full.txt`
  with the tool reference taken from the live schemas.
- Test: `python tests/agent_smoke.py` and `tests/agent_view_smoke.py` (mock server + Playwright).
- **A new feature ships with its agent tool.** `python tests/agent_parity_test.py` fails when a toolbar button, shortcut or menu
  entry has no tool in `tests/agent_parity.json`, or no reason there why only the user does it.
