"""Smooth skins the kernel's own loft and sweep can't make: lofts that follow guide curves or leave their end
profiles at a set tangency, and sweeps that twist and scale along the path.

Every skin is a set of patches that share their borders. A patch is sampled as a grid of points on the wanted
surface and one bicubic B-spline goes exactly through that grid. All patches of a skin use the same stations along
its length, so neighbouring patches meet in the very same curve and the skin closes into a watertight solid.
"""
import math

import numpy as np

import FreeCAD as App
import Part

V = App.Vector


class SkinError(Exception):
    """A problem with the picked curves, worded for the user."""


def xyz(p):
    return np.array([p.x, p.y, p.z])


def unit(a):
    n = np.linalg.norm(a, axis=-1, keepdims=True)
    return a / np.where(n < 1e-300, 1.0, n)


# ---------------------------------------------------------------- cubic B-spline interpolation

def _knots(t):
    """Not-a-knot cubic knots for interpolation at t: cubic data with breaks at any station but the second and
    the second to last comes back exactly."""
    return np.concatenate(([t[0]] * 4, t[2:-2], [t[-1]] * 4))


def _collocation(t, knots):
    n = len(t)
    A = np.zeros((n, n))
    for i, x in enumerate(t):
        s = min(max(int(np.searchsorted(knots, x, side="right")) - 1, 3), n - 1)
        N = [1.0]
        for d in range(1, 4):
            new = [0.0] * (d + 1)
            for r in range(d):
                a, b = knots[s + r + 1 - d], knots[s + r + 1]
                w = N[r] / (b - a) if b > a else 0.0
                new[r] += (b - x) * w
                new[r + 1] += (x - a) * w
            N = new
        A[i, s - 3:s + 1] = N
    return A


def fit_surface(P, u, v):
    """A bicubic B-spline surface through the grid P[iu, iv] at the parameters u, v (at least 4 each)."""
    ku, kv = _knots(u), _knots(v)
    nu, nv = len(u), len(v)
    C = np.linalg.solve(_collocation(u, ku), P.reshape(nu, -1)).reshape(nu, nv, 3)
    C = np.linalg.solve(_collocation(v, kv), C.transpose(1, 0, 2).reshape(nv, -1)).reshape(nv, nu, 3).transpose(1, 0, 2)
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots([[V(*C[i, j]) for j in range(nv)] for i in range(nu)],
                               [4] + [1] * (nu - 4) + [4], [4] + [1] * (nv - 4) + [4],
                               ku[3:-3].tolist(), kv[3:-3].tolist(), False, False, 3, 3)
    return s


def fit_curve(P, t):
    """A cubic B-spline curve through the points P at the parameters t."""
    k = _knots(t)
    C = np.linalg.solve(_collocation(t, k), P)
    c = Part.BSplineCurve()
    c.buildFromPolesMultsKnots([V(*p) for p in C], [4] + [1] * (len(t) - 4) + [4], k[3:-3].tolist(), False, 3)
    return c


def _solve(A, R):
    return np.linalg.solve(A, R.reshape(len(R), -1)).reshape(R.shape)


def spline_slopes(t, Y, period=None, start=None, end=None):
    """Slopes at t of the C2 cubic spline through Y (natural ends, or the given end slopes, or periodic)."""
    n = len(t)
    Y = np.asarray(Y, float)
    if period is not None:
        h = np.diff(np.append(t, t[0] + period))
        if n == 1:
            return np.zeros_like(Y)
        A, R = np.zeros((n, n)), np.zeros_like(Y)
        for i in range(n):
            hm, hp, im, ip = h[i - 1], h[i], (i - 1) % n, (i + 1) % n
            A[i, im] += 1 / hm
            A[i, i] += 2 / hm + 2 / hp
            A[i, ip] += 1 / hp
            R[i] = 3 * ((Y[i] - Y[im]) / hm ** 2 + (Y[ip] - Y[i]) / hp ** 2)
        return _solve(A, R)
    h = np.diff(t)
    A, R = np.zeros((n, n)), np.zeros_like(Y)
    for i in range(1, n - 1):
        A[i, i - 1], A[i, i], A[i, i + 1] = 1 / h[i - 1], 2 / h[i - 1] + 2 / h[i], 1 / h[i]
        R[i] = 3 * ((Y[i] - Y[i - 1]) / h[i - 1] ** 2 + (Y[i + 1] - Y[i]) / h[i] ** 2)
    if start is None:
        A[0, 0], A[0, 1], R[0] = 2, 1, 3 * (Y[1] - Y[0]) / h[0]
    else:
        A[0, 0], R[0] = 1, start
    if end is None:
        A[-1, -1], A[-1, -2], R[-1] = 2, 1, 3 * (Y[-1] - Y[-2]) / h[-1]
    else:
        A[-1, -1], R[-1] = 1, end
    return _solve(A, R)


