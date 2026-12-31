"""3D curves, guided lofts, twisting sweeps, patterns, move face, threads and wrap on the real kernel (no server needed).
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/advanced_shapes_engine.py [name filter]"""
import math, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401  (sets up the module paths Part lives on)
import Part
import regen
from regen import Studio

ONLY = sys.argv[1] if len(sys.argv) > 1 else ""
fails, V, pi = [], FreeCAD.Vector, math.pi


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""))
    if not cond:
        fails.append(name)


def near(name, got, want, tol=1e-3):
    check(name, got is not None and abs(got - want) <= tol * max(1.0, abs(want)), "%s (want %.4f)" % (got if got is None else "%.4f" % got, want))


def build(*feats):
    return Studio(list(feats)).run()


def vol(st, pid="E1.0"):
    s = dict.get(st.parts, pid)
    if st.errors:
        print("     errors:", st.errors)
    return s.Volume if s is not None and s.isValid() else None


def error(name, st, fid, text):
    check(name, text in st.errors.get(fid, ""), st.errors.get(fid, "no error"))


def sk(i, plane, *ents):
    return {"id": i, "type": "sketch", "plane": plane, "entities": list(ents)}


circ = lambda i, x, y, r: {"id": i, "type": "circle", "c": [x, y], "r": r}
rect = lambda i, a, b, c, d: {"id": i, "type": "rect", "p1": [a, b], "p2": [c, d]}
line = lambda i, a, b: {"id": i, "type": "line", "a": a, "b": b}
arc3 = lambda i, c, r, a0, a1: {"id": i, "type": "arc", "c": c, "r": r, "a0": a0, "a1": a1}
spl = lambda i, *p: {"id": i, "type": "spline", "pts": [list(q) for q in p]}
pt = lambda i, x, y: {"id": i, "type": "point", "p": [x, y]}
R = lambda s, c, a=None: dict({"kind": "region", "sketch": s, "c": c}, **({"a": a} if a else {}))
C = lambda s, e: {"kind": "skcurve", "sketch": s, "entity": e}
F = lambda p, c, n=None: dict({"kind": "face", "part": p, "c": c}, **({"n": n} if n else {}))
E = lambda p, c: {"kind": "edge", "part": p, "c": c}
P = lambda *ids: [{"kind": "part", "part": i} for i in ids]
FT = lambda *ids: [{"kind": "feature", "id": i} for i in ids]
AX = lambda *d: {"kind": "axis", "o": [0, 0, 0], "d": list(d)}
off = lambda i, d, ref="Top": {"id": i, "type": "plane", "planeType": "offset", "ref": ref, "offset": d}
D = lambda i: {"kind": "datum", "id": i}


def ext(i, s, c, depth, op="new", a=None, **k):
    return dict({"id": i, "type": "extrude", "regions": [R(s, c, a)], "depth": depth, "op": op}, **k)


def box(w=20, d=20, h=20):
    return [sk("S1", "Top", rect("r", 0, 0, w, d)), ext("E1", "S1", [w / 2, d / 2, 0], h)]


def mesh_volume(s):
    P, T = s.tessellate(0.01)
    return sum(P[a].dot(P[b].cross(P[c])) for a, b, c in T) / 6


groups = []
group = lambda fn: groups.append(fn) or fn


