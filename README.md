# GromaCAD

Groma for short: a free, open-source CAD app with built-in stress and airflow analysis.

> **Experimental.** GromaCAD is early, experimental software. Every release is a pre-release: expect bugs,
> missing features and changes to the document format between versions. Keep backups of designs you care about,
> and don't rely on its simulation results for anything safety-critical. Bug reports are welcome.

A free, local, parametric CAD app for Windows, Linux and macOS, with FreeCAD's geometry engine underneath.

## Install

GromaCAD comes with its own trimmed copy of FreeCAD, so there is nothing else to install. It installs for your
user only (no admin rights). When a newer release is out, a button in the top bar offers it; nothing is updated
until you click it and confirm.

There are two kinds of release on the [Releases](https://github.com/AvivShochat/GromaCAD/releases) page:

| Release | Built from | Tag | How to install |
|---------|-----------|-----|----------------|
| **Release** | `master` (approved) | `v0.28`, `v0.28.1`, ... | Windows: its Setup .exe; Linux, macOS: the one-line installer below or its package |
| **Develop build** | `develop` (finished features waiting for approval, less tested) | `v0.29-dev.1`, `v0.29-dev.2`, ... | Windows: its Setup .exe; Linux, macOS: its package (the one-line installers never pick it) |

**Windows:** open the release (or develop build) on the Releases page, download `GromaCAD-Setup-<version>.exe` and
run it. Setup asks whether to download the FreeCAD engine it needs (about 140 MB) or use a FreeCAD 1.1 that is
already installed, whether to add a desktop shortcut and open `.groma` files with GromaCAD, and offers to start
GromaCAD when it is done. Uninstall it from Windows Settings > Apps; your designs in its `documents` folder stay.
Windows may warn that Setup comes from an unknown publisher (it isn't code-signed): click **More info** >
**Run anyway**. Releases from before Setup existed (v0.28 and older) have a `-windows-x64.zip` package instead:
unzip it and run `Install GromaCAD.cmd`.

**Linux and macOS:** to install the newest release, run in a terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/AvivShochat/GromaCAD/master/scripts/packaging/install.sh | sh
```

or download the package for your computer from the release (`GromaCAD-<version>-linux-x64.tar.gz`,
`-macos-arm64.tar.gz` or `-macos-x64.tar.gz`; this is how to install a develop build), unpack it and run
`sh install.sh`.

On Windows the same one-line install of the newest release also works, in PowerShell:

```powershell
iex (irm https://raw.githubusercontent.com/AvivShochat/GromaCAD/master/scripts/packaging/install.ps1)
```

Updates only ever offer releases, never develop builds, and only one newer than what you have: a develop build
`v0.29-dev.1` is offered `v0.29` when it comes out, not the older `v0.28`. To move to a newer develop build,
install it the same way; your designs stay.

Where it goes: `%LOCALAPPDATA%\GromaCAD` on Windows (Desktop and Start menu shortcuts),
`~/.local/share/gromacad` on Linux (app menu entry and a `gromacad` command),
`~/Library/Application Support/GromaCAD` on macOS (`~/Applications/GromaCAD.app`). Your designs are saved
automatically in its `documents` folder, and installing again or updating never replaces them.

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
node tests/mates.test.mjs           # closed loops of mates and contacts
python tests/tangent_engine.py --port 8767   # tangent mates, against a running engine with FreeCAD
python tests/mates_test.py          # the same cases in the engine's twin
node tests/measure.test.mjs         # Measure panel math
node tests/units_test.mjs           # units and expressions (UI)
python tests/units_test.py          # the same cases in the engine
python tests/updater_test.py        # self-update against a fake release feed
python tests/openfoam_linux_test.py
python tests/custom_features_smoke.py   # Groma Script language (its geometry part needs FreeCAD's Python)
python tests/plugins_test.py        # plugin host: manifests, versions, loading, missing plugins
python tests/plugin_updates_test.py # official plugin updates: signatures, install, rollback, a core update that breaks a plugin
python tests/codex_setup_test.py    # adding Groma to Codex's config.toml
```

With `python engine/server.py --mock` running: `tests/math_smoke.py`, `tests/agent_smoke.py`, `tests/sim_smoke.py`,
and the Playwright UI tests (`tests/ui_smoke.py` first, then `asm_smoke.py`, `features_smoke.py`, `derived_smoke.py`,
`sketch_tools_smoke.py`, `sketch_trim_smoke.py`, `sketch_visibility_smoke.py`, `sketch_points_smoke.py`, `measure_smoke.py`; set `CHROME` to your Chrome if it isn't `/usr/bin/google-chrome`).
`plugins_ui_smoke.py` starts its own mock engine with the test plugins (port 8779), `plugin_updates_ui_smoke.py`
one with a signed local plugin feed (port 8780). `library_smoke.py` drives the Library tab
(builds the parts with the FreeCAD engine); `library_missing_smoke.py` needs an engine started without the Libraries plugin
(`GROMA_BUNDLED_PLUGINS=<empty folder>`). `drawing_smoke.py` and `drawing_missing_smoke.py` do the same for the Drawings
plugin (views are only projected with the FreeCAD engine), and `sheetmetal_smoke.py` / `sheetmetal_missing_smoke.py` for
the Sheet metal plugin, and `generative_smoke.py` (grows a part with the FreeCAD engine) / `generative_missing_smoke.py`.
`chamfer_smoke.py`, `transform_smoke.py`, `long_feature_list_engine.py`, `sheetmetal_engine.py`, `surface_features_engine.py` and `plugins_engine.py` run with FreeCAD's
Python against the real kernel; `measure_engine.py` checks exact distances against a running FreeCAD engine.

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

Claude, ChatGPT and Codex, Cursor, Gemini, Grok and other AI tools can build and edit models in Groma through MCP or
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