def hermite(t, Y, M, x, period=None):
    """The cubic spline with values Y and slopes M at t, evaluated at x."""
    Y, M, x = np.asarray(Y, float), np.asarray(M, float), np.asarray(x, float)
    if period is not None:
        x = t[0] + np.mod(x - t[0], period)
        t, Y, M = np.append(t, t[0] + period), np.concatenate((Y, Y[:1])), np.concatenate((M, M[:1]))
    k = np.clip(np.searchsorted(t, x, side="right") - 1, 0, len(t) - 2)
    h = t[k + 1] - t[k]
    s = (x - t[k]) / h
    sh = (-1,) + (1,) * (Y.ndim - 1)
    s, h = s.reshape(sh), h.reshape(sh)
    return ((1 + 2 * s) * (1 - s) ** 2 * Y[k] + s * (1 - s) ** 2 * h * M[k]
            + s * s * (3 - 2 * s) * Y[k + 1] + s * s * (s - 1) * h * M[k + 1])


# ---------------------------------------------------------------- curves by arc length

class Chain:
    """Connected edges as one curve, read by arc length (0 to 1)."""

    def __init__(self, wire):
        self.wire = wire
        self.edges = []
        for e in wire.OrderedEdges:
            L = e.Length
            if L > 1e-9:
                self.edges.append((e, L, e.Orientation == "Reversed"))
        if not self.edges:
            raise SkinError("One of the curves has no length")
        # OrderedEdges can leave a lone edge's direction open: keep each edge's end on the next one's start
        ends = [self._ends(i) for i in range(len(self.edges))]
        for i, (e, L, rev) in enumerate(self.edges):
            a, b = ends[i]
            if i == 0 and len(self.edges) > 1:
                c, d = ends[1]
                if min((b - c).Length, (b - d).Length) > min((a - c).Length, (a - d).Length) + 1e-7:
                    self.edges[0], ends[0] = (e, L, not rev), (b, a)
            elif i and (ends[i - 1][1] - a).Length > (ends[i - 1][1] - b).Length + 1e-7:
                self.edges[i], ends[i] = (e, L, not rev), (b, a)
        self.length = sum(L for _, L, _ in self.edges)
        self.cum = np.concatenate(([0.0], np.cumsum([L for _, L, _ in self.edges]))) / self.length
        self.cum[-1] = 1.0
        self.closed = (ends[0][0] - ends[-1][1]).Length < 1e-6 * max(1.0, self.length)

    def _ends(self, i):
        e, _, rev = self.edges[i]
        a, b = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
        return (b, a) if rev else (a, b)

    def reverse(self):
        self.edges = [(e, L, not r) for e, L, r in reversed(self.edges)]
        self.cum = 1.0 - self.cum[::-1]
        return self

    def _param(self, s):
        s = s % 1.0 if self.closed and not 0 <= s <= 1 else min(max(s, 0.0), 1.0)
        k = min(max(int(np.searchsorted(self.cum, s, side="right")) - 1, 0), len(self.edges) - 1)
        e, L, rev = self.edges[k]
        d = min(max((s - self.cum[k]) * self.length, 0.0), L)
        if rev:
            d = L - d
        return e, (e.FirstParameter if d <= 0 else e.LastParameter if d >= L else e.getParameterByLength(d)), rev

    def at(self, ss):
        return np.array([xyz(e.valueAt(p)) for e, p, _ in (self._param(float(s)) for s in ss)])

    def tangents(self, ss):
        out = []
        for s in ss:
            e, p, rev = self._param(float(s))
            t = xyz(e.tangentAt(p))
            out.append(-t if rev else t)
        return unit(np.array(out))

    def locate(self, p):
        """(arc length position of the point of the curve nearest to p, distance)."""
        best = (0.0, 1e99)
        for k, (e, L, rev) in enumerate(self.edges):
            d, pairs, _ = e.distToShape(Part.Vertex(p))
            if d < best[1] - 1e-9:
                q = pairs[0][0]
                a = e.FirstParameter
                u = min(max(e.Curve.parameter(q), a), e.LastParameter) if hasattr(e.Curve, "parameter") else a
                if (e.valueAt(u) - q).Length > 1e-4 * max(1.0, L):      # a periodic curve can answer a turn away
                    u = min((a + (e.LastParameter - a) * i / 720.0 for i in range(721)), key=lambda x: (e.valueAt(x) - q).Length)
                part = e.getLength(a, u) if hasattr(e, "getLength") else Part.Edge(e.Curve, a, u).Length if u > a else 0.0
                f = part / L
                best = (self.cum[k] + (1 - f if rev else f) * L / self.length, d)
        return best

    def kinks(self, tol=math.radians(2)):
        """Positions where the curve turns a corner."""
        out = []
        n = len(self.edges)
        for k in range(n):
            if k == 0 and not self.closed:
                continue
            e0, _, r0 = self.edges[k - 1]
            e1, _, r1 = self.edges[k]
            a = xyz(e0.tangentAt(e0.FirstParameter if r0 else e0.LastParameter)) * (-1 if r0 else 1)
            b = xyz(e1.tangentAt(e1.LastParameter if r1 else e1.FirstParameter)) * (-1 if r1 else 1)
            if math.acos(float(np.clip(unit(a) @ unit(b), -1, 1))) > tol:
                out.append(float(self.cum[k]) if k else 0.0)
        return out

    def joints(self):
        """Where the edges meet, and corners inside a closed single edge."""
        return [float(c) for c in self.cum[:-1]] if len(self.edges) > 1 else self.kinks()

    def turning(self, n=400):
        """(positions, running total of how far the curve has turned, in radians)."""
        s = np.linspace(0, 1, n + 1)
        t = self.tangents(s)
        ang = np.arccos(np.clip((t[1:] * t[:-1]).sum(1), -1, 1))
        return s, np.concatenate(([0.0], np.cumsum(ang)))