@group
def curves():
    xyz = lambda *p: {"kind": "xyz", "p": list(p)}
    st = build({"id": "C1", "type": "curvePoints", "points": [xyz(0, 0, 0), xyz(10, 0, 10), xyz(20, 10, 10)]})
    c = st.sketches["C1"]["curves"]["c0"]
    check("curve goes through its points", not st.errors and all(c.distToShape(Part.Vertex(V(*p)))[0] < 1e-6 for p in ((0, 0, 0), (10, 0, 10), (20, 10, 10))))
    st = build({"id": "C1", "type": "curvePoints", "points": [xyz(0, 0, 0), xyz(10, 0, 10)], "startDir": AX(0, 0, 1), "endDir": AX(1, 0, 0)})
    c = st.sketches["C1"]["curves"]["c0"]
    check("set end directions", (c.tangentAt(c.FirstParameter) - V(0, 0, 1)).Length < 1e-6 and (c.tangentAt(c.LastParameter) - V(1, 0, 0)).Length < 1e-6)
    st = build({"id": "C1", "type": "curvePoints", "closed": True, "points": [xyz(10, 0, 0), xyz(0, 10, 3), xyz(-10, 0, 0), xyz(0, -10, 3)]})
    check("closed curve", st.sketches["C1"]["curves"]["c0"].isClosed())
    b = box()
    st = build(*b, {"id": "C1", "type": "curvePoints", "curveKind": "straight", "points": [
        {"kind": "vertex", "part": "E1.0", "p": [0, 0, 20]}, {"kind": "vertex", "part": "E1.0", "p": [20, 0, 20]}, xyz(20, 0, 40)]})
    near("polyline from vertices", st.sketches["C1"]["curves"]["c0"].Length, 40)
    # a straight line projected onto a cylinder is half an ellipse arc seen from the side; from above a circle arc
    rod = [sk("S1", "Top", circ("c", 0, 0, 10)), ext("E1", "S1", [0, 0, 0], 30)]
    st = build(*rod, sk("S2", "Front", line("l", [-5, 5], [5, 15])),
               {"id": "C1", "type": "projectCurve", "curves": [dict(C("S2", "l"), kind="skline")], "faces": [F("E1.0", [0, 0, 15])]})
    check("project onto a cylinder: one side", len(st.sketches["C1"]["curves"]) == 1, st.errors or len(st.sketches["C1"]["curves"]))
    c = st.sketches["C1"]["curves"]["c0"]
    check("projected curve is on the face", all(abs(math.hypot(p.x, p.y) - 10) < 1e-5 and abs(p.z - p.x - 10) < 1e-4 for p in c.discretize(12)))
    st = build(sk("S1", "Front", arc3("a", [0, 0], 10, 0, pi / 2)), sk("S2", "Top", line("l", [0, 0], [10, 10])),
               {"id": "C1", "type": "projectCurve", "mode": "sketches", "curves": [C("S1", "a")], "curves2": [C("S2", "l")]})
    c = st.sketches["C1"]["curves"]["c0"]
    check("curve from two views", all(abs(p.x - p.y) < 1e-5 and abs(math.hypot(p.x, p.z) - 10) < 1e-5 for p in c.discretize(9)))
    st = build(*rod, sk("S2", "Right", circ("c", 0, 15, 5)), ext("E2", "S2", [0, 0, 15], 40, endType="symmetric"),
               {"id": "C1", "type": "intersectCurve", "a": F("E1.0", [0, 0, 15]), "b": F("E2.0", [0, 0, 15])})
    check("two cylinders cross in two loops", len(st.sketches["C1"]["curves"]) == 2 and all(e.isClosed() for e in st.sketches["C1"]["curves"].values()), st.errors)
    st = build(*rod, off("P1", 12), {"id": "C1", "type": "intersectCurve", "a": {"kind": "part", "part": "E1.0"}, "b": D("P1")})
    near("plane across a part", st.sketches["C1"]["curves"]["c0"].Length, 20 * pi)
    # curves are sweep paths, and come out for drawing
    r = regen.regenerate([{"id": "C1", "type": "curvePoints", "points": [xyz(0, 0, 0), xyz(0, 0, 20), xyz(0, 15, 35)], "startDir": AX(0, 0, 1)}, sk("S2", "Top", circ("c", 0, 0, 2)),
                          {"id": "W1", "type": "sweep", "regions": [R("S2", [0, 0, 0])], "path": [C("C1", "c0")], "op": "new"}])
    L = r["sketches"][0]["curves"][0]["len"]
    check("sweep along a 3D curve", not r["errors"] and abs(r["parts"][0]["volume"] - 4 * pi * L) < 0.01 * 4 * pi * L, r["errors"])


