"""Which point of a changed drawing view is the one a dimension was put on.

A dimension keeps the look of its view from when it was made: the points, the lines between them and the circles. When the
model has changed, the old look is matched with the present one by how the points are connected, not by which is nearest, so a
dimension on an edge follows that edge however far it moves. Where the answer is not certain there is none, and the drawing
says that the dimension lost its point: a wrong number must never look right. Plain Python, no FreeCAD."""
import hashlib
import json
import math
from collections import OrderedDict

LIMIT = 1500        # points: bigger views get no look (it would be saved with the document)
ROUNDS = 6
NEAR = 1e-3         # the same place, in model mm


def make(polylines, circles):
    """-> {"id", "p": [[x, y]], "e": [[i, j, 0 straight | 1 curved]], "c": [[i, radius, full]], "m": [points in the middle of
    a straight line]} or None for a very big view"""
    pts, cells = [], {}

    def at(q):
        cx, cy = math.floor(q[0] / NEAR), math.floor(q[1] / NEAR)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for k in cells.get((cx + i, cy + j), ()):
                    if math.hypot(pts[k][0] - q[0], pts[k][1] - q[1]) < NEAR:
                        return k
        pts.append([round(q[0], 5), round(q[1], 5)])
        cells.setdefault((cx, cy), []).append(len(pts) - 1)
        return len(pts) - 1
    edges = set()
    for pl in polylines:
        i, j = at(pl[0]), at(pl[-1])
        if len(pts) > LIMIT:
            return None
        if i != j:
            edges.add((min(i, j), max(i, j), 0 if len(pl) == 2 else 1))
    rings = sorted([at(c), round(c[2], 4), 1 if c[3] else 0] for c in circles)
    if len(pts) > LIMIT:
        return None
    # a line is often cut in pieces where another edge passes in front of it: those cuts come and go
    near = [set() for _ in pts]
    for i, j, k in edges:
        near[i].add((j, k))
        near[j].add((i, k))
    middle = []
    for i, n in enumerate(near):
        if len(n) < 2 or any(k for _, k in n):
            continue
        d = [(pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]) for j, _ in n]
        u = max(d, key=lambda v: math.hypot(*v))
        L = math.hypot(*u)
        if any(abs(u[0] * v[1] - u[1] * v[0]) / L > NEAR for v in d):
            continue
        ahead = [(math.hypot(*v), j) for v, (j, _) in zip(d, n) if u[0] * v[0] + u[1] * v[1] > 0]
        back = [(math.hypot(*v), j) for v, (j, _) in zip(d, n) if u[0] * v[0] + u[1] * v[1] < 0]
        if not ahead or not back:
            continue
        for j, k in n:
            near[j].discard((i, k))
        a, b = max(ahead)[1], max(back)[1]
        for x, far in [(j, b) for _, j in ahead] + [(j, a) for _, j in back]:
            near[x].add((far, 0))
            near[far].add((x, 0))
        near[i] = set()
        middle.append(i)
    out = {"p": pts, "e": sorted([i, j, k] for i, n in enumerate(near) for j, k in n if i < j), "c": rings, "m": middle}
    out["id"] = hashlib.sha1(json.dumps([out["p"], out["e"], out["c"]]).encode()).hexdigest()[:12]
    return out


def find(look, q, tol=2 * NEAR):
    """number of the look's point at q, or None"""
    best = min(range(len(look["p"])), key=lambda i: _far(look["p"][i], q), default=None)
    return best if best is not None and _far(look["p"][best], q) < tol else None


