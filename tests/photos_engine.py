"""The Photo feature (plugins/photos) on the real kernel: relief, cut-out and picture on flat, round and free-form faces.
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/photos_engine.py [name filter]"""
import math, os, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import numpy as np
import FreeCAD
import Part
import plugins
import regen

DOCS = tempfile.mkdtemp(prefix="groma-photos-")
os.makedirs(os.path.join(DOCS, "_files"))
regen.DOC_DIR = DOCS
os.environ.setdefault("GROMA_PLUGIN_HOME", DOCS)
plugins.load_all(ROOT)
from groma_plugin_photos import raster  # noqa: E402

ONLY = sys.argv[1] if len(sys.argv) > 1 else ""
fails, V, pi = [], FreeCAD.Vector, math.pi


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""), flush=True)
    if not cond:
        fails.append(name)


def near(name, got, want, tol=1e-3):
    check(name, got is not None and abs(got - want) <= tol * max(1.0, abs(want)), "%s (want %.4f)" % (got if got is None else "%.4f" % got, want))


def picture(name, px):
    with open(os.path.join(DOCS, "_files", name), "wb") as fh:
        fh.write(raster.write_png(np.asarray(px).astype(np.uint8)))
    return name


Y, X = np.mgrid[0:300, 0:400]
grey = lambda g: np.repeat(np.asarray(g)[..., None], 3, 2)
RAMP = picture("ramp.png", grey(X * 255 / 399))                 # black on the left, white on the right
WHITE = picture("white.png", grey(np.full((300, 400), 255)))
BLACK = picture("black.png", grey(np.zeros((300, 400))))
WAVES = picture("waves.png", grey(127 + 120 * np.sin(X / 17) * np.cos(Y / 23)))
RING = picture("ring.png", grey(np.where(abs(np.hypot(X - 200, Y - 150) - 90) < 30, 0, 255)))      # a dark ring, radii 60 and 120 px
DISC = picture("disc.png", np.dstack((grey(np.full((300, 400), 255)), np.where(np.hypot(X - 200, Y - 150) < 140, 255, 0))))     # round, transparent around

sk = lambda i, plane, *e: {"id": i, "type": "sketch", "plane": plane, "entities": list(e)}
rect = lambda a, b, c, d: {"id": "r", "type": "rect", "p1": [a, b], "p2": [c, d]}
circ = lambda r, i="c": {"id": i, "type": "circle", "c": [0, 0], "r": r}
ext = lambda i, s, c, d, op="new": {"id": i, "type": "extrude", "regions": [{"kind": "region", "sketch": s, "c": c}], "depth": d, "op": op}
F = lambda c, n=None, p="E1.0": dict({"kind": "face", "part": p, "c": c}, **({"n": n} if n else {}))
PLATE = [sk("S1", "Top", rect(-50, -50, 50, 50)), ext("E1", "S1", [0, 0, 0], 10)]
ROD = [sk("S1", "Top", circ(25)), ext("E1", "S1", [0, 0, 0], 80)]
TOP, ROUND = F([0, 0, 10], [0, 0, 1]), F([0, 0, 40])


def photo(face, pic=WAVES, **k):
    return dict({"id": "P1", "type": "photo", "name": "Photo 1", "file": pic, "faces": [face] if isinstance(face, dict) else face, "width": 40, "look": "relief",
                 "op": "add", "depth": 1.5, "base": 0.3, "style": "wrap", "contrast": False}, **k)


def mesh_volume(s):
    """The kernel's own volume of a trimmed or dense spline face is off by up to a few percent."""
    P, T = s.tessellate(0.01)
    P, T = np.array([tuple(p) for p in P]), np.array(T)
    return np.einsum("ij,ij->i", P[T[:, 0]], np.cross(P[T[:, 1]], P[T[:, 2]])).sum() / 6