@group
def lofts():
    two = [sk("S1", "Top", circ("c", 0, 0, 10)), off("P1", 30), sk("S2", D("P1"), circ("c", 0, 0, 10))]
    prof = [R("S1", [0, 0, 0]), R("S2", [0, 0, 30])]
    g = sk("G", "Front", arc3("a", [-5, 15], 5 ** .5 * 15 / 5 ** .5 * math.sqrt(2), -pi / 4, pi / 4), arc3("b", [5, 15], 15 * math.sqrt(2), 3 * pi / 4, 5 * pi / 4))
    st = build(*two, g, {"id": "E1", "type": "loft", "profiles": prof, "guides": [C("G", "a"), C("G", "b")], "op": "new"})
    s = st.parts.get("E1.0")
    check("guided loft builds", s is not None and s.isValid(), st.errors)
    bb = s.optimalBoundingBox(False)
    near("guided loft follows its guides", bb.XMax, -5 + 15 * math.sqrt(2), 1e-4)
    near("guided loft keeps the other direction", bb.YMax, 10, 1e-4)
    st = build(*two, sk("G", "Front", line("a", [11, 0], [11, 30])), {"id": "E1", "type": "loft", "profiles": prof, "guides": [C("G", "a")], "op": "new"})
    error("a guide that misses says so", st, "E1", "misses profile 1 by 1 mm")
    n = {"id": "E1", "type": "loft", "profiles": prof, "startCondition": "normal", "endCondition": "normal", "op": "new"}
    near("normal ends on equal circles make a cylinder", vol(build(*two, n)), 3000 * pi, 1e-5)
    # tangent to a tapered block: the loft carries its slope on
    blk = [sk("S1", "Top", rect("r", -10, -10, 10, 10)), off("P1", 10), sk("S2", D("P1"), rect("r", -8, -8, 8, 8)),
           {"id": "E1", "type": "loft", "profiles": [R("S1", [0, 0, 0]), R("S2", [0, 0, 10])], "op": "new"}, off("P2", 40), sk("S3", D("P2"), rect("r", -8, -8, 8, 8))]
    lo = {"id": "L1", "type": "loft", "profiles": [F("E1.0", [0, 0, 10], [0, 0, 1]), R("S3", [0, 0, 40])], "startCondition": "tangent", "op": "new"}
    st = build(*blk, lo)
    s = st.parts.get("L1.0")
    check("tangent loft builds", s is not None and s.isValid() and not st.errors, st.errors)
    side = max(s.Faces, key=lambda f: f.CenterOfMass.x)
    m = side.normalAt(*side.Surface.parameter(V(8, 0, 10)))
    check("tangent loft has no crease", m.getAngle(V(10, 0, 2)) < 1e-3, math.degrees(m.getAngle(V(10, 0, 2))))
    st = build(*blk, dict(lo, op="add"))
    check("tangent loft joins its block", not st.errors and len(st.part_order) == 1 and len(st.parts["E1.0"].Solids) == 1, st.errors)


@group
def sweeps():
    s = [sk("S1", "Top", rect("r", -5, -5, 5, 5), rect("h", -2, -2, 2, 2)), sk("S2", "Front", line("l", [0, 0], [0, 50]))]
    w = {"id": "E1", "type": "sweep", "regions": [R("S1", [0, 0, 0], 84)], "path": [C("S2", "l")], "op": "new"}
    near("twist keeps the volume", vol(build(*s, dict(w, twist=270))), 84 * 50, 1e-4)
    st = build(*s, dict(w, twist=45))
    near("twisted end is turned", max(v.Point.x for v in st.parts["E1.0"].Vertexes if v.Point.z > 49), 5 * math.sqrt(2), 1e-6)
    near("scale along the path", vol(build(*s, dict(w, scale=0.5))), 84 * 50 * 1.75 / 3, 1e-4)
    st = build(s[0], sk("S2", "Front", line("l", [0, 0], [0, 50]), line("m", [0, 50], [30, 50])), dict(w, twist=90, path=[C("S2", "l"), C("S2", "m")]))
    error("twist refuses a corner", st, "E1", "sharp corner")
    near("plain sweep unchanged", vol(build(*s, w)), 84 * 50, 1e-6)


HOLE = [sk("S2", "Top", circ("c", 5, 5, 2)), ext("H1", "S2", [5, 5, 0], 10, "remove")]


