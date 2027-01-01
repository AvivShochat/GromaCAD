"""Meshes come in with their flat and round faces found again, on the real kernel (no server needed).
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/mesh_faces_engine.py [name filter]"""
import math, os, shutil, struct, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD
import Part
import numpy as np
import meshfaces
import regen

ONLY = sys.argv[1] if len(sys.argv) > 1 else ""
fails, V = [], FreeCAD.Vector
regen.DOC_DIR = tempfile.mkdtemp(prefix="groma_mesh_test_")
os.makedirs(os.path.join(regen.DOC_DIR, "_files"))


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""))
    if not cond:
        fails.append(name)


def near(name, got, want, tol=1e-4):
    check(name, abs(got - want) <= tol * max(1.0, abs(want)), "%.4f (want %.4f)" % (got, want))


def mesh_of(shape, fine=0.05, digits=None, scale=1.0):
    """Triangles as an STL holds them: 32-bit numbers, or rounded text."""
    P, T = shape.tessellate(fine)
    P = np.array([tuple(p) for p in P]) * scale
    P = np.round(P, digits) if digits is not None else P.astype("<f4").astype(float)
    P, at = np.unique(P, axis=0, return_inverse=True)
    T = at.reshape(-1)[np.array(T)]
    return P, T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])]


def stl(name, P, T):
    with open(os.path.join(regen.DOC_DIR, "_files", name), "wb") as fh:
        fh.write(b" " * 80 + struct.pack("<I", len(T)))
        for t in P[T]:
            fh.write(struct.pack("<12fH", 0, 0, 0, *t.ravel(), 0))


def kinds(shape):
    out = {}
    for f in shape.Faces:
        k = f.Surface.TypeId[10:]
        out[k] = out.get(k, 0) + 1
    return out


def bracket():
    b = Part.makeBox(100, 60, 10).fuse(Part.makeBox(10, 60, 60)).removeSplitter()
    b = b.makeFillet(8, [e for e in b.Edges if abs(e.BoundBox.ZLength) > 5 and e.BoundBox.XMin > 90
                         or e.BoundBox.YLength > 50 and abs(e.BoundBox.XMin - 10) < 1e-6 and abs(e.BoundBox.ZMin - 10) < 1e-6])
    for y in (15, 45):
        b = b.cut(Part.makeCylinder(3.3, 30, V(75, y, -5))).cut(Part.makeCone(3.3, 6.6, 3.3, V(75, y, 6.7)))
        b = b.cut(Part.makeCylinder(4, 30, V(-5, y, 40), V(1, 0, 0))).cut(Part.makeCylinder(7, 5, V(6, y, 40), V(1, 0, 0)))
    return b


def rounded_box():
    b = Part.makeBox(40, 30, 20)
    return b.makeFillet(4, b.Edges).cut(Part.makeCylinder(6, 40, V(20, 15, -1)))


def boss():
    b = Part.makeBox(60, 60, 8).fuse(Part.makeCylinder(12, 30, V(30, 30, 0))).removeSplitter()
    b = b.makeFillet(5, [e for e in b.Edges if e.Curve.TypeId.endswith("Circle") and abs(e.BoundBox.ZMin - 8) < 1e-3])
    b = b.cut(Part.makeCylinder(3, 60, V(30, -1, 20), V(0, 1, 0)))
    b.rotate(V(0, 0, 0), V(1, 2, 3), 37)
    b.translate(V(12.3, 4.5, -6))
    return b


def pipes():
    a = Part.makeCylinder(10, 60, V(0, 0, -30)).fuse(Part.makeCylinder(6, 40, V(0, 0, 0), V(1, 0, 0)))
    return a.cut(Part.makeCylinder(7, 70, V(0, 0, -35))).cut(Part.makeCylinder(4, 50, V(0, 0, 0), V(1, 0, 0)))


def wavy():
    pts = [[V(x * 10, y * 10, 12 + 3 * math.sin(x * 1.1) * math.cos(y * .9)) for y in range(7)] for x in range(9)]
    s = Part.BSplineSurface()
    s.interpolate(pts)
    return Part.makeBox(80, 60, 30).cut(s.toShape().extrude(V(0, 0, 30))).cut(Part.makeCylinder(4, 60, V(20, 20, -1)))


def tight_corners():
    """The top fillet is larger than half the corner radius it goes round: R < r."""
    b = Part.makeBox(30, 20, 10)
    b = b.makeFillet(4, [e for e in b.Edges if abs(e.BoundBox.ZLength) > 5])
    return b.makeFillet(3, [e for e in b.Edges if e.BoundBox.ZMin > 9.99])


