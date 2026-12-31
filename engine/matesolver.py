"""Mechanism solver: moves the free motions of an assembly's mates until closed loops of mates close and tangent
faces touch. Twin of ui/js/matesolver.js (read the notes there): the same steps in the same order, so the window and
the engine always agree. tests/mates_cases.json runs through both. Pure math: no FreeCAD, no numpy.

Matrices are row-major lists of 12 numbers [r00 r01 r02 tx  r10 r11 r12 ty  r20 r21 r22 tz]."""
import math
from math import atan2, cos, floor, hypot, pi, sin, sqrt

RAD = pi / 180
INF = float("inf")

# ---------------------------------------------------------------- rigid matrices
IDENT = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]


def mul(A, B):
    o = []
    for i in (0, 4, 8):
        a, b, c = A[i], A[i + 1], A[i + 2]
        o += [a * B[0] + b * B[4] + c * B[8], a * B[1] + b * B[5] + c * B[9], a * B[2] + b * B[6] + c * B[10],
              a * B[3] + b * B[7] + c * B[11] + A[i + 3]]
    return o


def inv(M):
    a, b, c, x, d, e, f, y, g, h, i, z = M
    return [a, d, g, -(a * x + d * y + g * z), b, e, h, -(b * x + e * y + h * z), c, f, i, -(c * x + f * y + i * z)]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def point(M, p):
    return [M[i] * p[0] + M[i + 1] * p[1] + M[i + 2] * p[2] + M[i + 3] for i in (0, 4, 8)]


def dirn(M, p):
    return [M[i] * p[0] + M[i + 1] * p[1] + M[i + 2] * p[2] for i in (0, 4, 8)]


def pos(M):
    return [M[3], M[7], M[11]]


def elem(kind, axis, v):
    """one elementary motion: 't'ranslate along or 'r'otate about x/y/z"""
    if kind == "t":
        M = IDENT[:]
        M[3 + 4 * axis] = v
        return M
    c, s = cos(v), sin(v)
    if axis == 0:
        return [1.0, 0.0, 0.0, 0.0, 0.0, c, -s, 0.0, 0.0, s, c, 0.0]
    if axis == 1:
        return [c, 0.0, s, 0.0, 0.0, 1.0, 0.0, 0.0, -s, 0.0, c, 0.0]
    return [c, -s, 0.0, 0.0, s, c, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]


def moved(M, w, v, c):
    """move a matrix by a small world twist: turn by w about the world point c, then shift by v"""
    a = sqrt(dot(w, w))
    R = IDENT[:]
    if a > 1e-15:
        x, y, z = w[0] / a, w[1] / a, w[2] / a
        s, k = sin(a), cos(a)
        t = 1 - k
        R = [t * x * x + k, t * x * y - s * z, t * x * z + s * y, 0.0, t * x * y + s * z, t * y * y + k, t * y * z - s * x, 0.0,
             t * x * z - s * y, t * y * z + s * x, t * z * z + k, 0.0]
    d = dirn(R, c)
    R[3], R[7], R[11] = c[0] - d[0] + v[0], c[1] - d[1] + v[1], c[2] - d[2] + v[2]
    return ortho(mul(R, M))


def ortho(M):
    x, y = [M[0], M[4], M[8]], [M[1], M[5], M[9]]
    n = sqrt(dot(x, x))
    x = [q / n for q in x]
    d = dot(x, y)
    y = [q - d * x[i] for i, q in enumerate(y)]
    n = sqrt(dot(y, y))
    y = [q / n for q in y]
    z = cross(x, y)
    return [x[0], y[0], z[0], M[3], x[1], y[1], z[1], M[7], x[2], y[2], z[2], M[11]]


def rot_err(P, Q):
    """rotation vector that turns the axes of P into those of Q (world frame)"""
    def R(i, j):
        return Q[4 * i] * P[4 * j] + Q[4 * i + 1] * P[4 * j + 1] + Q[4 * i + 2] * P[4 * j + 2]
    v = [R(2, 1) - R(1, 2), R(0, 2) - R(2, 0), R(1, 0) - R(0, 1)]
    s, c = sqrt(dot(v, v)), R(0, 0) + R(1, 1) + R(2, 2) - 1
    if s < 1e-7 and c > 0:
        return [v[0] / 2, v[1] / 2, v[2] / 2]
    if s < 1e-7:            # half a turn: the axis is the largest column of R + I
        b = 0
        for i in (1, 2):
            if R(i, i) > R(b, b):
                b = i
        a = [R(i, b) + (1 if i == b else 0) for i in range(3)]
        n = sqrt(dot(a, a))
        return [q / n * pi for q in a]
    k = atan2(s, c) / s
    return [v[0] * k, v[1] * k, v[2] * k]