@group
def patterns():
    b = box(60, 40, 10)
    h = pi * 4 * 10
    lin = {"id": "L1", "type": "linearPattern", "what": "feature", "features": FT("H1"), "direction": AX(1, 0, 0), "distance": 10, "count": 6}
    near("pattern a hole", vol(build(*b, *HOLE, lin)), 24000 - 6 * h, 1e-6)
    grid = dict(lin, second=True, direction2=AX(0, 1, 0), distance2=10, count2=4)
    near("pattern a hole in a grid", vol(build(*b, *HOLE, grid)), 24000 - 24 * h, 1e-6)
    near("skip instances", vol(build(*b, *HOLE, dict(grid, skip="3, 5-7"))), 24000 - 20 * h, 1e-6)
    error("bad skip text", build(*b, *HOLE, dict(grid, skip="a")), "L1", "Skip")
    near("pattern of a pattern", vol(build(*b, *HOLE, dict(lin, count=3), dict(lin, id="L2", features=FT("H1", "L1"), direction=AX(0, 1, 0), count=3))), 24000 - 9 * h, 1e-6)
    boss = [sk("S3", "Top", circ("c", 5, 35, 3)), ext("B1", "S3", [5, 35, 0], 15, "add")]
    near("pattern a boss", vol(build(*b, *boss, dict(lin, features=FT("B1")))), 24000 + 6 * 9 * pi * 5, 1e-6)
    st = build(*b, {"id": "FI", "type": "fillet", "edges": [E("E1.0", [30, 0, 10])], "radius": 1}, dict(lin, features=FT("FI")))
    error("a fillet can't be patterned", st, "L1", "can't be repeated by itself")
    st = build(*b, *HOLE, {"id": "M1", "type": "mirror", "mirrorType": "feature", "features": FT("H1"), "plane": D("P1")})
    error("missing mirror plane", st, "M1", "Missing reference")
    near("mirror a hole", vol(build(*b, *HOLE, off("P1", 30, "Right"), {"id": "M1", "type": "mirror", "mirrorType": "feature", "features": FT("H1"), "plane": D("P1")})), 24000 - 2 * h, 1e-6)
    near("circular pattern of a hole", vol(build(sk("S1", "Top", circ("c", 0, 0, 20)), ext("E1", "S1", [0, 0, 0], 10), sk("S2", "Top", circ("c", 12, 0, 2)),
         ext("H1", "S2", [12, 0, 0], 10, "remove"), {"id": "C1", "type": "circularPattern", "what": "feature", "features": FT("H1"), "axis": AX(0, 0, 1), "count": 8})), 4000 * pi - 8 * h, 1e-6)
    # whole parts: ids stay put when an instance is skipped
    peg = [sk("S1", "Top", circ("c", 0, 0, 2)), ext("E1", "S1", [0, 0, 0], 5)]
    pl = {"id": "L1", "type": "linearPattern", "parts": P("E1.0"), "direction": AX(1, 0, 0), "distance": 10, "count": 4}
    st = build(*peg, dict(pl, skip="3"))
    check("skipping keeps part ids", list(st.part_order) == ["E1.0", "L1.0", "L1.200"], list(st.part_order))
    check("same ids without skipping", list(build(*peg, pl).part_order) == ["E1.0", "L1.0", "L1.100", "L1.200"])
    # along a curve
    path = sk("S3", "Top", arc3("a", [0, 30], 30, -pi / 2, 0))
    cp = {"id": "L1", "type": "curvePattern", "parts": P("E1.0"), "path": [C("S3", "a")], "count": 4, "spacing": "equal", "orient": "follow"}
    st = build(*peg, path, cp)
    ends = [st.parts[p].CenterOfMass for p in st.part_order]
    check("along a curve: last at the end", len(ends) == 4 and (ends[-1] - V(30, 30, 2.5)).Length < 1e-6, st.errors or ends)
    bar = [sk("S1", "Top", rect("r", -1, -4, 1, 4)), ext("E1", "S1", [0, 0, 0], 5)]
    st = build(*bar, path, cp)
    bb = st.parts["L1.200"].BoundBox
    check("turns with the curve", bb.XLength > 7.9 and bb.YLength < 2.1, (bb.XLength, bb.YLength))
    bb = build(*bar, path, dict(cp, orient="keep")).parts["L1.200"].BoundBox
    check("or keeps its direction", bb.XLength < 2.1, bb.XLength)
    error("too long for the curve", build(*peg, path, dict(cp, spacing="distance", distance=20)), "L1", "need 60 mm of curve")
    # on sketch points, and filling an area
    pts = sk("S4", "Top", pt("a", 5, 5), pt("b", 25, 8), pt("c", 40, 30))
    sp = {"id": "L1", "type": "sketchPattern", "what": "feature", "features": FT("H1"), "sketch": {"kind": "sketch", "sketch": "S4"}}
    near("on sketch points", vol(build(*b, *HOLE, pts, sp)), 24000 - 3 * h, 1e-6)
    fp = {"id": "L1", "type": "fillPattern", "what": "feature", "features": FT("H1"), "area": F("E1.0", [30, 20, 10], [0, 0, 1]), "distance": 10, "layout": "square", "margin": 1}
    near("fill a face, square", vol(build(*b, *HOLE, fp)), 24000 - 24 * h, 1e-6)
    st = build(*b, *HOLE, dict(fp, layout="hex", distance=6))
    n = (24000 - vol(st)) / h
    check("fill a face, staggered", abs(n - round(n)) < 1e-4 and 50 < n < 70, n)
    st = build(*b, *HOLE, dict(fp, layout="hex", distance=6, margin=2.5))      # wider than the gap between two holes
    cyl = [g.Surface.Center for g in st.parts["E1.0"].Faces if g.Surface.TypeId == "Part::GeomCylinder"]
    at = sorted(math.hypot(q.x - 5, q.y - 5) for q in cyl)
    check("no gap around the original", abs(at[1] - 6) < 1e-6, at[:3])
    # the cache replays patterns of features the same way
    a = build(*b, *HOLE, grid)
    c = build(*b, sk("S2", "Top", circ("c", 5, 5, 2.5)), HOLE[1], grid)
    near("editing the hole updates the pattern", vol(c), 24000 - 24 * pi * 6.25 * 10, 1e-6)
    near("and going back", vol(build(*b, *HOLE, grid)), vol(a), 1e-9)


