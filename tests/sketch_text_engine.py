"""Sketch text on the real kernel: regions, holes in letters, text in a plate, engraving and raised letters.
Run with FreeCAD's Python (no server needed):  PYTHONPATH=<freecad>/lib <freecad>/bin/python tests/sketch_text_engine.py"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401
import regen
import textoutline
from regen import Studio

fails = []
def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""))
    if not cond:
        fails.append(name)

def text(t, x=0.0, y=0.0, h=10.0, font=None, mirror=False):
    o = textoutline.outline(t, font)
    w = h * o["w"] / o["h"] * (-1 if mirror else 1)
    return {"type": "text", "id": "t1", "o": [x, y], "u": [w / o["w"], 0], "v": [0, h / o["h"]], "outline": o}

def sketch(*ents, plane="Top", fid="S"):
    return {"id": fid, "type": "sketch", "name": fid, "plane": plane, "entities": list(ents)}

def extrude(st, k, fid="E", **kw):
    _, c, a = st.sketches["S"]["regions"][k]
    return dict({"id": fid, "type": "extrude", "name": fid, "depth": 5, "op": "new",
                 "regions": [{"kind": "region", "sketch": "S", "c": [c.x, c.y, c.z], "a": a}]}, **kw)

def run(*fs):
    st = Studio(list(fs)).run()
    return st

# one region for the whole text, and its letters have their holes
for t in ("GROMA", "B8@®&", "שלום 12", "i%"):
    t0 = time.time()
    st = run(sketch(text(t)))
    rs = st.sketches["S"]["regions"] if "S" in st.sketches else []
    check("%s is one region" % t, len(rs) == 1 and not st.errors, st.errors or "%.2f s, %d letters" % (time.time() - t0, len(rs[0][0].Faces)))
o = run(sketch(text("O"))).sketches["S"]["regions"][0][0]
check("the O has a hole", len(o.Faces) == 1 and len(o.Faces[0].Wires) == 2)
check("capital letters are as high as asked", abs(run(sketch(text("H"))).sketches["S"]["regions"][0][0].BoundBox.YLength - 10) < 0.01)

# raised letters: one part per letter, right volume
s = sketch(text("GROMA"))
st0 = run(s)
area = st0.sketches["S"]["regions"][0][2]
st = run(s, extrude(st0, 0))
check("extruded text", not st.errors and len(st.parts) == 5 and abs(sum(p.Volume for p in st.parts.values()) - 5 * area) < 1e-3, st.errors or len(st.parts))
check("solids are valid", all(p.isValid() and p.Volume > 0 for p in st.parts.values()))
m = run(sketch(text("GROMA", mirror=True)))
check("mirrored text", not m.errors and abs(m.sketches["S"]["regions"][0][2] - area) < 1e-3)

# a plate with the text in the same sketch: plate without the letters, the insides of O, R and A, and the text
plate = {"type": "rect", "id": "r", "p1": [-10, -10], "p2": [70, 20]}
s = sketch(plate, text("GROMA"))
st0 = run(s)
rs = st0.sketches["S"]["regions"]
big = max(range(len(rs)), key=lambda i: rs[i][2])
check("plate, 3 insides and the text", len(rs) == 5, len(rs))
check("areas add up to the plate", abs(sum(r[2] for r in rs) - 80 * 30) < 1e-2, "%.3f" % sum(r[2] for r in rs))
st = run(s, extrude(st0, big))
check("plate with the text cut through", not st.errors and len(st.parts) == 1, st.errors)

# engraving and adding on a solid block
block = [dict(sketch(dict(plate), fid="S0")), None]
b0 = run(block[0]).sketches["S0"]["regions"][0]
block[1] = {"id": "B", "type": "extrude", "name": "B", "depth": 5, "op": "new", "regions": [{"kind": "region", "sketch": "S0", "c": [b0[1].x, b0[1].y, b0[1].z], "a": b0[2]}]}
s = sketch(text("GROMA"), plane={"kind": "face", "part": "B.0", "c": [30, 5, 5], "n": [0, 0, 1]})
st0 = run(*block, s)
for op, flip, want in (("remove", True, 80 * 30 * 5 - 2 * area), ("add", False, 80 * 30 * 5 + 2 * area)):
    st = run(*block, s, extrude(st0, 0, op=op, flip=flip, depth=2))
    v = sum(p.Volume for p in st.parts.values())
    check("text %s" % op, not st.errors and len(st.parts) == 1 and abs(v - want) < 1e-2, st.errors or "%.3f" % (v - want))

# the whole answer the window gets, and a long text in a reasonable time
t0 = time.time()
res = regen.regenerate([sketch(text("The quick brown fox jumps over 13 lazy dogs")), ], None)
check("a 43 letter text rebuilds quickly", not res["errors"] and time.time() - t0 < 5, "%.2f s" % (time.time() - t0))
r = res["sketches"][0]["regions"][0]
check("the region has a mesh", len(r["idx"]) > 300 and len(r["verts"]) > 300)
bad = run(sketch(text("AB")), {"id": "W", "type": "sweep", "name": "W", "regions": [], "path": []})
check("sweeping text fails politely", "W" in bad.errors)
print("FAILED: %s" % fails if fails else "all sketch text checks passed")
sys.exit(1 if fails else 0)