# ---------------------------------------------------------------- mates
MATE_OPS = {
    "fastened": [], "revolute": [("r", 2, "rz")], "slider": [("t", 2, "tz")], "cylindrical": [("r", 2, "rz"), ("t", 2, "tz")],
    "pinSlot": [("t", 0, "tx"), ("r", 2, "rz")], "planar": [("t", 0, "tx"), ("t", 1, "ty"), ("r", 2, "rz")],
    "parallel": [("t", 0, "tx"), ("t", 1, "ty"), ("t", 2, "tz"), ("r", 2, "rz")],
    "ball": [("r", 2, "rz"), ("r", 1, "ry"), ("r", 0, "rx")], "screw": [("r", 2, "rz")],
}
FLIP = [1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0]


def extract(m, F):
    """free motion values (radians, mm) that best give the relative pose F"""
    rz = atan2(F[4], F[0])
    t = m["type"]
    if t == "revolute":
        return {"rz": rz}
    if t == "slider":
        return {"tz": F[11]}
    if t == "cylindrical":
        return {"rz": rz, "tz": F[11]}
    if t == "pinSlot":
        return {"tx": F[3], "rz": rz}
    if t == "planar":
        return {"tx": F[3], "ty": F[7], "rz": rz}
    if t == "parallel":
        return {"tx": F[3], "ty": F[7], "tz": F[11], "rz": rz}
    if t == "ball":
        return {"rz": rz, "ry": math.asin(max(-1.0, min(1.0, -F[8]))), "rx": atan2(F[9], F[10])}
    if t == "screw":
        return {"rz": rz + 2 * pi * floor((F[11] / m["lead"] * 2 * pi - rz) / (2 * pi) + 0.5) if m.get("lead") else rz}
    return {}


# ---------------------------------------------------------------- contacts (tangent mate); surfaces as in matesolver.js
RANK = {"plane": 0, "prof": 1, "cyl": 2, "sph": 3, "cone": 4}
PAIRS = {("plane", "plane"), ("plane", "prof"), ("plane", "cyl"), ("plane", "sph"), ("plane", "cone"), ("prof", "cyl"), ("prof", "sph"),
         ("cyl", "cyl"), ("cyl", "sph"), ("sph", "sph")}


def can_touch(a, b):
    return (a["t"], b["t"]) in PAIRS or (b["t"], a["t"]) in PAIRS


def unit(a):
    n = sqrt(dot(a, a)) or 1.0
    return [a[0] / n, a[1] / n, a[2] / n]


def place(M, s):
    out = dict(s, o=point(M, s["o"]))
    if s.get("z"):
        out["z"] = unit(dirn(M, s["z"]))
    if s.get("x"):
        out["x"] = dirn(M, s["x"])
    return out


def hermite(p, q, h, u):
    u2 = u * u
    u3 = u2 * u
    a, b, c, d = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, 3 * u2 - 2 * u3, u3 - u2
    return (a * p[0] + b * h * p[2] + c * q[0] + d * h * q[2], a * p[1] + b * h * p[3] + c * q[1] + d * h * q[3])


GOLD = (sqrt(5) - 1) / 2


def outline_min(s, f):
    pts = s["pts"]
    n = len(pts)
    best, fb = 0, INF
    for i in range(n):
        v = f(pts[i])
        if v < fb:
            fb, best = v, i
    at = (best, 0.0, fb)
    for i in (best - 1, best):
        if not s.get("closed") and (i < 0 or i >= n - 1):
            continue
        p, q = pts[(i + n) % n], pts[(i + 1) % n]
        h = hypot(q[0] - p[0], q[1] - p[1])
        if h < 1e-12:
            continue
        lo, hi = 0.0, 1.0
        u1, u2 = hi - GOLD, lo + GOLD
        f1, f2 = f(hermite(p, q, h, u1)), f(hermite(p, q, h, u2))
        for _ in range(44):
            if f1 < f2:
                hi, u2, f2 = u2, u1, f1
                u1 = hi - GOLD * (hi - lo)
                f1 = f(hermite(p, q, h, u1))
            else:
                lo, u1, f1 = u1, u2, f2
                u2 = lo + GOLD * (hi - lo)
                f2 = f(hermite(p, q, h, u2))
        u = (lo + hi) / 2
        v = f(hermite(p, q, h, u))
        if v < at[2]:
            at = ((i + n) % n, u, v)
    return at


