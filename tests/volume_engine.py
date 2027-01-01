"""The volume of parts with spline faces and edges against volumes known from mathematics. The kernel's own Shape.Volume is off
for those. Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/volume_engine.py"""
import math, os, sys, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import numpy as np
import FreeCAD
import Part
import plugins
import regen
import volume

fails, V, pi = [], FreeCAD.Vector, math.pi


def near(name, shape, want, tol=1e-6, exact=True):
    """exact: integrated here, without falling back to the kernel"""
    t = time.time()
    got = volume.volume(shape)
    t = time.time() - t
    ok = shape.isValid() and abs(got - want) <= tol * want
    if exact:
        for f in shape.Faces:
            if not volume._simple(f):
                try:
                    volume.face_flux(f)
                except Exception as e:
                    ok = False
                    name += " [%s: %s]" % (f.Surface.TypeId[10:], e)
    print("%s %-40s %.4f  want %.4f  kernel %.4f  %.0f ms" % ("ok  " if ok else "FAIL", name, got, want, shape.Volume, t * 1e3), flush=True)
    if not ok:
        fails.append(name)


def moved(s):
    s = s.copy()
    s.Placement = FreeCAD.Placement(V(100, -50, 7), FreeCAD.Rotation(V(1, 1, 0), 30))
    return s


def line_points(c, n=200001):
    return np.array([tuple(c.value(t)) for t in np.linspace(c.FirstParameter, c.LastParameter, n)])


# a star with a spline outline, 10 thick
star = Part.BSplineCurve()
star.interpolate([V((1 + .3 * math.sin(5 * a)) * 20 * math.cos(a), (1 + .3 * math.sin(5 * a)) * 20 * math.sin(a), 0) for a in np.arange(40) * pi / 20], PeriodicFlag=True)
q = line_points(star)
area = abs((q[:-1, 0] * q[1:, 1] - q[1:, 0] * q[:-1, 1]).sum() / 2)
body = Part.Face(Part.Wire(star.toShape())).extrude(V(0, 0, 10))
near("spline outline, extruded", body, area * 10)
near("  turned and far away", moved(body), area * 10)
near("  mirrored", body.mirror(V(3, 0, 0), V(1, 0, 0)), area * 10)
near("  every face a B-spline", body.toNurbs(), area * 10)
near("  with a round hole", body.cut(Part.makeCylinder(5, 30, V(0, 0, -5))), (area - 25 * pi) * 10)
near("  two bodies in one part", Part.makeCompound([body, body.translated(V(80, 0, 0))]), area * 20)
half = body.cut(Part.makeBox(100, 100, 100, V(0, -50, -50)))
near("  cut in two: the halves add up", Part.makeCompound([half, body.cut(half).translated(V(50, 0, 0))]), area * 10)
side = Part.makeCylinder(4, 60, V(-30, 0, 5), V(1, 0, 0))
near("  drilled from the side: both add up", Part.makeCompound([body.cut(side), body.common(side).translated(V(99, 0, 0))]), area * 10, 1e-5)

# a wavy profile turned around the axis
p = Part.BSplineCurve()
p.interpolate([V(10 + 3 * math.sin(i * 1.3), 0, i * 4) for i in range(12)])
q = line_points(p)
m = (q[1:] + q[:-1]) / 2
turned = (pi * m[:, 0] ** 2 * np.diff(q[:, 2])).sum()
w = Part.Wire([p.toShape(), Part.makeLine(p.EndPoint, V(0, 0, 44)), Part.makeLine(V(0, 0, 44), V(0, 0, 0)), Part.makeLine(V(0, 0, 0), p.StartPoint)])
body = Part.Face(w).revolve(V(0, 0, 0), V(0, 0, 1), 360)
near("spline profile, revolved", body, turned)
near("  a quarter of it", Part.Face(w).revolve(V(0, 0, 0), V(0, 0, 1), 90), turned / 4)
# hollowed by 1 mm: the inside is an offset surface
inside = body.makeThickness([max(body.Faces, key=lambda f: f.CenterOfMass.z)], -1, 1e-3)
f = next(f for f in inside.Faces if f.Surface.TypeId == "Part::GeomOffsetSurface")
v0, v1 = f.ParameterRange[2:]
q = np.array([tuple(f.Surface.value(0, t)) for t in np.linspace(v0, v1, 100001)])
r = np.hypot(q[:, 0], q[:, 1])
near("  hollowed by 1 mm", inside, turned - (pi * ((r[1:] + r[:-1]) / 2) ** 2 * np.diff(q[:, 2])).sum(), 1e-4)

# a wavy surface with a flat bottom
b = Part.BSplineSurface()
b.interpolate([[V(x * 4, y * 4, 10 + 2 * math.sin(x) * math.cos(y * 1.1)) for y in range(14)] for x in range(14)])
body = Part.Face(b).extrude(V(0, 0, -25))
near("wavy top, same bottom", body, 52 * 52 * 25)
tool = Part.makeCylinder(20, 60, V(26, 26, -30))
near("  cut to a disc", body.common(tool), pi * 400 * 25, 1e-5)
near("  the rest around the disc", body.cut(tool), (52 * 52 - pi * 400) * 25, 1e-5)

near("sphere as a rational B-spline", Part.makeSphere(10).toNurbs(), 4000 * pi / 3)
near("torus as a rational B-spline", moved(Part.makeTorus(20, 5).toNurbs()), 2 * pi * pi * 20 * 25)
near("cone as a B-spline", Part.makeCone(12, 0, 30).toNurbs(), pi * 144 * 10)
near("box, still the kernel", moved(Part.makeBox(10, 20, 30)), 6000, 1e-9)

# a volume is never lost to an unusual face, and the numbers people see use it
real, volume.face_flux = volume.face_flux, lambda f: 1 / 0
near("unusual face: the kernel's number", body, body.Volume, 1e-9, exact=False)
volume.face_flux = real
plugins.load_all(ROOT)
pts = [[float(x) for x in star.value(t)][:2] for t in np.linspace(star.FirstParameter, star.LastParameter, 31)[:-1]]
sk = {"id": "S1", "type": "sketch", "plane": "Top", "entities": [{"id": "s", "type": "spline", "pts": pts, "closed": True}]}
feats = [sk, {"id": "E1", "type": "extrude", "regions": [{"kind": "region", "sketch": "S1", "c": [0, 0, 0]}], "depth": 10, "op": "new"}]
r = regen.regenerate(feats)
st = regen.Studio(feats).run()
want = volume.volume(st.parts["E1.0"])
import geomjobs  # noqa: E402
got = [r["parts"][0]["volume"], geomjobs.measure([{"features": feats, "part": "E1.0", "name": "Star"}])["items"][0]["volume_mm3"]]
ok = not r["errors"] and all(abs(g - want) < 1e-3 for g in got) and abs(want - st.parts["E1.0"].Volume) > 1
print(("ok  " if ok else "FAIL") + " a part and Measure for agents show the exact volume", got, want, r["errors"], flush=True)
if not ok:
    fails.append("shown")
print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
sys.exit(bool(fails))
