"""Engine check for the Organic shapes plugin (Edit organically): run with FreeCAD's python.

A sculpted face must leave a valid exact solid: the outline and the other faces stay where they are, holes and fillets
work after it, a resized part stretches the sculpt, and a sculpt that runs through the part is refused."""
import base64, json, math, os, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import numpy as np
import plugins, regen
import Part          # after regen, which loads FreeCAD
plugins.load_all(ROOT)
assert plugins.PLUGINS["organic"].loaded, plugins.PLUGINS["organic"].status_text()
from groma_plugin_organic import builder, grid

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


def sculpt_many(feats, faces, shape, **kw):
    """An organic feature on several faces whose displacement is shape(x, y, z, n) -> (dx, dy, dz) in the world, as the
    window would write it. -> (feature, what the engine told the window)"""
    f = dict({"id": "O", "type": "organic", "faces": faces, "cells": 48}, **kw)
    st, _ = run(feats + [dict(f, live=True)])
    lay = dict.get(st.tools, "#O")
    assert lay and not any("error" in p for p in lay["patches"]), (st.errors, lay)
    f["patches"] = []
    for p in lay["patches"]:
        nu, nv = p["grid"]
        w, tu, n = np.frombuffer(base64.b64decode(p["points"]), "<f4").reshape(3, nu, nv, 3).astype(float)
        d = np.stack(np.broadcast_arrays(*shape(w[..., 0], w[..., 1], w[..., 2], n)), axis=-1).astype(float)
        d = np.stack([(d * x).sum(-1) for x in (tu, np.cross(n, tu), n)], axis=-1)          # world -> the grid's own axes
        d[np.array(list(p["lock"])).reshape(nu, nv) == "1"] = 0
        text, scale = grid.encode(d)
        f["patches"].append({"grid": [nu, nv], "wrap": p["wrap"], "disp": text, "scale": scale, "dir": p["dir"], "size": p["size"]})
    return f, lay


def sculpt(feats, face, shape, **kw):
    f, lay = sculpt_many(feats, [face], lambda x, y, z, n: shape(x, y), **kw)
    return f, lay["patches"][0]


def refaced(f, *faces, **kw):
    return dict(f, faces=list(faces), **kw)


def kinds_of(s):
    return sorted(x.Surface.TypeId.split("Geom")[1] for x in s.Faces)


def hill(cx, cy, h, r):
    def fn(x, y):
        z = h * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * r * r))
        return 0 * z, 0 * z, z
    return fn


# ---- fine grids: the quick test for the cells inside an outline, and triangles straight from the net
import netmesh
t_ = np.linspace(0, 2 * math.pi, 200, endpoint=False)
odd = [np.array([[1, 1], [39, 1], [39, 29], [20, 12.5], [1, 29]], float), np.c_[12 + 4.3 * np.cos(t_), 8 + 4.3 * np.sin(t_)]]
I, J = np.meshgrid(np.arange(40) + 0.5, np.arange(30) + 0.5, indexing="ij")
check("cells inside an outline: same answer row by row", (grid.cells_inside(odd, (40, 30)) == grid.inside(np.c_[I.ravel(), J.ravel()], odd).reshape(40, 30)).all())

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
    st, r = run(block(rect(w, hh), [w / 2, hh / 2, 0]) + [refaced(hill_f, top((w / 2, hh / 2)))])
    k = w * hh / 6000.0
    want = w * hh * 20 + 15 * 2 * math.pi * 81 * k
    ok = not st.errors and r.isValid() and abs(r.Volume - want) < 0.02 * want
    c = r.CenterOfMass
    check("resized to %d x %d the sculpt stretches" % (w, hh), ok and c.x < w / 2, (st.errors, r.Volume, want, c))
    peak = max((v for f in r.Faces if f.Surface.TypeId == "Part::GeomBSplineSurface" for v in f.tessellate(0.1)[0]), key=lambda p: p.z)
    check("  and its top is at 40 % of the width, as high as before", abs(peak.x - 0.4 * w) < 0.03 * w and abs(peak.z - r.BoundBox.ZMin - 35) < 1, peak)