def stations(lo, hi, curves, step=0.14, least=9, most=260):
    """Parameters from lo to hi, closer together where the curves turn faster. curves: [(x, running turn)]."""
    x = np.linspace(lo, hi, 401)
    rate = np.zeros(400)
    for cx, cy in curves:
        rate = np.maximum(rate, np.diff(np.interp(x, cx, cy)))
    # an even spread everywhere, plus one station per `step` radians; smoothed so spacing changes gradually
    ker = np.ones(15) / 15
    rate = np.convolve(np.pad(rate, 7, mode="edge"), ker, mode="valid")
    dens = rate / step + (least - 1) / 400.0
    c = np.concatenate(([0.0], np.cumsum(dens)))
    n = int(min(max(math.ceil(c[-1]) + 1, least), most))
    out = np.interp(np.linspace(0, c[-1], n), c, x)
    out[0], out[-1] = lo, hi
    return out


# ---------------------------------------------------------------- skins into solids

def skin_faces(grids):
    """[(P, u, v, closed in u)] -> (faces, start edges, end edges)."""
    faces, a, b = [], [], []
    for P, u, v, closed in grids:
        if closed:      # wrap a few stations round, fit, and cut back: the seam comes out smooth
            k, per = 6, u[-1] - u[0]
            P = np.concatenate((P[-1 - k:-1], P, P[1:1 + k]))
            uu = np.concatenate((u[-1 - k:-1] - per, u, u[1:1 + k] + per))
            s = fit_surface(P, uu, v)
            s.segment(u[0], u[-1], v[0], v[-1])
        else:
            s = fit_surface(P, u, v)
        faces.append(s.toShape())
        for lst, vv in ((a, v[0]), (b, v[-1])):
            c = s.vIso(vv)
            if closed:
                c = c.toShape()
                lst.append(c)
            elif np.linalg.norm(P[0, 0 if vv == v[0] else -1] - P[-1, 0 if vv == v[0] else -1]) > 1e-9 or \
                    np.ptp(P[:, 0 if vv == v[0] else -1], axis=0).max() > 1e-9:
                lst.append(c.toShape())
    return faces, a, b


def cap(edges):
    return Part.Face(Part.Wire(Part.sortEdges(edges)[0]))


