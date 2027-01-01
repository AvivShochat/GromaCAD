"""Puts the sculpting engine and both brushes into one page that opens with a double click:  python make.py <out.html>"""
import os, re, sys
here = os.path.dirname(os.path.abspath(__file__))
read = lambda *p: open(os.path.join(here, *p), encoding="utf-8").read()
code = read("..", "..", "plugins", "organic", "ui", "clay.js") + "\n" + read("brushes.js")
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write(read("page.html").replace("/*CODE*/", re.sub(r"^export ", "", code, flags=re.M)))
