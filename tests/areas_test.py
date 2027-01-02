"""engine/areas.py: a feature finds its sketch area again after the sketch changed. No FreeCAD, no server."""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import areas as A

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""))
    if not ok:
        fails.append(name)


def area(c, a, outer, inner=(), kind="line"):
    return ((c, 0, 0), a, A.mark({(x[1:], x[0]) for x in outer.split()}, set(inner), {x[1:]: "circle" if x[1] == "c" else kind for x in outer.split()}))


def ref(x):
    return {"kind": "region", "sketch": "S", "c": list(x[0]), "a": x[1], "b": x[2]}


BOX = "+l1 +l2 +l3 +l4"
plate, h1, h2 = area(30, 1721, BOX, ["c1", "c2"]), area(15, 28, "+c1"), area(45, 50, "+c2")
far = [area(15, 28, "+c1"), area(100, 50, "+c2"), area(66, 3821, BOX, ["c1", "c2"])]
check("a plate stays the plate", A.choose(ref(plate), far) == 2)
check("  without a mark it went by the nearest, as before", A.choose(dict(ref(plate), b=None), far) == 0)
check("a hole stays that hole", A.choose(ref(h2), far) == 1)
check("one hole more changes nothing", A.choose(ref(plate), far[:2] + [area(66, 3800, BOX, ["c1", "c2", "c3"]), area(90, 20, "+c3")]) == 2)
check("a hole that reaches the edge changes nothing", A.choose(ref(plate), [area(15, 28, "+c1"), area(60, 3700, BOX + " -c2", ["c1"]), area(100, 20, "+c2 +l2")]) == 1)
left, right = area(9, 39, "+c1 +l1"), area(11, 39, "+c1 -l1")
check("halves of a circle are told apart by their side", [A.choose(ref(x), [area(70, 39, "+c1 -l1"), area(60, 39, "+c1 +l1")]) for x in (left, right)] == [1, 0])
check("a deleted hole doesn't become the next one", A.choose(ref(h1), [area(45, 50, "+c2"), plate]) is None)
check("one drawn again in the same place is taken", A.choose(ref(h1), [area(16, 30, "+c9"), plate]) == 0)
check("the only area is taken", A.choose(ref(h1), [area(200, 900, "+l7 +l8 +l9")]) == 0)
new = dict(ref(plate), b={"k": plate[2]["k"]})
check("a sketch an agent drew again: the one most alike", A.choose(new, [area(15, 28, "+c7"), area(200, 9000, "+m1 +m2 +m3 +m4", ["c7"])]) == 1)
check("no areas", A.choose(new, []) is None)
f = [{"type": "sketch", "x": ref(h1)}, {"type": "extrude", "regions": [ref(h1)], "inputs": {"p": {"v": [ref(h2)]}}}]
check("references are found wherever they are, not in sketches", len(list(A.refs_in(f))) == 2)
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
