"""Agent tools import_dxf and trace_picture, over HTTP, and what the window shows of them.
Start the server first:  python engine/server.py --mock   then:  python tests/sketch_trace_agent.py [outdir]"""
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

from PIL import Image
from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_trace_agent"
os.makedirs(OUT, exist_ok=True)
DOC = "Trace agent %d" % int(time.time())
fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(info)))
    if not cond:
        fails.append(name)


def call(tool, want_error=False, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": dict({"document": DOC}, **args)}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if want_error:
        return "" if r.get("ok") else str(r.get("error"))
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


g = lambda *p: "".join("%s\n%s\n" % (p[i], p[i + 1]) for i in range(0, len(p), 2))
line = lambda layer, a, b: g(0, "LINE", 8, layer, 10, a[0], 20, a[1], 11, b[0], 21, b[1])
sq = [(0, 0), (4, 0), (4, 2), (0, 2)]
DXF = (g(0, "SECTION", 2, "HEADER", 9, "$INSUNITS", 70, 5, 0, "ENDSEC", 0, "SECTION", 2, "ENTITIES") + "".join(line("Outline", a, b) for a, b in zip(sq, sq[1:] + sq[:1]))
       + g(0, "CIRCLE", 8, "Holes", 10, 2, 20, 1, 40, 0.5) + line("Notes", (9, 9), (9, 12)) + g(0, "TEXT", 8, "Notes", 10, 0, 20, 0, 40, 1, 1, "hi") + g(0, "ENDSEC", 0, "EOF")).encode()
b64 = lambda b: base64.b64encode(b).decode()
dxf = {"data_base64": b64(DXF), "filename": "plate.dxf"}

call("create_document", name=DOC)
r = call("import_dxf", look_only=True, **dxf)
check("look_only lists the layers and changes nothing", [q["name"] for q in r["layers"]] == ["Outline", "Holes", "Notes"] and r["units"] == "cm" and r["left_out"] == {"texts": 1}, r)
r = call("import_dxf", plane="Top", layers=["outline", "Holes"], name="Plate", **dxf)
check("a new sketch with two layers, in mm", r["imported"] == 5 and r["size"] == [40, 20] and r["loose_ends"] == 0 and r["region_count"] >= 1, r)
call("extrude", sketch="Plate", regions="largest", depth=5)
r = call("import_dxf", sketch="Plate", layers=["Notes"], x=100, placement="corner", **dxf)
f = call("get_feature", feature="Plate")
check("added to what was there", len(f["sketch"]["curves"]) == 6 and r["loose_ends"] == 2 and r["loose_ends_at"][0][0] == 100, r)
check("an unknown layer is named", "Outline, Holes" in call("import_dxf", True, sketch="Plate", layers=["x"], **dxf))
check("a file that is no DXF is refused", "DXF" in call("import_dxf", True, plane="Top", data_base64=b64(b"hello"), filename="a.dxf"))
check("sketch or plane is asked for", "plane" in call("import_dxf", True, **dxf))

# a photo taken on its side, with the place it was taken in it: 400 x 200 as stored, 200 x 400 as shown; the top as shown is red
im = Image.new("RGB", (400, 200), (30, 60, 200))
im.paste((220, 30, 30), (0, 0, 100, 200))       # its left becomes the top with orientation 6
ex = Image.Exif()
ex[0x112], ex[0x10E] = 6, "SECRET PLACE"
bio = io.BytesIO()
im.save(bio, "JPEG", exif=ex, comment=b"SECRET NOTE")
r = call("trace_picture", plane="Top", name="Traced", data_base64=b64(bio.getvalue()), filename="photo.jpeg", opacity=1,
         known_length={"from": [0, 0], "to": [200, 0], "mm": 50}, pixel=[0, 400], x=10, y=20)
p = r["pictures"][0]
check("size from a known length, a pixel put in its place", p["pixels"] == [200, 400] and p["width"] == 50 and p["height"] == 100 and p["bottom_left"] == [10, 20] and p["mm_per_pixel"] == 0.25, p)
f = call("get_feature", feature="Traced")
kept = urllib.request.urlopen(URL + "api/picture?file=" + f["sketch"]["pictures"][0]["file"]).read()
k = Image.open(io.BytesIO(kept))
check("what the photo says about its place is gone, its way up is kept", b"SECRET" not in kept and k.getexif().get(0x112) == 6 and k.tobytes() == Image.open(bio).tobytes())
r = call("trace_picture", sketch="Traced", angle=90, pixel=[0, 400], x=0, y=0)
p = r["pictures"][0]
check("turned round that pixel", p["bottom_left"] == [0, 0] and p["top_left"] == [-100, 0], p)
r = call("trace_picture", sketch="Traced", angle=0, width=50, x=25, y=50)
call("update_sketch", sketch="Traced", entities=[{"type": "circle", "cx": 25, "cy": 50, "r": 10}])
check("update_sketch keeps the picture", len(call("get_feature", feature="Traced")["sketch"].get("pictures", [])) == 1)
sys.path.insert(0, os.path.join(os.environ.get("GROMA_REPO") or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."), "engine"))
from agent import SketchBuilder  # noqa: E402
check("so does adding to a sketch (a revolve's axis)", len(SketchBuilder(call("get_feature", feature="Traced")["sketch"]).result().get("pictures", [])) == 1)
png = io.BytesIO()
Image.new("RGBA", (30, 10), (0, 0, 0, 90)).save(png, "PNG")
r = call("trace_picture", sketch="Traced", data_base64=b64(png.getvalue()), filename="logo.png", width=30)
check("a second picture", len(r["pictures"]) == 2)
check("which one is asked for", "Which" in call("trace_picture", True, sketch="Traced", width=5))
r = call("trace_picture", sketch="Traced", picture="logo.png", remove=True)
check("and removed again", len(r["pictures"]) == 1)
check("other files are refused", "PNG" in call("trace_picture", True, plane="Top", data_base64=b64(b"root:x:0:0"), filename="a.png"))
check("a cut-off JPEG is refused", "damaged" in call("trace_picture", True, plane="Top", data_base64=b64(bio.getvalue()[:60]), filename="a.jpg"))

with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    page = b.new_page(viewport={"width": 1200, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(URL + "?doc=" + DOC.replace(" ", "%20"))
    page.wait_for_timeout(2500)
    call("set_visibility", hide=["Part 1"])
    call("run_window_command", command="edit", item={"feature": "Traced"})
    page.wait_for_timeout(2000)
    shot = call("screenshot", view="current")
    page.screenshot(path=os.path.join(OUT, "agent_picture.png"))
    data = shot.get("data") or shot.get("png_base64") or shot.get("image") or ""
    im = Image.open(io.BytesIO(base64.b64decode(data.split(",")[-1]))).convert("RGB") if data else Image.open(os.path.join(OUT, "agent_picture.png")).convert("RGB")
    W, H = im.size
    pts = [(x, y, im.getpixel((x, y))) for x in range(0, W, 4) for y in range(0, H, 4)]
    red = [y for x, y, c in pts if c[0] > 180 and c[1] < 90 and c[2] < 90]
    blue = [y for x, y, c in pts if c[2] > 170 and c[0] < 70 and c[1] < 100]
    check("the agent sees the picture the right way up", len(red) > 100 and len(blue) > 300 and sum(red) / len(red) < sum(blue) / len(blue), (list(shot), len(red), len(blue)))
    check("no page errors", not errors, errors)
    b.close()
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
