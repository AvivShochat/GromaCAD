# GromaCAD's website

https://avivshochat.github.io/GromaCAD/ : one page that offers the right download for the visitor's computer. The
Windows button looks up the newest release when the page opens (an approved release with a Setup .exe first, a develop
build only while there is none), so a new release needs no change here. The links written in the page are the fallback.

GitHub Pages serves the `gh-pages` branch, which holds a copy of this folder. To publish a change after it is merged:

    git fetch origin gh-pages:refs/remotes/origin/gh-pages
    git push origin "$(git commit-tree develop:site -p origin/gh-pages -m 'Publish the website')":refs/heads/gh-pages

The 3D part (`part.js`, plain WebGL 2, no libraries) shows real GromaCAD output: `part.bin` holds the housing's mesh after
each feature and the other assembly parts, `stress.bin` a CalculiX result from a Simulation tab (4,000 N; the page scales
it to the slider, since the simulation is linear). Browsers without WebGL 2 get `app.webp` instead. `sketch.webp`,
`sheet.webp`, `app.webp` and `share.png` are pictures of sample parts. The fonts are Inter and Inter Tight (OFL, licences here).
