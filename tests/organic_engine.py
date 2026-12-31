"""Engine check for the Organic shapes plugin (Edit organically): run with FreeCAD's python.

A sculpted face must leave a valid exact solid: the outline and the other faces stay where they are, holes and fillets
work after it, a resized part stretches the sculpt, and a sculpt that runs through the part is refused."""
import json, math, os, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import numpy as np
import plugins, regen
import Part          # after regen, which loads FreeCAD
plugins.load_all(ROOT)
assert plugins.PLUGINS["organic"].loaded, plugins.PLUGINS["organic"].status_text()
from groma_plugin_organic import grid

FAIL = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "   %s" % (info,)))
    if not ok:
        FAIL.append(name)


def rect(w=100, h=60):
    return [{"id": "r", "type": "rect", "p1": [0, 0], "p2": [w, h]}]


def block(ents, c, depth=20):
    return [{"id": "S", "type": "sketch", "plane": "Top", "entities": ents},
            {"id": "E", "type": "extrude", "op": "new", "regions": [{"kind": "region", "sketch": "S", "c": c}], "endType": "blind", "depth": depth}]


def top(c, z=20):
    return {"kind": "face", "part": "E.0", "c": [c[0], c[1], z], "n": [0, 0, 1]}


def run(feats):
    st = regen.Studio(feats).run()
    return st, st.parts.get("E.0")


def sculpt(feats, face, shape, **kw):
    """An organic feature whose displacement is shape(x, y) -> (dx, dy, dz), as the window would write it."""
    f = dict({"id": "O", "type": "organic", "face": face, "cells": 48}, **kw)
    st, _ = run(feats + [dict(f, live=True)])
    lay = dict.get(st.tools, "#O")
    assert lay, st.errors
    nu, nv = lay["grid"]
    p = grid.net(np.zeros((nu, nv, 3)), *lay["size"])
    o, u, v = (np.array(lay[k]) for k in "ouv")
    w = o + p[..., :1] * u + p[..., 1:2] * v
    d = np.stack(np.broadcast_arrays(*shape(w[..., 0], w[..., 1])), axis=-1).astype(float)
    d = d @ np.array([lay["u"], lay["v"], lay["n"]]).T          # world -> the grid's own axes
    lock = np.array(list(lay["lock"])).reshape(nu, nv) == "1"
    d[lock] = 0
    f["disp"], f["scale"] = grid.encode(d)
    f.update(grid=[nu, nv], dir=lay["u"], size=lay["size"])
    return f, lay


def hill(cx, cy, h, r):
    def fn(x, y):
        z = h * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * r * r))
        return 0 * z, 0 * z, z
    return fn


box = block(rect(), [50, 30, 0])
_, plain = run(box)

# ---- a hill on a box
hill_f, lay = sculpt(box, top((50, 30)), hill(40, 30, 15, 9))
check("a rectangle only locks its outer row", lay["lock"].count("1") == 2 * sum(lay["grid"]) - 4, lay["grid"])
t = time.time()
st, s = run(box + [hill_f])
print("     built in %.2f s" % (time.time() - t))
check("hill: no error", not st.errors, st.errors)
check("hill: one valid solid with 6 faces", s.isValid() and len(s.Solids) == 1 and len(s.Faces) == 6)
want = 120000 + 15 * 2 * math.pi * 81
check("hill: the volume it should have", abs(s.Volume - want) < 0.02 * want, (s.Volume, want))
edges = lambda x: sorted(tuple(round(c, 5) for c in e.CenterOfMass) for e in x.Edges)
check("hill: every edge is where it was", edges(s) == edges(plain), edges(s))

# ---- exact features after it
hole = [{"id": "S2", "type": "sketch", "plane": "Top", "entities": [{"id": "c", "type": "circle", "c": [40, 30], "r": 4}]},
        {"id": "H", "type": "extrude", "op": "remove", "regions": [{"kind": "region", "sketch": "S2", "c": [40, 30, 0]}],
         "endType": "throughAll", "mergeAll": True}]