st, r = run(block(rect(), [50, 30, 0], 35) + [refaced(hill_f, top((50, 30), 35))])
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
print("    ", kinds_of(d))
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
st, m = run(block(rect() + [{"id": "c", "type": "circle", "c": [48, 30], "r": 5}], [10, 30, 0]) + [refaced(hill_f, top((50, 30)))])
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

# ---- only the sculpted region turns organic. bump: compact, like a brush; it leaves everything outside r untouched
def bump(at, h, r, along=None):
    at = np.array(at, float)

    def fn(x, y, z, n):
        d2 = ((np.stack([x, y, z], -1) - at) ** 2).sum(-1) / r ** 2
        w = np.where(d2 < 1, (1 - np.minimum(d2, 1)) ** 2, 0) * h
        k = n if along is None else np.broadcast_to(np.array(along, float), n.shape)
        return tuple(w * k[..., i] for i in range(3))
    return fn


def face_near(shape, at):
    """The reference the window makes for the face at a point."""
    v = Part.Vertex(*at)
    fc = min(shape.Faces, key=lambda x: x.distToShape(v)[0])
    c, n = regen.face_center(fc), regen.face_normal(fc)
    return {"kind": "face", "part": "E.0", "c": list(c), "n": list(n)}


def kinds(s):
    return sorted(x.Surface.TypeId.split("Geom")[1] for x in s.Faces)


def try_bump(name, feats, at, h, r, more=1, **kw):
    """Sculpt a bump and a dent of the same size on the face at a point."""
    _, s0 = run(feats)
    f, lay = sculpt_many(feats, [face_near(s0, at)], bump(at, h, r), **kw)
    t = time.time()
    st, s1 = run(feats + [f])
    t = time.time() - t
    g, _ = sculpt_many(feats, [face_near(s0, at)], bump(at, -h / 2, r), **kw)
    st2, s2 = run(feats + [g])
    want = h * math.pi * r * r / 3
    ok = not st.errors and not st2.errors and s1.isValid() and s2.isValid()
    check("%s: a bump and a dent" % name, ok and s1.Volume - s0.Volume > 0.6 * want and s2.Volume < s0.Volume - 0.2 * want,
          (st.errors, st2.errors, s0.Volume, s1.Volume, s2.Volume, want))
    check("  the rest of the face stays the exact one", ok and set(kinds(s0)) <= set(kinds(s1)) and len(s1.Faces) == len(s0.Faces) + more, (kinds(s0), kinds(s1)))
    print("     %s, %.2f s, wrap %s" % (lay["patches"][0]["grid"], t, lay["patches"][0]["wrap"]))
    return f, s1


bf, s1 = try_bump("box", box, (50, 30, 20), 8, 12)
check("  its edges stay in one piece", len(s1.Edges) == 16, len(s1.Edges))
try_bump("box, next to its edge", box, (50, 4, 20), 5, 12)
rod = block([{"id": "o", "type": "circle", "c": [0, 0], "r": 20}], [0, 0, 0], 60)
cf, _ = try_bump("cylinder", rod, (-20, 0, 30), 6, 12)
cs, _ = try_bump("cylinder, across its seam", rod, (20, 0, 30), 6, 12)
st, s1 = run(rod + [cs, {"id": "S2", "type": "sketch", "plane": "Right", "entities": [{"id": "c", "type": "circle", "c": [0, 30], "r": 3}]},
                    {"id": "H", "type": "extrude", "op": "remove", "regions": [{"kind": "region", "sketch": "S2", "c": [0, 0, 30]}], "endType": "throughAll", "mergeAll": True}])
check("  a hole through that bump is a true cylinder", not st.errors and s1.isValid() and kinds(s1).count("Cylinder") >= 2, (st.errors, kinds(s1)))
thick = block([{"id": "o", "type": "circle", "c": [0, 0], "r": 30}], [0, 0, 0], 90)
_, r0 = run(thick)
st, r1 = run(thick + [refaced(cf, face_near(r0, (-30, 0, 45)))])
check("  a thicker, longer cylinder carries the bump along", not st.errors and r1.isValid() and abs(r1.BoundBox.XMin + 36) < 0.5, (st.errors, r1.BoundBox))


def ring(x, y, z, n):
    w = 4 * np.exp(-((z - 30) / 8) ** 2) * (abs(z - 30) < 25)
    return tuple(w * n[..., i] for i in range(3))


