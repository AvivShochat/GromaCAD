# Source code for bundled programs

The GNU GPL and LGPL require that anyone who receives these programs in binary form can get
their exact source code. Every GromaCAD release that ships them attaches these source archives to
the same GitHub release, next to the download. They are also available from the projects
themselves at the links below.

| Program | Version shipped | Source |
| --- | --- | --- |
| FreeCAD (and its bundled libraries) | 1.1.4 | https://github.com/FreeCAD/FreeCAD/releases/tag/1.1.4 (source archive), Windows dependencies: https://github.com/FreeCAD/FreeCAD-LibPack |
| Gmsh | 4.15.0 | https://gmsh.info/src/gmsh-4.15.0-source.tgz |
| CalculiX CrunchiX | 2.22 | http://www.dhondt.de/ccx_2.22.src.tar.bz2 |
| OpenFOAM (only if a release bundles it) | v2606 | https://dl.openfoam.com/source/v2606/ |
| SciPy | as bundled | https://github.com/scipy/scipy/releases |
| three.js | r187 | https://github.com/mrdoob/three.js/releases/tag/r187 |
| Heebo (font) | v28 | https://github.com/google/fonts/tree/main/ofl/heebo |
| Allerta Stencil (font) | v24 | https://github.com/google/fonts/tree/main/ofl/allertastencil |

GromaCAD trims files it does not use out of the FreeCAD runtime but does not change FreeCAD's
code. If a release ever ships a modified FreeCAD, its patches or source are published with that
release.

If any link here stops working, open an issue on the GromaCAD repository and the source will be
provided. This offer is valid for three years after each release.

## Release checklist

1. Download the source archives above for the exact versions in the build.
2. Attach them to the GitHub release.
3. Check the bundle still contains `LICENSE`, `THIRD_PARTY_NOTICES.md`, `SOURCES.md`, `licenses/`,
   and FreeCAD's own `doc/LICENSE.html` and `doc/ThirdPartyLibraries.html`.
4. Leave out programs GromaCAD does not use (for example Graphviz `dot.exe` in FreeCAD's `bin`).
