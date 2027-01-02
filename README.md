# GromaCAD

Groma for short: a free, open-source CAD app with built-in stress and airflow analysis.

> **Early software.** GromaCAD is not finished, and that includes the stable versions: expect bugs,
> missing features and changes to the document format between versions. Keep backups of designs you care about,
> and don't rely on its simulation results for anything safety-critical. Bug reports are welcome.

A free, local, parametric CAD app for Windows, Linux and macOS, with FreeCAD's geometry engine underneath.

## Install

**[Go to the download page](https://gromacad.com/)**: it picks the right download for your computer.
Or do it from here:

| Your computer | Do this |
|---------------|---------|
| **Windows** | Download `GromaCAD-Setup-<version>.exe` from the [Releases](https://github.com/AvivShochat/GromaCAD/releases) page, run it and click through. |
| **Linux, macOS** | Paste this in a terminal: `curl -fsSL https://raw.githubusercontent.com/AvivShochat/GromaCAD/master/scripts/packaging/install.sh \| sh` |

That's all: GromaCAD opens when it is done and offers to show you how to make a first part. It brings its own
trimmed copy of FreeCAD, needs no admin rights and no account, and saves your designs by itself. The airflow solver
(OpenFOAM) is optional: GromaCAD offers to set it up the first time you run a flow simulation.

- **Windows says "Windows protected your PC"?** Setup isn't code-signed yet. Click **More info** > **Run anyway**.
- **No Setup .exe on the release** (v0.28 and older)? Download its `-windows-x64.zip`, unzip it and run
  `Install GromaCAD.cmd`.
- **Updates:** a button in the top bar offers a newer release. Nothing is updated until you click it and confirm.
- **Uninstall:** on Windows, Settings > Apps. Your designs stay in the `documents` folder.

### More about installing

**Experimental versions.** Every release has its own number. Those marked Experimental (0.35 and older: Preview) on the Releases page (tags like `v0.30-dev`) are built from `develop`: finished features
waiting for approval, less tested than a stable version (`v0.31`, built from `master`). Updates and the one-line installer
never pick them. On Windows run the experimental version's Setup .exe. On Linux and macOS paste
`curl -fsSL https://raw.githubusercontent.com/AvivShochat/GromaCAD/develop/scripts/packaging/install.sh | GROMA_DEVELOP=1 sh`
in a terminal, or download the package
(`GromaCAD-<version>-linux-x64.tar.gz`, `-macos-arm64.tar.gz` or `-macos-x64.tar.gz`), unpack it and run
`sh install.sh`; the same works for installing a release without the one-liner. An experimental version is offered
the next stable version with a higher number, never an older one. To move to a newer one, install it the same way.

**Setup's options on Windows.** Install folder, desktop shortcut and opening `.groma` files with GromaCAD. If the
computer already has FreeCAD 1.1, Setup also asks whether to use that instead of downloading its own copy (about
140 MB). The newest release can also be installed from PowerShell:

```powershell
iex (irm https://raw.githubusercontent.com/AvivShochat/GromaCAD/master/scripts/packaging/install.ps1)
```

**Where it goes.** `%LOCALAPPDATA%\GromaCAD` on Windows, `~/.local/share/gromacad` on Linux (app menu entry and a
`gromacad` command), `~/Library/Application Support/GromaCAD` on macOS (`~/Applications/GromaCAD.app`). Your designs
are in its `documents` folder; installing again or updating never replaces them.

### Run the newest master or develop from source

Releases are snapshots, so a branch can be ahead of its newest release. To run a branch's newest code, use a git
checkout with the FreeCAD that an installed GromaCAD already carries. A checkout never updates itself; `git pull`
brings in the branch's newest code.

1. Install GromaCAD once (above), which gives you its trimmed FreeCAD, or install
   [FreeCAD 1.1](https://www.freecad.org/downloads.php).
2. Get the branch (here `develop`; write `master` instead for approved work only):

   ```sh
   git clone -b develop https://github.com/AvivShochat/GromaCAD.git GromaCAD-develop
   ```

3. Close the installed GromaCAD if it is open (both use port 8765, and the second one would only open a window
   on the first one's engine), then start the checkout:

   | System | Start |
   |--------|-------|
   | Linux | `FREECAD_DIR=~/.local/share/gromacad/freecad GromaCAD-develop/scripts/gromacad` |
   | macOS | `FREECAD_DIR="$HOME/Library/Application Support/GromaCAD/freecad" GromaCAD-develop/scripts/gromacad` |
   | Windows | In PowerShell run `setx FREECAD_DIR "$env:LOCALAPPDATA\GromaCAD\freecad"` once, then double-click `Groma.vbs` in the `GromaCAD-develop` folder |

   With FreeCAD 1.1 installed in its usual place you can leave `FREECAD_DIR` out (see [Run it from source](#run-it-from-source)).

To update it later: `git -C GromaCAD-develop pull`. The checkout keeps its designs in its own `documents` folder,
separate from the installed copy's.

## Use it from another computer

Start **GromaCAD Server** (`gromacad --server` on Linux / macOS, `scripts\server.bat` on Windows) and open the
address it prints from any browser on your network, with the access code it shows. See [docs/REMOTE.md](docs/REMOTE.md).

## Run it from source

You need FreeCAD 1.1 (its Python runs the engine) and Chrome, Chromium or Edge for the app window.

| System | Start |
|--------|-------|
| Windows | double-click `Groma.vbs` (finds FreeCAD in Program Files, or set `FREECAD_DIR`) |
| Linux / macOS | `scripts/gromacad` (finds FreeCAD's AppImage under `~/Applications`, `FreeCAD.app`, `/usr/lib/freecad`, or `FREECAD_DIR`) |
| Any, without FreeCAD | `python engine/server.py --mock`, then open http://127.0.0.1:8765. A stand-in engine with approximate shapes (Remove, Fillet and Chamfer are off), good for UI work. |

After changing `engine/*.py`, restart the engine; after changing `ui/`, reload the window (Ctrl+R).
How the code fits together: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Tests

GitHub Actions runs the test suite on every push and pull request ([.github/workflows/tests.yml](.github/workflows/tests.yml)):
the quick tests below, the mock-engine and headless-Chrome tests, and the FreeCAD engine tests with the Linux runtime
from the latest release.

These run with plain Python 3 and Node, no FreeCAD needed:

```sh
node tests/solver.test.mjs          # sketch constraint solver
node tests/sketch_corners.test.mjs  # sketch fillets, chamfers, text box
node tests/sketch_agent.test.mjs    # sketches made by AI agents (needs python3 too)
node tests/mates.test.mjs           # closed loops of mates and contacts
python tests/tangent_engine.py --port 8767   # tangent mates, against a running engine with FreeCAD
python tests/mates_test.py          # the same cases in the engine's twin
node tests/fits_twin.test.mjs       # Edit in place: the window and the engine agree (needs python3 too)
python tests/fits_engine.py --port 8767      # the same with real parts, against a running engine with FreeCAD
node tests/comments.test.mjs        # comment pins that follow the model, merging with an AI agent's answers
node tests/measure.test.mjs         # Measure panel math
node tests/waits.test.mjs           # every request to the engine says what the user waits for
node tests/units_test.mjs           # units and expressions (UI)
python tests/units_test.py          # the same cases in the engine
python tests/updater_test.py        # self-update against a fake release feed
python tests/openfoam_linux_test.py
python tests/openfoam_mac_test.py   # Set up OpenFOAM on a Mac, with a stand-in app (the real one: tests/openfoam_mac_real.py)
python tests/custom_features_smoke.py   # Groma Script language (its geometry part needs FreeCAD's Python)
python tests/custom_features_agent.py   # an AI agent adds a feature (against a running engine, --mock checks less)
python tests/plugins_test.py        # plugin host: manifests, versions, loading, missing plugins
python tests/dxf_test.py            # DXF drawings into sketches
python tests/agent_parity_test.py   # every button, shortcut and menu entry has an AI agent tool
python tests/guide_test.py              # the guide AI agents get covers every tool, and is up to date
python tests/agent_news_test.py         # an agent that comes back after an update hears what is new
python tests/agent_security_test.py # downloads stay on the public internet; expert simulation settings stay plain text
python tests/remote_keys_test.py    # server mode: each agent's own key works and can be removed on its own
python tests/caller_test.py        # which program sent a request, on this system
python tests/launcher_test.py      # starting GromaCAD while another copy runs (Linux, macOS)
python tests/agent_gate_test.py     # a new agent and risky actions need a real Allow; no answer or no window never counts as yes
python tests/plugin_contract_test.py # plugin API: names, SDK, a third-party plugin, what bundled plugins may import
python tests/plugin_updates_test.py # official plugin updates: signatures, install, rollback, a core update that breaks a plugin
python tests/codex_setup_test.py    # adding Groma to AI apps: their settings files stay intact and private
python tests/closed_window_test.py # closing the window mid-answer is not an engine error
python tests/own_page_only_test.py # other web sites can't use the engine; the window, AI apps and server mode can
```

(These call agent tools with a window open, so the window asks about a new AI app: put `{"ask_new": false}` in `agents.json` in the
test computer's settings folder, or click Allow once.)

With `python engine/server.py --mock` running: `tests/math_smoke.py`, `tests/agent_smoke.py`, `tests/agent_view_smoke.py`, `tests/sim_smoke.py`,
and the Playwright UI tests (`tests/ui_smoke.py` first, then `asm_smoke.py`, `features_smoke.py`, `derived_smoke.py`,
`sketch_tools_smoke.py`, `sketch_trim_smoke.py`, `sketch_visibility_smoke.py`, `sketch_points_smoke.py`, `sketch_corners_smoke.py`, `sketch_trace_smoke.py`, `sketch_trace_agent.py`, `measure_smoke.py`, `surface_check_smoke.py`, `work_alongside_smoke.py`, `docmerge_test.py` (needs no server), `comments_smoke.py`, `comments_mark_smoke.py`, `advanced_shapes_smoke.py`, `advanced_shapes_agent.py`, `photos_smoke.py`, `photos_agent.py`, `frames_smoke.py`, `frames_test.py` (needs no server), `part_tools_smoke.py`, `assembly_open_smoke.py`, `open_tab_smoke.py`, `mesh_live_smoke.py`, `standins_smoke.py`, `opening_smoke.py`, `phone_drawing_smoke.py`, `custom_features_ui_smoke.py`, `partslist_smoke.py`; set `CHROME` to your Chrome if it isn't `/usr/bin/google-chrome`).
`fits_smoke.py` tries Edit in place in a real window; it needs a running engine with FreeCAD (`GROMA_PORT`).
`welcome_smoke.py` checks the start card of a new install on its own mock engine (port 8781).
`plugins_ui_smoke.py` starts its own mock engine with the test plugins (port 8779), `plugin_updates_ui_smoke.py`
one with a signed local plugin feed (port 8780). `library_smoke.py` drives the Library tab
(builds the parts with the FreeCAD engine); `library_missing_smoke.py` needs an engine started without the Libraries plugin
(`GROMA_BUNDLED_PLUGINS=<empty folder>`). `drawing_smoke.py` and `drawing_missing_smoke.py` do the same for the Drawings
plugin (views are only projected with the FreeCAD engine), and `sheetmetal_smoke.py` / `sheetmetal_missing_smoke.py` for
the Sheet metal plugin, and `generative_smoke.py` (grows a part with the FreeCAD engine) / `generative_missing_smoke.py`.
`chamfer_smoke.py`, `transform_smoke.py`, `long_feature_list_engine.py`, `overlap_repeats_engine.py`, `saved_models_engine.py`, `sheetmetal_engine.py`, `frames_engine.py`, `volume_engine.py`, `surface_features_engine.py`, `step_colours_engine.py`, `part_tools_engine.py`, `fits_fields_engine.py`, `surface_check_engine.py`, `advanced_shapes_engine.py`, `reverse_fillet_engine.py`, `photos_engine.py`, `sketch_dxf_engine.py`, `mesh_faces_engine.py`, `mesh_live_engine.py`, `always_answers_engine.py`, `side_by_side_engine.py`, `assembly_drawing_engine.py` (progress, Stop, no blocking) and `plugins_engine.py` run with FreeCAD's
Python against the real kernel; `measure_engine.py` checks exact distances against a running FreeCAD engine, `partslist_engine.py` parts lists (also with `--mock`),
`arc_edges_smoke.py` Use and length fields on rounded edges (Playwright, FreeCAD engine).

### Branches

`master` holds only approved work, `develop` holds finished features waiting for approval, and work in progress
lives on `feature/<name>` branches that merge into `develop`. Details: [CONTRIBUTING.md](CONTRIBUTING.md).

## Using it

Part Designs and Assemblies are tabs at the bottom, the feature list on the
left with a rollback bar, feature dialogs with live preview, and the same mouse controls
(right-drag rotate, middle-drag pan, scroll zoom). Press **?** in the app for every shortcut.

Sketches are fully constraint-based: blue geometry is under-defined, black is fully defined.
Dimensions drive the geometry. Edit any sketch later and everything downstream updates.

Variables: the **#** button in the toolbar adds a variable (e.g. `L = 80`). Type `=L/2` (or any
expression) into a number field of a feature; change the variable and the model follows.

## Status

What's done and what's next: [docs/ROADMAP.md](docs/ROADMAP.md). Changes per release: [CHANGELOG.md](CHANGELOG.md).
Found a bug? In the app, the engine menu > **Report a problem** fills in a GitHub issue for you.

## AI agents

Claude, ChatGPT and Codex, Cursor, Antigravity, Gemini, Grok and other AI tools can build and edit models in Groma through MCP or
plain HTTP; what they make is ordinary, editable, fully dimensioned features. They can do what you
can (assemblies, versions, simulations and their results) and have math tools on top: a calculator,
equation curves, airfoils and a maximum-efficiency propeller designer. In Groma open the
document menu > "Connect an AI agent" and click **Add** next to your AI app, or see [docs/AGENT_API.md](docs/AGENT_API.md).

## License

GromaCAD is free software under the [GNU General Public License v3.0 or later](LICENSE), with one added term:
anyone who shares GromaCAD or a program built from its code must keep it free (same license, source included) and
credit GromaCAD ("Based on GromaCAD"). The designs you make with GromaCAD are yours: the license covers the source
code only. See [LICENSE-TERMS.md](LICENSE-TERMS.md) for the terms in plain words.
It uses FreeCAD (LGPL-2.1-or-later), Gmsh and CalculiX (GPL-2.0) and OpenFOAM (GPL-3.0), each
under its own license: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), the `licenses/`
folder, and [SOURCES.md](SOURCES.md) for where to get their source code.

## Trademarks

GromaCAD is an independent open-source project. It is not affiliated with, endorsed by, or
sponsored by PTC Inc., Onshape, Dassault Systèmes, Autodesk or any other CAD vendor. All product
names and trademarks belong to their owners.

This offering is not approved or endorsed by OpenCFD Limited, producer and distributor of the
OpenFOAM software via www.openfoam.com, and owner of the OPENFOAM® and OpenCFD® trade marks.