def run(name, before, f, want=None, tol=2e-3, face_limit=40):
    """build, check validity, how much was added or removed; -> (studio, part)"""
    t = time.time()
    st = regen.Studio(before).run()
    v0 = mesh_volume(st.parts["E1.0"]) if want is not None else 0
    st = regen.Studio(before + [f]).run()
    s = st.parts.get("E1.0")
    ok = not st.errors and s is not None and s.isValid() and len(s.Solids) == 1 and len(s.Faces) <= face_limit
    check(name + " builds", ok, (st.errors or "%d faces" % len(s.Faces), "%.1f s" % (time.time() - t)))
    if want is not None and ok:
        near(name + ": volume", mesh_volume(s) - v0, want, tol)
    return st, s


def error(name, before, f, text):
    st = regen.Studio(before + [f]).run()
    check(name, text in st.errors.get("P1", ""), st.errors or "no error")


groups = []
group = lambda fn: groups.append(fn) or fn


@group
def flat():
    run("relief on a plate", PLATE, photo(TOP), face_limit=12)
    run("white is high", PLATE, photo(TOP, WHITE), 40 * 30 * 1.5)
    run("black is low", PLATE, photo(TOP, BLACK), 40 * 30 * 0.3)
    run("turned round: black is high", PLATE, photo(TOP, BLACK, invert=True), 40 * 30 * 1.5)
    run("a ramp is half", PLATE, photo(TOP, RAMP), 40 * 30 * 0.9, 4e-3)
    run("engraved", PLATE, photo(TOP, RAMP, op="remove"), -40 * 30 * 0.9, 4e-3)
    st, s = run("ramp", PLATE, photo(TOP, RAMP, x=5, y=-8))
    hi = lambda x, y: s.common(Part.makeLine(V(x, y, 5), V(x, y, 20))).BoundBox.ZMax - 10
    near("dark on the left", hi(5 - 18, -8), 0.3 + 1.2 * 0.05, 0.02)
    near("bright on the right", hi(5 + 18, -8), 0.3 + 1.2 * 0.95, 0.02)
    st, s = run("mirrored", PLATE, photo(TOP, RAMP, mirror=True))
    near("bright on the left", s.common(Part.makeLine(V(-18, 0, 5), V(-18, 0, 20))).BoundBox.ZMax - 10, 1.44, 0.02)
    st, s = run("turned 90 degrees", PLATE, photo(TOP, RAMP, angle=90))
    near("bright at the far side", s.common(Part.makeLine(V(0, 18, 5), V(0, 18, 20))).BoundBox.ZMax - 10, 1.44, 0.02)
    st, s = run("upright on a side", PLATE, photo(F([0, -50, 5], [0, -1, 0]), RAMP, width=8))
    near("its right is to the right", s.common(Part.makeLine(V(3.6, -45, 5), V(3.6, -60, 5))).BoundBox.YMin, -51.44, 0.02)
    run("over the edge", PLATE, photo(TOP, WHITE, x=45), 25 * 30 * 1.5)
    run("larger than the face", PLATE, photo(TOP, WHITE, width=200), 100 * 100 * 1.5)
    hole = PLATE + [sk("S2", "Top", circ(8)), ext("E2", "S2", [0, 0, 0], 10, "remove")]
    run("around a hole", hole, photo(F([0, 0, 10], [0, 0, 1]), WHITE), (1200 - 64 * pi) * 1.5)
    run("oval", PLATE, photo(TOP, WHITE, outline="oval"), pi * 20 * 15 * 1.5, 5e-3)
    run("a silhouette", PLATE, photo(TOP, DISC, look="cut"), pi * 14 ** 2 * 1.5, 5e-3)
    run("transparent parts stay out", PLATE, photo(TOP, DISC), pi * 14 ** 2 * 1.5, 1e-2)
    coin = [sk("S1", "Top", circ(18)), ext("E1", "S1", [0, 0, 0], 3)]
    run("a coin", coin, photo(F([0, 0, 3], [0, 0, 1]), WHITE, width=60), pi * 18 ** 2 * 1.5)
    run("a coin with waves", coin, photo(F([0, 0, 3], [0, 0, 1]), width=60))
    error("misses", PLATE, photo(TOP, x=200), "misses the face")
    error("no file", PLATE, photo(TOP, "gone.png"), "missing")
    error("no face", PLATE, photo([]), "Select the face")
    error("lowest point too high", PLATE, photo(TOP, base=2), "lowest point")