def close_solid(faces, caps, tol=1e-4):
    """Side faces and end caps sewn into one solid."""
    sh = Part.makeCompound(list(faces) + list(caps)).copy()
    sh.sewShape(tol)
    if len(sh.Shells) != 1 or not sh.Shells[0].isClosed():
        raise SkinError("The shape does not close up into a solid")
    so = Part.Solid(sh.Shells[0])
    if not so.isValid():
        so.fix(1e-6, 1e-6, tol)
    if so.Volume < 0:
        so = Part.Solid(so.Shells[0].reversed())
    if not so.isValid() or so.Volume <= 1e-9:
        raise SkinError("The result crosses itself")
    return so


def skin_solid(grids):
    faces, a, b = skin_faces(grids)
    return close_solid(faces, [cap(a), cap(b)])


# ---------------------------------------------------------------- lofts

def _loop_normal(P):
    c = P.mean(0)
    return np.cross(P - c, np.roll(P, -1, 0) - c).sum(0)


def _match(loops, hits):
    """Matching positions on the profiles. hits[j] = positions of the guides on profile j (or one start each).
    -> (u of each match, S[j][k] position on profile j (growing), corner[k])."""
    m = len(loops)
    n = len(hits[0])
    tol = 1e-5
    order = sorted(range(n), key=lambda i: hits[0][i])
    base = [hits[j][order[0]] for j in range(m)]
    rel = [[(hits[j][i] - base[j]) % 1.0 for i in order] for j in range(m)]
    for j in range(m):
        for i in range(1, n):
            if rel[j][i] <= rel[j][i - 1] + tol:
                raise SkinError("The guide curves meet the profiles in a different order on profile %d, or two guides meet it "
                                "at the same point" % (j + 1))
    corners = []
    for j in range(m):
        cs = sorted((c - base[j]) % 1.0 for c in loops[j].joints())
        corners.append([c for c in cs])
    S, corner = [[] for _ in range(m)], []
    for i in range(n):
        lo = [rel[j][i] for j in range(m)]
        hi = [rel[j][i + 1] if i + 1 < n else 1.0 for j in range(m)]
        at = any(min(abs(c - lo[j]), 1 - abs(c - lo[j])) < tol for j in range(m) for c in corners[j])
        for j in range(m):
            S[j].append(lo[j])
        corner.append(at)
        inside = [[(c - lo[j]) / (hi[j] - lo[j]) for c in corners[j] if lo[j] + tol < c < hi[j] - tol] for j in range(m)]
        if len({len(x) for x in inside}) == 1:
            rows = list(zip(*inside))                       # the same number of corners: first to first, and so on
        else:
            fr = []
            for f in sorted(x for xs in inside for x in xs):
                if not fr or f - fr[-1] > 0.004:
                    fr.append(f)
            rows = [(f,) * m for f in fr]
        for r in rows:
            for j in range(m):
                S[j].append(lo[j] + r[j] * (hi[j] - lo[j]))
            corner.append(True)
    S = np.array(S)
    return S.mean(0), S, corner


def _start(prev, prev0, loop):
    """Where profile `loop` starts so it lines up with the profile before it (which starts at prev0)."""
    n = 48
    ref = prev.at((prev0 + np.arange(n) / n) % 1.0)
    ref = ref - ref.mean(0)
    cand = loop.joints() or [i / 96.0 for i in range(96)]
    if len(cand) > 1 and len(prev.joints()) != len(cand) and prev.joints():
        cand = cand + [i / 48.0 for i in range(48)]
    fine = loop.at(np.arange(960) / 960.0)
    fine = fine - fine.mean(0)
    size = np.sqrt((ref ** 2).sum(1).mean()) / max(np.sqrt((fine ** 2).sum(1).mean()), 1e-9)
    best = min(cand, key=lambda c: ((fine[(np.round((c + np.arange(n) / n) * 960).astype(int)) % 960] * size - ref) ** 2).sum())
    return float(best)