def many_sided():
    """Flat walls and chamfers that turn 60 degrees from one to the next."""
    c = [V(15 * math.cos(math.radians(a)), 15 * math.sin(math.radians(a)), 0) for a in range(0, 361, 60)]
    b = Part.Face(Part.makePolygon(c)).extrude(V(0, 0, 10))
    return b.makeChamfer(1, [e for e in b.Edges if e.BoundBox.ZMin > 9.99])


def curved_edge(n=40, m=10):
    """A bar with a quarter round along an elliptic edge, as triangles ring by ring."""
    rings = []
    for t in np.linspace(0, 1.4, n):
        c = np.array([30 * math.cos(t), 20 * math.sin(t), 0])
        out = np.array([20 * math.cos(t), 30 * math.sin(t), 0])
        out /= np.linalg.norm(out)
        a = np.linspace(0, math.pi / 2, m)
        rings.append(np.concatenate(([c], c + 2 * (np.cos(a)[:, None] * out + np.sin(a)[:, None] * [0, 0, 1]))))
    k = m + 1
    P = np.concatenate(rings).astype("<f4").astype(float)
    T = []
    for i in range(n - 1):
        for j in range(k):
            a, b, c, d = i * k + j, i * k + (j + 1) % k, (i + 1) * k + j, (i + 1) * k + (j + 1) % k
            T += [(a, c, b), (b, c, d)]
    for j in range(1, k - 1):
        T += [(0, j, j + 1), ((n - 1) * k, (n - 1) * k + j + 1, (n - 1) * k + j)]
    T = np.array(T)
    v = (P[T[:, 0]] * np.cross(P[T[:, 1]], P[T[:, 2]])).sum() / 6
    return P, T if v > 0 else T[:, ::-1], abs(v)


groups = []
group = lambda fn: groups.append(fn) or fn


@group
def exact():
    for make in (bracket, rounded_box, boss, pipes, tight_corners, many_sided):
        s = make()
        for fine in (0.2, 0.03):
            P, T = mesh_of(s, fine)
            (x, ks, rep), = meshfaces.convert(P, T)
            n = "%s, %d triangles" % (make.__name__, len(T))
            check(n + ": a valid solid", x.ShapeType == "Solid" and x.isValid())
            check(n + ": the original faces", kinds(x) == kinds(s) and rep["mesh"] == 0, kinds(x))
            near(n + ": the original volume", x.Volume, s.Volume, 2e-5)
            if abs(x.Volume - s.Volume) > 2e-5 * s.Volume:       # seen once on one of GitHub's computers: say which face it is
                print("     " + str([(f.Surface.TypeId[10:], round(f.Area, 3), round(f.Volume, 3), max(v.Tolerance for v in f.Vertexes)) for f in x.Faces]))
                print("     " + str([(f.Surface.TypeId[10:], round(f.Area, 3), round(f.Volume, 3)) for f in s.Faces]))


@group
def fillet_along_a_curve():
    P, T, v = curved_edge()
    (x, ks, rep), = meshfaces.convert(P, T)
    k = kinds(x)
    check("a round along a curved edge is one face, not a row of strips", sum(f.Area > 100 for f in x.Faces if f.Surface.TypeId.endswith("BSplineSurface")) == 1 and sum(n for t, n in k.items() if t != "Plane") < 10, k)
    check("  a valid solid", x.ShapeType == "Solid" and x.isValid())
    near("  the same volume", x.Volume, v, 0.02)


@group
def rounded_off():
    s = bracket()
    P, T = mesh_of(s, 0.1, digits=3)
    (x, ks, rep), = meshfaces.convert(P, T)
    check("points rounded to 0.001: same faces", kinds(x) == kinds(s) and x.isValid(), kinds(x))
    near("points rounded to 0.001: volume", x.Volume, s.Volume, 1e-3)
    rng = np.random.RandomState(3)
    P, T = mesh_of(s, 0.1)
    (x, ks, rep), = meshfaces.convert(P + rng.uniform(-0.01, 0.01, P.shape), T, tol=0.05)
    check("rough points with a tolerance: a valid solid", x.isValid() and rep["closed"])
    check("rough points with a tolerance: most of it found", rep["area"] > 0.9 and rep["gap"] < 0.06, rep)


@group
def free_form():
    s = wavy()
    P, T = mesh_of(s, 0.2)
    (x, ks, rep), = meshfaces.convert(P, T)
    k = kinds(x)
    check("wavy top: valid solid, one kind per face", x.isValid() and x.ShapeType == "Solid" and len(ks) == len(x.Faces))
    check("wavy top: hole found", k.get("Cylinder") == 1, k)
    check("wavy top: flat sides found", ks.count("plane") >= 5, ks.count("plane"))
    check("wavy top: one smooth curved face", k.get("BSplineSurface") == 1 and ks.count("mesh") < 60, (k, ks.count("mesh")))
    top = max((f for f in x.Faces if f.Surface.TypeId.endswith("BSplineSurface")), key=lambda f: f.Area, default=None)
    off = max(top.distToShape(Part.Vertex(V(*p)))[0] for p in P[(P[:, 2] > 5) & (P[:, 2] < 20) & (P[:, 0] > 1) & (P[:, 0] < 79) & (P[:, 1] > 1) & (P[:, 1] < 59)][::9]) if top else 9
    check("wavy top: the face follows the mesh", off < 0.2, off)
    near("wavy top: volume", x.Volume, s.Volume, 2e-3)
    c = x.cut(Part.makeBox(10, 10, 60, V(40, 25, -5)))
    check("wavy top: can be cut", c.isValid() and c.Volume < x.Volume - 500)