@group
def faces():
    b = box(20, 20, 10)
    mv = {"id": "M1", "type": "moveFace", "moveType": "offset", "distance": 5}
    top = F("E1.0", [10, 10, 10], [0, 0, 1])
    near("pull a face", vol(build(*b, dict(mv, faces=[top]))), 6000)
    near("push a face", vol(build(*b, dict(mv, faces=[top], flip=True))), 2000)
    error("push it right through", build(*b, dict(mv, faces=[top], flip=True, distance=15)), "M1", "Nothing would be left")
    hole = [sk("S2", "Top", circ("c", 10, 10, 4)), ext("H1", "S2", [10, 10, 0], 10, "remove")]
    wall = F("E1.0", [10, 10, 5])
    near("offset a hole's wall makes it smaller", vol(build(*b, *hole, dict(mv, faces=[wall], distance=1))), 4000 - 90 * pi)
    near("or bigger", vol(build(*b, *hole, dict(mv, faces=[wall], distance=1, flip=True))), 4000 - 250 * pi)
    near("pull a face with a hole in it", vol(build(*b, *hole, dict(mv, faces=[F("E1.0", [10, 10, 10], [0, 0, 1])]))), 6000 - 240 * pi)
    st = build(*b, *hole, dict(mv, moveType="translate", direction=AX(1, 0, 0), distance=3, faces=[wall]))
    near("move a hole", vol(st), 4000 - 160 * pi)
    near("the hole is where it should be", next(f.Surface.Center.x for f in st.parts["E1.0"].Faces if f.Surface.TypeId == "Part::GeomCylinder"), 13)
    # tapered sides carry on at their own slope
    fr = [sk("S1", "Top", rect("r", -10, -10, 10, 10)), off("P1", 10), sk("S2", D("P1"), rect("r", -8, -8, 8, 8)),
          {"id": "E1", "type": "loft", "profiles": [R("S1", [0, 0, 0]), R("S2", [0, 0, 10])], "op": "new"}]
    st = build(*fr, dict(mv, faces=[F("E1.0", [0, 0, 10], [0, 0, 1])], distance=10))
    near("tapered sides keep their slope", vol(st), 20 / 3 * (400 + 144 + 240))
    # an L with a concave corner
    ell = [sk("S1", "Top", *[line("l%d" % i, a, c) for i, (a, c) in enumerate(zip([[0, 0], [20, 0], [20, 5], [5, 5], [5, 20], [0, 20]], [[20, 0], [20, 5], [5, 5], [5, 20], [0, 20], [0, 0]]))]),
           ext("E1", "S1", [7, 7, 0], 10)]
    near("concave outline", vol(build(*ell, dict(mv, faces=[F("E1.0", [6, 6, 10], [0, 0, 1])]))), 175 * 15)
    st = build(*b, {"id": "FI", "type": "fillet", "edges": [E("E1.0", [10, 0, 10])], "radius": 2}, dict(mv, faces=[top]))
    error("a filleted face explains itself", st, "M1", "blends smoothly")