def loft_grids(wires, guides=(), start=None, end=None, tangents=None):
    """Patches of a loft through closed profiles that follows guide curves.
    start / end: None (free), or ("normal", size) / ("tangent", size); tangents(which, chain, positions, corner flags)
    gives the leaving directions for "tangent"."""
    m = len(wires)
    loops = [Chain(w) for w in wires]
    for j, lp in enumerate(loops):
        if not lp.closed:
            raise SkinError("Profile %d is not a closed loop" % (j + 1))
    ring = np.arange(240) / 240.0
    pts = [lp.at(ring) for lp in loops]
    cen = [p.mean(0) for p in pts]
    nor = [unit(_loop_normal(p)) for p in pts]
    for j in range(1, m):      # all profiles go round the same way
        d = unit(cen[j] - cen[j - 1])
        a, b = nor[j - 1] @ d, nor[j] @ d
        same = a * b if min(abs(a), abs(b)) > 0.15 else nor[j - 1] @ nor[j]
        if same < 0:
            loops[j].reverse()
            nor[j] = -nor[j]
    gs = [Chain(w) for w in guides]
    tol = 0.02
    if gs:
        hits, along = [], []
        for i, g in enumerate(gs):
            if g.kinks():
                raise SkinError("Guide %d has a sharp corner: guides must be smooth" % (i + 1))
        for j, lp in enumerate(loops):
            row, al = [], []
            for i, g in enumerate(gs):
                d, pairs, _ = g.wire.distToShape(lp.wire)
                if d > tol:
                    raise SkinError("Guide %d misses profile %d by %.3g mm: every guide must touch every profile" % (i + 1, j + 1, d))
                row.append(lp.locate(pairs[0][1])[0] % 1.0)
                al.append(g.locate(pairs[0][0])[0])
            hits.append(row)
            along.append(al)
        along = np.array(along)
        for i, g in enumerate(gs):
            d = np.diff(along[:, i])
            if (d < 0).all():
                g.reverse()
                along[:, i] = 1 - along[:, i]
            elif not (d > 0).all():
                raise SkinError("Guide %d does not pass the profiles in the picked order" % (i + 1))
        order = sorted(range(len(gs)), key=lambda i: hits[0][i])
        hits = [[h[i] for i in order] for h in hits]
        gs, along = [gs[i] for i in order], along[:, order]
        base = [h[0] for h in hits]
    else:
        base = [(loops[0].joints() or [0.0])[0]]
        for j in range(1, m):
            base.append(_start(loops[j - 1], base[-1], loops[j]))
        hits = [[b] for b in base]
    um, S, corner = _match(loops, hits)
    n = len(um)
    if gs:
        gu = np.array([um[k] for k in range(n) if any(abs(S[0][k] - (h - base[0]) % 1.0) < 1e-12 for h in hits[0])])
        # blends: 1 at their own guide, 0 at the others; smooth round a smooth profile, independent on each side of
        # a corner (so the straight side of a square stays straight between two guides on its corners)
        card = np.eye(len(gs))
        card_m = spline_slopes(gu, card, period=1.0)

        def blend(x, lo, hi):
            if lo is None:
                return hermite(gu, card, card_m, x, period=1.0)
            gg = np.concatenate((gu - 1, gu, gu + 1, gu + 2))
            cc = np.concatenate([card] * 4)
            at = np.array([lo] + [g for g in gg if lo + 1e-9 < g < hi - 1e-9] + [hi])
            val = np.stack([np.interp(at, gg, cc[:, i]) for i in range(len(gs))], axis=1)
            return hermite(at, val, spline_slopes(at, val), x)
    # lengthwise parameter: the average distance between neighbouring profiles
    if gs:
        step = np.mean([np.diff(along[:, i]) * g.length for i, g in enumerate(gs)], axis=0)
    else:
        us = np.arange(64) / 64.0
        q = [lp.at((base[j] + np.interp(us, np.append(um, 1.0), np.append(S[j], 1.0))) % 1.0) for j, lp in enumerate(loops)]
        step = np.array([np.linalg.norm(q[j + 1] - q[j], axis=1).mean() for j in range(m - 1)])
    if step.min() < 1e-6:
        raise SkinError("Two profiles are in the same place")
    vj = np.concatenate(([0.0], np.cumsum(step)))
    if gs:
        gm = spline_slopes(vj, along)
        turn = []
        for i, g in enumerate(gs):
            sx, sy = g.turning()
            turn.append((np.interp(sx, along[:, i], vj, left=-1, right=vj[-1] + 1), sy))
        bend = start or end
        v = np.concatenate([stations(vj[j], vj[j + 1], turn, least=17 if bend or m > 2 else 11)[0 if j == 0 else 1:] for j in range(m - 1)])
        amount = np.clip(hermite(vj, along, gm, v), 0, 1)
        G = [g.at(amount[:, i]) for i, g in enumerate(gs)]
    else:
        v = np.concatenate([np.linspace(vj[j], vj[j + 1], 7)[0 if j == 0 else 1:] for j in range(m - 1)])
    turns = []
    for j, lp in enumerate(loops):
        sx, sy = lp.turning(720)
        # running turn from the start point on, over the common parameter
        rate = np.diff(sy)
        mid = ((sx[1:] + sx[:-1]) / 2 - base[j]) % 1.0
        o = np.argsort(mid)
        turns.append((np.interp(mid[o], np.append(S[j], 1.0), np.append(um, 1.0)), np.cumsum(rate[o])))

    def slopes_at(which, ss, where):
        j = 0 if which == "start" else m - 1
        spec = start if which == "start" else end
        if not spec:
            return None
        nrm = nor[j]
        d = cen[1] - cen[0] if which == "start" else cen[-1] - cen[-2]
        if nrm @ d < 0:
            nrm = -nrm
        if spec[0] == "normal":
            D = np.repeat(nrm[None], len(ss), 0)
        else:
            D = tangents(j, loops[j], ss, where, nrm if which == "start" else -nrm)
            if which == "end":
                D = -D
        return D * spec[1]

    ks = [k for k, c in enumerate(corner) if c]
    runs = [(None, None)] if not ks else [(ks[i], ks[i + 1] if i + 1 < len(ks) else ks[0] + n) for i in range(len(ks))]
    U2, S2 = np.concatenate((um, um + 1.0)), np.concatenate((S, S + 1.0), axis=1)
    grids = []
    for a, b in runs:
        closed = a is None
        lo, hi = (0.0, 1.0) if closed else (U2[a], U2[b])
        cur = [(np.concatenate((x, x + 1)), np.concatenate((y, y + y[-1]))) for x, y in turns]
        straight = not closed and all(np.interp(hi, *c) - np.interp(lo, *c) < 1e-6 for c in cur)
        if straight and not gs and not (start or end):
            u = np.linspace(lo, hi, 4)
        else:
            u = stations(lo, hi, cur, least=33 if closed else 13)
        prof = []
        for j, lp in enumerate(loops):
            if closed:
                D = S[j] - um
                s = u + hermite(um, D, spline_slopes(um, D, period=1.0), u, period=1.0) if n > 1 else u + D[0]
            else:
                kk = np.arange(a, b + 1)
                s = hermite(U2[kk], S2[j][kk], spline_slopes(U2[kk], S2[j][kk]), u)
                s[0], s[-1] = S2[j][a], S2[j][b]
            if (np.diff(s) <= 0).any():
                s = np.interp(u, U2, S2[j])
            pos = (base[j] + s) % 1.0
            P = lp.at(pos)
            if closed:
                P[-1] = P[0]
            prof.append((P, pos))
        Q = np.array([p for p, _ in prof])
        ends = (None, None) if closed else (True, True)
        M = spline_slopes(vj, Q, start=slopes_at("start", prof[0][1], ends), end=slopes_at("end", prof[-1][1], ends))
        L = hermite(vj, Q, M, v)                             # [v, u, 3]
        if gs:
            A = blend(u, None if closed else lo, hi)          # [u, guide]
            # the same loft along each guide, so the correction is zero on the profiles
            X = np.array([lp.at([(base[j] + S[j][np.argmin(abs(um - g0))]) % 1.0 for g0 in gu]) for j, lp in enumerate(loops)])
            se = [None, None]
            for w, j in ((0, 0), (1, m - 1)):
                if (start, end)[w]:
                    se[w] = slopes_at("start" if w == 0 else "end",
                                      [(base[j] + S[j][np.argmin(abs(um - g0))]) % 1.0 for g0 in gu], (None, None))
            XM = spline_slopes(vj, X, start=se[0], end=se[1])
            LX = hermite(vj, X, XM, v)                        # [v, guide, 3]
            dG = np.stack(G, axis=1) - LX
            L = L + np.einsum("ug,vgk->vuk", A, dG)
        # snap to the profiles exactly
        grids.append((L.transpose(1, 0, 2), u, v, closed))
    return grids