gf, lay = sculpt_many(rod, [face_near(run(rod)[1], (-20, 0, 30))], ring)
st, s1 = run(rod + [gf])
check("a swelling all around a cylinder", not st.errors and s1.isValid() and abs(s1.BoundBox.XMax - 24) < 0.1 and abs(s1.BoundBox.XMin + 24) < 0.1, (st.errors, s1.BoundBox))

drilled = rod + [{"id": "S2", "type": "sketch", "plane": "Right", "entities": [{"id": "c", "type": "circle", "c": [0, 30], "r": 5}]},
                 {"id": "H", "type": "extrude", "op": "remove", "regions": [{"kind": "region", "sketch": "S2", "c": [0, 0, 30]}], "endType": "throughAll", "mergeAll": True}]
_, s0 = run(drilled)
mouth = lambda s: sorted(tuple(np.round(tuple(e.CenterOfMass), 4)) for e in s.Edges if e.BoundBox.ZMin > 20 and e.BoundBox.ZMax < 40)
df2, _ = sculpt_many(drilled, [face_near(s0, (0, 20, 30))], bump((20, 0, 30), 5, 16))
st, s1 = run(drilled + [df2])
check("a stroke over a hole in a cylinder flows around it", not st.errors and s1.isValid() and s1.Volume > s0.Volume + 150, (st.errors, s0.Volume, s1.Volume))
check("  the hole's edge stays", all(min(sum((a - b) ** 2 for a, b in zip(m, q)) for q in [tuple(e.CenterOfMass) for e in s1.Edges]) < 1e-4 for m in mouth(s0) if m[0] > 0) or
      s1.common(Part.makeCylinder(4.9, 60, regen.V(-30, 0, 30), regen.V(1, 0, 0))).Volume < 1e-6)


def loft(kinds_, zs=(0, 25, 50)):
    out = []
    for i, (k, z) in enumerate(zip(kinds_, zs)):
        out.append({"id": "P%d" % i, "type": "plane", "planeType": "offset", "ref": {"kind": "plane", "name": "Top"}, "offset": z})
        ent = {"id": "c", "type": "circle", "c": [0, 0], "r": k} if k > 0 else {"id": "r", "type": "rect", "p1": [k, k], "p2": [-k, -k]}
        out.append({"id": "L%d" % i, "type": "sketch", "plane": {"kind": "plane", "datum": "P%d" % i, "name": "P%d" % i} if z else "Top", "entities": [ent]})
    out.append({"id": "E", "type": "loft", "op": "new", "profiles": [{"kind": "region", "sketch": "L%d" % i, "c": [0, 0, z]} for i, z in enumerate(zs)]})
    return out


def on_skin(feats, d, z):
    """Where a ray from the middle leaves the part."""
    _, s = run(feats)
    line = Part.makeLine(regen.V(0, 0, z), regen.V(d[0] * 200, d[1] * 200, z)).common(s)
    return max((tuple(v.Point) for v in line.Vertexes), key=lambda p: p[0] * d[0] + p[1] * d[1])


vase = loft([14, 24, 12])
lf, _ = try_bump("round loft", vase, on_skin(vase, (-1, 0), 25), 5, 12)
try_bump("round loft, across its seam", vase, on_skin(vase, (1, 0), 25), 5, 12)
wide = loft([14, 34, 12], (0, 30, 60))
_, w0 = run(wide)
st, w1 = run(wide + [refaced(lf, face_near(w0, on_skin(wide, (-1, 0), 30)))])
check("  a wider loft carries the bump along", not st.errors and w1.isValid() and on_skin(wide + [refaced(lf, face_near(w0, on_skin(wide, (-1, 0), 30)))], (-1, 0), 30)[0] < on_skin(wide, (-1, 0), 30)[0] - 4.5, st.errors)
tower = loft([-20, -12, -18])
try_bump("square loft", tower, on_skin(tower, (0, 1), 25), 5, 8)

