"""The volume, surface area and centre of mass of parts with spline faces and edges against those known from mathematics. The
kernel's own Shape.Volume, Shape.Area and CenterOfGravity are off for those. Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/volume_engine.py"""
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

# ---- surface area and centre of mass
def same(name, shape, want_area=None, want_center=None, tol=1e-6):
    t = time.time()
    got = volume.area(shape)
    v, each = volume.measure(shape)
    t1 = time.time()
    c = volume.center(shape)
    t2 = time.time()
    d = (c - V(*want_center)).Length if want_center else 0
    size = shape.BoundBox.DiagonalLength
    ok = (want_area is None or abs(got - want_area) <= tol * want_area) and abs(sum(each) - got) <= 1e-9 * got and d <= tol * size \
        and len(each) == len(shape.Faces) and abs(v - volume.volume(shape)) <= 1e-9 * abs(v)
    print("%s %-40s area %.4f  want %s  kernel %.4f  %.0f ms | centre off by %.6f, kernel by %.6f  %.0f ms" % (
        "ok  " if ok else "FAIL", name, got, "%.4f" % want_area if want_area else "-", shape.Area, (t1 - t) * 1e3, d,
        (shape.CenterOfGravity - V(*want_center)).Length if want_center else 0, (t2 - t1) * 1e3), flush=True)
    if not ok:
        fails.append("area / centre: " + name)


# the bulgy outline of an egg: no symmetry to hide behind
egg = Part.BSplineCurve()
egg.interpolate([V((1 + .25 * math.sin(a) + .2 * math.cos(3 * a)) * 20 * math.cos(a), (1 + .25 * math.sin(a) + .2 * math.cos(3 * a)) * 20 * math.sin(a), 0) for a in np.arange(24) * pi / 12], PeriodicFlag=True)
q = line_points(egg)
x0, y0, x1, y1 = q[:-1, 0], q[:-1, 1], q[1:, 0], q[1:, 1]
turn = x0 * y1 - x1 * y0
A = turn.sum() / 2
cx, cy = ((x0 + x1) * turn).sum() / (6 * A), ((y0 + y1) * turn).sum() / (6 * A)
around = np.hypot(x1 - x0, y1 - y0).sum()
A = abs(A)
egg_face = Part.Face(Part.Wire(egg.toShape()))
body = egg_face.extrude(V(0, 0, 10))
same("spline outline, extruded", body, 2 * A + 10 * around, (cx, cy, 5))
same("  every face a B-spline", body.toNurbs(), 2 * A + 10 * around, (cx, cy, 5))
m = moved(body)
same("  turned and far away", m, 2 * A + 10 * around, tuple(m.Placement.multVec(V(cx, cy, 5))))
same("  with a round hole", body.cut(Part.makeCylinder(5, 30, V(0, 0, -5))), 2 * (A - 25 * pi) + 10 * around + 100 * pi, (cx * A / (A - 25 * pi), cy * A / (A - 25 * pi), 5))
same("  a flat face alone", egg_face, A, (cx, cy, 0))
half = body.cut(Part.makeBox(100, 100, 100, V(0, -50, -50)))
other = body.cut(half)
same("  cut in two: the halves add up", Part.makeCompound([half, other]), None, (cx, cy, 5))
side = Part.makeCylinder(4, 60, V(-30, 0, 5), V(1, 0, 0))
same("  drilled from the side: both add up", Part.makeCompound([body.cut(side), body.common(side)]), None, (cx, cy, 5), 1e-5)

