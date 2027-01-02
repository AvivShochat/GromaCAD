"""plugins/drawings/engine/anchors.py: a dimension finds its points again after the model changed, or says that it can't;
so do balloons, note arrows, section lines and detail circles.
No FreeCAD, no server."""
import importlib.util, os, sys

spec = importlib.util.spec_from_file_location("anchors", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "drawings", "engine", "anchors.py"))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""))
    if not ok:
        fails.append(name)


def poly(*pts):
    return [[pts[i], pts[(i + 1) % len(pts)]] for i in range(len(pts))]


def box(x, y, w, h):
    return poly((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def view(lines, holes=()):
    look = A.make(lines, [(x, y, r, 1) for x, y, r in holes])
    return look, [q for q in look["p"]], [[x, y, r, 1] for x, y, r in holes]


def dim(old, new, tol=6, **d):
    """-> (value, what it says)"""
    now, why = A.follow(dict(d, look=old[0]["id"]), {old[0]["id"]: old[0]}, *new, tol)
    k = d["kind"]
    if k in ("diameter", "radius"):
        return (round(now["r"], 3), tuple(now["c"])), why
    return round(abs(now["b"][0] - now["a"][0]) if k == "h" else abs(now["b"][1] - now["a"][1]), 3), why


W = dict(kind="h", a=[0, 0], b=[40, 0])
plate = view(box(0, 0, 40, 20), [(10, 10, 3), (30, 10, 3)])
check("nothing changed", dim(plate, plate, **W) == (40, None))
check("a far longer plate is followed", dim(plate, view(box(0, 0, 200, 20), [(50, 10, 3), (150, 10, 3)]), **W) == (200, None))
H = dict(kind="h", a=[0, 0], b=[30, 10])
check("so is its second hole", dim(plate, view(box(0, 0, 60, 20), [(15, 10, 3), (45, 10, 3)]), **H) == (45, None), dim(plate, view(box(0, 0, 60, 20), [(15, 10, 3), (45, 10, 3)]), **H))
# a hole comes to lie where the other was: which one is it?
r = dim(plate, view(box(0, 0, 40, 20), [(30, 10, 3), (36, 10, 3)]), **H)
check("one hole where the other was is not taken for it in silence", r[1] is not None or r[0] == 36, r)
check("a hole taken away is said", dim(plate, view(box(0, 0, 40, 20), [(10, 10, 3)]), **H)[1] == "lost")
check("holes that stay are kept when one is added", dim(plate, view(box(0, 0, 40, 20), [(10, 10, 3), (30, 10, 3), (20, 5, 3)]), **H) == (30, None))
D = dict(kind="diameter", c=[30, 10], r=3)
check("a diameter follows its hole", dim(plate, view(box(0, 0, 60, 20), [(15, 10, 5), (45, 10, 5)]), **D) == ((5, (45, 10)), None))
odd = view(box(0, 0, 40, 20), [(10, 10, 3), (30, 10, 4)])
check("holes of different size are told apart when they pass each other", dim(odd, view(box(0, 0, 60, 20), [(50, 10, 3), (20, 10, 4)]), **dict(D, r=4)) == ((4, (20, 10)), None))
# a step that moves past the place where another corner was
step = lambda a, b: view(poly((0, 0), (60, 0), (60, 10), (b, 10), (b, 20), (a, 20), (a, 30), (0, 30)))
S = dict(kind="h", a=[0, 30], b=[20, 30])
check("the edge of a step is followed", dim(step(20, 40), step(38, 50), **S) == (38, None), dim(step(20, 40), step(38, 50), **S))
check("  also close to where the other one was", dim(step(20, 40), step(39, 55), **S) == (39, None))
# a corner that is rounded is not there any more
cut = view([[(0, 0), (40, 0)], [(40, 0), (40, 15)], [(40, 15), (38, 18), (35, 20)], [(35, 20), (0, 20)], [(0, 20), (0, 0)]])
bare = view(box(0, 0, 40, 20))
check("a corner that was rounded off is said", dim(bare, cut, kind="v", a=[40, 0], b=[40, 20])[1] == "lost")
check("  the other corners are kept", dim(bare, cut, **W) == (40, None))
# a line cut in two by an edge passing in front of it is still one line
check("a line that is now drawn in pieces", dim(bare, view([[(0, 0), (25, 0)], [(25, 0), (70, 0)], [(70, 0), (70, 20)], [(70, 20), (0, 20)], [(0, 20), (0, 0)]]), **W) == (70, None))
grid = lambda p, n: view(box(-10, -10, 200, 100), [(i * p, j * 10, 2) for i in range(n) for j in range(3)])
G = dict(kind="h", a=[0, 0], b=[20, 0])
check("a pattern with twice the spacing", dim(grid(10, 5), grid(20, 5), **G) == (40, None), dim(grid(10, 5), grid(20, 5), **G))
check("a pattern that has moved on by one place asks", dim(grid(10, 5), view(box(-10, -10, 200, 100), [(10 + i * 10, j * 10, 2) for i in range(5) for j in range(3)]), **G)[1] == "lost")
wedge = lambda h: view(poly((0, 0), (40, 0), (30, h), (10, h)))
now, why = A.follow(dict(kind="angle", c=[20, 40], a=[0, 0], b=[40, 0], look=wedge(20)[0]["id"]), {wedge(20)[0]["id"]: wedge(20)[0]}, *wedge(30), 6)
check("the corner of an angle where two lines would meet", why is None and abs(now["c"][0] - 20) < 1e-6 and abs(now["c"][1] - 60) < 1e-6, (now, why))
# drawings from before
new = view(box(0, 0, 43, 20))
now, why = A.follow(W, None, *new, 6)
check("an older drawing says when a point was only near", why == "moved" and now["b"] == [43, 0], (now, why))
check("  and nothing when it is where it was", A.follow(W, None, *bare, 6)[1] is None)
check("  and that nothing is near", A.follow(W, None, *view(box(0, 0, 90, 20)), 6)[1] == "lost")
# ---- arrows, balloons, section lines, detail circles
near = lambda a, b: len(a) == len(b) and all(abs(x - y) < 1e-3 for x, y in zip(a, b))
tip = lambda old, new, *q: A.place(old[0], new[0], q, 1.0)
wide, one = view(box(0, 0, 80, 20), [(10, 10, 3), (66, 10, 6)]), view(box(0, 0, 40, 20), [(10, 10, 3)])


def goes(name, got, want):
    check(name, got[1] and near(got[0], want), got)


def asks(name, got, stays):
    check(name, not got[1] and near(got[0], stays), got)


goes("an arrow on a corner goes with it", tip(plate, wide, 40, 20), [80, 20])
goes("one on the edge of a hole stays on that edge", tip(plate, wide, 33, 10), [72, 10])
goes("  also when it was only near it", tip(plate, wide, 33.5, 10), [72.5, 10])
goes("one inside a hole stays in it", tip(plate, wide, 31.5, 10), [69, 10])
goes("one on an edge keeps its part of the way", tip(plate, wide, 20, 20), [40, 20])
goes("one on a face stays between the same things", tip(plate, wide, 20, 10), [38, 10])
goes("one on a part that is moved as a whole goes along", tip(plate, view(box(7, 5, 40, 20), [(17, 15, 3), (37, 15, 3)]), 21, 4), [28, 9])
asks("one whose hole is gone says so", tip(plate, one, 33, 10), [33, 10])
goes("  the others stay", tip(plate, one, 13, 10), [13, 10])
goes("a corner rounded elsewhere on its edge doesn't matter", tip(bare, cut, 40, 8), [40, 8])
goes("a hole added elsewhere doesn't matter", tip(bare, plate, 20, 4), [20, 4])
check("without a look it stays", A.place(None, wide[0], [33, 10], 1) == ([33, 10], True))
check("a view that grew too big to compare asks", A.place(plate[0], None, [33, 10], 1)[1] is False)
line = lambda old, new, *p: (lambda r: ([*r[0][0], *r[0][1]], r[1]))(A.cut(old[0], new[0], p[:2], p[2:], 1.0))
goes("a section through a hole goes with it", line(plate, wide, 30, -5, 30, 25), [66, -5, 66, 25])
goes("  beside its middle, too", line(plate, wide, 31, -5, 31, 25), [68, -5, 68, 25])
goes("one along both holes", line(plate, view(box(0, 0, 40, 30), [(10, 18, 3), (30, 18, 3)]), -5, 10, 45, 10), [-5, 18, 45, 18])
asks("  says so when they no longer lie on a line", line(plate, view(box(0, 0, 40, 30), [(10, 18, 3), (30, 10, 4)]), -5, 10, 45, 10), [-5, 10, 45, 10])
asks("one whose hole is gone says so", line(plate, one, 30, -5, 30, 25), [30, -5, 30, 25])
goes("one between the holes stays between them", line(plate, wide, 20, -5, 20, 25), [38, -5, 38, 25])
goes("one across the middle of a plate stays in the middle", line(bare, view(box(0, 0, 40, 50)), -5, 10, 45, 10), [-5, 25, 45, 25])
got = line(plate, view(box(0, 0, 40, 40), [(10, 10, 3), (30, 30, 3)]), 10, 10, 30, 10)
check("a level one stays level or asks", not got[1], got)
slant = view(box(0, 0, 40, 40), [(10, 10, 3), (30, 30, 3)])
got = line(slant, view(box(0, 0, 60, 40), [(10, 10, 3), (50, 30, 3)]), 5, 5, 35, 35)
check("a slanted one turns with its two holes", got[1] and all(abs((y - 10) * 40 - (x - 10) * 20) < 0.01 for x, y in (got[0][:2], got[0][2:])) and got[0][2] > got[0][0], got)
ring = lambda old, new, x, y, r: A.circle(old[0], new[0], [x, y], r, 1.0)
goes("a detail round a hole goes with it", ring(plate, wide, 30, 10, 6), [66, 10])
goes("  also when it isn't round its middle", ring(plate, wide, 31, 11, 6), [67, 11])
goes("one round a corner goes with it", ring(plate, wide, 39, 19, 4), [79, 19])
asks("one whose hole is gone says so", ring(plate, one, 31, 11, 6), [31, 11])
tab = {"dims": [{"look": "a"}], "balloons": [{"look": "c", "view": "V"}], "views": [{"kind": "detail", "look": "d"}, {"kind": "base"}], "notes": [{"leader": {"look": "e"}}, {}],
       "looks": {k: 1 for k in "abcde"}}
A.drop_unused(tab)
check("looks nobody needs are dropped", sorted(tab["looks"]) == ["a", "c", "d", "e"])
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
