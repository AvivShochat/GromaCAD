"""DXF drawings into sketches: read(data) -> Drawing, Drawing.sketch(options) -> points, curves and constraints.

read() understands the 2D geometry of ASCII DXF files of any version: LINE, CIRCLE, ARC, ELLIPSE, LWPOLYLINE, POLYLINE
(with bulges), SPLINE and POINT, in the drawing itself and in blocks, moved, turned, scaled and repeated. Anything else
(texts, dimensions, hatches, solids) is counted, so the window can say what was left out. Curves are kept in the file's
own units as plain tuples; what a sketch has no curve for (part of an ellipse, a NURBS) becomes a sketch spline that
follows it within FIT of its size.

sketch() takes the layers that are wanted, converts to mm, joins ends that nearly meet, drops lines drawn twice and
gives the sketch model of ui/js/solver.js.

The file is untrusted: it is only ever read as numbers and names, everything that can multiply (blocks in blocks) is
counted against MAX_CURVES, and a file that makes no sense ends in a UserError. No FreeCAD in here."""
import hashlib
import math
import random
import re
import string
import threading

import progress
from splinemath import spline_derivs
from usererror import UserError

MAX_MB = 100
MAX_CURVES = 200000       # in a drawing
MAX_SKETCH = 4000         # in one sketch: more would make it slow to draw in and to extrude
FIT = 2e-5                # a fitted spline stays this close to the real curve, as a share of the curve's size
MAX_FIT = 160             # points of one fitted spline
UNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m", 13: "um", 9: "mil", 14: "dm", 10: "yd"}
MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8, "um": 0.001, "mil": 0.0254, "dm": 100.0, "yd": 914.4}
OPTIONS = ("layers", "units", "place", "x", "y", "angle", "join", "level", "dashed")        # of Drawing.sketch
LEFT_OUT = {"TEXT": "texts", "MTEXT": "texts", "ATTRIB": "texts", "ATTDEF": "texts", "DIMENSION": "dimensions", "ARC_DIMENSION": "dimensions",
            "LARGE_RADIAL_DIMENSION": "dimensions", "LEADER": "leaders", "MULTILEADER": "leaders", "MLEADER": "leaders", "TOLERANCE": "dimensions",
            "HATCH": "hatches", "SOLID": "filled areas", "TRACE": "filled areas", "WIPEOUT": "filled areas", "IMAGE": "pictures", "3DFACE": "3D faces", "MESH": "3D faces",
            "3DSOLID": "3D bodies", "BODY": "3D bodies", "REGION": "3D bodies", "SURFACE": "3D bodies"}
SILENT = {"VIEWPORT", "SEQEND", "VERTEX", "ENDBLK"}
ID = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)     # columns x, y, z and the offset


# ------------------------------------------------------------------ the text of the file
def _text(data):
    if len(data) > MAX_MB * 1024 * 1024:
        raise UserError("That drawing is over %d MB" % MAX_MB)
    if data[:22] == b"AutoCAD Binary DXF\r\n\x1a\x00":
        raise UserError("This is a binary DXF. Save it as an ASCII (text) DXF and import that")
    if re.match(rb"AC10\d\d", data[:6]):
        raise UserError("This is a DWG file, not a DXF. Open it where it was made and save it as DXF")
    if data[:4] == b"PK\x03\x04" or data[:4] == b"%PDF" or b"SECTION" not in data[:200000].upper():
        raise UserError("This is not a DXF drawing")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace")
    head = data[:60000].decode("latin-1")
    ver = re.search(r"\$ACADVER\s+1\s+AC(\d+)", head)
    if ver and int(ver.group(1)) >= 1021:
        return data.decode("utf-8", "replace")
    page = re.search(r"\$DWGCODEPAGE\s+3\s+(\S+)", head)
    enc = (page.group(1).lower() if page else "").replace("ansi_", "cp").replace("dos", "cp")
    try:
        return data.decode(enc or "cp1252", "replace")
    except LookupError:
        return data.decode("cp1252", "replace")


def _name(s):
    """A layer or block name as people see it: \\U+05D0 is how old files write other alphabets"""
    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s.strip())[:120]


def _records(text):
    """(type, [(code, value)…]) for every group 0 of the file"""
    if "\n" not in text:
        text = text.replace("\r", "\n")
    lines = text.split("\n")
    n, kind, tags = len(lines), None, []
    i = 0
    while i + 1 < n:
        if not i % 20000:
            progress.report(i, n, "%Reading the file")
        code = lines[i].strip()
        if not code and i + 2 >= n:
            break
        try:
            code = int(code)
        except ValueError:
            raise UserError("This DXF is damaged near line %d" % (i + 1))
        v = lines[i + 1].strip()
        i += 2
        if code == 0:
            if kind:
                yield kind, tags
            kind, tags = v.upper(), []
            if kind == "EOF":
                return
        elif code != 999:
            tags.append((code, v))
    if kind:
        yield kind, tags


def _num(v):
    try:
        x = float(v)
    except ValueError:
        raise UserError("This DXF is damaged: %r is not a number" % v[:40])
    if not abs(x) < 1e12:          # also NaN
        raise UserError("This DXF is damaged: a coordinate is out of range")
    return x