b = Part.BSplineSurface()          # a ruled surface: z = x y / 10 over 10 x 10
b.interpolate([[V(x, y, x * y / 10) for y in range(0, 11, 2)] for x in range(0, 11, 2)])
g = (np.arange(4000) + .5) / 400
want = np.sqrt(1 + (g[:, None] ** 2 + g[None, :] ** 2) / 100).mean() * 100
f = Part.Face(b)
same("a twisted surface", f, want)
body = f.extrude(V(0, 0, -25))
same("  25 deep", body, None, (5, 5, -10))
same("  cut by a ball", Part.makeCompound([body.cut(Part.makeSphere(6, V(5, 5, 0))), body.common(Part.makeSphere(6, V(5, 5, 0)))]), None, (5, 5, -10), 1e-5)
same("sphere as a rational B-spline", Part.makeSphere(10, V(3, 4, 5)).toNurbs(), 400 * pi, (3, 4, 5))
same("torus as a rational B-spline", Part.makeTorus(20, 5).toNurbs(), 4 * pi * pi * 100, (0, 0, 0))
same("half a ball as a B-spline", Part.makeSphere(10).common(Part.makeBox(40, 40, 20, V(-20, -20, 0))).toNurbs(), 300 * pi, (0, 0, 3.75), 2e-5)
same("cone as a B-spline", Part.makeCone(12, 0, 30).toNurbs(), pi * 144 + pi * 12 * math.hypot(12, 30), (0, 0, 7.5), 2e-5)
same("box, still the kernel", Part.makeBox(10, 20, 30), 2200, (5, 10, 15), 1e-9)
# round faces beside a spline one: cone, torus and ball in one part with the egg
mixed = [Part.makeCone(9, 4, 12, V(60, 0, 0)), Part.makeTorus(12, 3, V(0, 80, 9), V(1, 2, 3)), Part.makeSphere(7, V(0, 0, 60))]
for s in mixed:
    f = volume._simple, volume.volume(s)
    volume._simple = lambda f: False          # the round faces worked out here, too
    got, want = volume.center(s), s.CenterOfGravity
    volume._simple = f[0]
    ok = (got - want).Length < 1e-5
    print("%s %-40s off by %.7f" % ("ok  " if ok else "FAIL", "  round faces of a " + s.Faces[0].Surface.TypeId[10:], (got - want).Length))
    if not ok:
        fails.append("round faces")

# a volume is never lost to an unusual face, and the numbers people see use it
real, volume.face_sums = volume.face_sums, lambda *a: 1 / 0
near("unusual face: the kernel's number", body, body.Volume, 1e-9, exact=False)
same("unusual face: the kernel's numbers", body, body.Area, tuple(body.CenterOfGravity), 1e-9)
volume.face_sums = real
plugins.load_all(ROOT)
pts = [[float(x) for x in star.value(t)][:2] for t in np.linspace(star.FirstParameter, star.LastParameter, 31)[:-1]]
sk = {"id": "S1", "type": "sketch", "plane": "Top", "entities": [{"id": "s", "type": "spline", "pts": pts, "closed": True}]}
feats = [sk, {"id": "E1", "type": "extrude", "regions": [{"kind": "region", "sketch": "S1", "c": [0, 0, 0]}], "depth": 10, "op": "new"}]
r = regen.regenerate(feats)
st = regen.Studio(feats).run()
want = volume.volume(st.parts["E1.0"])
import geomjobs  # noqa: E402
m = geomjobs.measure([{"features": feats, "part": "E1.0", "name": "Star"}])["items"][0]
got = [r["parts"][0]["volume"], m["volume_mm3"]]
ok = not r["errors"] and all(abs(g - want) < 1e-3 for g in got) and abs(want - st.parts["E1.0"].Volume) > 1
print(("ok  " if ok else "FAIL") + " a part and Measure for agents show the exact volume", got, want, r["errors"], flush=True)
if not ok:
    fails.append("shown")
part = st.parts["E1.0"]
top = max(range(len(part.Faces)), key=lambda i: part.Faces[i].CenterOfMass.z)
q = line_points(part.Faces[top].Edges[0].Curve)
flat = abs((q[:-1, 0] * q[1:, 1] - q[1:, 0] * q[:-1, 1]).sum() / 2)
want = 2 * flat + 10 * np.linalg.norm(np.diff(q, axis=0), axis=1).sum()
got = [sum(f["area"] for f in r["parts"][0]["faces"]), m["area_mm2"], r["sketches"][0]["regions"][0]["a"]]
ok = all(abs(g - w) < 1e-6 * w for g, w in zip(got, (want, want, flat))) and abs(part.Area - want) > 1
print(("ok  " if ok else "FAIL") + " a part, Measure and a sketch area show the exact surface area", got, want, flat, flush=True)
# the Measure panel asks for the distance with the area it shows: the exact one, or the kernel's from a rough first look
item = lambda a: {"features": feats, "part": "E1.0", "kind": "face", "index": top, "area": a}
low = {"features": feats, "part": "E1.0", "kind": "vertex", "point": [0, 0, -5]}
asked = [geomjobs.measure_refs([item(a), low]) for a in (r["parts"][0]["faces"][top]["area"], part.Faces[top].Area, 5.0)]
ok2 = abs(asked[0].get("min", 0) - 15) < 1e-6 and asked[1] == asked[0] and asked[2].get("error") == "The face changed"
print(("ok  " if ok2 else "FAIL") + " Measure finds the face by its area", asked, flush=True)
if not ok or not ok2:
    fails.append("shown area")
print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
sys.exit(bool(fails))