def _far(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class _Graph:
    def __init__(self, look):
        self.p = look["p"]
        self.out = [{} for _ in self.p]           # {(curved, which way): [neighbours]}
        for i, j, k in look["e"]:
            dx, dy = self.p[j][0] - self.p[i][0], self.p[j][1] - self.p[i][1]
            L = math.hypot(dx, dy) * 1e-3
            sx, sy = (dx > L) - (dx < -L), (dy > L) - (dy < -L)
            self.out[i].setdefault((k, sx, sy), []).append(j)
            self.out[j].setdefault((k, -sx, -sy), []).append(i)
        self.rings = [[] for _ in self.p]
        for i, r, full in look["c"]:
            self.rings[i].append((r, full))
        self.middle = set(look.get("m") or ())
        xs, ys = [q[0] for q in self.p] or [0], [q[1] for q in self.p] or [0]
        self.box = (min(xs), min(ys), max(xs), max(ys))

    def labels(self, names):
        """for every round the kind of each point: first what starts there, then also what its neighbours are like"""
        name = lambda t: names.setdefault(t, len(names))
        now = [name(("middle",) if i in self.middle else (tuple(sorted((d, len(n)) for d, n in o.items())), len(r), sum(f for _, f in r)))
               for i, (o, r) in enumerate(zip(self.out, self.rings))]
        rounds = [now]
        for _ in range(ROUNDS):
            now = [name((now[i], tuple(sorted((d, tuple(sorted(now[j] for j in n))) for d, n in o.items())))) for i, o in enumerate(self.out)]
            rounds.append(now)
        return rounds


class Match:
    """The points of an old look found again in a new one: point(i) -> number in the new look, or None when not certain"""

    def __init__(self, old, new):
        self.a, self.b, self.to, self.back = _Graph(old), _Graph(new), {}, {}
        names = {}
        self.la, self.lb = self.a.labels(names), self.b.labels(names)
        here = {}
        for j, q in enumerate(self.b.p):
            here.setdefault((round(q[0] / NEAR), round(q[1] / NEAR)), []).append(j)
        self.still = {}                            # old point -> the new point of the same sort in exactly the same place
        for i, q in enumerate(self.a.p):
            x, y = round(q[0] / NEAR), round(q[1] / NEAR)
            got = [j for u in (-1, 0, 1) for v in (-1, 0, 1) for j in here.get((x + u, y + v), ()) if _far(self.b.p[j], q) < NEAR and self.lb[0][j] == self.la[0][i]]
            if got:
                self.still[i] = got[0]
        for k in range(ROUNDS, -1, -1):
            for o, n in self.groups(k):
                if len(o) == len(n) == 1 and self.still.get(o[0], n[0]) == n[0]:
                    self.pair(o[0], n[0])
            self.spread()
        for k in range(ROUNDS, -1, -1):
            for o, n in self.groups(k):
                if len(o) == len(n) > 1:
                    for i, j in self.assign(o, n):
                        self.pair(i, j)
            self.spread()
        for o, n in self.groups(0):                # some came or went: the others count only if they stayed where they were
            stay = [(i, self.still[i]) for i in o if self.still.get(i) in n]
            if len(stay) >= min(len(o), len(n)):
                for i, j in stay:
                    self.pair(i, j)

    def groups(self, k):
        o, n = {}, {}
        for i, t in enumerate(self.la[k]):
            if i not in self.to:
                o.setdefault(t, []).append(i)
        for j, t in enumerate(self.lb[k]):
            if j not in self.back:
                n.setdefault(t, []).append(j)
        return [(v, n[t]) for t, v in o.items() if t in n and v[0] not in self.a.middle]

    def pair(self, i, j):
        if i not in self.to and j not in self.back:
            self.to[i], self.back[j] = j, i

    def spread(self):
        """from a pair along lines that only go one way, to the next pair"""
        todo = list(self.to.items())
        while todo:
            i, j = todo.pop()
            for d, n in self.a.out[i].items():
                m = self.b.out[j].get(d, ())
                if len(n) == len(m) == 1 and n[0] not in self.to and m[0] not in self.back and self.la[0][n[0]] == self.lb[0][m[0]] \
                        and self.still.get(n[0], m[0]) == m[0]:
                    self.pair(n[0], m[0])
                    todo.append((n[0], m[0]))

    def assign(self, o, n):
        """points of one sort, as many as before: each to the one in the same order, [] when that isn't clear"""
        P, Q = self.a.p, self.b.p
        if all(self.still.get(i) in n for i in o):
            return [(i, self.still[i]) for i in o]
        size = lambda g, i: tuple(sorted(g.rings[i]))
        so, sn = {}, {}
        for i in o:
            so.setdefault(size(self.a, i), []).append(i)
        for j in n:
            sn.setdefault(size(self.b, j), []).append(j)
        if len(so) > 1 and {s: len(v) for s, v in so.items()} == {s: len(v) for s, v in sn.items()}:
            return [x for s, v in so.items() for x in ([(v[0], sn[s][0])] if len(v) == 1 else self.assign(v, sn[s]))]
        frame = lambda pts: (min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))
        fo, fn = frame([P[i] for i in o]), frame([Q[j] for j in n])
        rel = lambda q, f: ((q[0] - f[0]) / ((f[2] - f[0]) or 1.0), (q[1] - f[1]) / ((f[3] - f[1]) or 1.0))
        key = lambda q, f: tuple(round(x, 3) for x in rel(q, f))
        spots = {key(Q[j], fn): j for j in n}
        whole = [(i, spots.get(key(P[i], fo))) for i in o]
        scaled = len(o) > 2 and len(spots) == len(n) and len({j for _, j in whole}) == len(o) and all(j is not None for _, j in whole)
        if scaled:
            got = whole
        elif len(o) <= 40:
            plain = _cheapest([[_far(P[i], Q[j]) ** 2 for j in n] for i in o])
            shape = _cheapest([[_far(rel(P[i], self.a.box), rel(Q[j], self.b.box)) ** 2 for j in n] for i in o])
            if plain != shape:
                return []
            got = [(i, n[c]) for i, c in zip(o, plain)]
        else:
            return []
        if any(self.still.get(i, j) != j for i, j in got):
            # one has come to lie where another was: a pattern with a new spacing, or one taken away and one added?
            wider = any(abs((fo[k + 2] - fo[k]) - (fn[k + 2] - fn[k])) > NEAR for k in (0, 1))
            if not (scaled and wider):
                return []
        return got

    def point(self, i):
        j = self.to.get(i)
        if j is None:
            return self.still.get(i) if i in self.a.middle else None
        for d, n in self.a.out[i].items():         # its neighbours must be its neighbours still
            for x in n:
                y = self.to.get(x)
                if y is not None and y not in self.b.out[j].get(d, ()) and len(self.b.out[j].get(d, ())) == len(n):
                    return None
        return j

    def ring(self, i, r):
        """new radius of the circle of radius r round old point i -> (new point, radius) or None"""
        j = self.point(i)
        if j is None:
            return None
        was, now = sorted({q for q, _ in self.a.rings[i]}), sorted({q for q, _ in self.b.rings[j]})
        if not was or not now:
            return None
        k = min(range(len(was)), key=lambda x: abs(was[x] - r))
        if len(was) == len(now):
            return j, now[k]
        same = [q for q in now if abs(q - was[k]) < NEAR]
        return (j, same[0]) if same else None


