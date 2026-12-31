"""Outlines a tangent mate rolls along (engine/outline.py) on real FreeCAD shapes, and a roller on them (matesolver)."""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: E402
import Part  # noqa: E402

import matesolver  # noqa: E402
import outline  # noqa: E402

V = FreeCAD.Vector
bad = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        bad.append(what)


def dist(o, x, y, z=3.0):
    """signed distance from a world point to the outline, as the solver sees it"""
    s = dict(o["surf"], o=o["o"], z=o["z"])
    return matesolver.outline_dist(matesolver.place(matesolver.IDENT, s), [x, y, z])


def side(shape, test):
    return next(i for i, f in enumerate(shape.Faces) if test(f))


# egg cam: big arc r20 at the origin, small arc r8 at (0, 25), tangent lines between them
b = math.asin((20 - 8) / 25.0)
cb, sb = math.cos(b), math.sin(b)
P = lambda r, cy, s: V(s * r * cb, cy + r * sb, 0)
w = Part.Wire([Part.Arc(P(20, 0, 1), V(0, -20, 0), P(20, 0, -1)).toShape(), Part.makeLine(P(20, 0, -1), P(8, 25, -1)),
               Part.Arc(P(8, 25, -1), V(0, 33, 0), P(8, 25, 1)).toShape(), Part.makeLine(P(8, 25, 1), P(20, 0, 1))])
cam = Part.Face(w).extrude(V(0, 0, 6))
cam = cam.cut(Part.makeCylinder(4, 6))
big = side(cam, lambda f: f.Surface.TypeId == "Part::GeomCylinder" and abs(f.Surface.Radius - 20) < 1e-6)
o = outline.face_outline(cam, big)
check(o is not None and len(o["faces"]) == 4 and o["surf"]["closed"], "egg cam: four faces, closed")
check(abs(dist(o, 0, -27) - 7) < 1e-5 and abs(dist(o, 0, 40) - 7) < 1e-5, "egg cam: distance to the arcs")
check(abs(dist(o, 0, 0) + 20) < 1e-5, "egg cam: inside is negative")
m = (P(20, 0, 1) + P(8, 25, 1)) * 0.5
check(abs(dist(o, m.x + 5 * cb, m.y + 5 * sb) - 5) < 1e-5, "egg cam: distance to the flank")
line = side(cam, lambda f: f.Surface.TypeId == "Part::GeomPlane" and abs(f.normalAt(0, 0).z) < 0.1)
check(outline.face_outline(cam, line)["faces"] == o["faces"], "egg cam: the same outline from a flank")

# slot in a plate: the pin runs inside, the free side is the slot
plate = Part.makeBox(80, 40, 6, V(-40, -20, 0))
slot = Part.makeBox(30, 10, 6, V(-15, -5, 0)).fuse([Part.makeCylinder(5, 6, V(-15, 0, 0)), Part.makeCylinder(5, 6, V(15, 0, 0))]).removeSplitter()
plate = plate.cut(slot)
s = outline.face_outline(plate, side(plate, lambda f: f.Surface.TypeId == "Part::GeomCylinder"))
check(s["surf"]["closed"] and len(s["faces"]) == 4 and abs(dist(s, 10, 0) - 5) < 1e-5 and dist(s, 10, 9) < 0, "slot: free inside")

# spline cam with a cross hole through its side
bs = Part.BSplineCurve()
bs.interpolate([V(20 * math.cos(a) * (1 + .3 * math.cos(2 * a)), 20 * math.sin(a), 0) for a in [2 * math.pi * k / 12 for k in range(12)]], PeriodicFlag=True)
sp = Part.Face(Part.Wire(bs.toShape())).extrude(V(0, 0, 10)).cut(Part.makeCylinder(1.5, 60, V(0, -30, 5), V(0, 1, 0)))
o = outline.face_outline(sp, side(sp, lambda f: f.Surface.TypeId not in ("Part::GeomPlane", "Part::GeomCylinder")))
check(o["surf"]["closed"], "spline cam: closed although a hole crosses it")
err = 0
for k in range(40):
    a = 2 * math.pi * k / 40
    q = V(45 * math.cos(a), 45 * math.sin(a), 0)
    err = max(err, abs(dist(o, q.x, q.y) - bs.toShape().distToShape(Part.Vertex(q))[0]))
check(err < 1e-4, "spline cam: distances match the exact curve (%.1e mm)" % err)
check(outline.face_outline(Part.makeSphere(5), 0) is None, "a ball has no outline")
box = Part.makeBox(10, 10, 10)
check(len(outline.face_outline(box, 0)["faces"]) == 1, "a sharp box side stays one face")
print("points: %d" % len(o["surf"]["pts"]))
sys.exit(1 if bad else 0)
