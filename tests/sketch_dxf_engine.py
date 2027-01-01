"""Imported DXF drawings on the real kernel: closed outlines give regions, and their extrusions have the exact size.
Run with FreeCAD's Python (no server needed):  PYTHONPATH=<freecad>/lib <freecad>/bin/python tests/sketch_dxf_engine.py"""
import math, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401
import dxf
from mock_engine import sketch_to_entities
from regen import Studio

fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""))
    if not cond:
        fails.append(name)


g = lambda *p: "".join("%s\n%s\n" % (p[i], p[i + 1]) for i in range(0, len(p), 2))


def solids(entities, largest=False, volume=lambda q: q.Volume, **opts):
    """-> (volume of every region, or of the largest, extruded 10 mm, errors, the sketch)"""
    o = dxf.read((g(0, "SECTION", 2, "ENTITIES") + entities + g(0, "ENDSEC", 0, "EOF")).encode()).sketch(**opts)
    s = {"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": sketch_to_entities(o["sketch"])}
    st = Studio([s]).run()
    regs = st.sketches["S"]["regions"] if "S" in st.sketches else []
    if largest:
        regs = [max(regs, key=lambda r: r[2])]
    e = {"id": "E", "type": "extrude", "name": "E", "depth": 10, "op": "new", "regions": [{"kind": "region", "sketch": "S", "c": [c.x, c.y, c.z], "a": a} for _, c, a in regs]}
    st = Studio([s, e]).run()
    bad = [p for p in st.parts.values() if not p.isValid()]
    return sorted(sum(volume(q) for q in p.Solids) for p in st.parts.values()), dict(st.errors, **({"invalid": len(bad)} if bad else {})), o


def mesh_volume(shape):
    """From a fine mesh: the kernel's own Volume is some 0.05% off for solids with spline walls"""
    P, T = shape.tessellate(0.002)
    return abs(sum(P[a].dot(P[b].cross(P[c])) for a, b, c in T)) / 6


near = lambda a, b, tol=1e-3: abs(a - b) < tol * abs(b)
b = math.tan(math.pi / 8)
plate = g(0, "LWPOLYLINE", 70, 1) + "".join(g(10, x, 20, y, 42, k) for x, y, k in ((10, 0, 0), (90, 0, b), (100, 10, 0), (100, 50, b), (90, 60, 0), (10, 60, b), (0, 50, 0), (0, 10, b)))
holes = "".join(g(0, "CIRCLE", 10, x, 20, 30, 40, 6) for x in (20, 80))
V, err, o = solids(plate + holes, True)
want = (100 * 60 - (4 - math.pi) * 100 - 2 * math.pi * 36) * 10
check("a plate with round corners and two holes", near(max(V, default=0), want, 1e-6) and not err, (V, want, err))

# the same outline with gaps of 0.006 mm between its lines, turned, in inches
V, err, o = solids("".join(g(0, "LINE", 10, x0, 20, y0, 11, x1, 21, y1) for x0, y0, x1, y1 in ((0, 0, 2, 0), (2.0002, 0, 2, 1), (2, 1.0002, 0, 1), (0, 1, 0, 0.0002))), units="in", angle=30)
check("small gaps are closed", len(V) == 1 and near(V[0], 2 * 25.4 * 25.4 * 10) and not err and not o["loose"], (V, err, o["loose"]))

V, err, o = solids(g(0, "ELLIPSE", 10, 0, 20, 0, 11, 30, 21, 0, 40, 0.5, 41, 0, 42, math.pi) + g(0, "LINE", 10, -30, 20, 0, 11, 30, 21, 0))
check("half an ellipse", len(V) == 1 and near(V[0], math.pi * 30 * 15 / 2 * 10, 1e-4) and not err, (V, math.pi * 2250, err))

# a closed uniform spline: its area from the curve itself
P = [(0, 0), (30, -12), (60, 9), (66, 45), (24, 60), (-9, 36)]
C = P + P[:3]
K = list(range(13))
V, err, o = solids(g(0, "SPLINE", 70, 3, 71, 3, 72, 13, 73, 9) + "".join(g(40, k) for k in K) + "".join(g(10, x, 20, y) for x, y in C), volume=mesh_volume)
f = dxf._nurbs(C, K, [1] * 9, 3)
Q = [f(3 + 6 * i / 6000) for i in range(6000)]
area = abs(sum(a[0] * c[1] - c[0] * a[1] for a, c in zip(Q, Q[1:] + Q[:1]))) / 2
check("a smooth closed spline", len(V) == 1 and near(V[0], area * 10, 1e-4) and not err, (V, area * 10, err))

t = time.time()
cell = lambda x, y: g(0, "LINE", 10, x, 20, y, 11, x + 4, 21, y, 0, "LINE", 10, x + 4, 20, y, 11, x + 4, 21, y + 4, 0, "ARC", 10, x + 2, 20, y + 4, 40, 2, 50, 0, 51, 180, 0, "LINE", 10, x, 20, y + 4, 11, x, 21, y)
o = dxf.read((g(0, "SECTION", 2, "ENTITIES") + "".join(cell(x, y) for x in range(0, 200, 10) for y in range(0, 240, 12)) + g(0, "ENDSEC", 0, "EOF")).encode()).sketch()
st = Studio([{"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": sketch_to_entities(o["sketch"])}]).run()
check("1,600 lines and arcs give 400 regions in seconds", len(st.sketches["S"]["regions"]) == 400 and time.time() - t < 20, "%d, %.1f s" % (len(st.sketches["S"]["regions"]), time.time() - t))

print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