@group
def sharp():
    ring = pi * (12 ** 2 - 6 ** 2)
    st, s = run("cut-out on a plate", PLATE, photo(TOP, RING, look="cut"), ring * 1.5, 5e-3, 20)
    check("cut-out has clean walls", len(s.Faces) <= 14, len(s.Faces))
    run("cut-out engraved", PLATE, photo(TOP, RING, look="cut", op="remove"), -ring * 1.5, 5e-3, 20)
    run("the light part", PLATE, photo(TOP, RING, look="cut", invert=True), (1200 - ring) * 1.5, 5e-3, 20)
    run("cut-out around a rod", ROD, photo(ROUND, RING, look="cut"), ring * 1.5 * (25.75 / 25), 1e-2, 20)
    error("nothing left", PLATE, photo(TOP, WHITE, look="cut"), "threshold")


@group
def round_():
    ro, ri = 26.5, 25
    run("around a rod", ROD, photo(ROUND, WHITE), (ro ** 2 - ri ** 2) / 2 * (40 / 25) * 30, 5e-3, 12)
    run("around a rod, engraved", ROD, photo(ROUND, WHITE, op="remove"), -(25 ** 2 - 23.5 ** 2) / 2 * (40 / 25) * 30, 5e-3, 12)
    st, s = run("almost all the way round", ROD, photo(ROUND, width=150), face_limit=12)
    st, s = run("where it was clicked", ROD, photo(ROUND, WHITE, at=[0, 25, 10], width=10))
    b = s.BoundBox
    check("is on that side", b.YMax > 26.4 and b.YMin > -25.1 and b.XMax < 25.1, (b.YMax, b.YMin))
    st, s = run("ramp around a rod", ROD, photo(ROUND, RAMP, at=[0, -25, 10]))
    hi = lambda a: s.common(Part.makeLine(V(0, 0, 40), V(40 * math.sin(a), -40 * math.cos(a), 40))).Length - 25
    check("reads left to right from outside", hi(0.7) > 1.3 and hi(-0.7) < 0.5, (hi(-0.7), hi(0.7)))
    error("too wide", ROD, photo(ROUND, width=160), "all the way round")
    tube = ROD + [sk("S2", "Top", circ(20)), ext("E2", "S2", [0, 0, 0], 80, "remove")]
    inner = F([0, 0, 40], None)
    inner["c"] = [0, 0, 40]
    st = regen.Studio(tube).run()
    fc = next(f for f in st.parts["E1.0"].Faces if f.Surface.TypeId.endswith("Cylinder") and f.Surface.Radius < 21)
    u = [sum(fc.ParameterRange[k:k + 2]) / 2 for k in (0, 2)]
    n = fc.normalAt(*u)
    run("inside a tube", tube, photo(F([0, 0, 40], [n.x, n.y, n.z]), WHITE, width=20), (20 ** 2 - 18.5 ** 2) / 2 * (20 / 20) * 15, 5e-3, 14)
    cone = [dict(ROD[0]), dict(ROD[1], draft=True, draftAngle=10)]
    run("on a cone", cone, photo(ROUND, WHITE), 40 * 30 * 1.5, 0.05, 12)
    run("cut-out on a cone", cone, photo(ROUND, RING, look="cut"), pi * 108 * 1.5, 0.05, 20)
    drilled = ROD + [sk("S2", "Right", {"id": "c", "type": "circle", "c": [0, 40], "r": 5}), dict(ext("E2", "S2", [0, 0, 40], 60, "remove"), endType="symmetric")]
    big = max(regen.Studio(drilled).run().parts["E1.0"].Faces, key=lambda f: f.Area)
    c, n = regen.face_center(big), regen.face_normal(big)
    st, s = run("around a rod with a hole", drilled, photo(F([c.x, c.y, c.z], [n.x, n.y, n.z]), WHITE, at=[25, 0, 40]), (40 * 30 - pi * 25) * 1.5 * 1.03, 0.03, 14)
    run("seen straight on a rod", ROD, photo(ROUND, style="project", at=[0, -25, 10]), face_limit=12)
    st, s = run("straight on and wider than the rod", ROD, photo(ROUND, style="project", at=[0, -25, 10], width=70), face_limit=16)


