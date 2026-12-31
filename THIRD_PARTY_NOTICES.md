# Third-party software in GromaCAD

GromaCAD's own code is licensed under the GNU General Public License v3.0 or later (see `LICENSE`), with an
additional attribution term under its section 7(b) (see `LICENSE-TERMS.md`).
GromaCAD also ships, or works with, the open-source programs below. Each keeps its own license.
The full license texts are in the `licenses/` folder. Where to get the source for each bundled
binary is listed in `SOURCES.md`.

gmsh, CalculiX and OpenFOAM are separate programs. GromaCAD starts them as their own processes
and exchanges files with them; it does not link to them.

| Component | Version | License | How GromaCAD uses it | License text |
| --- | --- | --- | --- | --- |
| [FreeCAD](https://www.freecad.org) | 1.1.4 | LGPL-2.1-or-later | Geometry engine. GromaCAD's engine runs in FreeCAD's Python and imports its modules | `licenses/LGPL-2.1.txt`, `licenses/FreeCAD-LICENSE.html` |
| Libraries bundled inside FreeCAD (Open CASCADE Technology 7.8.1, Python 3.11, NumPy 1.26, Qt 6.8, PySide, Coin3D, Boost, Eigen, FreeType, Salome SMESH, VTK, Xerces-C, zlib and others) | as listed | LGPL-2.1 (OCCT with its additional exception), LGPL-3.0, PSF, BSD-3-Clause, MPL-2.0, Boost and others | Come with the FreeCAD runtime | `licenses/FreeCAD-ThirdPartyLibraries.html` lists each one with its license; `licenses/LGPL-3.0.txt` |
| [Gmsh](https://gmsh.info) | 4.15.0 | GPL-2.0-or-later, with Gmsh's linking exceptions | Separate program (`gmsh.exe`) that meshes parts for structural simulation | `licenses/GPL-2.0.txt` |
| [CalculiX CrunchiX](http://www.calculix.de) | 2.22 | GPL-2.0 | Separate program (`ccx.exe`) that solves structural simulations | `licenses/GPL-2.0.txt` |
| [OpenFOAM](https://www.openfoam.com) (OpenCFD release) | v2606 (macOS: v2506 to v2612) | GPL-3.0-or-later | Separate programs for fluid simulation. Installed from openfoam.com, or on macOS as the separately developed [OpenFOAM.app](https://github.com/gerlero/openfoam-app) (GPL-3.0) from its GitHub releases; not shipped inside GromaCAD unless a release says so | `licenses/GPL-3.0.txt` |
| [SciPy](https://scipy.org) | as bundled in the runtime | BSD-3-Clause | Generative design and motion checks in the engine (comes with the runtime, next to NumPy) | `licenses/BSD-3-Clause-SciPy.txt` |
| [three.js](https://threejs.org) | r187 | MIT | 3D viewport in the browser UI (`ui/vendor/three`) | `licenses/MIT-three.js.txt` |
| Heebo Regular and Bold | v28 (Google Fonts) | SIL OFL 1.1 | Fonts for sketch text (`engine/fonts`). Overlapping strokes were merged into single outlines | `licenses/OFL-1.1-Heebo.txt` |
| Allerta Stencil | v24 (Google Fonts) | SIL OFL 1.1 | Stencil font for sketch text (`engine/fonts`), unchanged | `licenses/OFL-1.1-AllertaStencil.txt` |

Fonts: the two families above are only for sketch text; everything else uses the fonts already installed on your computer.
Icons, logo and help guides are original work made for GromaCAD.
Fastener sizes in the Library come from published ISO dimension values (facts); no ISO text or drawings are reproduced.

## Trademarks and affiliation

GromaCAD is an independent open-source project. It is not affiliated with, endorsed by, or
sponsored by PTC Inc., Onshape, Dassault Systèmes, Autodesk or any other CAD vendor. All product
names and trademarks belong to their owners.

FreeCAD, Gmsh and CalculiX are named only to credit the software GromaCAD uses; their projects do
not endorse GromaCAD.

This offering is not approved or endorsed by OpenCFD Limited, producer and distributor of the
OpenFOAM software via www.openfoam.com, and owner of the OPENFOAM® and OpenCFD® trade marks.
