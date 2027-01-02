"""Sketches whose dimensions are formulas ("=width/2") take the variables' present values, also when no window is open.

Python twin of solve() in ui/js/solver.js (the same residuals and the same least-change steps, so both sides land on the same
shape) and of refreshDimValues in ui/js/mathx.js. tests/sketch_follow.test.mjs compares them. No FreeCAD, no numpy."""
import copy
import json
import math
from collections import OrderedDict

import mathx

EPS = 1e-9


# ------------------------------------------------------------------ the constraints, as in solver.js
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _len(v):
    return math.hypot(v[0], v[1])


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


class _Model:
    """a sketch with its unknowns in one list: x, y of every free point and the radius of every free circle and ellipse"""

    def __init__(self, sk):
        self.points, self.curves = sk["points"], {c["id"]: c for c in sk.get("curves", [])}
        self.at, self.X, self.names = {}, [], []
        for pid, p in self.points.items():
            if p.get("fixed") or pid == "O":
                continue
            self.at[pid] = len(self.X)
            self.X += [float(p["x"]), float(p["y"])]
            self.names += [(pid, "x"), (pid, "y")]
        self.ra = {}
        for c in self.curves.values():
            if c["type"] in ("circle", "ellipse") and not c.get("fixedR"):
                self.ra[c["id"]] = len(self.X)
                self.X.append(float(c["r"]))
                self.names.append((c["id"], "r"))
        extra = [{"type": "arcRadius", "c": c["id"]} for c in self.curves.values() if c["type"] == "arc"]
        extra += [{"type": "textBox", "c": c["id"]} for c in self.curves.values() if c["type"] == "text"]
        self.cons = [k for k in sk.get("cons", []) if not k.get("disabled") and not k.get("driven")] + extra

    def P(self, pid):
        i = self.at.get(pid)
        if i is None:
            p = self.points.get(pid) or {"x": 0.0, "y": 0.0}
            return (p["x"], p["y"])
        return (self.X[i], self.X[i + 1])

    def R(self, cid):
        c = self.curves[cid]
        if c["type"] in ("circle", "ellipse"):
            i = self.ra.get(cid)
            return c["r"] if i is None else self.X[i]
        return _len(_sub(self.P(c["s"]), self.P(c["c"])))

    def line(self, lid):
        c = self.curves[lid]
        a = self.P(c["p1"])
        return a, _sub(self.P(c["p2"]), a)

    def vars(self, k):
        out = {}

        def point(pid):
            i = self.at.get(pid)
            if i is not None:
                out[i] = out[i + 1] = True
        for key in ("p", "q", "p1", "p2", "pt"):
            if k.get(key):
                point(k[key])
        for key in ("l", "l1", "l2", "c", "c1", "c2", "curve"):
            c = self.curves.get(k.get(key))
            if c is None:
                continue
            for q in {"line": ("p1", "p2"), "circle": ("c",), "arc": ("c", "s", "e"), "ellipse": ("c", "a")}.get(c["type"], ()):
                point(c[q])
            if c["type"] in ("spline", "text"):
                for q in c["pts"]:
                    point(q)
            if c["id"] in self.ra:
                out[self.ra[c["id"]]] = True
        return list(out)

    def residuals(self, k):
        t, P, R, line = k["type"], self.P, self.R, self.line
        if t == "coincident":
            return _sub(P(k["p"]), P(k["q"]))
        if t in ("horizontal", "vertical"):
            i = 1 if t == "horizontal" else 0
            return (line(k["l"])[1][i],) if k.get("l") else (P(k["p"])[i] - P(k["q"])[i],)
        if t in ("parallel", "perpendicular"):
            a, b = line(k["l1"])[1], line(k["l2"])[1]
            return ((_cross if t == "parallel" else _dot)(a, b) / max(_len(a) * _len(b), EPS) * max(_len(a), 1),)
        if t == "equal":
            size = lambda c: _len(line(c)[1]) if self.curves[c]["type"] == "line" else R(c)
            return (size(k["c1"]) - size(k["c2"]),)
        if t == "midpoint":
            if k.get("l"):
                a, d = line(k["l"])
                b = (a[0] + d[0], a[1] + d[1])
            else:
                a, b = P(k["p1"]), P(k["p2"])
            m = P(k["pt"])
            return (m[0] - (a[0] + b[0]) / 2, m[1] - (a[1] + b[1]) / 2)
        if t == "onLine":
            a, d = line(k["l"])
            return (_cross(d, _sub(P(k["pt"]), a)) / max(_len(d), EPS),)
        if t == "onCircle":
            return (_len(_sub(P(k["pt"]), P(self.curves[k["c"]]["c"]))) - R(k["c"]),)
        if t == "concentric":
            return _sub(P(self.curves[k["c1"]]["c"]), P(self.curves[k["c2"]]["c"]))
        if t == "equalDistance":
            return (_len(_sub(P(k["p"]), P(k["q"]))) - _len(_sub(P(k["p1"]), P(k["p2"]))),)
        if t == "tangent":
            if k.get("c1"):
                c1, c2 = self.curves[k["c1"]], self.curves[k["c2"]]
                A, B = P(c1["c"]), P(c2["c"])
                shared = c1["type"] == "arc" and c2["type"] == "arc" and next((p for p in (c1["s"], c1["e"]) if p in (c2["s"], c2["e"])), None)
                if shared:
                    u, v = _sub(A, P(shared)), _sub(B, P(shared))
                    return (_cross(u, v) / max(_len(u), _len(v), EPS),)
                r1, r2 = R(k["c1"]), R(k["c2"])
                return (_len(_sub(A, B)) - (abs(r1 - r2) if k.get("inside") else r1 + r2),)
            a, d = line(k["l"])
            c = self.curves[k["c"]]
            if c["type"] == "arc":
                ln = self.curves[k["l"]]
                shared = next((p for p in (ln["p1"], ln["p2"]) if p in (c["s"], c["e"])), None)
                if shared:
                    return (_dot(_sub(P(shared), P(c["c"])), d) / max(_len(d), EPS),)
            return (abs(_cross(d, _sub(P(c["c"]), a))) / max(_len(d), EPS) - R(k["c"]),)
        if t == "symmetric":
            a, d = line(k["l"])
            p, q = P(k["p"]), P(k["q"])
            L = max(_len(d), EPS)
            return (_cross(d, _sub(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), a)) / L, _dot(_sub(q, p), d) / L)
        if t == "normal":
            a, d = line(k["l"])
            return (_cross(d, _sub(P(self.curves[k["c"]]["c"]), a)) / max(_len(d), EPS),)
        if t == "textBox":
            c = self.curves[k["c"]]
            A, B, C, D = [P(i) for i in c["pts"]]
            o = c.get("outline") or {}
            up, q = _sub(D, A), (o["w"] / o["h"] if o.get("h", 0) > 0 and o.get("w", 0) > 0 else 1) * (-1 if c.get("mirror") else 1)
            return (B[0] - A[0] - q * up[1], B[1] - A[1] + q * up[0], C[0] - B[0] - up[0], C[1] - B[1] - up[1])
        if t == "arcRadius":
            c = self.curves[k["c"]]
            return (_len(_sub(P(c["s"]), P(c["c"]))) - _len(_sub(P(c["e"]), P(c["c"]))),)
        if t == "distance":
            return (_len(_sub(P(k["p"]), P(k["q"]))) - k["value"],)
        if t in ("hDistance", "vDistance"):
            i = 0 if t == "hDistance" else 1
            return (abs(P(k["q"])[i] - P(k["p"])[i]) - k["value"],)
        if t == "length":
            return (_len(line(k["l"])[1]) - k["value"],)
        if t in ("pointLineDistance", "lineDistance"):
            a, d = line(k["l"] if t == "pointLineDistance" else k["l1"])
            q = P(k["pt"]) if t == "pointLineDistance" else line(k["l2"])[0]
            return (abs(_cross(d, _sub(q, a))) / max(_len(d), EPS) - k["value"],)
        if t == "diameter":
            return (2 * R(k["c"]) - k["value"],)
        if t == "radius":
            return (R(k["c"]) - k["value"],)
        if t == "angle":
            a, b = line(k["l1"])[1], line(k["l2"])[1]
            ang, want = math.atan2(abs(_cross(a, b)), _dot(a, b)), math.radians(k["value"])
            return ((min(ang, math.pi - ang) - min(want, math.pi - want)) * 20,)
        return ()


