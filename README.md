# GromaCAD

Groma for short: a free, open-source CAD app with built-in stress and airflow analysis.

A free, local CAD app that works like modern CAD, with FreeCAD's geometry engine underneath.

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

## Using it

It follows modern CAD: Part Studios and Assemblies as tabs at the bottom, the feature list on the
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
