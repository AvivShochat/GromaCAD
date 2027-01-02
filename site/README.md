# GromaCAD's website

https://gromacad.com/ : one page that offers the right download for the visitor's computer. The
main download is the newest stable release (built from `master`); below it is the newest experimental version, built from `develop` (tag
`...-dev`). The page looks both up when it opens, so a new release needs no change here. The links written in the page are the fallback.

GitHub Pages serves the `gh-pages` branch, which holds a copy of this folder. To publish a change after it is merged:

    git fetch origin gh-pages:refs/remotes/origin/gh-pages
    git push origin "$(git commit-tree develop:site -p origin/gh-pages -m 'Publish the website')":refs/heads/gh-pages

The 3D part (`part.js`, plain WebGL 2, no libraries) shows real GromaCAD output: a groma, the Roman
surveying tool the app is named after. `part.bin` holds the mesh of each part, `stress.bin` CalculiX results for its frame
pulled with 400 N along x, y and z on one mesh made by a Simulation tab (movement and von Mises stress per solve, and how
the stresses combine); the page mixes the three for any pull, which the linear simulation allows. `flow.bin` holds smoke lines traced
through the 3D flow of an OpenFOAM result (10 m/s, ground on, no plumb lines). Browsers without WebGL 2 get `app.webp` instead. `sketch.webp`,
`sheet.webp`, `stress.webp`, `app.webp` and `share.png` are pictures of sample parts. On a phone the groma comes first and the downloads are folded. The fonts are Inter and Inter Tight (OFL, licences here).

GitHub lets browsers keep `index.html` for ten minutes, so the page checks for a newer copy when it opens. It compares the
`?v=` number of `part.js`: raise it with every change to the page, and the `?v=` of a data file when that file changes.

Downloads are counted by GitHub, per release file; `downloads.js` adds up the files someone fetches to install GromaCAD and
says what is left out. `downloads.html` (not linked from the page) shows the numbers by version and system. The page itself
shows the total once it reaches `COUNT_FROM` in `index.html`.

For search engines, `index.html` has a canonical link and a description of the app as structured data (no ratings, because
there are none), and `sitemap.xml` lists the pages to index. `downloads.html` is `noindex` on purpose. `robots.txt` points to the sitemap.
The first structured-data block (`WebSite`) tells Google the site's name; Google reads it only from the root of a domain.
`googlefe8291734c769d35.html` proves to Google Search Console that the site is Aviv's. Keep it, or Google drops the verification.

The page leads with GromaCAD as a full CAD program: the groma on top, then the video, the main features, and the newer tools. There is one
place about AI agents (Aviv's choice), and small features such as the screw library get a line of text, not a box.

`demo.mp4` (poster `demo.webp`) is a recording of 0.38 with a sample engine, sped up. The other engine parts, the test setup and the drawing were
prepared beforehand, and Claude made the changes at the end through the agent tools. `core-*.webp`, `new-frame.webp`, `new-thin.webp` and
`new-agent.webp` are sample parts made the same way. The times on the buttons under the video (`data-at`) belong to that recording.

The dark section (`#new`) shows features that are only in the experimental version, and says so. When a stable release has them, change that
sentence. The gear tool was written by an AI agent with `create_custom_feature`.

The "Updated" date and the three newest releases come from GitHub when the page opens. Each release shows the first three things its notes put in
bold under "### New since ...", leaving out those that start with "Fixed". The ones written in the page are the fallback.
The lists of what works, works with limits and is missing (`.ready`) and the comparison with other apps (`.compare`) are written by hand: check them
with each stable release.
The cat is "Chelsea" by Stefan van der Walt (CC0, from scikit-image).

`privacy.html` says what GromaCAD sends over the internet and when; the Microsoft Store and SignPath ask for it. Change it, with
its date, before a version that sends anything else comes out.

The domain is gromacad.com (Porkbun, DNS points at GitHub Pages). `CNAME` tells GitHub Pages to use it: a publish replaces the whole
`gh-pages` branch, so without that file the domain is dropped. The old address is https://avivshochat.github.io/GromaCAD/.