@group
def freeform():
    ball = [sk("S1", "Front", {"id": "a", "type": "arc", "c": [0, 0], "r": 25, "a0": -pi / 2, "a1": pi / 2}, {"id": "l", "type": "line", "a": [0, 25], "b": [0, -25]}),
            {"id": "E1", "type": "revolve", "regions": [{"kind": "region", "sketch": "S1", "c": [10, 0, 0]}], "axis": {"kind": "skline", "sketch": "S1", "entity": "l", "a": [0, 25], "b": [0, -25]}, "angle": 360, "op": "new"}]
    run("on a ball", ball, photo(F([0, 0, 0]), WHITE, at=[0, -25, 0], width=24), 24 * 18 * 1.5, 1e-2, 12)
    run("engraved into a ball", ball, photo(F([0, 0, 0]), at=[0, -25, 0], width=24, op="remove"), face_limit=12)
    st, s = run("covering a ball's front", ball, photo(F([0, 0, 0]), at=[0, -25, 0], width=80), face_limit=12)
    loft = [sk("S1", "Top", circ(25)), {"id": "D1", "type": "plane", "planeType": "offset", "ref": "Top", "offset": 60}, sk("S2", {"kind": "datum", "id": "D1"}, {"id": "e", "type": "ellipse", "c": [0, 0], "a": [30, 0], "r": 15}),
            {"id": "E1", "type": "loft", "profiles": [{"kind": "region", "sketch": "S1", "c": [0, 0, 0]}, {"kind": "region", "sketch": "S2", "c": [0, 0, 60]}], "op": "new"}]
    st = regen.Studio(loft).run()
    if st.errors:
        print("     ", st.errors)
    side = max(st.parts["E1.0"].Faces, key=lambda f: f.Area)
    c = side.CenterOfMass
    face = F([c.x, c.y, c.z])
    run("on a loft", loft, photo(face, WHITE, at=[0, -20, 30], width=20), 20 * 15 * 1.5, 1e-2, 12)
    run("cut-out on a loft", loft, photo(face, RING, at=[0, -20, 30], width=20, look="cut"), pi * (6 ** 2 - 3 ** 2) * 1.5, 1e-2, 16)
    # over several faces at once: a plate with a rounded edge
    soft = PLATE + [{"id": "X1", "type": "fillet", "edges": [{"kind": "edge", "part": "E1.0", "c": [50, 0, 10]}], "radius": 6}]
    st = regen.Studio(soft).run()
    cyl = next(f for f in st.parts["E1.0"].Faces if f.Surface.TypeId.endswith("Cylinder"))
    c, n = cyl.CenterOfMass, cyl.normalAt(*[sum(cyl.ParameterRange[k:k + 2]) / 2 for k in (0, 2)])
    two = [F([-3, 0, 10], [0, 0, 1]), F([c.x, c.y, c.z], [n.x, n.y, n.z])]
    run("across two faces", soft, photo(two, x=40, width=24), face_limit=20)


@group
def shown():
    st = regen.regenerate(PLATE + [photo(TOP, look="picture")])
    p = st["parts"][0]
    check("a picture leaves the part as it is", not st["errors"] and abs(p["volume"] - 1e5) < 1e-3 and p["pictures"][0]["file"] == WAVES, st["errors"])
    mv = {"id": "T1", "type": "transform", "transformType": "translateXYZ", "parts": [{"kind": "part", "part": "E1.0"}], "dx": 7, "dy": 0, "dz": 5}
    q = regen.regenerate(PLATE + [photo(TOP, look="picture"), mv])["parts"][0]["pictures"][0]
    check("it moves with the part", np.allclose(q["o"], (7, 0, 15)) and np.allclose(q["n"], (0, 0, 1)), q["o"])
    st = regen.regenerate(PLATE + [photo(TOP, look="picture"), dict(ext("E3", "S1", [0, 0, 0], 2, "remove"), suppressed=True)])
    check("later features keep it", "pictures" in st["parts"][0])
    st = regen.regenerate(ROD + [photo(ROUND, look="picture")])
    check("around a rod", st["parts"][0]["pictures"][0]["map"] == "cylinder", st["errors"])
    st = regen.regenerate(PLATE + [photo(TOP, colours=True)])
    check("a relief can show its colours", st["parts"][0]["pictures"][0]["shown"], st["errors"])
    st = regen.regenerate(PLATE + [photo(TOP, look="picture", x=200)])
    check("the room on the face", st["parts"][0]["pictures"][0]["room"] == [-50, 50, -50, 50], st["parts"][0]["pictures"][0]["room"])