bend = [{"id": "S", "type": "sketch", "plane": "Top", "entities": [{"id": "c", "type": "circle", "c": [0, 0], "r": 8}]},
        {"id": "Q", "type": "sketch", "plane": "Front", "entities": [{"id": "l", "type": "line", "a": [0, 0], "b": [0, 20]}, {"id": "a", "type": "arc", "c": [30, 20], "r": 30, "a0": math.pi / 2, "a1": math.pi}]},
        {"id": "E", "type": "sweep", "op": "new", "regions": [{"kind": "region", "sketch": "S", "c": [0, 0, 0]}],
         "path": [{"kind": "skline", "sketch": "Q", "entity": "l"}, {"kind": "skcurve", "sketch": "Q", "entity": "a"}]}]
st, b0 = run(bend)
print("     sweep:", st.errors, b0 and kinds(b0))
if b0:
    a45 = math.radians(135)
    try_bump("sweep around a bend", bend, (30 + 38 * math.cos(a45), 0, 20 + 38 * math.sin(a45)), 4, 7)
ball = [{"id": "S", "type": "sketch", "plane": "Front", "entities": [{"id": "l", "type": "line", "a": [0, -20], "b": [0, 20]}, {"id": "a", "type": "arc", "c": [0, 0], "r": 20, "a0": -math.pi / 2, "a1": math.pi / 2}]},
        {"id": "E", "type": "revolve", "op": "new", "regions": [{"kind": "region", "sketch": "S", "c": [8, 0, 0]}], "axis": {"kind": "skline", "sketch": "S", "entity": "l", "a": [0, -20], "b": [0, 20]}, "angle": 360, "revType": "full"}]
st, b0 = run(ball)
print("     ball:", st.errors, b0 and kinds(b0))
if b0:
    try_bump("ball", ball, (-20, 0, 0), 5, 10)

# ---- a stroke across the edge between two faces
corner = lambda x, y, z, n: bump((50, 0, 20), 6, 14, (0, -0.7071, 0.7071))(x, y, z, n)
two = [top((50, 30)), {"kind": "face", "part": "E.0", "c": [50, 0, 10], "n": [0, -1, 0]}]
ef, lay = sculpt_many(box, two, corner)
check("two faces of a box get the same cells along their edge", lay["patches"][0]["grid"][0] == lay["patches"][1]["grid"][0], [p["grid"] for p in lay["patches"]])
st, s1 = run(box + [ef])
check("across an edge that is locked: both sides rise, the edge stays", not st.errors and s1.isValid() and s1.Volume > 120200 and not lay["links"]
      and Part.Vertex(50, 0, 20).distToShape(Part.Compound(s1.Edges))[0] < 1e-6, (st.errors, s1.Volume, lay["links"]))
sf, lay = sculpt_many(box, two, corner, softEdges=True)
check("with edges that may move they are linked", len(lay["links"]) == 1, lay["links"])
t = time.time()
st, s1 = run(box + [sf])
print("     moved edge in %.2f s, %s" % (time.time() - t, kinds(s1)))
run(box + [dict(sf, live=True)])
last = builder._LAST[-1][2]
check("accepting reuses what the open dialog built", last.isSame(run(box + [dict(sf, name="accepted")])[1]))
check("across an edge that moves", not st.errors and s1.isValid() and s1.BoundBox.YMin < -3.9 and s1.BoundBox.ZMax > 23.9, (st.errors, s1.BoundBox))
check("  the rest of both faces stays flat", kinds(s1).count("Plane") == 6 and len(s1.Faces) == 8, kinds(s1))
st, r = run(block(rect(150, 60), [75, 30, 0]) + [refaced(sf, top((75, 30)), {"kind": "face", "part": "E.0", "c": [75, 0, 10], "n": [0, -1, 0]})])
check("  and follows a longer box", not st.errors and r.isValid() and r.BoundBox.YMin < -3.9, (st.errors, r.BoundBox))
rim = lambda x, y, z, n: bump((-20, 0, 60), 5, 12)(x, y, z, n)
both = [face_near(run(rod)[1], (-20, 0, 30)), {"kind": "face", "part": "E.0", "c": [0, 0, 60], "n": [0, 0, 1]}]
rf, lay = sculpt_many(rod, both, rim, softEdges=True)
st, s1 = run(rod + [rf])
check("a round rim stays put, both sides of it are sculpted", not st.errors and s1.isValid() and not lay["links"], (st.errors, lay["links"]))
_, t0 = run(tower)
sides = [face_near(t0, on_skin(tower, d, 25)) for d in ((0, 1), (1, 0))]
c0 = on_skin(tower, (0.7071, 0.7071), 25)
tw, lay = sculpt_many(tower, sides, bump(c0, 5, 9, (0.7071, 0.7071, 0)), softEdges=True)
st, s1 = run(tower + [tw])
check("the edge between two sides of a loft moves", not st.errors and s1.isValid() and len(lay["links"]) == 1 and s1.Volume > t0.Volume + 200, (st.errors, lay["links"], s1.Volume, t0.Volume))