class _Entity:
    """One record: its groups by code. One number: get(40, 1.0). All of a code: all(10)"""
    __slots__ = ("kind", "tags", "by", "children")

    def __init__(self, kind, tags):
        self.kind, self.tags, self.children = kind, tags, []
        self.by = {}
        for c, v in tags:
            self.by.setdefault(c, v)

    def get(self, code, default=0.0):
        v = self.by.get(code)
        return default if v is None else _num(v)

    def int(self, code, default=0):
        v = self.get(code, default)
        return int(v)

    def all(self, code):
        return [_num(v) for c, v in self.tags if c == code]

    def xyz(self, code, default=(0.0, 0.0, 0.0)):
        return (self.get(code, default[0]), self.get(code + 10, default[1]), self.get(code + 20, default[2]))


# ------------------------------------------------------------------ moving things in space
def _mul(M, N):
    """M after N"""
    def lin(v):
        return tuple(M[r] * v[0] + M[3 + r] * v[1] + M[6 + r] * v[2] for r in range(3))
    o = lin(N[9:12])
    return lin(N[0:3]) + lin(N[3:6]) + lin(N[6:9]) + (o[0] + M[9], o[1] + M[10], o[2] + M[11])


def _at(M, p):
    return (M[0] * p[0] + M[3] * p[1] + M[6] * p[2] + M[9], M[1] * p[0] + M[4] * p[1] + M[7] * p[2] + M[10])


def _dir(M, p):
    return (M[0] * p[0] + M[3] * p[1] + M[6] * p[2], M[1] * p[0] + M[4] * p[1] + M[7] * p[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 1.0)


def _plane(e):
    """A flat entity has coordinates of its own when it doesn't face straight up (the DXF "arbitrary axis" rule).
    Drawings seen from behind are the common case: x runs the other way."""
    if 210 not in e.by and 230 not in e.by:
        return ID
    n = _unit(e.xyz(210, (0.0, 0.0, 1.0)))
    if n[2] > 1 - 1e-9:
        return ID
    x = _unit(_cross((0.0, 1.0, 0.0) if abs(n[0]) < 1 / 64 and abs(n[1]) < 1 / 64 else (0.0, 0.0, 1.0), n))
    return x + _cross(n, x) + n + (0.0, 0.0, 0.0)


# ------------------------------------------------------------------ curves
def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _seg_dist(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    L = vx * vx + vy * vy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L)) if L > 1e-30 else 0.0
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)


def _conic(C, U, V, t0, t1):
    """C + U cos t + V sin t for t0..t1 as sketch curves; [] when it is seen from the side"""
    u2, v2, uv, cr = U[0] ** 2 + U[1] ** 2, V[0] ** 2 + V[1] ** 2, U[0] * V[0] + U[1] * V[1], U[0] * V[1] - U[1] * V[0]
    big = max(u2, v2)
    if big < 1e-24 or abs(cr) < 1e-7 * big:
        return []
    full = t1 - t0 > 2 * math.pi - 1e-7
    if abs(u2 - v2) < 1e-7 * big and abs(uv) < 1e-7 * big:
        r = math.sqrt((u2 + v2) / 2)
        if full:
            return [("circle", C, r)]
        b = math.atan2(U[1], U[0])
        return [("arc", C, r, b + t0, b + t1) if cr > 0 else ("arc", C, r, b - t1, b - t0)]
    at = lambda t: (C[0] + U[0] * math.cos(t) + V[0] * math.sin(t), C[1] + U[1] * math.cos(t) + V[1] * math.sin(t))
    if full:
        t = 0.5 * math.atan2(2 * uv, u2 - v2)
        c, s = math.cos(t), math.sin(t)
        return [("ellipse", C, (U[0] * c + V[0] * s, U[1] * c + V[1] * s), math.hypot(V[0] * c - U[0] * s, V[1] * c - U[1] * s))]
    n = max(2, math.ceil((t1 - t0) / 0.6))
    return _follow(at, [t0 + (t1 - t0) * i / n for i in range(n + 1)], False)


