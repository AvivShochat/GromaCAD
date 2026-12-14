# GromaCAD

Groma for short: a free, open-source CAD app with built-in stress and airflow analysis.

> **Experimental.** GromaCAD is early, experimental software. Every release is a pre-release: expect bugs,
> missing features and changes to the document format between versions. Keep backups of designs you care about,
> and don't rely on its simulation results for anything safety-critical. Bug reports are welcome.

A free, local, parametric CAD app with FreeCAD's geometry engine underneath.

## Run it (Windows)

1. Install **FreeCAD 1.1** (or newer) from https://www.freecad.org/downloads.php using the normal installer.
2. Unzip this folder anywhere, e.g. `C:\Groma`.
3. Double-click `scripts\run.bat`.

Groma opens in its own window.

If Windows says "An Application Control policy has blocked this file", that's Smart App Control
blocking scripts downloaded from the web. Right-click the zip → Properties → tick **Unblock** → OK,
then unzip again (or create the launcher locally, as done on Aviv's PC: `Start Groma.bat`). Your documents are saved automatically in the `documents` folder.

No FreeCAD yet? `scripts\run-preview.bat` runs the interface with a simple stand-in engine
(needs Python 3). Shapes are approximate and Remove / Fillet / Chamfer are off in that mode.

## Use it from another computer

Start **GromaCAD Server** (`gromacad --server` on Linux / macOS, `scripts\server.bat` on Windows) and open the
address it prints from any browser on your network, with the access code it shows. See [docs/REMOTE.md](docs/REMOTE.md).

## Using it

Part Designs and Assemblies are tabs at the bottom, the feature list on the
left with a rollback bar, feature dialogs with live preview, and the same mouse controls
(right-drag rotate, middle-drag pan, scroll zoom). Press **?** in the app for every shortcut.

Sketches are fully constraint-based: blue geometry is under-defined, black is fully defined.
Dimensions drive the geometry. Edit any sketch later and everything downstream updates.

Variables: the **#** button in the toolbar adds a variable (e.g. `L = 80`). Type `=L/2` (or any
expression) into a number field of a feature; change the variable and the model follows.

## Status

See `docs/ROADMAP.md`.

## AI agents

Claude, Cursor, Gemini, Grok and other AI tools can build and edit models in Groma through MCP or
plain HTTP; what they make is ordinary, editable, fully dimensioned features. They can do what you
can (assemblies, versions, simulations and their results) and have math tools on top: a calculator,
equation curves, airfoils and a maximum-efficiency propeller designer. In Groma open the
document menu > "Connect an AI agent", or see [docs/AGENT_API.md](docs/AGENT_API.md).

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
