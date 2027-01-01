"""Reverse fillet on the real kernel (no server needed): fillets come off and the part is what it was before them.
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/reverse_fillet_engine.py"""
import os, struct, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD
import Part
import regen
import unfillet

V, fails = FreeCAD.Vector, []
regen.DOC_DIR = tempfile.mkdtemp(prefix="groma_unfillet_test_")
os.makedirs(os.path.join(regen.DOC_DIR, "_files"))


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info != "" else ""), flush=True)
    if not cond:
        fails.append(name)


def given(shape):
    """A feature list that starts with this shape as an imported STEP file"""
    given.n += 1
    shape.exportStep(os.path.join(regen.DOC_DIR, "_files", "s%d.step" % given.n))
    return {"id": "I%d" % given.n, "type": "import", "file": "s%d.step" % given.n, "label": "s", "units": "mm", "placement": "file"}


given.n = 0


def off(first, *picks, **more):
    """The studio after Reverse fillet on the curved faces nearest to the picked points"""
    st = regen.Studio([first]).run()
    pid = first["id"] + ".0"
    faces = [f for f in st.parts[pid].Faces if f.Surface.TypeId != "Part::GeomPlane" or more.get("flat")]
    refs = []
    for p in picks:
        f = min(faces, key=lambda g: g.distToShape(Part.Vertex(V(*p)))[0])
        refs.append({"kind": "face", "part": pid, "c": list(regen.face_center(f)), "n": list(regen.face_normal(f))})
    st = regen.Studio([first, {"id": "R1", "type": "reverseFillet", "faces": refs, "connected": more.get("connected", False)}]).run()
    return st, st.parts[pid]


def same(name, shape, want, *picks, **more):
    st, r = off(given(shape), *picks, **more)
    check(name, not st.errors and r.isValid() and abs(r.Volume / want.Volume - 1) < 1e-5 and len(r.Faces) == len(want.Faces),
          "" if not st.errors else st.errors)
    return st


def upright(s):
    return [e for e in s.Edges if e.BoundBox.ZLength > 1 and e.BoundBox.XLength + e.BoundBox.YLength < 1e-6]


def level(s, z):
    return [e for e in s.Edges if abs(e.BoundBox.ZMin - z) < 1e-6 and abs(e.BoundBox.ZMax - z) < 1e-6]


b = Part.makeBox(40, 30, 10)
ups = upright(b)
near = lambda e, x, y: abs(e.CenterOfMass.x - x) + abs(e.CenterOfMass.y - y) < 1e-6
three = b.makeFillet(5, [e for e in ups if not near(e, 0, 0)])
four = b.makeFillet(5, ups)
rim = four.makeFillet(2, level(four, 10))
same("an outside corner", four, three, (1.46, 1.46, 5))
same("all four at once", four, b, (1.46, 1.46, 5), (38.5, 1.46, 5), (1.46, 28.5, 5), (38.5, 28.5, 5))
same("the rim around rounded corners, one click", rim, four, (20, 0.5, 9.5))
same("a corner with a smaller fillet around its rim", rim, three.makeFillet(2, level(three, 10)), (1.46, 1.46, 4))
same("rim and corner picked together", rim, three, (20, 0.5, 9.5), (1.46, 1.46, 4))
same("connected: everything goes", rim, b, (20, 0.5, 9.5), connected=True)
L = b.fuse(Part.makeBox(10, 30, 30)).removeSplitter()
same("an inside corner", L.makeFillet(4, [e for e in L.Edges if (e.CenterOfMass - V(10, 15, 10)).Length < 0.1]), L, (11, 15, 11))
all2 = b.makeFillet(2, b.Edges)
same("one edge of a box that is round everywhere", all2, b.makeFillet(2, [e for e in b.Edges if (e.CenterOfMass - V(20, 0, 10)).Length > 0.1]), (20, 0.5, 9.5))
boss = b.fuse(Part.makeCylinder(6, 15, V(20, 15, 5))).removeSplitter()
same("around the foot of a boss", boss.makeFillet(2, [e for e in level(boss, 10) if abs(e.Length - 37.699) < 0.01]), boss, (26.4, 15, 10.6))
drill = Part.makeCylinder(1.5, 60, V(-10, 2, 5), V(1, 0, 0))
same("a hole runs through the fillet", four.cut(drill), three.cut(drill), (1.46, 1.46, 9))
pocket = b.cut(Part.makeBox(20, 15, 5, V(10, 8, 5))).removeSplitter()
round3 = pocket.makeFillet(3, [e for e in upright(pocket) if abs(e.Length - 5) < 1e-6])
same("the floor of a pocket with round corners", round3.makeFillet(1, [e for e in level(round3, 5)]), round3, (20, 8.3, 5.3))

# what isn't a fillet, or can't come off, is said and leaves the part alone
hole = b.cut(Part.makeCylinder(4, 20, V(20, 15, -5)))
for name, shape, pick, words, flat in (
        ("a hole", hole, (24, 15, 5), "isn't a fillet", False), ("a flat face", four, (20, 15, 10), "is flat", True),
        ("a rounded slot end", Part.makeBox(30, 10, 6).fuse(Part.makeCylinder(5, 6, V(30, 5, 0))).removeSplitter(), (35, 5, 3), "rounded end", False)):
    st, r = off(given(shape), pick, flat=flat)
    check("%s: says what it is, part unchanged" % name, words in st.errors.get("R1", "") and abs(r.Volume - shape.Volume) < 1e-6 * shape.Volume, st.errors)
st, r = off(given(hole.makeFillet(5, upright(hole)[:4])), (1.46, 1.46, 5), (24, 15, 5))
check("a fillet and a hole: the fillet goes, the hole stays and is named", "1 of 2" in st.errors.get("R1", "") and r.Volume > hole.makeFillet(5, upright(hole)[:4]).Volume + 5, st.errors)

# stuck kernel: the helper is stopped, the part stays and the next one works
was, unfillet.PATIENCE = unfillet.PATIENCE, 0.0
st, r = off(given(four.makeFillet(1, level(four, 10))), (1.46, 1.46, 4))
unfillet.PATIENCE = was
check("too slow: stopped and said", "too complicated" in st.errors.get("R1", ""), st.errors)
same("and the next one works", three, b.makeFillet(5, [e for e in ups if near(e, 40, 30) or near(e, 0, 30)]), (38.5, 1.46, 5))

# a mesh whose faces were found
P, T = four.tessellate(0.01)
with open(os.path.join(regen.DOC_DIR, "_files", "m.stl"), "wb") as fh:
    fh.write(b" " * 80 + struct.pack("<I", len(T)))
    for t in T:
        fh.write(struct.pack("<12fH", 0, 0, 0, *[x for i in t for x in P[i]], 0))
mesh = {"id": "I99", "type": "import", "file": "m.stl", "label": "m", "units": "mm", "placement": "file", "meshFaces": "find"}
st, r = off(mesh, (1.46, 1.46, 5))
check("a mesh: a corner comes off", not st.errors and abs(r.Volume / three.Volume - 1) < 1e-3, st.errors or r.Volume / three.Volume)
check("a mesh: says it's approximate", "STEP" in st.notes.get("R1", ""), st.notes)

print("\nFAILED: " + ", ".join(fails) if fails else "\nall ok")
sys.stdout.flush()
os._exit(1 if fails else 0)
