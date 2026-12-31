"""Rebuild time must not blow up with the number of features (run with FreeCAD's Python, like chamfer_smoke.py).

FreeCAD names every face and edge after its history. Left alone, the longest name doubles with each boolean on the
same part (22 million characters after 17 of them), so a part with 40 bosses and holes ran out of memory. The engine
drops the names (engine/elementnames.py); this checks that they stay dropped and the part is right."""
import math, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
fc = os.environ.get("FREECAD_DIR")
if fc:
    sys.path += [os.path.join(fc, "lib"), os.path.join(fc, "bin"), os.path.join(fc, "Mod")]
import FreeCAD  # noqa: E402,F401
import regen  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def pegs(n):
    """A 200 x 60 x 8 plate with n round pegs (r 3.5, up to z = 20), each with a through hole (r 1.5)."""
    region = lambda s, x, y: [{"kind": "region", "sketch": s, "c": [x, y, 0]}]
    F = [{"id": "S", "type": "sketch", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [200, 60]}]},
         {"id": "B", "type": "extrude", "op": "new", "endType": "blind", "depth": 8, "regions": region("S", 100, 30)}]
    for i in range(n):
        x, y = 8 + (i % 20) * 9.5, 15 if i < 20 else 45
        F += [{"id": "P%d" % i, "type": "sketch", "plane": "Top", "entities": [{"type": "circle", "c": [x, y], "r": 3.5}]},
              {"id": "A%d" % i, "type": "extrude", "op": "add", "endType": "blind", "depth": 20, "regions": region("P%d" % i, x, y)},
              {"id": "Q%d" % i, "type": "sketch", "plane": "Top", "entities": [{"type": "circle", "c": [x, y], "r": 1.5}]},
              {"id": "R%d" % i, "type": "extrude", "op": "remove", "endType": "blind", "depth": 30, "regions": region("Q%d" % i, x, y)}]
    return F


names = lambda sh: sum(map(len, getattr(sh, "ElementMap", None) or {}))

st = regen.Studio(pegs(10)).run()
check("no element names left on the part", names(st.parts["B.0"]) == 0, names(st.parts["B.0"]))
if fails:            # 40 pegs with names would use up the memory: stop here
    sys.exit(1)

t0 = time.time()
st = regen.Studio(pegs(40)).run()
dt = time.time() - t0
sh = st.parts["B.0"]
want = 200 * 60 * 8 + 40 * (math.pi * 3.5 ** 2 * 12 - math.pi * 1.5 ** 2 * 20)
check("all 162 features build", not st.errors, st.errors)
check("the volume is right", abs(sh.Volume - want) < 0.01, (sh.Volume, want))
check("it takes seconds, not minutes (%.1f s)" % dt, dt < 30, dt)

# the quick "do they touch" answer must agree with the exact distance
import Part  # noqa: E402
V = FreeCAD.Vector
plate = Part.makeBox(100, 100, 10)
ring = Part.makeCylinder(10, 10, V(50, 50, 0)).cut(Part.makeCylinder(8, 30, V(50, 50, -5)))
for name, a, b, want in (
        ("a hole through the plate", Part.makeCylinder(4, 40, V(50, 50, -20)), plate, True),
        ("a box standing on the plate", Part.makeBox(5, 5, 5, V(10, 10, 10)), plate, True),
        ("a box just above the plate", Part.makeBox(5, 5, 5, V(10, 10, 10.0005)), plate, False),
        ("a pin inside a ring, not touching", ring, Part.makeCylinder(3, 10, V(50, 50, 0)), False),
        ("a row of holes, one off the plate", Part.makeCompound([Part.makeCylinder(4, 40, V(x, 50, -20)) for x in (150, 50)]), plate, True)):
    check("touching: " + name, regen.touches(a, b) == want and (a.distToShape(b)[0] < 1e-5) == want)
sys.exit(1 if fails else 0)
