"""Chamfer types on the real kernel (no server needed).
Run with FreeCAD's Python:  "C:\\Program Files\\FreeCAD 1.1\\bin\\python.exe" tests\\chamfer_smoke.py"""
import math, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401  (sets up the module paths Part lives on)
import Part
from regen import Studio

fails = []
def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + info if info else ""))
    if not cond:
        fails.append(name)

def box():
    return Part.makeBox(10, 10, 10)

def top_face(s):
    return max(s.Faces, key=lambda f: f.CenterOfMass.z)

def edge_at(s, x, z):
    return min(s.Edges, key=lambda e: (e.CenterOfMass - FreeCAD.Vector(x, 5, z)).Length)

def spec(t, faces=(), flip=False, d2=None, angle=None):
    sp = {"type": t, "flip": flip, "faces": list(faces)}
    if d2 is not None: sp["d2"] = d2
    if angle is not None: sp["angle"] = math.radians(angle)
    return sp

# 1. two distances, first distance on the selected top face
b = box(); t = top_face(b); e = edge_at(b, 10, 10)
res, failed = Studio._chamfer_try(b, [e], 1.0, spec("twoDistance", [t], d2=3.0))
top = top_face(res)
check("two-distance builds", failed == 0 and res.isValid())
check("two-distance volume", abs(res.Volume - (1000 - 0.5 * 1 * 3 * 10)) < 1e-6, "%.4f" % res.Volume)
check("distance 1 on the top face", abs(top.BoundBox.XMax - 9.0) < 1e-6, "top XMax %.4f" % top.BoundBox.XMax)

# 2. flip puts distance 1 on the side face
res, failed = Studio._chamfer_try(b, [e], 1.0, spec("twoDistance", [t], flip=True, d2=3.0))
check("flip swaps sides", abs(top_face(res).BoundBox.XMax - 7.0) < 1e-6, "top XMax %.4f" % top_face(res).BoundBox.XMax)

# 3. distance + angle: 30 deg from the top face on a square edge -> other distance = 2 * tan(30)
res, failed = Studio._chamfer_try(b, [e], 2.0, spec("distanceAngle", [t], angle=30))
d2 = 2 * math.tan(math.radians(30))
check("distance-angle volume", failed == 0 and abs(res.Volume - (1000 - 0.5 * 2 * d2 * 10)) < 1e-5, "%.4f" % res.Volume)
check("distance-angle top face", abs(top_face(res).BoundBox.XMax - 8.0) < 1e-6)

# 4. all four edges of the selected top face: distance 1 lands on the top face for every edge
res, failed = Studio._chamfer_try(b, list(t.Edges), 1.0, spec("twoDistance", [t], d2=2.0))
bb = top_face(res).BoundBox
check("face selection, 4 edges", failed == 0 and res.isValid(), "failed %d" % failed)
check("top face shrunk by distance 1 on every side",
      all(abs(v - w) < 1e-6 for v, w in ((bb.XMin, 1), (bb.XMax, 9), (bb.YMin, 1), (bb.YMax, 9))),
      "%.3f %.3f %.3f %.3f" % (bb.XMin, bb.XMax, bb.YMin, bb.YMax))
check("side walls lose distance 2", abs(res.BoundBox.ZMax - 10) < 1e-6 and
      abs(max(f.BoundBox.ZMax for f in res.Faces if abs(f.normalAt(0, 0).x - 1) < 1e-6) - 8.0) < 1e-6)

# 5. angle too steep for the corner fails cleanly
res, failed = Studio._chamfer_try(b, [e], 1.0, spec("distanceAngle", [t], angle=95))
check("steep angle reported as failed", failed == 1)

# 6. non-square corner: 120 deg wedge, distance-angle 30 deg
w = Part.makePolygon([FreeCAD.Vector(0, 0, 0), FreeCAD.Vector(10, 0, 0),
                      FreeCAD.Vector(10 + 10 * math.cos(math.radians(60)), 0, 10 * math.sin(math.radians(60))),
                      FreeCAD.Vector(0, 0, 10 * math.sin(math.radians(60))), FreeCAD.Vector(0, 0, 0)])
prism = Part.Face(w).extrude(FreeCAD.Vector(0, 10, 0))
edge = min(prism.Edges, key=lambda e: (e.CenterOfMass - FreeCAD.Vector(10, 5, 0)).Length)  # the 120 deg edge
bottom = min(prism.Faces, key=lambda f: f.CenterOfMass.z)
res, failed = Studio._chamfer_try(prism, [edge], 2.0, spec("distanceAngle", [bottom], angle=30))
# triangle with 2 mm on the bottom, 120 deg corner, 30 deg at the bottom: other side = 2 sin30 / sin150 = 2
check("120 deg corner", failed == 0 and abs((prism.Volume - res.Volume) - 0.5 * 2 * 2 * math.sin(math.radians(120)) * 10) < 1e-5,
      "removed %.4f" % (prism.Volume - res.Volume))

print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