# ---- faces found on an imported mesh (engine/meshfaces.py) can be sculpted too
import meshfaces
src = Part.makeBox(60, 40, 20).cut(Part.makeCylinder(6, 40, regen.V(15, 20, -5)))
pts, tri = src.tessellate(0.02)
found = meshfaces.convert(np.array([tuple(p) for p in pts]), np.array(tri))[0][0]
solid = found.Solids[0]
flat = max((x for x in solid.Faces if regen.is_planar(x) and regen.face_normal(x).z > 0.9), key=lambda x: x.Area)
p, = builder.lay_out([(flat, {})], {"cells": 48})
p.disp = np.where(p.lock[..., None], 0, np.stack(bump((42, 20, 20), 6, 10)(*np.moveaxis(p.base, 2, 0), p.frame[2]), -1) @ np.array([[0, 0, 0], [0, 0, 0], [0, 0, 1.0]]))
s1 = builder.sculpt(solid, [p])
builder.check(s1)
check("a flat face found on an imported mesh is sculpted, its hole stays a cylinder", s1.isValid() and s1.Volume > solid.Volume + 300 and "Cylinder" in kinds(s1), (solid.Volume, s1.Volume, kinds(s1)))

# ---- a free-form mesh (a figure, a scan) stays triangles on import: its triangles are sculpted (engine/trimesh.py)
trimesh = sys.modules[builder.__name__.rsplit(".", 1)[0] + ".trimesh"]
pts, tri = Part.makeSphere(20).tessellate(0.1)
P = np.array([tuple(p) for p in pts])
P *= (1 + 0.08 * np.sin(P[:, :1] / 4) * np.cos(P[:, 1:2] / 5) + 0.05 * np.sin(P[:, 2:] / 3))
blob = meshfaces.triangles(P, np.array(tri), False)[0].Solids[0]
blob = blob.cut(Part.makeCylinder(4, 60, regen.V(0, 0, -30))).cut(Part.makeBox(60, 60, 20, regen.V(-30, -30, -33))).Solids[0]


class Ctx:
    def __init__(self, shape):
        self.parts, self.tools, self.notes = {"p": shape}, {}, {}

    def resolve_face(self, ref):
        return min(self.parts[ref["part"]].Faces, key=lambda x: x.CenterOfMass.distanceToPoint(regen.V(*ref["c"])))

    def set_part_result(self, pid, shape):
        self.parts[pid] = shape


def mesh_feature(shape, move, **kw):
    small = [x for x in shape.Faces if regen.is_planar(x) and x.Area < 20]
    f = dict({"id": "O", "faces": [{"kind": "face", "part": "p", "c": list(x.CenterOfMass), "n": [0, 0, 1]} for x in (small[3], small[-3])], "cells": 48}, **kw)
    c = Ctx(shape)
    builder.f_organic(c, dict(f, patches=[], live={"have": []}))
    a, b = c.tools["#O"]["patches"]
    r = trimesh.Region(shape, 0, {}, f["cells"])
    r.disp = np.where(r.lock[:, None], 0, move(r.P))
    return dict(f, patches=[r.encode()]), a, b, r


