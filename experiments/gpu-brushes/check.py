"""Runs the speed test in Chrome without a window and prints the times:  python check.py <page> [--software]
Fails when the graphics card's surface differs from the processor's by more than 0.001 mm. --software: this computer has
no graphics card, so only check that both give the same surface (small grids; the times say nothing)."""
import json, os, sys
from playwright.sync_api import sync_playwright
soft = "--software" in sys.argv
chrome = next((c for c in (os.environ.get("CHROME"), "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome") if c and os.path.exists(c)), None)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=chrome, args=["--enable-unsafe-webgpu"] + (["--use-webgpu-adapter=swiftshader"] if soft else ["--enable-gpu", "--ignore-gpu-blocklist"]))
    pg = b.new_page()
    pg.on("console", lambda m: print("page:", m.text[:600]))
    pg.goto("file://" + os.path.abspath(sys.argv[1]))
    r = pg.evaluate("(a) => run(...a)", [[64, 160], 3, True] if soft else [[160, 320, 640, 1280], 9, False])
    b.close()
print("card:", r["card"], "| one small touch and back: %s ms" % r.get("roundTrip"), "|", r["browser"])
for x in r["rows"]:
    print("  ".join("%s %s" % (k, round(v, 5) if k == "off" else round(v, 1)) for k, v in x.items()))
if r.get("error") or r["card"] == "none" or any(x.get("off", 1) > 1e-3 for x in r["rows"]):
    sys.exit("FAIL " + str(r.get("error") or "no graphics card, or another surface"))