t = time.time()
st, h = run(box + [hill_f] + hole)
print("     hole through it in %.2f s" % (time.time() - t))
cyl = [x for x in h.Faces if x.Surface.TypeId == "Part::GeomCylinder"]
check("a hole through the sculpt is a true cylinder", not st.errors and h.isValid() and len(cyl) == 1 and abs(cyl[0].Surface.Radius - 4) < 1e-9, st.errors)
check("the hole goes up through the hill", cyl and cyl[0].BoundBox.ZMax > 30, cyl and cyl[0].BoundBox)
st, x = run(box + [hill_f, {"id": "F", "type": "fillet", "edges": [{"kind": "edge", "part": "E.0", "c": [0, 0, 10]}], "radius": 3}])
check("a fillet of an edge that meets the sculpt", not st.errors and x.isValid() and x.Volume < s.Volume, st.errors)

# ---- resizing stretches it
for w, hh in ((160, 60), (45, 60), (100, 90)):       # 45: the other side is the longer one now, the sculpt must not turn
    st, r = run(block(rect(w, hh), [w / 2, hh / 2, 0]) + [dict(hill_f, face=top((w / 2, hh / 2)))])
    k = w * hh / 6000.0
    want = w * hh * 20 + 15 * 2 * math.pi * 81 * k
    ok = not st.errors and r.isValid() and abs(r.Volume - want) < 0.02 * want
    c = r.CenterOfMass
    check("resized to %d x %d the sculpt stretches" % (w, hh), ok and c.x < w / 2, (st.errors, r.Volume, want, c))
    peak = max((v for f in r.Faces if f.Surface.TypeId == "Part::GeomBSplineSurface" for v in f.tessellate(0.1)[0]), key=lambda p: p.z)
    check("  and its top is at 40 % of the width, as high as before", abs(peak.x - 0.4 * w) < 0.03 * w and abs(peak.z - r.BoundBox.ZMin - 35) < 1, peak)
st, r = run(block(rect(), [50, 30, 0], 35) + [dict(hill_f, face=top((50, 30), 35))])
check("a taller part carries it up", not st.errors and abs(r.Volume - s.Volume - 6000 * 15) < 1, st.errors)

# ---- a round face with a hole in it, and an overhang
disc = [{"id": "o", "type": "circle", "c": [50, 50], "r": 45}, {"id": "i", "type": "circle", "c": [80, 50], "r": 6}]
db = block(disc, [40, 50, 0])


def mushroom(x, y):
    z = np.exp(-(((x - 42) ** 2 + (y - 50) ** 2) / (2 * 15.0 ** 2)) ** 2)
    return -45 * z ** 2, 0 * z, 30 * z


df, lay = sculpt(db, top((50 - 30 * 36 / (2025 - 36), 50)), mushroom)
_, flat_disc = run(db)
st, d = run(db + [df])
check("round face with a hole: valid", not st.errors and d.isValid() and len(d.Faces) == 4, st.errors)
check("round face: the outline and the hole stay", d.isValid() and edges(d) == edges(flat_disc))
check("the sculpt may hang over the outline", d.BoundBox.XMin < 2, d.BoundBox)
st, _ = run(db + [dict(df, live=True)])
check("the open dialog checks it but leaves the part alone", not st.errors and abs(st.parts["E.0"].Volume - flat_disc.Volume) < 1e-6)

# ---- a plate with round corners and screw holes, sculpted right up to them
corners = [{"kind": "edge", "part": "E.0", "c": [x, y, 6]} for x in (0, 120) for y in (0, 50)]
plate = block([{"id": "r", "type": "rect", "p1": [0, 0], "p2": [120, 50]}, {"id": "c1", "type": "circle", "c": [12, 25], "r": 4},
               {"id": "c2", "type": "circle", "c": [108, 25], "r": 4}], [60, 25, 0], 12) + [{"id": "F0", "type": "fillet", "edges": corners, "radius": 12}]


def mound(x, y):
    z = np.exp(-((x - 60) / 45.0) ** 4 - ((y - 25) / 17.0) ** 4)
    return 0 * z, 6 * z * np.sin((y - 25) / 8.0), 20 * z


pf, _ = sculpt(plate, top((60, 25), 12), mound, cells=64)
st, pl = run(plate + [pf])
check("a plate with round corners and holes", not st.errors and pl.isValid() and pl.Volume > 90000, st.errors)