@group
def flat_loft_sides():
    """The sides of a loft between squares are flat, but the kernel stores them as B-splines."""
    fr = [sk("S1", "Top", rect("r", -10, -10, 10, 10)), off("P1", 10), sk("S2", D("P1"), rect("r", -8, -8, 8, 8)),
          {"id": "E1", "type": "loft", "profiles": [R("S1", [0, 0, 0]), R("S2", [0, 0, 10])], "op": "new"}]
    L = math.hypot(2, 10)
    n = [10 / L, 0, 2 / L]
    side = F("E1.0", [9.02, 0, 4.9], n)
    r = regen.regenerate(fr)
    faces = r["parts"][0]["faces"]
    check("all six faces are flat", len(faces) == 6 and all(f["planar"] for f in faces), [f["planar"] for f in faces])
    area, v0 = 18 * L, 10 / 3 * (400 + 256 + 320)
    near("extrude a side", vol(build(*fr, ext("E2", "S1", [0, 0, 0], 5, regions=[side])), "E2.0"), area * 5)
    st = build(*fr, sk("S3", side, circ("c", 0, 0, 2)))
    o, x, y, z = st.sketches["S3"]["frame"] if "S3" in st.sketches else (V(), V(), V(), V())
    check("sketch on a side", not st.errors and (z - V(*n)).Length < 1e-6 and abs((V(10, 0, 0) - o).dot(z)) < 1e-6, (st.errors, o, z))
    c = o + x * 0
    st = build(*fr, sk("S3", side, circ("c", 0, 0, 2)), ext("E2", "S3", [c.x, c.y, c.z], 3, "add"))
    check("boss on a side", not st.errors and vol(st) > v0 + 1, (st.errors, vol(st)))
    st = build(*fr, {"id": "M1", "type": "mirror", "parts": P("E1.0"), "plane": side, "op": "new"})
    check("mirror about a side", not st.errors and len(st.part_order) == 2 and abs(st.parts[st.part_order[1]].Volume - v0) < 1e-3, st.errors)
    near("push a side", vol(build(*fr, {"id": "M1", "type": "moveFace", "moveType": "offset", "faces": [side], "distance": 0.001})), v0 + area * 0.001, 1e-6)
    # a dome with a flat outline and a face bent by 0.01 mm are not flat
    for h in (8, 0.04, 0):
        s = Part.BSplineSurface()
        s.buildFromPolesMultsKnots([[V(i * 10, j * 10, h if i == j == 1 else 0) for j in range(3)] for i in range(3)], [3, 3], [3, 3], [0, 1], [0, 1], False, False, 2, 2)
        check("free-form face raised by %g" % (h / 4), regen.is_planar(s.toShape().Faces[0]) == (h == 0))
    import featlang
    check("the same in Groma Script", all(featlang._is_planar(f) for f in build(*fr).parts["E1.0"].Faces))
    st = build(sk("S1", "Top", circ("c", 0, 0, 10)), off("P1", 10), sk("S2", D("P1"), circ("c", 0, 0, 8)), dict(fr[3]))
    check("a round loft's side is not flat", sorted(regen.is_planar(f) for f in st.parts["E1.0"].Faces)[0] is False)