def _as_line_or_arc(P):
    """Is the curve through P (points along it) really a line or an arc? Many programs save those as splines."""
    a, b = P[0], P[-1]
    size = max(_dist(a, p) for p in P)
    if size < 1e-12:
        return []
    if max(_seg_dist(p, a, b) for p in P) < 1e-6 * size and _dist(a, b) > 1e-6 * size:
        # (and it doesn't run back and forth on itself)
        ux, uy = b[0] - a[0], b[1] - a[1]
        s = [(p[0] - a[0]) * ux + (p[1] - a[1]) * uy for p in P]
        if all(y >= x - 1e-9 * abs(s[-1]) for x, y in zip(s, s[1:])):
            return [("line", a, b)]
    m, k = P[len(P) // 3], P[2 * len(P) // 3]
    D = 2 * (a[0] * (m[1] - k[1]) + m[0] * (k[1] - a[1]) + k[0] * (a[1] - m[1]))
    if abs(D) < 1e-9 * size * size:
        return None
    q = lambda p: p[0] ** 2 + p[1] ** 2
    c = ((q(a) * (m[1] - k[1]) + q(m) * (k[1] - a[1]) + q(k) * (a[1] - m[1])) / D,
         (q(a) * (k[0] - m[0]) + q(m) * (a[0] - k[0]) + q(k) * (m[0] - a[0])) / D)
    r = _dist(c, a)
    if r > 1e4 * size or any(abs(_dist(c, p) - r) > 2e-6 * size for p in P):
        return None
    turn, last = 0.0, math.atan2(a[1] - c[1], a[0] - c[0])
    first = last
    for p in P[1:]:
        t = math.atan2(p[1] - c[1], p[0] - c[0])
        step = math.remainder(t - last, 2 * math.pi)
        if turn and step * turn < -1e-12:
            return None
        turn, last = turn + step, t
    if abs(turn) > 2 * math.pi - 1e-4:
        return [("circle", c, r)]
    return [("arc", c, r, first, first + turn) if turn > 0 else ("arc", c, r, first + turn, first)]


def _off(q, p0, p1, d0, d1, h, t):
    """How far q is from one span of a sketch spline (its ends, the derivatives there, its length), looking from t on"""
    best = math.inf
    for _ in range(6):
        a, b, c, e = (2 * t - 3) * t * t + 1, ((t - 2) * t + 1) * t * h, (3 - 2 * t) * t * t, (t - 1) * t * t * h
        x, y = a * p0[0] + b * d0[0] + c * p1[0] + e * d1[0] - q[0], a * p0[1] + b * d0[1] + c * p1[1] + e * d1[1] - q[1]
        best = min(best, math.hypot(x, y))
        a, b, c, e = 6 * (t - 1) * t, ((3 * t - 4) * t + 1) * h, 6 * (1 - t) * t, (3 * t - 2) * t * h
        u, v = a * p0[0] + b * d0[0] + c * p1[0] + e * d1[0], a * p0[1] + b * d0[1] + c * p1[1] + e * d1[1]
        t = max(0.0, min(1.0, t - (x * u + y * v) / (u * u + v * v or 1.0)))
    return best


def _follow(at, params, closed):
    """A curve at(t) over the given parameters -> the sketch curve that follows it. closed: smooth where it ends too."""
    fine = [params[0]]
    for a, b in zip(params, params[1:]):
        fine += [a + (b - a) * k / 4 for k in (1, 2, 3, 4)]
    while len(fine) < 13:
        fine = [x for a, b in zip(fine, fine[1:]) for x in (a, (a + b) / 2)] + [fine[-1]]
    P = [at(t) for t in fine]
    known = _as_line_or_arc(P)
    if known is not None:
        return known
    size = max(max(p[k] for p in P) - min(p[k] for p in P) for k in (0, 1))
    tol = FIT * size
    T = list(params)
    if len(T) < 4:
        T = [x for a, b in zip(T, T[1:]) for x in (a, a + (b - a) / 3, a + 2 * (b - a) / 3)] + [T[-1]]
    for _ in range(9):
        Q = [at(t) for t in T]
        pts = Q[:-1] if closed else Q
        h, d = spline_derivs(pts, closed)
        bad, n = [], len(pts)
        for i in range(len(T) - 1):
            p0, p1, d0, d1, hh = pts[i], pts[(i + 1) % n], d[i], d[(i + 1) % n], h[i]
            for s in (0.2, 0.5, 0.8):
                if _off(at(T[i] + (T[i + 1] - T[i]) * s), p0, p1, d0, d1, hh, s) > tol:
                    bad.append(i)
                    break
        if not bad or len(T) + len(bad) > MAX_FIT:
            break
        bad = set(bad)
        T = [x for i in range(len(T) - 1) for x in ((T[i], (T[i] + T[i + 1]) / 2) if i in bad else (T[i],))] + [T[-1]]
    return [("spline", pts, closed)]


def _nurbs(ctrl, knots, weights, p):
    """-> at(t) of a NURBS curve in the plane"""
    H = [(x * w, y * w, w) for (x, y), w in zip(ctrl, weights)]
    n = len(ctrl)

    def at(t):
        lo, hi = p, n - 1
        while lo < hi:                       # the span with knots[k] <= t < knots[k + 1]
            m = (lo + hi + 1) // 2
            if knots[m] <= t:
                lo = m
            else:
                hi = m - 1
        k = lo
        d = [H[k - p + j] for j in range(p + 1)]
        for r in range(1, p + 1):
            for j in range(p, r - 1, -1):
                u, v = knots[k - p + j], knots[k + 1 + j - r]
                a = (t - u) / (v - u) if v > u else 0.0
                A, B = d[j - 1], d[j]
                d[j] = (A[0] + (B[0] - A[0]) * a, A[1] + (B[1] - A[1]) * a, A[2] + (B[2] - A[2]) * a)
        x, y, w = d[p]
        return (x / w, y / w)
    return at


def _spline(e, M):
    """A SPLINE entity; None when its numbers don't fit together"""
    xs, ys, zs = e.all(10), e.all(20), e.all(30)
    flags, p = e.int(70), e.int(71, 3)
    if not xs:
        fx, fy, fz = e.all(11), e.all(21), e.all(31)
        fz = fz if len(fz) == len(fx) else [0.0] * len(fx)
        if len(fx) < 2 or len(fx) != len(fy):
            return None
        P = [_at(M, q) for q in zip(fx, fy, fz)]
        P = [q for i, q in enumerate(P) if not i or _dist(q, P[i - 1]) > 1e-12]
        closed = bool(flags & 1) or len(P) > 3 and _dist(P[0], P[-1]) < 1e-9
        if closed and _dist(P[0], P[-1]) < 1e-9:
            P.pop()
        if len(P) < 2 or len(P) > 2000:
            return None
        return [("line", P[0], P[1])] if len(P) == 2 else [("spline", P, closed)]
    zs = zs if len(zs) == len(xs) else [0.0] * len(xs)
    knots, w = e.all(40), e.all(41)
    n = len(xs)
    if not 1 <= p <= 25 or len(ys) != n or n <= p or len(knots) != n + p + 1 or any(b < a for a, b in zip(knots, knots[1:])):
        return None
    w = w if len(w) == n else [1.0] * n
    if min(w) <= 0:
        return None
    C = [_at(M, q) for q in zip(xs, ys, zs)]
    if p == 1:
        return [("line", a, b) for a, b in zip(C, C[1:])]
    t0, t1 = knots[p], knots[n]
    if t1 <= t0:
        return None
    at = _nurbs(C, knots, w, p)
    spans = [t for i, t in enumerate(knots) if t0 <= t <= t1 and (not i or t > knots[i - 1])]
    size = max(max(c[k] for c in C) - min(c[k] for c in C) for k in (0, 1)) or 1.0

    def heading(t, side):
        for k in (1e-6, 1e-4, 1e-2):         # (a control point can sit on its neighbour)
            a, b = at(t), at(t + side * k * step)
            if _dist(a, b) > 1e-9 * size:
                return math.atan2(side * (b[1] - a[1]), side * (b[0] - a[0]))
        return None
    step = (t1 - t0) / max(len(spans) - 1, 1)
    bend = lambda a, b: a is not None and b is not None and abs(math.remainder(a - b, 2 * math.pi)) > 0.003
    # a sketch spline is smooth, so it is cut where this one has a corner
    cuts = [0] + [i for i in range(1, len(spans) - 1) if knots.count(spans[i]) >= p and bend(heading(spans[i], -1), heading(spans[i], 1))] + [len(spans) - 1]
    ring = _dist(at(t0), at(t1)) < 1e-7 * size
    smooth = ring and len(cuts) == 2 and not bend(heading(t1, -1), heading(t0, 1))
    out = []
    for a, b in zip(cuts, cuts[1:]):
        part = spans[a:b + 1]
        if ring and len(cuts) == 2 and not smooth:      # a drop: closed, with its corner where it starts
            mid = len(part) // 2
            if mid == 0 or len(part) < 3:
                part = [part[0], (part[0] + part[-1]) / 2, part[-1]]
                mid = 1
            out += _follow(at, part[:mid + 1], False) + _follow(at, part[mid:], False)
        else:
            out += _follow(at, part, smooth)
    return out


def _polyline(P, bulge, closed, flat):
    """P in the entity's plane, bulge per corner (0 = straight on), flat(P) -> sketch, as an affine map (C, X, Y)"""
    out = []
    n = len(P)
    C0, X, Y = flat
    at = lambda p: (C0[0] + X[0] * p[0] + Y[0] * p[1], C0[1] + X[1] * p[0] + Y[1] * p[1])
    for i in range(n if closed else n - 1):
        a, b, k = P[i], P[(i + 1) % n], bulge[i]
        d = _dist(a, b)
        if d < 1e-12:
            continue
        if abs(k) < 1e-9:
            out.append(("line", at(a), at(b)))
            continue
        turn = 4 * math.atan(k)
        r = d * (1 + k * k) / (4 * k)          # negative for a clockwise arc
        h = d * (1 - k * k) / (4 * k)          # from the middle of a-b to the centre, to the left
        c = ((a[0] + b[0]) / 2 - (b[1] - a[1]) / d * h, (a[1] + b[1]) / 2 + (b[0] - a[0]) / d * h)
        t = math.atan2(a[1] - c[1], a[0] - c[0])
        R = abs(r)
        t0, t1 = (t, t + turn) if turn > 0 else (t + turn, t)
        out += _conic(at(c), (X[0] * R, X[1] * R), (Y[0] * R, Y[1] * R), t0, t1)
    # a ring drawn as two or more arcs is a circle
    if closed and len(out) > 1 and all(q[0] == "arc" for q in out):
        c, r = out[0][1], out[0][2]
        if all(_dist(q[1], c) < 1e-6 * r and abs(q[2] - r) < 1e-6 * r for q in out) and abs(sum(q[4] - q[3] for q in out) - 2 * math.pi) < 1e-5:
            return [("circle", c, r)]
    return out


# ------------------------------------------------------------------ the drawing
class Drawing:
    """layers: [{name, shown, count}], curves: [(layer index, dashed, curve)], left_out: {what: how many}"""

    def __init__(self):
        self.units, self.curves, self.left_out, self.damaged = None, [], {}, 0
        self.layers, self._layer, self._dashes, self._blocks = [], {}, {}, {}
        self._tables = {}

    def layer(self, name):
        name = _name(name) or "0"
        k = name.casefold()
        if k not in self._layer:
            t = self._tables.get(k, {})
            self._layer[k] = len(self.layers)
            self.layers.append({"name": t.get("name", name), "shown": t.get("shown", True), "count": 0})
        return self._layer[k]

    def dashed(self, e, layer):
        lt = e.by.get(6, "BYLAYER").strip().casefold()
        if lt in ("bylayer", "byblock", ""):
            lt = self._tables.get(layer.casefold(), {}).get("line", "")
        return self._dashes.get(lt, False)

    def add(self, e, M, inside=None, depth=0):
        """One entity seen through M. inside: the layer of the block reference it is in"""
        k = e.kind
        if e.int(60) or e.int(67) and not depth:          # hidden, or on a printed sheet
            return
        layer = _name(e.by.get(8, "0")) or "0"
        if layer == "0" and inside:
            layer = inside
        if k == "INSERT":
            return self.insert(e, M, layer, depth)
        fn = getattr(self, "_" + k.lower(), None) if k in ("LINE", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "SPLINE", "POINT") else None
        if fn is None:
            if k not in SILENT:
                what = LEFT_OUT.get(k, "other things")
                self.left_out[what] = self.left_out.get(what, 0) + 1
            return
        got = fn(e, M)
        if got is None:
            self.damaged += 1
            return
        dashed = self.dashed(e, layer)
        i = self.layer(layer)
        for c in got:
            self.curves.append((i, dashed, c))
        self.layers[i]["count"] += len(got)
        if len(self.curves) > MAX_CURVES:
            raise UserError("This drawing has more than %d lines and curves, too many for a sketch" % MAX_CURVES)

    def insert(self, e, M, layer, depth):
        b = self._blocks.get(_name(e.by.get(2, "")).casefold())
        if not b or depth > 20:
            return
        base, members = b
        a = math.radians(e.get(50))
        co, si = math.cos(a), math.sin(a)
        sx, sy, sz = e.get(41, 1.0) or 1.0, e.get(42, 1.0) or 1.0, e.get(43, 1.0) or 1.0
        p, W = e.xyz(10), _mul(M, _plane(e))
        cols, rows = max(1, e.int(70, 1)), max(1, e.int(71, 1))
        dx, dy = e.get(44), e.get(45)
        self._turns = getattr(self, "_turns", 0) + cols * rows
        if self._turns > MAX_CURVES or cols * rows * len(members) > MAX_CURVES:
            raise UserError("This drawing repeats its blocks too often for a sketch")
        for i in range(cols):
            for j in range(rows):
                ox, oy = co * dx * i - si * dy * j, si * dx * i + co * dy * j
                T = (co * sx, si * sx, 0.0, -si * sy, co * sy, 0.0, 0.0, 0.0, sz, p[0] + ox, p[1] + oy, p[2])
                N = _mul(W, _mul(T, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, -base[0], -base[1], -base[2])))
                for q in members:
                    self.add(q, N, layer, depth + 1)
                progress.report(len(self.curves), 0, "lines and curves")

    def _line(self, e, M):
        a, b = _at(M, e.xyz(10)), _at(M, e.xyz(11))
        return [("line", a, b)] if _dist(a, b) > 1e-12 else []

    def _point(self, e, M):
        return [("point", _at(M, e.xyz(10)))]

    def _circle(self, e, M, t0=0.0, t1=2 * math.pi):
        W, r = _mul(M, _plane(e)), abs(e.get(40))
        return _conic(_at(W, e.xyz(10)), _dir(W, (r, 0, 0)), _dir(W, (0, r, 0)), t0, t1)

    def _arc(self, e, M):
        a, b = math.radians(e.get(50) % 360), math.radians(e.get(51, 360.0) % 360)
        return self._circle(e, M, a, b if b > a + 1e-9 else b + 2 * math.pi)

    def _ellipse(self, e, M):
        u, n, k = e.xyz(11), _unit(e.xyz(210, (0.0, 0.0, 1.0))), e.get(40, 1.0)
        v = _cross(n, u)
        a, b = e.get(41), e.get(42, 2 * math.pi)
        a, span = a % (2 * math.pi), (b - a) % (2 * math.pi)
        if span < 1e-7 or span > 2 * math.pi - 1e-7:
            span = 2 * math.pi
        return _conic(_at(M, e.xyz(10)), _dir(M, u), _dir(M, (v[0] * k, v[1] * k, v[2] * k)), a, a + span)

    def _flat(self, W, z):
        return _at(W, (0.0, 0.0, z)), _dir(W, (1.0, 0.0, 0.0)), _dir(W, (0.0, 1.0, 0.0))

    def _lwpolyline(self, e, M):
        P, B = [], []
        for c, v in e.tags:
            if c == 10:
                P.append([_num(v), 0.0])
                B.append(0.0)
            elif c == 20 and P:
                P[-1][1] = _num(v)
            elif c == 42 and P:
                B[-1] = _num(v)
        return _polyline(P, B, bool(e.int(70) & 1), self._flat(_mul(M, _plane(e)), e.get(38)))

    def _polyline(self, e, M):
        f = e.int(70)
        if f & (16 | 64):
            self.left_out["3D faces"] = self.left_out.get("3D faces", 0) + 1
            return []
        V = [v for v in e.children if not v.int(70) & 16]          # 16: the frame of a curve, not the curve
        if f & 8:
            P = [_at(M, v.xyz(10)) for v in V]
            return _polyline(P, [0.0] * len(P), bool(f & 1), ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)))
        return _polyline([v.xyz(10)[:2] for v in V], [v.get(42) for v in V], bool(f & 1), self._flat(_mul(M, _plane(e)), e.get(30)))

    def _spline(self, e, M):
        return _spline(e, M)

    # -------------------------------------------------------------- what the window and agents are told
    def about(self):
        box = self.box(range(len(self.layers)))
        guess = self.units or "mm"
        return {"units": self.units, "layers": self.layers, "left_out": self.left_out, "damaged": self.damaged, "count": len(self.curves),
                "dashed": sum(1 for c in self.curves if c[1]), "size": [box[2] - box[0], box[3] - box[1]] if box else [0, 0],
                "place": self.place(box, MM[guess])}

    def box(self, layers):
        want, lo, hi = set(layers), [math.inf] * 2, [-math.inf] * 2
        for i, _, c in self.curves:
            if i in want:
                for p in _extent(c):
                    for k in (0, 1):
                        lo[k], hi[k] = min(lo[k], p[k]), max(hi[k], p[k])
        return lo + hi if lo[0] <= hi[0] else None

    @staticmethod
    def place(box, mm):
        """'file' when the drawing lies near the origin, else 'center': maps and sheets are often kilometres away"""
        if not box:
            return "file"
        reach = max(box[2] - box[0], box[3] - box[1], 10 / mm)
        return "file" if all(box[k] - reach <= 0 <= box[k + 2] + reach for k in (0, 1)) else "center"

    def sketch(self, layers=None, units=None, place=None, x=0.0, y=0.0, angle=0.0, join=0.01, level=True, dashed="construction"):
        """The chosen layers (indices; None: those shown in the drawing) as a sketch.
        -> {sketch: {points, curves, cons}, count, size, loose, doubles, tiny}; loose: ends that meet nothing, in mm"""
        want = {i for i, q in enumerate(self.layers) if q["shown"]} if layers is None else {int(i) for i in layers}
        picked = [q for q in self.curves if q[0] in want and not (q[1] and dashed == "leave out")]
        if len(picked) > MAX_SKETCH:
            raise UserError("%d lines and curves are too many for one sketch (%d at most). Leave out some layers" % (len(picked), MAX_SKETCH))
        mm = MM.get(units or self.units or "mm")
        if not mm:
            raise UserError("Unknown unit %r" % (units,))
        box = self.box(want)
        if not box:
            return {"sketch": {"points": {}, "curves": [], "cons": []}, "count": 0, "size": [0, 0], "loose": [], "doubles": 0, "tiny": 0}
        place = place or self.place(box, mm)
        ox, oy = {"center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), "corner": (box[0], box[1])}.get(place, (0.0, 0.0))
        a = math.radians(float(angle))
        co, si = math.cos(a), math.sin(a)
        co, si = (round(co), round(si)) if abs(math.remainder(a, math.pi / 2)) < 1e-9 else (co, si)
        b = _Builder(max(float(join), 1e-6), (co * mm, si * mm, float(x) - mm * (co * ox - si * oy), float(y) - mm * (si * ox + co * oy)), a, mm)
        for n, (_, dash, c) in enumerate(picked):
            progress.report(n, len(picked), "line or curve")
            b.add(c, dash and dashed == "construction")
        out = b.result(level)
        out["size"] = [(box[2] - box[0]) * mm, (box[3] - box[1]) * mm]
        return out


def _extent(c):
    """Points whose box is the curve's box (for splines: nearly)"""
    k = c[0]
    if k == "line":
        return c[1:3]
    if k == "point":
        return c[1:2]
    if k == "spline":
        return c[1]
    (x, y), r = c[1], c[2]
    if k == "ellipse":
        w, h = math.hypot(c[2][0], c[3] * c[2][1] / math.hypot(*c[2])), math.hypot(c[2][1], c[3] * c[2][0] / math.hypot(*c[2]))
        return (x - w, y - h), (x + w, y + h)
    if k == "circle":
        return (x - r, y - r), (x + r, y + r)
    out = [(x + r * math.cos(t), y + r * math.sin(t)) for t in c[3:5]]
    q = math.ceil(c[3] / (math.pi / 2))
    while q * math.pi / 2 < c[4]:
        out.append((x + r * math.cos(q * math.pi / 2), y + r * math.sin(q * math.pi / 2)))
        q += 1
    return out


# ------------------------------------------------------------------ the sketch
class _Builder:
    def __init__(self, join, move, angle, mm):
        self.join, self.move, self.angle, self.mm = join, move, angle, mm
        self.points, self.curves, self.cons = {}, [], []
        self.ends, self.exact = {}, {}        # grids: where the ends of curves are, and where any point is
        self.seen, self.doubles, self.tiny = {}, 0, 0
        self.tag = "".join(random.choices(string.ascii_lowercase + string.digits, k=5))

    def id(self, kind, n):
        return "%s%s%s" % (kind, self.tag, n)

    def at(self, p):
        a, b, c, d = self.move
        return (a * p[0] - b * p[1] + c, b * p[0] + a * p[1] + d)

    def near(self, grid, p, tol):
        i, j = math.floor(p[0] / tol), math.floor(p[1] / tol)
        best, bd = None, tol
        for u in (i, i - 1, i + 1):
            for v in (j, j - 1, j + 1):
                for pid in grid.get((u, v), ()):
                    q = self.points[pid]
                    d = math.hypot(q["x"] - p[0], q["y"] - p[1])
                    if d <= bd:
                        best, bd = pid, d
        return best

    def point(self, p, end=True):
        """An end joins an end within reach; a centre only a point in the very same place"""
        pid = self.near(self.ends, p, self.join) if end else self.near(self.exact, p, 1e-7)
        if pid:
            return pid
        pid = self.id("p", len(self.points))
        self.points[pid] = {"x": p[0], "y": p[1]}
        for grid, tol in ((self.ends, self.join), (self.exact, 1e-7)) if end else ((self.exact, 1e-7),):
            grid.setdefault((math.floor(p[0] / tol), math.floor(p[1] / tol)), []).append(pid)
        return pid

    def xy(self, pid):
        return self.points[pid]["x"], self.points[pid]["y"]

    def curve(self, same, construction, **c):
        """same: what makes two curves the same one. A solid line wins over a dashed one on top of it."""
        old = self.seen.get(same)
        if old is not None:
            self.doubles += 1
            if not construction:
                old.pop("construction", None)
            return
        c = dict({"id": self.id("c", len(self.curves))}, **c)
        if construction:
            c["construction"] = True
        self.seen[same] = c
        self.curves.append(c)

    def add(self, c, construction):
        k, g = c[0], lambda v: round(v / (2 * self.join))
        if k == "line":
            a, b = self.point(self.at(c[1])), self.point(self.at(c[2]))
            if a == b:
                self.tiny += 1
                return
            self.curve(("line", frozenset((a, b))), construction, type="line", p1=a, p2=b)
        elif k == "circle" or k == "arc" and c[2] * self.mm < self.join:
            C, r = self.at(c[1]), c[2] * self.mm
            if r < self.join:
                self.tiny += 1
                return
            self.curve(("circle", g(C[0]), g(C[1]), g(r)), construction, type="circle", c=self.point(C, False), r=r)
        elif k == "arc":
            C, r = self.at(c[1]), c[2] * self.mm
            t0, t1 = c[3] + self.angle, c[4] + self.angle
            s, e = (self.point((C[0] + r * math.cos(t), C[1] + r * math.sin(t))) for t in (t0, t1))
            if s == e:
                if t1 - t0 > math.pi:
                    self.add(("circle", c[1], c[2]), construction)
                else:
                    self.tiny += 1
                return
            # the ends may have moved a hair to meet their neighbours: put the centre at the same distance from both
            (x0, y0), (x1, y1) = self.xy(s), self.xy(e)
            d = math.hypot(x1 - x0, y1 - y0)
            n = ((y0 - y1) / d, (x1 - x0) / d)
            m = ((x0 + x1) / 2, (y0 + y1) / 2)
            h = (C[0] - m[0]) * n[0] + (C[1] - m[1]) * n[1]
            C = (m[0] + n[0] * h, m[1] + n[1] * h)
            self.curve(("arc", s, e, g(C[0]), g(C[1])), construction, type="arc", c=self.point(C, False), s=s, e=e)
        elif k == "ellipse":
            C, u, r = self.at(c[1]), c[2], c[3] * self.mm
            a, b = self.move[:2]
            A = (C[0] + a * u[0] - b * u[1], C[1] + b * u[0] + a * u[1])
            if r < self.join:
                self.tiny += 1
                return
            self.curve(("ellipse", g(C[0]), g(C[1]), g(r), g(_dist(A, C))), construction, type="ellipse", c=self.point(C, False), a=self.point(A, False), r=r)
        elif k == "spline":
            P = [self.at(p) for p in c[1]]
            closed = c[2]
            ids = [self.point(P[0], not closed)]
            for p in P[1:-1]:
                if _dist(p, self.xy(ids[-1])) > 1e-6:
                    ids.append(self.point(p, False))
            last = self.point(P[-1], not closed)
            if last != ids[-1]:
                ids.append(last)
            if len(ids) < (3 if closed else 2):
                self.tiny += 1
                return
            if len(ids) == 2:
                self.curve(("line", frozenset(ids)), construction, type="line", p1=ids[0], p2=ids[1])
                return
            m = self.xy(ids[len(ids) // 2])
            self.curve(("spline", frozenset((ids[0], ids[-1])), len(ids), g(m[0]), g(m[1])), construction, type="spline", pts=ids, closed=closed)
        elif k == "point":
            self.points[self.point(self.at(c[1]), False)]["standalone"] = True

    def result(self, level):
        ends = {}
        for c in self.curves:
            if c.get("construction"):
                continue
            two = (c["p1"], c["p2"]) if c["type"] == "line" else (c["s"], c["e"]) if c["type"] == "arc" else (c["pts"][0], c["pts"][-1]) \
                if c["type"] == "spline" and not c["closed"] else ()
            for p in two:
                ends[p] = ends.get(p, 0) + 1
        loose = [self.xy(p) for p, n in ends.items() if n == 1]
        if len(loose) <= 400:
            loose = [p for p in loose if not self.touches(p)]
        if level:
            for n, c in enumerate(self.curves):
                if c["type"] == "line":
                    (x0, y0), (x1, y1) = self.xy(c["p1"]), self.xy(c["p2"])
                    t = 1e-5 if abs(y1 - y0) < 1e-5 else 0
                    if t or abs(x1 - x0) < 1e-5:
                        self.cons.append({"id": self.id("k", n), "type": "horizontal" if t else "vertical", "l": c["id"]})
        return {"sketch": {"points": self.points, "curves": self.curves, "cons": self.cons}, "count": len(self.curves), "loose": loose,
                "doubles": self.doubles, "tiny": self.tiny}

    def touches(self, p):
        """Does a loose end lie on another line, circle or arc? (a rib that meets a wall in the middle)"""
        for c in self.curves:
            if c.get("construction"):
                continue
            if c["type"] == "line":
                a, b = self.xy(c["p1"]), self.xy(c["p2"])
                if min(_dist(p, a), _dist(p, b)) > self.join and _seg_dist(p, a, b) <= self.join:
                    return True
            elif c["type"] in ("circle", "arc"):
                C = self.xy(c["c"])
                r = c["r"] if c["type"] == "circle" else _dist(C, self.xy(c["s"]))
                if abs(_dist(p, C) - r) > self.join:
                    continue
                if c["type"] == "circle":
                    return True
                s, e = self.xy(c["s"]), self.xy(c["e"])
                if min(_dist(p, s), _dist(p, e)) > self.join:
                    t, t0, t1 = (math.atan2(q[1] - C[1], q[0] - C[0]) for q in (p, s, e))
                    if (t - t0) % (2 * math.pi) < (t1 - t0) % (2 * math.pi):
                        return True
        return False


# ------------------------------------------------------------------ reading
def read(data):
    d = Drawing()
    section, block, poly, todo = "", None, None, []
    for kind, tags in _records(_text(data)):
        if kind == "SECTION":
            section = (tags[0][1] if tags else "").upper()
            if section == "HEADER":
                for (c, v), (_, x) in zip(tags, tags[1:]):
                    if c == 9 and v.upper() == "$INSUNITS":
                        d.units = UNITS.get(int(_num(x)))
        elif kind == "ENDSEC":
            section, block, poly = "", None, None
        elif section == "TABLES":
            e = _Entity(kind, tags)
            if kind == "LAYER":
                n = _name(e.by.get(2, "0"))
                d._tables[n.casefold()] = {"name": n, "shown": e.get(62, 7) >= 0 and not e.int(70) & 1, "line": e.by.get(6, "").strip().casefold()}
            elif kind == "LTYPE":
                d._dashes[e.by.get(2, "").strip().casefold()] = e.int(73) > 0
        elif section in ("BLOCKS", "ENTITIES"):
            e = _Entity(kind, tags)
            if kind == "BLOCK":
                block = (e.xyz(10), [])
                d._blocks[_name(e.by.get(2, "")).casefold()] = block
            elif kind == "ENDBLK":
                block = None
            elif kind == "VERTEX":
                if poly is not None:
                    poly.children.append(e)
            elif kind == "SEQEND":
                poly = None
            else:
                poly = e if kind == "POLYLINE" else None
                if section == "ENTITIES":
                    todo.append(e)
                elif block is not None:
                    block[1].append(e)
    for i, e in enumerate(todo):
        progress.report(i, len(todo), "line or curve")
        d.add(e, ID)
    if not d.curves:
        got = ", ".join(sorted(d.left_out))
        raise UserError("There are no lines or curves in this drawing" + (" (only %s)" % got if got else ""))
    return d


# ---- drawings that were read a moment ago, so choosing other layers or units doesn't read the file again
_lock = threading.Lock()
_kept = {}


def keep(data):
    """-> (id, Drawing)"""
    k = hashlib.sha256(data).hexdigest()[:32]
    with _lock:
        d = _kept.pop(k, None)
    d = d or read(data)
    with _lock:
        _kept[k] = d
        while len(_kept) > 3:
            del _kept[next(iter(_kept))]
    return k, d


def kept(k):
    with _lock:
        return _kept.get(k)