push = lambda h: lambda P: np.clip(1 - ((P - [20, 0, 2]) ** 2).sum(1) / 100, 0, 1)[:, None] ** 2 * [h, 0, 0]
f, a, b, r = mesh_feature(blob, push(5))
check("a mesh's triangles come as one region, a stroke on a triangle next to the hole too", a.get("mesh") and b == {"same": 0, "part": "p"}, (a.get("mesh"), str(b)[:80]))
check("  its rim next to exact faces is locked", 20 < int(r.lock.sum()) < len(r.P) / 2, int(r.lock.sum()))
c = Ctx(blob)
builder.f_organic(c, f)
s1 = c.parts["p"]
check("  sculpted it is a solid, the hole and the flat foot stay exact", s1.isValid() and s1.Volume > blob.Volume + 100 and "Cylinder" in kinds(s1)
      and abs(max(x.Area for x in s1.Faces if regen.is_planar(x)) - max(x.Area for x in blob.Faces if regen.is_planar(x))) < 1e-6, (blob.Volume, s1.Volume))
cut = s1.cut(Part.makeCylinder(2, 60, regen.V(-30, 0, 2), regen.V(1, 0, 0)))
check("  and a hole goes through it", cut.isValid() and cut.Volume < s1.Volume - 200, (s1.Volume, cut.Volume))
big = blob.copy(); big.scale(1.25)
c = Ctx(big)
builder.f_organic(c, dict(f, faces=[dict(x, c=[v * 1.25 for v in x["c"]]) for x in f["faces"]]))
check("  the sculpt follows a resized mesh", abs((c.parts["p"].Volume - big.Volume) / (s1.Volume - blob.Volume) / 1.25 ** 3 - 1) < 0.05, (c.parts["p"].Volume - big.Volume, s1.Volume - blob.Volume))
for name, shape, feature, want in (("a dent through the other side", blob, mesh_feature(blob, push(-60))[0], "runs through itself"), ("an open surface", Part.makeCompound([Part.Shell(blob.Faces[:-5])]), f, "not a solid")):
    try:
        builder.f_organic(Ctx(shape), feature)
        got = "no message"
    except regen.FeatureError as e:
        got = str(e)
    check("  %s is refused" % name, want in got, got)

# ---- a part with small faults of its own, as imported files often have: they are not the sculpt's fault
tee = Part.makeCylinder(20, 80).fuse(Part.makeCylinder(15, 40, regen.V(0, 0, 40), regen.V(1, 0, 0)))
tee = tee.cut(Part.makeCylinder(17, 80)).cut(Part.makeCylinder(12, 40, regen.V(0, 0, 40), regen.V(1, 0, 0))).Solids[0]
tee.fixTolerance(2e-7)
try:
    tee.check(True)
    faulty = False
except Exception:
    faulty = True
pipe = max((x for x in tee.Faces if x.Surface.TypeId.endswith("Cylinder") and abs(x.Surface.Radius - 20) < 1e-6), key=lambda x: x.Area)


def push(h):
    p, = builder.lay_out([(pipe, {})], {"cells": 48})
    w = bump((-20, 0, 40), h, 10)(*np.moveaxis(p.base, 2, 0), p.frame[2])
    d = np.stack(w, -1)
    p.disp = np.where(p.lock[..., None], 0, np.stack([(d * k).sum(-1) for k in p.frame], -1))
    x = builder.sculpt(tee, [p])
    builder.check(x, tee, [p])
    return x


check("a part with faults of its own can be sculpted", tee.isValid() and faulty and push(3).Volume > tee.Volume + 200 and push(-2).Volume < tee.Volume - 100, faulty)
try:
    push(-5)
    check("  but not through its 3 mm wall", False)
except builder.FeatureError as e:
    check("  but not through its 3 mm wall", "another face" in str(e), e)

# ---- steep bumps on both sides of a locked edge run into each other. The general fuse would cut them up into a solid that
# passes for a valid one but that no hole goes through
tube = Part.makeCylinder(16, 20).fuse(Part.makeCylinder(18, 20, regen.V(0, 0, 20))).cut(Part.makeCylinder(14, 40)).Solids[0]
sides = [max((x for x in tube.Faces if x.Surface.TypeId.endswith("Cylinder") and abs(x.Surface.Radius - r) < 1e-6), key=lambda x: x.Area) for r in (16, 18)]


