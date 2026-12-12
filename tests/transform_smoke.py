"""Transform feature (translate, translate XYZ, rotate; move or copy) on the real kernel (no server needed).
Run with FreeCAD's Python:  "C:\\Program Files\\FreeCAD 1.1\\bin\\python.exe" tests\\transform_smoke.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401  (sets up the module paths Part lives on)
from regen import Studio

fails = []
def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + info if info else ""))
    if not cond:
        fails.append(name)

# a 20 x 10 x 5 box at the origin (part "B.0") and a d10 x 10 cylinder at (50, 0) (part "C.0")
BASE = [
    {"id": "S", "type": "sketch", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
    {"id": "B", "type": "extrude", "op": "new", "endType": "blind", "depth": 5,
     "regions": [{"kind": "region", "sketch": "S", "c": [10, 5, 0]}]},
    {"id": "S2", "type": "sketch", "plane": "Top", "entities": [{"type": "circle", "c": [50, 0], "r": 5}]},
    {"id": "C", "type": "extrude", "op": "new", "endType": "blind", "depth": 10,
     "regions": [{"kind": "region", "sketch": "S2", "c": [50, 0, 0]}]},
    {"id": "#L", "type": "variable", "varName": "L", "expr": "7"},
]
BOX = {"kind": "part", "part": "B.0"}

def run(*feats):
    st = Studio(BASE + list(feats)).run()
    return st

def bb(st, pid):
    b = st.parts[pid].BoundBox
    return [round(v, 4) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]

def near(a, b, tol=1e-4):
    return all(abs(x - y) < tol for x, y in zip(a, b))

def T(**kw):
    f = {"id": "T", "type": "transform", "parts": [BOX], "copy": False, "flip": False}
    f.update(kw)
    return f

st = run()
check("base builds", not st.errors and "B.0" in st.parts and "C.0" in st.parts, str(st.errors))

# 1. translate along the Front plane's normal (-Y), distance as an expression
st = run(T(transformType="translate", direction={"kind": "plane", "name": "Front"}, distance="=L + 3"))
check("translate: no errors", not st.errors, str(st.errors))
check("translate along Front normal by =L+3", near(bb(st, "B.0"), [0, -10, 0, 20, 0, 5]), str(bb(st, "B.0")))
check("translate keeps the volume", abs(st.parts["B.0"].Volume - 1000) < 1e-6)

# 2. translate along a straight edge (the box's edge along X at y=0, z=0), flipped
st = run(T(transformType="translate", direction={"kind": "edge", "part": "B.0", "c": [10, 0, 0]}, distance=4, flip=True))
check("translate along an edge, flipped", near(bb(st, "B.0"), [-4, 0, 0, 16, 10, 5]), str(bb(st, "B.0")))

# 3. translate along a planar face normal (the top face, +Z)
st = run(T(transformType="translate", direction={"kind": "face", "part": "B.0", "c": [10, 5, 5], "n": [0, 0, 1]}, distance=2))
check("translate along a face normal", near(bb(st, "B.0"), [0, 0, 2, 20, 10, 7]), str(bb(st, "B.0")))

# 4. translate XYZ
st = run(T(transformType="translateXYZ", dx=1, dy=-2, dz="=L"))
check("translate XYZ", near(bb(st, "B.0"), [1, -2, 7, 21, 8, 12]), str(bb(st, "B.0")))

# 5. rotate 90 deg about the box's vertical edge at (0,0) (+Z, right-hand rule): +X turns to +Y
st = run(T(transformType="rotate", axis={"kind": "edge", "part": "B.0", "c": [0, 0, 2.5]}, angle=90))
b = bb(st, "B.0")
check("rotate about a straight edge", not st.errors and near(b, [-10, 0, 0, 0, 20, 5]), str(b))
check("rotate keeps the volume", abs(st.parts["B.0"].Volume - 1000) < 1e-6)

# 6. rotate about a cylindrical face's axis (the cylinder at x=50): the box goes round to x 80..100
st = run(T(transformType="rotate", axis={"kind": "face", "part": "C.0", "c": [50, 0, 5]}, angle=180))
check("rotate about a cylindrical face's axis", near(bb(st, "B.0"), [80, -10, 0, 100, 0, 5]), str(bb(st, "B.0")) + " " + str(st.errors))

# 7. rotate about a circular edge's axis (top circle of the cylinder)
st = run(T(transformType="rotate", axis={"kind": "edge", "part": "C.0", "c": [45, 0, 10]}, angle=180))
check("rotate about a circular edge's axis", near(bb(st, "B.0"), [80, -10, 0, 100, 0, 5]), str(bb(st, "B.0")) + " " + str(st.errors))

# 8. copy: the original stays, the copy is a new part "<featureId>.<n>"
st = run(T(transformType="translateXYZ", dx=30, copy=True))
check("copy keeps the original", near(bb(st, "B.0"), [0, 0, 0, 20, 10, 5]))
check("copy adds T.0", "T.0" in st.parts and near(bb(st, "T.0"), [30, 0, 0, 50, 10, 5]), str(list(st.parts)))
check("copy part count", len(st.parts) == 3, str(list(st.parts)))
# without copy: same parts, same ids
st = run(T(transformType="translateXYZ", dx=30))
check("move keeps part ids", sorted(st.parts) == ["B.0", "C.0"], str(list(st.parts)))

# 9. two parts at once
st = run(T(transformType="translateXYZ", dz=100, parts=[BOX, {"kind": "part", "part": "C.0"}]))
check("two parts move", bb(st, "B.0")[2] == 100 and bb(st, "C.0")[2] == 100)

# 10. a fillet after a moved part, picking an edge where it is now
fil = {"id": "FL", "type": "fillet", "radius": 1, "edges": [{"kind": "edge", "part": "B.0", "c": [10, 0, 105]}]}
st = run(T(transformType="translateXYZ", dz=100), fil)
check("fillet after the move resolves", not st.errors and st.parts["B.0"].Volume < 1000 - 1e-3,
      "%s vol %.3f" % (st.errors, st.parts["B.0"].Volume))

# 11. failures are reported and don't break the studio
for name, f in [("no parts", T(parts=[], transformType="translateXYZ", dx=1)),
                ("no direction", T(transformType="translate", distance=3)),
                ("no axis", T(transformType="rotate", angle=30)),
                ("rotate about a planar face", T(transformType="rotate", angle=30,
                                                 axis={"kind": "face", "part": "B.0", "c": [10, 5, 5], "n": [0, 0, 1]})),
                ("unknown type", T(transformType="scale"))]:
    st = run(f, fil)
    check("error reported: " + name, "T" in st.errors and "B.0" in st.parts and "C.0" in st.parts, st.errors.get("T", ""))

print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