@group
def threads():
    t = {"id": "T1", "type": "thread", "size": "auto"}
    rod = [sk("S1", "Top", circ("c", 0, 0, 4)), ext("E1", "S1", [0, 0, 0], 15)]
    st = build(*rod, dict(t, face=F("E1.0", [0, 0, 7.5])))
    v, right = vol(st), st.parts["E1.0"]
    # removed: the groove's cross section times its helix length (the centroid's path)
    P0, h = 1.25, 0.6134 * 1.25
    w0, w1 = .875 * P0, .875 * P0 - 2 * h * math.tan(pi / 6)
    A = (w0 + w1) / 2 * h
    rc = 4 - h * (w0 + 2 * w1) / (3 * (w0 + w1))
    near("M8 rod", 240 * pi - (v or 0), A * 2 * pi * rc * 15 / P0, 0.01)
    check("says which thread", "M8" in st.notes.get("T1", ""), st.notes)
    bolt = [sk("S1", "Top", circ("c", 0, 0, 8)), ext("E1", "S1", [0, 0, 0], 5), sk("S2", "Top", circ("c", 0, 0, 3)), ext("E2", "S2", [0, 0, 0], 20, "add")]
    st = build(*bolt, dict(t, face=F("E1.0", [0, 0, 12.5]), extent="length", length=8))
    s = st.parts["E1.0"]
    check("bolt: head and shank end untouched", not st.errors and all(s.isInside(V(2.95 * math.cos(a), 2.95 * math.sin(a), z), 1e-6, True) for z in (5.1, 8, 11.5) for a in range(6)), st.errors)
    check("bolt: thread at the tip", not all(s.isInside(V(2.8 * math.cos(a), 2.8 * math.sin(a), z), 1e-6, True) for z in (14, 17, 19.9) for a in range(6)))
    nut = [sk("S1", "Top", rect("r", -8, -8, 8, 8)), ext("E1", "S1", [0, 0, 0], 8), sk("S2", "Top", circ("c", 0, 0, 3.2)), ext("H1", "S2", [0, 0, 0], 8, "remove")]
    st = build(*nut, dict(t, face=F("E1.0", [0, 0, 4]), size="M8"))
    s = st.parts["E1.0"]
    check("M8 nut bores its hole to size", not st.errors and s.isValid() and 1.5 * 100 < 2048 - vol(st) < pi * 16 * 8, (st.errors, vol(st)))
    error("hole too wide for the thread", build(*nut, dict(t, face=F("E1.0", [0, 0, 4]), size="M6")), "T1", "needs a hole of")
    # a nut and bolt made with clearance do not touch
    a = build(*rod, dict(t, face=F("E1.0", [0, 0, 7.5]), clearance=0.15)).parts["E1.0"]
    c = build(*nut, dict(t, face=F("E1.0", [0, 0, 4]), size="M8", clearance=0.15)).parts["E1.0"]
    both = min((a.common(c.translated(V(0, 0, z * P0 / 4))).Volume for z in range(4)))
    check("a printed pair fits together", both < 1e-3, both)
    # compared as meshes: the kernel's volume integral over helical faces is only good to about 0.5 % and varies by computer
    left = build(*rod, dict(t, face=F("E1.0", [0, 0, 7.5]), leftHanded=True)).parts["E1.0"]
    near("left-handed", mesh_volume(left), mesh_volume(right), 1e-5)
    edge = lambda s: [s.isInside(V(3.8 * math.cos(a), 3.8 * math.sin(a), 7.8), 1e-6, True) for a in (0.3, 1.3, 2.3, 3.3, 4.3, 5.3)]
    check("left-handed turns the other way", edge(left) != edge(right), (edge(left), edge(right)))