# ---------------------------------------------------------------- twisting, scaling sweeps

def path_frames(path, ss, axis=None, fixed=False):
    """(points, frames [n, 3, 3] whose columns move with the path). The frame does not spin about the path;
    along a helix (axis given) it keeps its angle to the axis."""
    P, T = path.at(ss), path.tangents(ss)
    n = len(ss)
    if fixed:
        return P, np.repeat(np.eye(3)[None], n, 0)
    if axis is not None:
        z = unit(np.asarray(axis, float))
        X = unit(np.cross(T, z))
        return P, np.stack((X, np.cross(T, X), T), axis=2)
    t0 = T[0]
    r = unit(np.cross(t0, [0, 0, 1.0] if abs(t0[2]) < 0.9 else [1.0, 0, 0]))
    R = [r]
    for i in range(n - 1):       # double reflection (Wang et al. 2008): a frame with no spin
        v1 = P[i + 1] - P[i]
        c1 = v1 @ v1
        if c1 < 1e-24:
            R.append(R[-1])
            continue
        rl = R[-1] - 2 / c1 * (v1 @ R[-1]) * v1
        tl = T[i] - 2 / c1 * (v1 @ T[i]) * v1
        v2 = T[i + 1] - tl
        c2 = v2 @ v2
        r = rl if c2 < 1e-24 else rl - 2 / c2 * (v2 @ rl) * v2
        R.append(unit(r - T[i + 1] * (r @ T[i + 1])))
    R = np.array(R)
    return P, np.stack((R, np.cross(T, R), T), axis=2)