def _cheapest(cost):
    """the assignment of rows to columns with the smallest sum (Hungarian method) -> column of each row"""
    n = len(cost)
    u, v, row, way = [0.0] * (n + 1), [0.0] * (n + 1), [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        row[0], j0 = i, 0
        low, used = [math.inf] * (n + 1), [False] * (n + 1)
        while True:
            used[j0] = True
            i0, step, j1 = row[j0], math.inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    c = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if c < low[j]:
                        low[j], way[j] = c, j0
                    if low[j] < step:
                        step, j1 = low[j], j
            for j in range(n + 1):
                if used[j]:
                    u[row[j]] += step
                    v[j] -= step
                else:
                    low[j] -= step
            j0 = j1
            if row[j0] == 0:
                break
        while j0:
            row[j0], j0 = row[way[j0]], way[j0]
    out = [0] * n
    for j in range(1, n + 1):
        out[row[j] - 1] = j - 1
    return out


_kept = OrderedDict()


def match(old, new):
    k = (old.get("id"), new.get("id"))
    if k not in _kept:
        _kept[k] = Match(old, new)
        while len(_kept) > 32:
            _kept.popitem(last=False)
    _kept.move_to_end(k)
    return _kept[k]


# ------------------------------------------------------------------ a dimension
def _cross(a, b, c, d):
    """where the lines a-b and c-d meet, or None"""
    den = (a[0] - b[0]) * (c[1] - d[1]) - (a[1] - b[1]) * (c[0] - d[0])
    if abs(den) < 1e-9 * max(1e-9, _far(a, b) * _far(c, d)):
        return None
    t = ((a[0] - c[0]) * (c[1] - d[1]) - (a[1] - c[1]) * (c[0] - d[0])) / den
    return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]


