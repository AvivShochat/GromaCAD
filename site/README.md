# GromaCAD's website

https://avivshochat.github.io/GromaCAD/ : one page that offers the right download for the visitor's computer. The
Windows button looks up the newest release when the page opens (an approved release with a Setup .exe first, a develop
build only while there is none), so a new release needs no change here. The links written in the page are the fallback.

GitHub Pages serves the `gh-pages` branch, which holds a copy of this folder. To publish a change after it is merged:

    git push origin "$(git subtree split --prefix site develop)":refs/heads/gh-pages

`app.webp` and `share.png` are screenshots of a sample part. The font is Inter Tight (inter-tight-LICENSE.txt).
