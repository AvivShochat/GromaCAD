"""Which area of a changed sketch is the one a feature was made from.

A sketch area is known by the curves round it: their ids, the side of each curve it lies on, and the curves of its holes. So a
plate stays the plate however far its sides move. Where it is and how big only decides between areas with the same curves, or
when its curves are not there any more. Plain Python, no FreeCAD; ui/js/areas.js has keep() for the window.

A mark ("b" of an area and of a reference to it): {"o": ["+<curve>", ...] round it, "i": [curves round its holes], "k": "line4",
the sorts of curves round it}. References from before 0.39 have none; they get it when their sketch first changes."""
import math

HOLES = 50          # ids of curves round holes kept in a mark: they only decide between areas alike


def mark(outer, inner, kinds):
    """outer: {(curve id, "+" or "-")}, inner: {curve id}, kinds: {curve id: type} -> the mark, None without any curve"""
    if not outer:
        return None
    n = {}
    for i in {i for i, _ in outer}:
        n[kinds.get(i, "")] = n.get(kinds.get(i, ""), 0) + 1
    return {"o": sorted(s + i for i, s in outer), "i": sorted(inner)[:HOLES], "k": "".join("%s%d" % x for x in sorted(n.items()))}


def _alike(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a or b else 1.0


def _far(ref, area):
    c, a = ref["c"], ref.get("a")
    d = math.sqrt(sum((x - y) ** 2 for x, y in zip(area[0], c)))
    if a is not None:       # a plate and its hole can have the same middle: the size tells them apart
        d += abs(math.sqrt(max(area[1], 0)) - math.sqrt(max(float(a), 0)))
    return d


def choose(ref, areas):
    """areas: [(centre, size, mark)] -> number of the one ref means, None when it is gone"""
    if not areas:
        return None
    every = range(len(areas))
    b = ref.get("b")
    if not b or not any(m for _, _, m in areas):
        return min(every, key=lambda i: _far(ref, areas[i]))
    bare = lambda o: [x[1:] for x in o]
    if b.get("o"):
        best = None
        for i in every:
            m = areas[i][2]
            s = _alike(bare(b["o"]), bare(m["o"])) if m else 0
            if s >= 0.3:
                # two halves of a circle have the same curves, each on its own side of the line
                k = (-round(s, 6), -_alike(b["o"], m["o"]), -_alike(b.get("i") or [], m["i"]), _far(ref, areas[i]))
                if best is None or k < best[0]:
                    best = (k, i)
        if best:
            return best[1]
    # its curves are gone. An agent that draws the whole sketch again says so (no "o"): then the most alike is meant. Otherwise
    # only one drawn again in the same place: a hole that was deleted must not turn into the next hole
    same = [i for i in every if areas[i][2] and areas[i][2]["k"] == b.get("k")]
    i = min(same or every, key=lambda i: _far(ref, areas[i]))
    near = _far(ref, areas[i]) <= math.sqrt(max(float(ref.get("a") or 0), 0))
    return i if near or len(areas) == 1 or not b.get("o") else None


def refs_in(features):
    """every reference to a sketch area in a list of features"""
    todo = [v for f in features if f.get("type") != "sketch" for v in f.values()]
    while todo:
        v = todo.pop()
        if isinstance(v, list):
            todo.extend(v)
        elif isinstance(v, dict):
            if v.get("kind") == "region" and v.get("sketch") and v.get("c"):
                yield v
            else:
                todo.extend(v.values())


def point_at(ref, area):
    """ref means this area ({"c", "a", "b"} of a rebuild) from now on"""
    ref.update(c=area["c"], a=area["a"])
    if area.get("b"):
        ref["b"] = area["b"]


def find(ref, sketches):
    """the area of a rebuild's "sketches" that ref means"""
    regs = next((s["regions"] for s in sketches or [] if s["id"] == ref["sketch"]), [])
    i = choose(ref, [(r["c"], r["a"], r.get("b")) for r in regs])
    return None if i is None else regs[i]