# ------------------------------------------------------------------ solving
def _system(m, cons):
    """-> (what is left of every constraint, its slopes {unknown: slope})"""
    X, r, rows = m.X, [], []
    for k, vs in cons:
        try:
            f0 = m.residuals(k)
        except (KeyError, TypeError, ValueError):
            continue
        J = [{} for _ in f0]
        for i in vs:
            was = X[i]
            X[i] = was + 1e-7
            f1 = m.residuals(k)
            X[i] = was
            for j, v in enumerate(f0):
                s = (f1[j] - v) / 1e-7
                if s:
                    J[j][i] = s
        r += f0
        rows += J
    return r, rows


def _least_change(rows, b):
    """y of (J J^T + a little) y = b: symmetric elimination, the row with the fewest neighbours first"""
    at = {}
    for a, row in enumerate(rows):
        for i in row:
            at.setdefault(i, []).append(a)
    A = []
    for a, row in enumerate(rows):
        out = {a: 1e-9}
        for i, v in row.items():
            for k in at[i]:
                out[k] = out.get(k, 0.0) + v * rows[k][i]
        A.append(out)
    y, left, order = list(b), set(range(len(b))), []
    while left:
        p = min(left, key=lambda k: len(A[k]))
        left.discard(p)
        order.append(p)
        d = A[p][p]
        near = [(k, v) for k, v in A[p].items() if k != p]
        for k, v in near:
            f, row = v / d, A[k]
            for j, w in near:
                row[j] = row.get(j, 0.0) - f * w
            row.pop(p, None)
            y[k] -= f * y[p]
    for p in reversed(order):
        v, d = y[p], A[p][p]
        for k, a in A[p].items():
            if k != p:
                v -= a * y[k]
        y[p] = v / d
    return y