@group
def wraps():
    rod = [sk("S1", "Top", circ("c", 0, 0, 10)), ext("E1", "S1", [0, 0, 0], 30), off("P1", 12, "Right")]
    s2 = sk("S2", D("P1"), circ("c", 0, 15, 4), rect("q", -1, 14, 1, 16))
    w = {"id": "W1", "type": "wrap", "regions": [R("S2", [12, 0, 15], 16 * pi - 4)], "face": F("E1.0", [0, 0, 15]), "depth": 1.5, "op": "add"}
    A = 16 * pi - 4
    near("raise on a cylinder", vol(build(*rod, s2, w)), 3000 * pi + A * (11.5 ** 2 - 100) / 20, 1e-5)
    near("engrave in a cylinder", vol(build(*rod, s2, dict(w, op="remove"))), 3000 * pi - A * (100 - 8.5 ** 2) / 20, 1e-5)
    st = build(*rod, s2, w)
    bb = st.parts["E1.0"].optimalBoundingBox(False)
    check("on the side of the sketch", abs(bb.XMax - 11.5) < 1e-3 and abs(bb.XMin + 10) < 1e-3, (bb.XMin, bb.XMax))
    wide = sk("S2", D("P1"), rect("q", -25, 12, 25, 18))
    near("wraps most of the way round", vol(build(*rod, wide, dict(w, regions=[R("S2", [12, 0, 15])]))), 3000 * pi + 300 * (11.5 ** 2 - 100) / 20, 1e-5)
    error("too wide", build(*rod, sk("S2", D("P1"), rect("q", -40, 12, 40, 18)), dict(w, regions=[R("S2", [12, 0, 15])])), "W1", "all the way round")
    st = build(*rod, s2, dict(w, style="project"))
    check("project onto a cylinder", not st.errors and 60 < vol(st) - 3000 * pi < 90, (st.errors, vol(st) and vol(st) - 3000 * pi))
    pipe = [sk("S1", "Top", circ("c", 0, 0, 13), circ("d", 0, 0, 10)), ext("E1", "S1", [0, 0, 0], 30, a=69 * pi), off("P1", 5, "Right")]
    st = build(*pipe, s2, dict(w, face=F("E1.0", [0, 0, 15.0001]), regions=[R("S2", [5, 0, 15], A)]))
    check("on a round wall", not st.errors and vol(st) > 2070 * pi, st.errors)
    cone = [sk("S1", "Top", circ("c", 0, 0, 12)), off("P0", 30), sk("S3", D("P0"), circ("c", 0, 0, 6)),
            {"id": "E1", "type": "loft", "profiles": [R("S1", [0, 0, 0]), R("S3", [0, 0, 30])], "op": "new"}]
    co = [sk("S1", "Front", *[line("l%d" % i, a, c) for i, (a, c) in enumerate(zip([[0, 0], [12, 0], [6, 30], [0, 30]], [[12, 0], [6, 30], [0, 30], [0, 0]]))]),
          {"id": "E1", "type": "revolve", "regions": [R("S1", [5, 0, 13])], "axis": {"kind": "skline", "sketch": "S1", "entity": "l3", "a": [0, 30], "b": [0, 0]}, "angle": 360, "op": "new"}]
    del cone
    v0 = 30 * pi / 3 * (144 + 36 + 72)
    st = build(*co, off("P1", 14, "Right"), s2, dict(w, regions=[R("S2", [14, 0, 15], A)]))
    got = (vol(st) or 0) - v0
    check("raise on a cone", not st.errors and A * 1.5 < got < A * 1.5 * 1.15, (st.errors, got, A * 1.5))
    near("raise on a flat face", vol(build(*box(20, 20, 10), sk("S2", "Top", circ("c", 10, 10, 4)), dict(w, regions=[R("S2", [10, 10, 0])], face=F("E1.0", [10, 10, 10], [0, 0, 1])))), 4000 + 24 * pi, 1e-5)


for g in groups:
    if ONLY and ONLY not in g.__name__:
        continue
    print("==", g.__name__)
    t0 = time.time()
    try:
        g()
    except Exception as e:
        import traceback
        traceback.print_exc()
        fails.append("%s stopped: %r" % (g.__name__, e))
    print("   %.1f s" % (time.time() - t0))
print("\nall passed" if not fails else "\nFAILED: " + ", ".join(fails))
sys.exit(1 if fails else 0)