def outline_dist(s, c):
    """signed distance of a world point to an outline (> 0 on the free side)"""
    y = cross(s["z"], s["x"])
    d = [c[k] - s["o"][k] for k in range(3)]
    px, py = dot(d, s["x"]), dot(d, y)
    i, u, v = outline_min(s, lambda q: (q[0] - px) ** 2 + (q[1] - py) ** 2)
    a, b = s["pts"][i], s["pts"][(i + 1) % len(s["pts"])]
    h = hypot(b[0] - a[0], b[1] - a[1])
    q = hermite(a, b, h, u) if u > 0 else a
    t0, t1 = a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u
    side = t1 * (px - q[0]) - t0 * (py - q[1])
    return (-1 if side < 0 else 1) * sqrt(max(0.0, v))


def perp(z, v):
    d = dot(z, v)
    return [v[0] - d * z[0], v[1] - d * z[1], v[2] - d * z[2]]


def contact_err(A, B, flip, L):
    """what is left to fix (mm; tilts times L) for two placed surfaces to touch; flip: the other side"""
    if RANK[A["t"]] > RANK[B["t"]]:
        A, B = B, A
    ao, bo, az, bz = A["o"], B["o"], A.get("z"), B.get("z")
    d = [bo[0] - ao[0], bo[1] - ao[1], bo[2] - ao[2]]
    sg = -1 if flip else 1
    k = (A["t"], B["t"])
    if k == ("plane", "plane"):
        return [(bz[i] + sg * az[i]) * L for i in range(3)] + [dot(az, d)]
    if k == ("plane", "cyl"):
        return [dot(az, bz) * L, dot(az, d) - sg * abs(B["r"])]
    if k == ("plane", "sph"):
        return [dot(az, d) - sg * abs(B["r"])]
    if k == ("plane", "cone"):
        return [(dot(az, bz) - sg * sin(B["a"])) * L, dot(az, d)]
    if k == ("plane", "prof"):
        y = cross(bz, B["x"])
        nx, ny = dot(az, B["x"]) * sg, dot(az, y) * sg
        return [dot(az, bz) * L, sg * outline_min(B, lambda p: nx * p[0] + ny * p[1])[2] + dot(az, d)]
    if k == ("prof", "cyl"):
        return [q * L for q in perp(az, bz)] + [outline_dist(A, bo) - sg * abs(B["r"])]
    if k == ("prof", "sph"):
        return [outline_dist(A, bo) - sg * abs(B["r"])]
    if k not in PAIRS:
        return []
    apart = abs(A["r"] - B["r"]) if flip else abs(A["r"] + B["r"])
    if k == ("cyl", "cyl"):
        q = perp(az, d)
        return [x * L for x in perp(az, bz)] + [sqrt(dot(q, q)) - apart]
    if k == ("cyl", "sph"):
        q = perp(az, d)
        return [sqrt(dot(q, q)) - apart]
    return [sqrt(dot(d, d)) - apart]


# ---------------------------------------------------------------- the solver
TOL = 1e-8          # stop here
HOLDS = 1e-4        # mm (tilts times the assembly's size): a mate off by less than this holds


class _Var:
    __slots__ = ("x", "lo", "hi", "ang", "held", "i", "float", "s")

    def __init__(self, x, lo, hi, ang, i, flt=False):
        self.x, self.lo, self.hi, self.ang, self.i, self.float, self.held, self.s = x, lo, hi, ang, i, flt, False, 1.0


class _Dof:
    __slots__ = ("v", "c", "o", "own")

    def __init__(self, v, c, o, own):
        self.v, self.c, self.o, self.own = v, c, o, own

    def val(self):
        return self.c * self.v.x + self.o