def sweep_grids(wire, path, twist=0.0, scale=1.0, axis=None, fixed=False):
    """Patches of a sweep of one closed wire along a smooth path, turning by `twist` degrees and growing to `scale`
    times its size at the far end, evenly along the path."""
    if path.closed:
        raise SkinError("Twist and scale need an open path")
    if path.kinks():
        raise SkinError("Twist and scale need a smooth path: this one has a sharp corner")
    lp = Chain(wire)
    p0, p1 = path.at([0.0, 1.0])
    near = lambda p: wire.distToShape(Part.Vertex(V(*p)))[0]
    if near(p1) < near(p0) - 1e-7:
        path.reverse()
        p0 = p1
    tw = math.radians(twist)
    sx, sy = path.turning()
    sx, idx = np.unique(sx, return_index=True)
    v = stations(0.0, 1.0, [(sx, sy[idx] + abs(tw) * sx)], step=0.2, least=9, most=1500)
    fine = np.unique(np.concatenate((v, np.linspace(0, 1, 401))))
    P, F = path_frames(path, fine, axis, fixed)
    at = np.searchsorted(fine, v)
    P, F = P[at], F[at]
    T = path.tangents(v) if fixed else F[:, :, 2]
    k = 1 + (scale - 1) * v
    # turn about the path direction
    c, s = np.cos(tw * v), np.sin(tw * v)
    K = np.zeros((len(v), 3, 3))
    K[:, 0, 1], K[:, 0, 2], K[:, 1, 0] = -T[:, 2], T[:, 1], T[:, 2]
    K[:, 1, 2], K[:, 2, 0], K[:, 2, 1] = -T[:, 0], -T[:, 1], T[:, 0]
    R = np.eye(3)[None] + s[:, None, None] * K + (1 - c)[:, None, None] * (K @ K)
    A = k[:, None, None] * (R @ F @ F[0].T)
    js = lp.joints()
    grids = []
    tx, ty = lp.turning(720)
    cur = (np.concatenate((tx, tx[1:] + 1)), np.concatenate((ty, ty[1:] + ty[-1])))
    runs = [(js[i], js[i + 1] if i + 1 < len(js) else js[0] + 1) for i in range(len(js))] or [(0.0, 1.0)]
    for lo, hi in runs:
        closed = not js
        if not closed and np.interp(hi, *cur) - np.interp(lo, *cur) < 1e-6:
            u = np.linspace(lo, hi, 4)
        else:
            u = stations(lo, hi, [cur], least=33 if closed else 9)
        q = lp.at(u % 1.0)
        if not closed:
            q[-1] = lp.at([hi % 1.0])[0]
        else:
            q[-1] = q[0]
        X = np.einsum("vij,uj->uvi", A, q - p0) + P[None]
        grids.append((X, u, v, closed))
    return grids
