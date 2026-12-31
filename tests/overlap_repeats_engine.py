"""The overlap check tests repeated pairs of an assembly once (a bolt in each hole) and must report the same as testing
every pair. Run with FreeCAD's Python, like chamfer_smoke.py. Exits 1 on a failed check."""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
fc = os.environ.get("FREECAD_DIR")
if fc:
    sys.path += [os.path.join(fc, "lib"), os.path.join(fc, "bin"), os.path.join(fc, "Mod")]
import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
import analysis  # noqa: E402

fails, V = [], App.Vector


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


plate = Part.makeBox(60, 60, 5).cut(Part.makeCylinder(3, 5, V(30, 30, 0)))
wedge = Part.makeBox(8, 5, 12).cut(Part.makeBox(4, 5, 6, V(4, 0, 6)))       # not symmetric, so a wrong pose shows
items, poses = [], {}


def put(i, model, shape, at, axis=V(0, 0, 1), ang=0.0, within=None):
    m = App.Placement(at, App.Rotation(axis, ang)).toMatrix()
    if within is not None:
        m = within.multiply(m)
    s = shape.copy()
    s.transformShape(m, True)
    items.append((i, i, s))
    poses[i] = (model, m)


# four plates, each turned another way, with the same three wedges: one through it, one just standing on it, one turned
for k, (at, axis, ang) in enumerate([(V(0, 0, 0), V(0, 0, 1), 0), (V(200, 0, 0), V(0, 0, 1), 90), (V(0, 200, 0), V(1, 2, 3), 40), (V(200, 200, 50), V(1, 0, 0), 180)]):
    M = App.Placement(at, App.Rotation(axis, ang)).toMatrix()
    put("plate%d" % k, "plate", plate, V(0, 0, 0), within=M)
    put("in%d" % k, "wedge", wedge, V(5, 5, -2), within=M)
    put("on%d" % k, "wedge", wedge, V(40, 5, 5), within=M)
    put("turned%d" % k, "wedge", wedge, V(10, 40, 1), V(1, 1, 0), 30, within=M)
put("deeper", "wedge", wedge, V(5, 20, -1))      # the same two models, but not the same position

tested = []
real, run = analysis.common_result, analysis._run_parallel
analysis.WORKERS = 1            # in this process, so the tests can be counted
analysis.common_result = lambda *a, **k: (tested.append(1), real(*a, **k))[1]


def flags(p):
    analysis._PAIR_CACHE.clear()
    del tested[:]
    m = []
    return {(f["a"], f["b"]): f for f in analysis.overlaps(items, meshes=m, poses=p)}, {(x["a"], x["b"]): x for x in m}, len(tested)


full, fm, nf = flags(None)
fast, qm, nq = flags(poses)
check("the same pairs overlap", set(full) == set(fast) and len(full) == 9, (sorted(full), sorted(fast)))
check("with the same volume", all(abs(full[k]["volume_mm3"] - fast[k]["volume_mm3"]) < 0.002 for k in full))
off = max(abs(a - b) for k in full for e in ("region_min", "region_max") for a, b in zip(full[k][e], fast[k][e]))
check("in the same place", off < 0.01, off)
span = lambda m: [f(m["verts"][k::3]) for k in range(3) for f in (min, max)]
off = max(abs(a - b) for k in fm for a, b in zip(span(fm[k]), span(qm[k])))
check("and drawn there", set(fm) == set(qm) and off < 0.01, off)
check("repeated pairs are tested once (%d instead of %d)" % (nq, nf), nq <= nf / 2, (nq, nf))
del tested[:]
moved = App.Placement(V(7, 8, 9), App.Rotation(V(0, 1, 0), 15)).toMatrix()
for n, (i, name, s) in enumerate(items):
    s = s.copy()
    s.transformShape(moved, True)
    items[n], poses[i] = (i, name, s), (poses[i][0], moved.multiply(poses[i][1]))
again = {(f["a"], f["b"]): f for f in analysis.overlaps(items, poses=poses)}
check("moving the whole assembly tests nothing again", set(again) == set(full) and not tested, len(tested))
sys.exit(1 if fails else 0)
