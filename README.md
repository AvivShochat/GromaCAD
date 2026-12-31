# GromaCAD's website

https://avivshochat.github.io/GromaCAD/ : one page that offers the right download for the visitor's computer. The
main download is the newest stable release (built from `master`); below it is the newest develop preview (tag
`...-dev`). The page looks both up when it opens, so a new release needs no change here. The links written in the page are the fallback.

GitHub Pages serves the `gh-pages` branch, which holds a copy of this folder. To publish a change after it is merged:

    git fetch origin gh-pages:refs/remotes/origin/gh-pages
    git push origin "$(git commit-tree develop:site -p origin/gh-pages -m 'Publish the website')":refs/heads/gh-pages

The 3D part (`part.js`, plain WebGL 2, no libraries) shows real GromaCAD output: a groma, the Roman
surveying tool the app is named after. `part.bin` holds the mesh of each part, `stress.bin` a CalculiX result for its frame
from a Simulation tab (400 N; the page scales it to the slider, since the simulation is linear). `flow.bin` holds smoke lines traced
through the 3D flow of an OpenFOAM result (10 m/s, ground on, no plumb lines). Browsers without WebGL 2 get `app.webp` instead. `sketch.webp`,
`sheet.webp`, `stress.webp`, `app.webp` and `share.png` are pictures of sample parts. On a phone the groma comes first and the downloads are folded. The fonts are Inter and Inter Tight (OFL, licences here).