class _Mate:
    def __init__(self, m):
        self.id, self.a, self.b, self.Ca, self.Cb, self.type = m["id"], m["a"], m["b"], m["Ca"], m["Cb"], m["type"]
        self.rot, self.flip, self.lead = m.get("rot") or 0, bool(m.get("flip")), float(m.get("lead") or 0)
        self.q, self.lim = m.get("q") or {}, m.get("lim") or {}
        self.ops = MATE_OPS.get(self.type, [])
        self.dof = {}
        self.free = None
        self.R = None
        self.seat = mul(self.Ca, elem("r", 2, self.rot * pi / 2))
        self.end = IDENT if self.flip else FLIP


class _Body:
    __slots__ = ("M", "float")

    def __init__(self, M):
        self.M, self.float = M, None


class _Group:
    def __init__(self):
        self.rows, self.vars, self.drag = [], set(), None


class Mechanism:
    """system: the same fields as solveMechanism in ui/js/matesolver.js (bodies: {id: {"M", "float"}})"""

    def __init__(self, system):
        self.mates = {m["id"]: _Mate(m) for m in system["mates"]}
        self.vars = []
        held = set(system.get("held") or ())
        tie_of = {}
        for t in system.get("ties") or []:
            tie_of.setdefault(t["b"], t)
        self.var_of = {}
        mates = self.mates

        def has(key):
            i, k = key.split("|")
            return i in mates and any(o[2] == k for o in mates[i].ops)

        def bind(key, depth):
            if key in self.var_of:
                return self.var_of[key]
            i, k = key.split("|")
            m = mates[i]
            u = RAD if k[0] == "r" else 1.0
            t = tie_of.get(key) if depth < 20 else None
            lo, hi = m.lim.get(k) or (None, None)
            if t is not None and has(t["a"]):
                s = bind(t["a"], depth + 1)
                ua = RAD if t["a"].split("|")[1][0] == "r" else 1.0
                f = t["k"] * u / ua
                d = _Dof(s.v, f * s.c, t["off"] * u + f * s.o, False)
                if d.c:
                    if lo is not None:
                        x = (lo * u - d.o) / d.c
                        if d.c > 0:
                            d.v.lo = max(d.v.lo, x)
                        else:
                            d.v.hi = min(d.v.hi, x)
                    if hi is not None:
                        x = (hi * u - d.o) / d.c
                        if d.c > 0:
                            d.v.hi = min(d.v.hi, x)
                        else:
                            d.v.lo = max(d.v.lo, x)
            else:
                x = float(m.q.get(k) or 0)
                if lo is not None:
                    x = max(x, lo)
                if hi is not None:
                    x = min(x, hi)
                v = _Var(x * u, -INF if lo is None else lo * u, INF if hi is None else hi * u, k[0] == "r", len(self.vars))
                self.vars.append(v)
                d = _Dof(v, 1.0, 0.0, True)
            self.var_of[key] = d
            if key in held:
                d.v.held = True
            return d

        for m in mates.values():
            for o in m.ops:
                m.dof[o[2]] = bind("%s|%s" % (m.id, o[2]), 0)
        for m in mates.values():       # a ball joint nothing ties, limits or holds turns freely in space: no gimbal lock
            if m.type != "ball":
                continue
            ds = [m.dof["rz"], m.dof["ry"], m.dof["rx"]]
            if all(d.own and not d.v.held and d.v.lo == -INF and d.v.hi == INF
                   and sum(1 for x in self.var_of.values() if x.v is d.v) == 1 for d in ds):
                m.free = [d.v.i for d in ds]
        self.bodies = {i: _Body(b["M"]) for i, b in system["bodies"].items()}
        for i, b in system["bodies"].items():
            if b.get("float"):
                f = []
                for k in range(6):
                    f.append(len(self.vars))
                    self.vars.append(_Var(0.0, -INF, INF, k < 3, len(self.vars), True))
                self.bodies[i].float = f
        self.edges = [(mates[e["mate"]], e["child"], e["parent"], mates[e["mate"]].a == e["child"]) for e in system["order"]]
        self.up = {e[1]: e for e in self.edges}
        tree = {e["mate"] for e in system["order"]}
        loops = [m for m in mates.values() if m.id not in tree]
        self.rows = [(m.id, m.a, m.b, m, None) for m in loops] + [(c["id"], c["a"], c["b"], None, c) for c in system.get("contacts") or []]
        for m in mates.values():
            if m.free:
                m.R = mul(mul(elem("r", 2, m.dof["rz"].val()), elem("r", 1, m.dof["ry"].val())), elem("r", 0, m.dof["rx"].val()))
        self.pose()
        pts = []
        for m in mates.values():
            pts += [point(self.at[m.a], pos(m.Ca)), point(self.at[m.b], pos(m.Cb))]
        for c in system.get("contacts") or []:
            pts += [point(self.at[c["a"]], c["sa"]["o"]), point(self.at[c["b"]], c["sb"]["o"])]
        L = sum((max(p[k] for p in pts) - min(p[k] for p in pts)) ** 2 for k in range(3)) if pts else 0.0
        self.L = max(5.0, sqrt(L) / 2)
        for v in self.vars:
            v.s = 1 / (self.L * (3 if v.float else 1)) if v.ang else 1.0
        in_tree = {e[0].dof[o[2]].v.i for e in self.edges for o in e[0].ops}
        for m in loops:       # a loop mate's own motion is read off the parts' present pose
            F = mul(mul(inv(mul(self.at[m.a], m.seat)), mul(self.at[m.b], m.Cb)), m.end)
            if m.free:
                m.R = ortho(F[:3] + [0.0] + F[4:7] + [0.0] + F[8:11] + [0.0])
                continue
            for k, x in extract({"type": m.type, "lead": m.lead}, F).items():
                d = m.dof[k]
                v = d.v
                if not d.own or v.held or v.i in in_tree:
                    continue
                if v.ang and m.type != "screw":
                    x += 2 * pi * floor((v.x - x) / (2 * pi) + 0.5)
                    if x > v.hi and x - 2 * pi >= v.lo:
                        x -= 2 * pi
                    if x < v.lo and x + 2 * pi <= v.hi:
                        x += 2 * pi
                v.x = max(v.lo, min(v.hi, x))
        for v in self.vars:
            v.x = max(v.lo, min(v.hi, v.x))
        self.pose()

    def free_motion(self, m):
        if m.free:
            return m.R
        F = IDENT
        for kind, ax, k in m.ops:
            x = m.dof[k].val()
            F = mul(F, elem(kind, ax, x))
            if m.type == "screw":
                F = mul(F, elem("t", 2, m.lead * x / (2 * pi)))
        return F

    def pose(self):
        self.at = {i: b.M for i, b in self.bodies.items() if i not in self.up}
        for m, child, parent, rev in self.edges:
            T = mul(mul(mul(m.seat, self.free_motion(m)), m.end), inv(m.Cb))
            self.at[child] = mul(self.at[parent], inv(T) if rev else T)

    def twists(self, m):
        """world twists (var, [w, v]) of a mate's second side against its first (v at the world origin)"""
        F = mul(self.at[m.a], m.seat)
        out = []
        if m.free:
            o = pos(F)
            for k, i in enumerate(m.free):
                w = [1.0 if q == k else 0.0 for q in range(3)]
                out.append((i, w + cross(o, w)))
            return out
        for kind, ax, k in m.ops:
            d = m.dof[k]
            z = [F[ax], F[4 + ax], F[8 + ax]]
            c = d.c
            if kind == "t":
                out.append((d.v.i, [0.0, 0.0, 0.0, z[0] * c, z[1] * c, z[2] * c]))
            else:
                v = cross(pos(F), z)
                if m.type == "screw":
                    p = m.lead / (2 * pi)
                    v = [v[q] + z[q] * p for q in range(3)]
                out.append((d.v.i, [z[0] * c, z[1] * c, z[2] * c, v[0] * c, v[1] * c, v[2] * c]))
            F = mul(F, elem(kind, ax, d.val()))
        return out

    def body_twists(self, i, sign, tw, cache):
        def add(k, t, s):
            a = tw.get(k)
            if a is None:
                a = tw[k] = [0.0] * 6
            for q in range(6):
                a[q] += s * t[q]
        while i in self.up:
            m, child, parent, rev = self.up[i]
            t = cache.get(m.id)
            if t is None:
                t = cache[m.id] = self.twists(m)
            for k, v in t:
                add(k, v, -sign if rev else sign)
            i = parent
        f = self.bodies[i].float
        if f:
            o = pos(self.at[i])
            for k in range(3):
                w = [1.0 if q == k else 0.0 for q in range(3)]
                add(f[k], w + cross(o, w), sign)
                add(f[3 + k], [0.0, 0.0, 0.0] + w, sign)

    def row_err(self, r, J=None, cache=None):
        _, a, b, m, c = r
        A, B, L = self.at[a], self.at[b], self.L
        if m is not None:
            P = mul(mul(mul(A, m.seat), self.free_motion(m)), m.end)
            Q = mul(B, m.Cb)
            w = rot_err(P, Q)
            e = [Q[3] - P[3], Q[7] - P[7], Q[11] - P[11], w[0] * L, w[1] * L, w[2] * L]
            if J is None:
                return e
            tw = {}
            self.body_twists(b, 1, tw, cache)
            self.body_twists(a, -1, tw, cache)
            for i, v in self.twists(m):
                t = tw.setdefault(i, [0.0] * 6)
                for q in range(6):
                    t[q] -= v[q]
            p = pos(Q)
            rows = [{} for _ in range(6)]
            for i, t in tw.items():
                x = cross(t, p)
                for q in range(3):
                    rows[q][i] = t[3 + q] + x[q]
                    rows[3 + q][i] = t[q] * L
            J += rows
            return e
        sa = place(A, c["sa"])
        flip = bool(c.get("flip"))
        e = contact_err(sa, place(B, c["sb"]), flip, L)
        if J is None:
            return e
        h, o, G = 1e-6, point(B, c["sb"]["o"]), []
        for k in range(6):
            u, z = [0.0] * 3, [0.0] * 3
            u[k % 3] = h / L if k < 3 else h
            e2 = contact_err(sa, place(moved(B, u, z, o) if k < 3 else moved(B, z, u, o), c["sb"]), flip, L)
            G.append([(x - e[i]) / u[k % 3] for i, x in enumerate(e2)])
        tw = {}
        self.body_twists(b, 1, tw, cache)
        self.body_twists(a, -1, tw, cache)
        rows = [{} for _ in e]
        for i, t in tw.items():
            q = cross(t, o)
            g = [t[0], t[1], t[2], t[3] + q[0], t[4] + q[1], t[5] + q[2]]
            for n, row in enumerate(rows):
                row[i] = sum(G[k][n] * g[k] for k in range(6))
        J += rows
        return e

    def drag_err(self, d, J=None, cache=None):
        p, w = point(self.at[d["body"]], d["p"]), d["w"]
        off = [p[k] - d["to"][k] for k in range(3)]
        e = [w * dot(d["u"], off), w * dot(d["v"], off)]
        if J is not None:
            tw = {}
            self.body_twists(d["body"], 1, tw, cache)
            r0, r1 = {}, {}
            for i, t in tw.items():
                q = cross(t, p)
                v = [t[3] + q[0], t[4] + q[1], t[5] + q[2]]
                r0[i], r1[i] = w * dot(d["u"], v), w * dot(d["v"], v)
            J += [r0, r1]
        return e

    def groups(self, drag=None):
        """rows that share a variable are solved together; the others on their own"""
        items = [(r, None) for r in self.rows] + ([(None, drag)] if drag else [])
        owner, par, vs = {}, list(range(len(items))), []

        def root(i):
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i

        for i, (r, d) in enumerate(items):
            tw, cache = {}, {}
            if r is not None:
                self.body_twists(r[1], 1, tw, cache)
                self.body_twists(r[2], -1, tw, cache)
                if r[3] is not None:
                    for t in self.twists(r[3]):
                        tw[t[0]] = [1.0]
            else:
                self.body_twists(d["body"], 1, tw, cache)
            mine = [k for k, t in tw.items() if not self.vars[k].held and any(t)]
            vs.append(mine)
            for k in mine:
                if k in owner:
                    par[root(i)] = root(owner[k])
                else:
                    owner[k] = i
        out = {}
        for i, (r, d) in enumerate(items):
            g = out.setdefault(root(i), _Group())
            if r is not None:
                g.rows.append(r)
            else:
                g.drag = d
            g.vars.update(vs[i])
        for g in out.values():
            g.vars = sorted(g.vars)
        return list(out.values())

    def save(self):
        return ([v.x for v in self.vars], [(m, m.R) for m in self.mates.values() if m.free],
                [(b, b.M) for b in self.bodies.values() if b.float])

    def load(self, s):
        for v, x in zip(self.vars, s[0]):
            v.x = x
        for m, R in s[1]:
            m.R = R
        for b, M in s[2]:
            b.M = M
        self.pose()

    def step(self, g, dz):
        d = {i: dz[n] * self.vars[i].s for n, i in enumerate(g.vars)}
        for m in self.mates.values():
            if m.free and m.free[0] in d:
                w = [d.pop(i, 0.0) for i in m.free]
                F = mul(self.at[m.a], m.seat)
                m.R = moved(m.R, [F[k] * w[0] + F[4 + k] * w[1] + F[8 + k] * w[2] for k in range(3)], [0.0] * 3, [0.0] * 3)
        for i, b in self.bodies.items():
            if b.float and b.float[0] in d:
                q = [d.pop(k, 0.0) for k in b.float]
                b.M = moved(b.M, q[:3], q[3:], pos(self.at[i]))
        for i, x in d.items():
            v = self.vars[i]
            v.x = max(v.lo, min(v.hi, v.x + x))
        self.pose()

    def errors(self, g, drag, J=None):
        cache, e = {}, []
        for r in g.rows:
            e += self.row_err(r, J, cache)
        if drag:
            e += self.drag_err(drag, J, cache)
        return e

    def solve_step(self, g, J, e, lam):
        n, m = len(g.vars), len(J)
        vs = [self.vars[i] for i in g.vars]
        lo, hi = [(v.lo - v.x) / v.s for v in vs], [(v.hi - v.x) / v.s for v in vs]
        fixed = [None] * n
        for _ in range(n + 1):
            free = [j for j in range(n) if fixed[j] is None]
            rhs = [-x - sum(J[i][j] * fixed[j] for j in range(n) if fixed[j]) for i, x in enumerate(e)]
            z = [x or 0.0 for x in fixed]
            if free:
                C = [[r[j] for j in free] for r in J]
                if m <= len(free):
                    A = [[sum(p * q for p, q in zip(C[i], C[k])) for k in range(i + 1)] for i in range(m)]
                    tr = sum(A[i][i] for i in range(m))
                    w = cholesky(A, lam * (tr / m or 1.0), rhs)
                    if w is None:
                        return None
                    y = [sum(C[i][j] * w[i] for i in range(m)) for j in range(len(free))]
                else:
                    T = list(zip(*C))
                    A = [[sum(p * q for p, q in zip(T[i], T[k])) for k in range(i + 1)] for i in range(len(free))]
                    tr = sum(A[i][i] for i in range(len(free)))
                    y = cholesky(A, lam * (tr / len(free) or 1.0), [sum(p * q for p, q in zip(t, rhs)) for t in T])
                    if y is None:
                        return None
                for j, x in zip(free, y):
                    z[j] = x
            out = False
            for j in free:
                if z[j] < lo[j]:
                    fixed[j], out = lo[j], True
                elif z[j] > hi[j]:
                    fixed[j], out = hi[j], True
            if not out:
                return z
        return None

    def converge(self, g, drag, iters):
        e = self.errors(g, drag)
        F, lam, slow, it = sq(e), 1e-6 if drag else 1e-9, 0, 0
        while it < iters and worst(e) > TOL and lam < 1e10:
            it += 1
            if not g.vars:
                break
            maps = []
            e = self.errors(g, drag, maps)
            J = [[r.get(i, 0.0) * self.vars[i].s for i in g.vars] for r in maps]
            done = False
            while lam < 1e10:
                z = self.solve_step(g, J, e, lam)
                if z is not None:
                    big, cap = worst(z), 0.6 * self.L
                    if big > cap:
                        z = [x * (cap / big) for x in z]
                    if big < 1e-13:
                        done = True
                        break
                    s = self.save()
                    self.step(g, z)
                    e2 = self.errors(g, drag)
                    F2 = sq(e2)
                    if F2 < F:
                        slow = slow + 1 if F2 > F * 0.999 else 0
                        e, F, lam = e2, F2, max(1e-9, lam / 10)
                        break
                    self.load(s)
                lam = max(lam * 10, 1e-7)
            if done or slow > 4:
                break
        return worst(self.errors(g, None)) < HOLDS

    def run(self, drag=None):
        ok = True
        if drag:
            n = drag["n"]
            u = unit(perp(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0]))
            drag = dict(drag, u=u, v=cross(n, u), w=0.02)
        for g in self.groups(drag):
            if worst(self.errors(g, None)) > TOL:
                s0 = self.save()
                if not self.converge(g, None, 80):
                    # not all of them can hold: keep those that can, first come first served, and leave the others open
                    self.load(s0)
                    ok = False
                    rows, g.rows = g.rows, []
                    for r in rows if len(rows) > 1 else []:
                        s1 = self.save()
                        g.rows.append(r)
                        if not self.converge(g, None, 80):
                            g.rows.pop()
                            self.load(s1)
            if g.drag:
                s1 = self.save()
                self.converge(g, g.drag, 30)
                if g.rows and not self.converge(g, None, 30):
                    self.load(s1)
        return ok

    def hunt(self):
        """parts far from where they fit (a new mate): try again from other starting values, nearest ones first"""
        s0 = self.save()
        seed = [12345]

        def rnd():
            seed[0] = (seed[0] * 16807) % 2147483647
            return seed[0] / 2147483647 * 2 - 1

        for g in self.groups():
            if worst(self.errors(g, None)) < HOLDS:
                continue
            s1 = self.save()
            ok = False
            for k in range(1, 25):
                a = min(1.0, k / 8)
                dz = []
                for i in g.vars:
                    v = self.vars[i]
                    if v.lo > -INF and v.hi < INF:
                        dz.append((v.lo + (v.hi - v.lo) * (rnd() + 1) / 2 - v.x) * a / v.s)
                    else:
                        dz.append(rnd() * a * (pi / v.s if v.ang else 0.5 * self.L))
                self.step(g, dz)
                ok = self.converge(g, None, 80)
                if ok:
                    break
                self.load(s1)
            if not ok:
                self.load(s0)
                return False
        return True

    def finish(self, ok):
        q = {}
        for m in self.mates.values():
            o = {}
            if m.free:
                for k, x in extract({"type": m.type, "lead": m.lead}, m.R).items():
                    o[k] = (x + 2 * pi * floor((m.dof[k].v.x - x) / (2 * pi) + 0.5)) / RAD
            else:
                for _, _, k in m.ops:
                    o[k] = m.dof[k].val() / (RAD if k[0] == "r" else 1.0)
            q[m.id] = o
        moves = {i for g in self.groups() for i in g.vars}
        return {"ok": ok, "err": {r[0]: worst(self.row_err(r)) for r in self.rows}, "bodies": self.at, "q": q,
                "floats": [i for i, b in self.bodies.items() if b.float], "loops": {r[0] for r in self.rows},
                "linked": {m.id for m in self.mates.values() if any(m.dof[o[2]].v.i in moves for o in m.ops)}}


def cholesky(A, lam, b):
    """(A + lam I) x = b for a symmetric positive A (lower triangle rows); None when it breaks down"""
    n, U = len(b), []
    for i in range(n):
        r = []
        for j in range(i + 1):
            q = U[j] if j < i else r
            s = A[i][j] + (lam if i == j else 0.0)
            for k in range(j):
                s -= r[k] * q[k]
            if i == j:
                if not s > 0:
                    return None
                r.append(sqrt(s))
            else:
                r.append(s / q[j])
        U.append(r)
    x = list(b)
    for i in range(n):
        for k in range(i):
            x[i] -= U[i][k] * x[k]
        x[i] /= U[i][i]
    for i in range(n - 1, -1, -1):
        for k in range(i + 1, n):
            x[i] -= U[k][i] * x[k]
        x[i] /= U[i][i]
    return x


def sq(e):
    return sum(x * x for x in e)


def worst(e):
    return max([abs(x) for x in e] or [0.0])


def solve_mechanism(system, search=False):
    S = Mechanism(system)
    ok = S.run(system.get("drag"))
    if not ok and search:
        ok = S.hunt()
    return S.finish(ok)