# the same plate as it was sculpted in the window: the kernel first called its outline "invalid curves on the surface"
pf = dict(json.load(open(os.path.join(ROOT, "tests", "fixtures", "organic_plate.json"))), id="O", type="organic", face=top((60, 25), 12))
st, pl = run(plate + [pf])
check("a plate sculpted by hand", not st.errors and pl.isValid() and pl.Volume > 90000, st.errors)

# ---- the outline moves into the sculpted area: a hole made before the sculpt
st, m = run(block(rect() + [{"id": "c", "type": "circle", "c": [48, 30], "r": 5}], [10, 30, 0]) + [dict(hill_f, face=top((50, 30)))])
check("a new hole in the sculpted area: eased, with a note", not st.errors and m.isValid() and "eased" in st.notes.get("O", ""), (st.errors, st.notes))

# ---- a face on the side, turned 30 degrees
c30, s30 = math.cos(math.radians(30)), math.sin(math.radians(30))
P = [[0, 0], [80 * c30, 80 * s30], [80 * c30 - 40 * s30, 80 * s30 + 40 * c30], [-40 * s30, 40 * c30]]
tilt = block([{"id": "l%d" % i, "type": "line", "a": P[i], "b": P[(i + 1) % 4]} for i in range(4)], [20, 30, 0], 30)
side = {"kind": "face", "part": "E.0", "c": [40 * c30, 40 * s30, 15], "n": [s30, -c30, 0]}
tf, lay = sculpt(tilt, side, lambda x, y: (8 * s30 * np.exp(-((x - 40 * c30) ** 2) / 200), -8 * c30 * np.exp(-((x - 40 * c30) ** 2) / 200), 0 * x))
_, t0 = run(tilt)
st, t1 = run(tilt + [tf])
check("a turned side face is a plain rectangle to the grid", lay["lock"].count("1") == 2 * sum(lay["grid"]) - 4, lay["size"])
check("a turned side face bulges out", not st.errors and t1.isValid() and t1.Volume > t0.Volume + 1000, st.errors)

# ---- what is refused
dent, _ = sculpt(box, top((50, 30)), hill(50, 30, -26, 9))
st, x = run(box + [dent])
check("a dent through the bottom is refused", "runs through" in st.errors.get("O", ""), st.errors)
check("  and the part stays as it was", abs(x.Volume - 120000) < 1e-6)


def fold(x, y):
    z = np.exp(-((x - 50) ** 2 + (y - 30) ** 2) / 60)
    return 40 * z * np.sign(50 - x) * (abs(x - 50) > 1), 0 * z, 6 * z


ff, _ = sculpt(box, top((50, 30)), fold)
st, x = run(box + [ff])
check("a surface folded through itself is refused", "runs through" in st.errors.get("O", ""), st.errors)
deep, _ = sculpt(box, top((50, 30)), hill(50, 30, -15, 9))
st, x = run(box + [deep])
check("a dent that stays inside is fine", not st.errors and x.Volume < 120000 - 5000, st.errors)

# ---- export
tmp = tempfile.mkdtemp()
_, h = run(box + [hill_f] + hole)
h.exportStep(os.path.join(tmp, "a.step"))
b = Part.Shape(); b.read(os.path.join(tmp, "a.step"))
check("STEP: comes back as the same smooth solid", b.isValid() and len(b.Faces) == 7 and abs(b.Volume - h.Volume) < 1e-4 * h.Volume, (len(b.Faces), b.Volume, h.Volume))
print("     STEP file %d KB" % (os.path.getsize(os.path.join(tmp, "a.step")) // 1024))
import MeshPart
for name, shape in (("a hole through a sculpted box", h), ("a sculpt hanging over a round face", d)):
    m = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.05, AngularDeflection=0.2)       # as server.py write_shape
    check("STL of %s is watertight" % name, m.isSolid() and not m.hasNonManifolds(), m)
    print("     %d triangles" % m.CountFacets)
r = regen.regenerate(box + [hill_f] + hole)
i = np.array(r["parts"][0]["idx"]).reshape(-1, 3)
check("the 3D view gets a mesh of it", not r["errors"] and len(i) > 500, (len(i), r["errors"]))

print("\n%d failed" % len(FAIL) if FAIL else "\nall passed")
sys.exit(1 if FAIL else 0)