@group
def drawn():
    t = time.time()
    s = regen.Studio(ROD + [photo(ROUND, width=90, detail=300)]).run().parts["E1.0"]
    t1 = time.time()
    d = regen.tessellate_part(s)
    t2 = time.time()
    check("a fine relief is ready to draw quickly", t2 - t1 < 3, "build %.1f s, triangles %.1f s, %d triangles" % (t1 - t, t2 - t1, len(d["idx"]) // 3))
    P, N, T = np.array(d["verts"]).reshape(-1, 3), np.array(d["norms"]).reshape(-1, 3), np.array(d["idx"]).reshape(-1, 3)
    vol = np.einsum("ij,ij->i", P[T[:, 0]], np.cross(P[T[:, 1]], P[T[:, 2]])).sum() / 6
    bare = regen.tessellate_part(regen.Studio(ROD).run().parts["E1.0"])
    Q, U = np.array(bare["verts"]).reshape(-1, 3), np.array(bare["idx"]).reshape(-1, 3)
    vol -= np.einsum("ij,ij->i", Q[U[:, 0]], np.cross(Q[U[:, 1]], Q[U[:, 2]])).sum() / 6
    near("the triangles are the same shape", vol, 90 * 67.5 * 0.8976 * 1.018, 0.05)         # the bare rod is drawn with flat sides, a little smaller
    g = max(d["groups"], key=lambda g: g[1])
    q = T[g[0]:g[0] + g[1]]
    W = np.cross(P[q[:, 1]] - P[q[:, 0]], P[q[:, 2]] - P[q[:, 0]])
    check("they face outwards, like their normals", ((W * N[q[:, 0]]).sum(1) > 0).mean() > 0.999)


@group
def stl():
    import gridmesh
    vol = lambda P, T: np.einsum("ij,ij->i", P[T[:, 0]], np.cross(P[T[:, 1]], P[T[:, 2]])).sum() / 6
    for name, before, f, bare, want in (
            ("plate", PLATE, [photo(TOP, RAMP, width=90, detail=320)], 1e5, 90 * 67.5 * 0.9),
            ("plate, engraved", PLATE, [photo(TOP, RAMP, width=60, op="remove", angle=30, x=3, y=3)], 1e5, -60 * 45 * 0.9),
            ("rod", ROD, [photo(ROUND, RAMP, width=90, detail=320)], pi * 625 * 80, 90 * 67.5 * 0.9 * 1.02),
            ("rod, engraved", ROD, [photo(ROUND, WAVES, op="remove")], pi * 625 * 80, None),
            ("two photos, one without shades at the edge", PLATE, [photo(TOP, WHITE, x=-25), photo(F([0, 0, 0], [0, 0, -1]), id="P2")], 1e5, None)):
        s = regen.Studio(before + f).run().parts["E1.0"]
        t = time.time()
        m = gridmesh.solid_mesh(s)
        check("STL of a relief: %s is closed" % name, m is not None and time.time() - t < 5, "%.1f s, %d triangles" % (time.time() - t, 0 if m is None else len(m[1])))
        if m and want:
            near("   and has its volume", vol(*m) - bare, want, 0.05)
    s = regen.Studio(PLATE + [photo(TOP, WAVES, width=90, outline="oval", detail=320)]).run().parts["E1.0"]
    check("one cut to an oval is meshed with a wider angle", gridmesh.angle(s) == 0.5 and gridmesh.angle(regen.Studio(ROD).run().parts["E1.0"]) == 0.2)
    check("other parts are left to the kernel", gridmesh.solid_mesh(regen.Studio(ROD).run().parts["E1.0"]) is None)


for g in groups:
    if ONLY in g.__name__:
        t = time.time()
        g()
        print("-- %s %.1f s" % (g.__name__, time.time() - t))
print("FAILED: " + ", ".join(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