@group
def odd_meshes():
    P, T = mesh_of(Part.makeBox(10, 10, 10))
    vol = lambda r: sorted(round(x.Volume, 3) for x, _, _ in r)
    r = meshfaces.convert(P, T[:, ::-1])
    check("inside out", vol(r) == [1000] and r[0][0].isValid())
    Q = np.unique(np.round(np.vstack((P, P + [10, 10, 0])), 6), axis=0)
    find = lambda X: np.array([int(np.argmin(np.linalg.norm(Q - p, axis=1))) for p in X])
    r = meshfaces.convert(Q, np.vstack((find(P)[T], find(P + [10, 10, 0])[T])))
    check("two boxes that share an edge", vol(r) == [1000, 1000] and all(x.isValid() for x, _, _ in r), vol(r))
    r = meshfaces.convert(np.vstack((P, P * 0.4 + 3)), np.vstack((T, T[:, ::-1] + len(P))))
    check("a hollow inside", vol(r) == [936] and r[0][0].isValid(), vol(r))
    r = meshfaces.convert(P, T[1:])
    check("a missing triangle: a surface", not r[0][2]["closed"] and len(r[0][0].Faces) == 6)
    s = Part.makeSphere(10)
    (x, ks, rep), = meshfaces.convert(*mesh_of(s, 0.05))
    check("a whole ball", x.isValid() and kinds(x) == {"Sphere": 1}, kinds(x))
    s = Part.makeTorus(20, 5)
    (x, ks, rep), = meshfaces.convert(*mesh_of(s, 0.05))
    check("a whole ring comes in one way or the other", x.isValid() and abs(x.Volume / s.Volume - 1) < 0.02, kinds(x))


def imp(name, **k):
    return dict({"id": "I1", "type": "import", "file": name, "label": name, "units": "mm", "placement": "file", "meshFaces": "find"}, **k)


@group
def editing():
    s = bracket()
    stl("bracket.stl", *mesh_of(s, 0.1))
    run = lambda *f: regen.Studio(list(f)).run()
    st = run(imp("bracket.stl"))
    p = st.parts.get("I1.0")
    check("import: found the faces", p is not None and len(p.Faces) == len(s.Faces) and not st.errors, st.errors)
    check("import: says how well it fits", "Found 10 flat and 11 round faces" in st.notes.get("I1", ""), st.notes)
    top = {"kind": "face", "part": "I1.0", "c": [55, 30, 10], "n": [0, 0, 1]}
    sk = {"id": "S1", "type": "sketch", "plane": top, "entities": [{"id": "c", "type": "circle", "c": [55, 30], "r": 5}]}
    st = run(imp("bracket.stl"), sk, {"id": "E1", "type": "extrude", "regions": [{"kind": "region", "sketch": "S1", "c": [55, 30, 10]}], "depth": 12, "op": "add"})
    check("sketch on a found face and extrude", not st.errors, st.errors)
    near("  its volume", st.parts["I1.0"].Volume, s.Volume + math.pi * 25 * 12, 1e-3)
    st = run(imp("bracket.stl"), {"id": "M1", "type": "moveFace", "faces": [{"kind": "face", "part": "I1.0", "c": [5, 30, 60], "n": [0, 0, 1]}], "distance": 10})
    check("move a found face", not st.errors, st.errors)
    near("  its volume", st.parts["I1.0"].Volume, s.Volume + 10 * 60 * 10, 1e-4)
    st = run(imp("bracket.stl"), {"id": "F1", "type": "fillet", "edges": [{"kind": "edge", "part": "I1.0", "c": [5, 0, 60]}], "radius": 2})
    check("fillet a found edge", not st.errors and st.parts["I1.0"].isValid(), st.errors)
    st = run(imp("bracket.stl", units="in"))
    near("inches", st.parts["I1.0"].Volume, s.Volume * 25.4 ** 3, 1e-4)
    st = run(imp("bracket.stl", showMatch=True))
    cols = regen.face_colours(st.parts["I1.0"])
    check("colors show what was found", cols and set(cols) == {regen.MATCH_COLOURS["plane"], regen.MATCH_COLOURS["round"]}, cols and set(cols))