def lean(h):
    ps = builder.lay_out([(x, {}) for x in sides], {"cells": 48})
    for p, up in zip(ps, (1, -1)):
        d = np.stack(bump((0, -17, 20), h, 7)(*np.moveaxis(p.base, 2, 0), p.frame[2]), -1)
        d[..., 2] += up * 0.8 * np.linalg.norm(d, axis=-1)
        p.disp = np.where(p.lock[..., None], 0, np.stack([(d * k).sum(-1) for k in p.frame], -1))
    x = builder.sculpt(tube, ps)
    builder.check(x, tube, ps)
    return x


try:
    x = lean(6)
    drill = Part.makeCylinder(2, 40, regen.V(0, 0, 24), regen.V(0, -1, 0))
    got = "no error, a hole takes %.1f" % (x.Volume - x.cut(drill).Volume)
except builder.FeatureError as e:
    got = str(e)
check("sculpts that run into each other across an edge are refused", "another face" in got, got)

# ---- export
tmp = tempfile.mkdtemp()
_, h = run(box + [hill_f] + hole)
h.exportStep(os.path.join(tmp, "a.step"))
b = Part.Shape(); b.read(os.path.join(tmp, "a.step"))
check("STEP: comes back as the same smooth solid", b.isValid() and len(b.Faces) == 7 and abs(b.Volume - h.Volume) < 1e-4 * h.Volume, (len(b.Faces), b.Volume, h.Volume))
print("     STEP file %d KB" % (os.path.getsize(os.path.join(tmp, "a.step")) // 1024))
import MeshPart
for name, shape in (("a moved edge", run(box + [sf])[1]), ("a bump across a seam", run(rod + [cs])[1]), ("a hole through a sculpted box", h), ("a sculpt hanging over a round face", d)):
    m = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.05, AngularDeflection=0.2)       # as server.py write_shape
    check("STL of %s is watertight" % name, m.isSolid() and not m.hasNonManifolds(), m)
    print("     %d triangles" % m.CountFacets)
r = regen.regenerate(box + [hill_f] + hole)
i = np.array(r["parts"][0]["idx"]).reshape(-1, 3)
check("the 3D view gets a mesh of it", not r["errors"] and len(i) > 500, (len(i), r["errors"]))


fine, _ = sculpt(box, top((50, 30)), lambda x, y: (0 * x, 0 * x, 2 * np.sin(x / 4) * np.sin(y / 5)), cells=320)
t0 = time.time()
st, r = run(box + [fine])
check("a 320 cell sculpt makes a valid solid", r is not None and r.isValid() and not st.errors, st.errors)
face = max((f for f in r.Faces if f.Surface.TypeId.endswith("BSplineSurface")), key=lambda f: f.Area)
n_ = face.normalAt(*[(a + b) / 2 for a, b in zip(face.ParameterRange[::2], face.ParameterRange[1::2])])
X, N, T = netmesh.triangles(face, 0.05, tuple(n_))
area = np.linalg.norm(np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1).sum() / 2
check("its net gives the face's triangles", abs(area / face.Area - 1) < 2e-3, (area, face.Area))
m = X[T].mean(axis=1)
m = m[(m[:, 0] > 2) & (m[:, 0] < 98) & (m[:, 1] > 2) & (m[:, 1] < 58)]         # the rim holds still, so there the shape is another
gap = np.abs(m[:, 2] - 20 - 2 * np.sin(m[:, 0] / 4) * np.sin(m[:, 1] / 5)).max()
check("  close to the shape that was sculpted", gap < 0.02, gap)
W = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
check("  facing out, with normals that agree", (W[:, 2] > 0).all() and ((W * N[T[:, 0]]).sum(1) > 0).all())
st, h = run(box + [fine, {"id": "S2", "type": "sketch", "plane": "Top", "entities": [{"id": "c", "type": "circle", "c": [50, 30], "r": 8}]},
                  {"id": "H", "type": "extrude", "op": "remove", "regions": [{"kind": "region", "sketch": "S2", "c": [50, 30, 0]}], "endType": "throughAll"}])
cut = [f for f in h.Faces if f.Surface.TypeId.endswith("BSplineSurface") and f.Area > 1000]
check("a face with a hole in it is left to the kernel's mesher", not st.errors and cut and all(netmesh.triangles(f, 0.05, (0, 0, 1)) is None for f in cut), st.errors)

print("\n%d failed" % len(FAIL) if FAIL else "\nall passed")
sys.exit(1 if FAIL else 0)
