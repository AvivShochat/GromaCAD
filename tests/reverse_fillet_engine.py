"""Reverse fillet on the real kernel (no server needed): fillets come off and the part is what it was before them.
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/reverse_fillet_engine.py"""
import os, struct, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD
import Part
import progress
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



def outline(corner):
    """A slab with a round of radius 2 below the corner. With the fillet, that runs straight into the round."""
    q = 0.5 ** 0.5
    line, arc = Part.makeLine, lambda *p: Part.Arc(*[V(x, y, 0) for x, y in p]).toShape()
    low = [line(V(0, 5, 0), V(21, 5, 0)), arc((21, 5), (21 + 2 * q, 7 - 2 * q), (23, 7))]
    top = [line(V(23, 7, 0), V(23, 10, 0)), line(V(23, 10, 0), V(0, 10, 0))] if corner else \
        [arc((23, 7), (20 + 3 * q, 7 + 3 * q), (20, 10)), line(V(20, 10, 0), V(0, 10, 0))]
    return Part.Face(Part.Wire(low + top + [line(V(0, 10, 0), V(0, 5, 0))])).extrude(V(0, 0, 10))


same("it runs into a curve: the corner carries on straight from there", outline(False), outline(True), (22.1, 9.1, 5))
one = b.makeFillet(5, [e for e in ups if near(e, 0, 0)])
same("a chamfer around its end goes along", one.makeChamfer(1.5, level(one, 10)), b.makeChamfer(1.5, level(b, 10)), (1.46, 1.46, 4))
far = b.makeFillet(2, [e for e in b.Edges if (e.CenterOfMass - V(0, 0, 5)).Length < 0.1 or (e.CenterOfMass - V(40, 30, 5)).Length < 0.1])
same("two that are far apart", far, b, (0.6, 0.6, 5), (39.4, 29.4, 5))

# the clean-up afterwards works without removeSplitter, which gives up when any edge of the part is awkward
fl = unfillet.Fillets(four)
i = next(k for k in fl.blends if fl.inner(k).x < 5 and fl.inner(k).y < 5)


class Awkward:
    """A shape whose removeSplitter fails"""
    def __init__(self, s):
        self.s = s

    def removeSplitter(self):
        raise RuntimeError("Geom_TrimmedCurve::parameters out of range")

    def __getattr__(self, name):
        return getattr(self.s, name)


raw = four
for block in unfillet._blocks(fl, i, {i}):
    raw = raw.fuse(block)
tidy = unfillet._tidy(fl, Awkward(raw))
check("pieces are joined again without the kernel's own clean-up", tidy.isValid() and len(tidy.Faces) == len(three.Faces) < len(raw.Faces)
      and abs(tidy.Volume - three.Volume) < 1e-3, (len(raw.Faces), len(tidy.Faces), len(three.Faces)))

# a failed try must not spoil the part for the next one: corners and edges are shared between shapes
fl = unfillet.Fillets(four.copy())
fl._clean = fl.shape.copy()
fl.shape.Vertexes[0].fixTolerance(5.0)
fl.restore()
check("a spoiled part is put back", max(v.Tolerance for v in fl.shape.Vertexes) < 1e-3)
new, info = unfillet.remove_one(fl.shape, unfillet._marks(fl, [i]), False, fl)
check("and the fillet still comes off", new is not None and abs(new.Volume - three.Volume) < 1e-3, info)
bad = three.copy()
bad.Vertexes[0].fixTolerance(5.0)
check("a result with a corner that could be anywhere is refused", not unfillet.good(fl, [i], bad) and unfillet.good(fl, [i], three))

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
# stuck at one of several: what was done stays, and a new helper goes on with the others
real, steps = unfillet._run, []


def spy(key, job, done, total):
    steps.append((job["kind"], len(job["points"])))
    if spy.stuck and job["kind"] == "quick" and len(steps) == 1:
        unfillet._end()
        return dict(unfillet.NOTHING, why="slow")
    return real(key, job, done, total)


spy.stuck, unfillet._run = True, spy
unfillet._steps.clear()
st, r = off(given(four), (38.5, 1.46, 5), (1.46, 1.46, 5))
check("stuck at the first of two: the second still comes off", len(steps) == 2 and "1 of 2" in st.errors.get("R1", "") and abs(r.Volume - three.Volume) < 1e-3, (steps, st.errors))
spy.stuck = False

# one more fillet picked: only that one is worked on, and the result is the one of a fresh start
unfillet._steps.clear()
S = regen.Studio([given(four)]).run()
solid = next(iter(S.parts.values()))
fl = unfillet.look(solid)
picks = [(fl.faces[i].Surface.TypeId, fl.inner(i)) for i in sorted(fl.blends)]
seen, grown = [], []
for n in (1, 2, 3, 4):
    steps.clear()
    grown.append(unfillet.remove(solid, picks[:n], False, seen.append)[0])
    check("pick %d: one step" % n, steps == [("quick", 1)], steps)
check("each one is shown when it is off", len(set(seen)) == 4, seen)
unfillet._steps.clear()
fresh = unfillet.remove(solid, picks)[0]
check("the same as all at once", abs(fresh.Volume - b.Volume) < 1e-3 and abs(grown[-1].Volume - fresh.Volume) < 1e-6 and len(fresh.Faces) == len(grown[-1].Faces) == 6)
steps.clear()
check("taking one back needs no work", abs(unfillet.remove(solid, picks[:2])[0].Volume - grown[1].Volume) < 1e-6 and not steps, steps)

# replaced by the next click while it works: the step runs on and is taken over
unfillet._steps.clear()
starts, was = [], unfillet._start
unfillet._start = lambda: starts.append(1) or was()
unfillet._end()
try:
    with progress.listen(None, lambda: bool(unfillet._going[0])):
        unfillet.remove(solid, picks[:1])
    check("the rebuild stops at once", False)
except progress.Stopped:
    check("the rebuild stops at once", bool(unfillet._going[0]))
two = unfillet.remove(solid, picks[:2])[0]
check("and its step is taken over", len(starts) == 1 and abs(two.Volume - grown[1].Volume) < 1e-6, starts)
unfillet._start, unfillet._run = was, real

# the kernel's own way: only next to free-form faces, and with a short limit
fl, asked = unfillet.Fillets(four), []
unfillet.may_hang = asked.append
check("plain faces: the kernel's own way isn't tried", unfillet.attempt(fl, [i], "kernel") is None and not asked)
known, unfillet.KNOWN = unfillet.KNOWN, ()
new = unfillet.attempt(fl, [i], "kernel")
unfillet.KNOWN = known
check("free-form faces: it is, with a short limit", asked == [unfillet.KERNEL_PATIENCE] and new is not None and abs(new.Volume - three.Volume) < 1e-3, asked)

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