def _far_end(look, i, c):
    """the other end of a straight line from point i that runs along c (the corner of an angle)"""
    P = look["p"]
    for a, b, k in look["e"]:
        if k == 0 and i in (a, b):
            j = b if a == i else a
            L = _far(P[i], P[j])
            if abs((P[j][0] - P[i][0]) * (c[1] - P[i][1]) - (P[j][1] - P[i][1]) * (c[0] - P[i][0])) / L < 5 * NEAR:
                return j
    return None


def follow(d, looks, look, snaps, circles, tol):
    """Where a dimension's points are now -> ({"a", "b", "c", "r"}, None, or "lost" / "moved" when a person has to check it)"""
    old = (looks or {}).get(d.get("look")) if look else None
    m = match(old, look) if old else None
    bad = []

    def nearest(p, need=True):
        q = min(snaps or [], key=lambda q: _far(p, q), default=None)
        if q is None or _far(p, q) >= tol:
            bad.extend(["lost"] if need else [])
            return list(p)
        if _far(p, q) > 2 * NEAR:
            if not need:
                return list(p)
            bad.append("moved")
        return list(q)

    def point(p, need=True):
        i = find(old, p) if m else None
        if i is None:
            return nearest(p, need)
        j = m.point(i)
        if j is None:
            n = len(bad)
            q = nearest(p)
            del bad[n:]
            bad.append("lost")
            return q
        return list(look["p"][j])
    k = d.get("kind")
    if k in ("diameter", "radius"):
        c, r = d.get("c") or d.get("a"), float(d.get("r") or 0)
        i = find(old, c) if m else None
        got = m.ring(i, r) if i is not None else None
        if got:
            return {"c": list(look["p"][got[0]]), "r": got[1]}, None
        q = min(circles or [], key=lambda q: _far(c, q) + abs((r or q[2]) - q[2]) * 0.5, default=None)
        if q is None or _far(c, q) + abs((r or q[2]) - q[2]) * 0.5 >= tol + r * 0.5:
            return {"c": list(c[:2]), "r": r or 1.0}, "lost"
        same = _far(c, q) < 2 * NEAR and (not r or abs(r - q[2]) < 2 * NEAR)
        return {"c": list(q[:2]), "r": q[2]}, "lost" if i is not None else None if same else "moved"
    out = {"a": point(d["a"]), "b": point(d["b"])}
    if k == "angle":
        c = d["c"]
        i = find(old, c) if m else None
        j = m.point(i) if i is not None else None
        if j is not None:
            out["c"] = list(look["p"][j])
        elif m and not bad:             # the corner where two lines would meet
            ends = []
            for p in (d["a"], d["b"]):
                i = find(old, p)
                e = _far_end(old, i, c) if i is not None else None
                ends += [m.point(i) if i is not None else None, m.point(e) if e is not None else None]
            q = _cross(*(look["p"][x] for x in ends)) if None not in ends else None
            out["c"] = q or list(c)
            if q is None:
                bad.append("lost")
        else:
            out["c"] = point(c, False)
    return out, "lost" if "lost" in bad else bad[0] if bad else None


def drop_unused(tab):
    """a drawing keeps only the looks its dimensions still need"""
    used = {d.get("look") for d in tab.get("dims") or []}
    if tab.get("looks"):
        tab["looks"] = {k: v for k, v in tab["looks"].items() if k in used}