def _islands(m):
    """the constraints in groups that share no unknown"""
    up = list(range(len(m.X)))

    def top(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    cons = [(k, m.vars(k)) for k in m.cons]
    for _, v in cons:
        for i in v[1:]:
            up[top(i)] = top(v[0])
    out = {}
    for k, v in cons:
        out.setdefault(top(v[0]) if v else -1, []).append((k, v))
    return out.values()


def _solve_island(m, cons):
    norm = lambda r: math.sqrt(sum(v * v for v in r))
    vs = sorted({i for _, v in cons for i in v})
    r, rows = _system(m, cons)
    res = norm(r)
    for _ in range(50):
        if res <= 1e-10:
            break
        y = _least_change(rows, [-v for v in r])
        dx = dict.fromkeys(vs, 0.0)
        for j, row in enumerate(rows):
            for i, v in row.items():
                dx[i] += v * y[j]
        was, step = {i: m.X[i] for i in vs}, 1.0
        for _ in range(12):
            for i in vs:
                m.X[i] = was[i] + step * dx[i]
            r1, rows1 = _system(m, cons)
            if norm(r1) < res:
                r, rows, res = r1, rows1, norm(r1)
                break
            step /= 2
        else:
            for i in vs:
                m.X[i] = was[i]
            break
    return res


def solve(sk):
    """Move the sketch's points (in place) until its constraints hold, as little as possible. False (and nothing moved) when
    they can't all hold."""
    m = _Model(sk)
    if not m.X:
        return True
    res = math.sqrt(sum(_solve_island(m, c) ** 2 for c in _islands(m)))
    if not res < 1e-7 * max(1.0, max(abs(v) for v in m.X)):
        return False
    for (key, what), v in zip(m.names, m.X):
        if what == "r":
            m.curves[key]["r"] = max(v, 1e-6)
        else:
            m.points[key][what] = v
    return True


# ------------------------------------------------------------------ formulas
def has_formulas(f):
    return isinstance(f, dict) and f.get("type") == "sketch" and any(k.get("expr") for k in (f.get("sketch") or {}).get("cons", []))


def set_values(sk, env):
    """the dimensions' values from their formulas (in place) -> (did any change, the first problem or None)"""
    changed, err = False, None
    for k in sk.get("cons", []):
        if not k.get("expr"):
            continue
        try:
            v = mathx.field_number(mathx.evaluate_q(k["expr"], env), "angle" if k["type"] == "angle" else "length", "That")
        except mathx.MathError as e:
            err = err or "%s: %s" % (k["expr"].lstrip("="), e)
            continue
        if abs(v - k.get("value", 0)) > 1e-9:
            k["value"], changed = v, True
    return changed, err


_done = OrderedDict()       # what was solved before: a rebuild asks for the same sketches again and again


def _current(f, before):
    """(the sketch of f at the variables' present values or None when it is there already, problem or None)"""
    env = mathx.env_of([g for g in before if isinstance(g, dict) and g.get("type") in ("variable", "configuration")])
    sk = dict(f["sketch"], cons=[dict(k) for k in f["sketch"]["cons"]])
    changed, err = set_values(sk, env)
    err = err and "Sketch dimension " + err
    if not changed:
        return None, err
    key = json.dumps([sk["points"], sk["curves"], sk["cons"]], sort_keys=True, default=str)
    if key not in _done:
        new = copy.deepcopy(sk)
        _done[key] = new if solve(new) else None
        while len(_done) > 64:
            _done.popitem(last=False)
    _done.move_to_end(key)
    if _done[key] is None:
        return None, "The sketch can't be solved with the variables' values"
    return copy.deepcopy(_done[key]), err


def followed(features):
    """The features with every sketch at its variables' present values; one that can't follow gets '__exprError', which the
    rebuild shows on it (as the window does). Returns the same list when there is nothing to do."""
    if not any(has_formulas(f) for f in features):
        return features
    out = []
    for i, f in enumerate(features):
        if has_formulas(f):
            sk, err = _current(f, features[:i])
            if sk or err:
                f = dict(f, **({"sketch": sk} if sk else {}), **({"__exprError": err} if err else {}))
        out.append(f)
    return out


def settle(features):
    """Put the solved shapes into the document's own features, for tools that read or extend a stored sketch."""
    for f, g in zip(features, followed(features)):
        if g is not f and g["sketch"] is not f["sketch"]:
            f["sketch"] = g["sketch"]