@group
def kept():
    old = imp("bracket.stl")
    stl("bracket.stl", *mesh_of(bracket(), 0.1))
    regen._import_cache.clear()
    del old["meshFaces"]
    n = len(regen.Studio([old]).run().parts["I1.0"].Faces)
    check("imports made before this feature keep their triangles", n > 100, n)
    regen._import_cache.clear()
    regen._PREFIX.clear()
    regen._FEAT.clear()
    d = os.path.join(regen.DOC_DIR, "_built", "faces")
    shutil.rmtree(d, ignore_errors=True)
    a = regen.Studio([imp("bracket.stl")]).run().parts["I1.0"]
    check("the found faces are kept on disk", len(os.listdir(d)) == 1)
    regen._import_cache.clear()
    regen._PREFIX.clear()
    regen._FEAT.clear()
    real, meshfaces.convert = meshfaces.convert, None      # would fail if it were asked again
    try:
        b = regen.Studio([imp("bracket.stl")]).run().parts["I1.0"]
    finally:
        meshfaces.convert = real
    check("and used the next time", len(b.Faces) == len(a.Faces) and abs(a.Volume - b.Volume) < 1e-6)


@group
def big():
    k = 70
    th, ph = np.linspace(0, np.pi, k + 2)[1:-1], np.arange(2 * k) * np.pi / k
    A, B = np.meshgrid(th, ph, indexing="ij")
    r = 30 + 3 * np.sin(3 * A) * np.cos(4 * B) + np.sin(7 * A + 2 * B)
    m = 2 * k
    P = np.vstack((np.stack((r * np.sin(A) * np.cos(B), r * np.sin(A) * np.sin(B), r * np.cos(A)), -1).reshape(-1, 3), [[0, 0, 30], [0, 0, -30]]))
    i, j = np.arange(k - 1)[:, None] * m, np.arange(m)[None]
    j2 = (j + 1) % m
    T = np.vstack((np.stack((i + j, i + m + j, i + m + j2), -1).reshape(-1, 3), np.stack((i + j, i + m + j2, i + j2), -1).reshape(-1, 3),
                   np.stack((np.full(m, k * m), j[0], j2[0]), -1), np.stack((np.full(m, k * m + 1), (k - 1) * m + j2[0], (k - 1) * m + j[0]), -1)))
    t = time.time()
    (x, ks, rep), = meshfaces.convert(P, T)
    t = time.time() - t
    check("an organic shape of %d triangles: a solid" % len(T), x.ShapeType == "Solid" and rep["closed"] and len(ks) == len(x.Faces))
    check("  no heap of tiny flat faces", ks.count("plane") < 300, ks.count("plane"))
    check("  in reasonable time", t < 60, "%.1f s" % t)
    try:
        meshfaces.convert(P, T, most=5000)
        check("  too many triangles are refused", False)
    except meshfaces.TooMany:
        check("  too many triangles are refused", True)


@group
def hole_in_triangles():
    """A mesh that stays triangles keeps its triangle edges out of the picture, also once a hole goes through it."""
    s = Part.Shape()
    s.makeShapeFromMesh(Part.makeSphere(30).tessellate(0.03), 0.001)
    s = Part.Solid(s)
    cut = s.cut(Part.makeCylinder(5, 80, V(3, 2, -40)))
    curved = [f for f in cut.Faces if len(f.Vertexes) == 3 and f.Surface.TypeId == "Part::GeomPlane" and not regen._straight(f)]
    check("a hole through %d triangles leaves some with a curved side" % len(s.Faces), len(s.Faces) > 3000 and len(curved) > 0, len(curved))
    for level in ("coarse", "fine"):
        d = regen.tessellate_part(cut, level)
        check("  %s: only the edges around the hole are drawn" % level, d["edges"] and all(abs(math.hypot(e["c"][0] - 3, e["c"][1] - 2) - 5) < 0.02 for e in d["edges"]),
              "%d of %d" % (len(d["edges"]), len(cut.Edges)))
        check("  %s: every face is there" % level, len(d["faces"]) == len(cut.Faces), (len(d["faces"]), len(cut.Faces)))
    box = s.cut(Part.makeBox(12, 12, 80, V(-5, -5, 0)))
    d = regen.tessellate_part(box)
    on = lambda c: min(abs(c[0] + 5), abs(c[0] - 7), abs(c[1] + 5), abs(c[1] - 7), abs(c[2])) < 0.02
    check("  a square pocket: only its own edges", d["edges"] and all(on(e["c"]) for e in d["edges"]), "%d of %d" % (len(d["edges"]), len(box.Edges)))
    check("  without a hole: none", not regen.tessellate_part(s)["edges"])


try:
    for g in groups:
        if ONLY in g.__name__:
            print("--", g.__name__)
            g()
finally:
    shutil.rmtree(regen.DOC_DIR, ignore_errors=True)
print("FAILED: %s" % ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
