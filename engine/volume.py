"""The exact volume of a part.

The kernel's Shape.Volume integrates over a face as if its surface and its outline were smooth in one piece, however many
pieces (knots) a spline is made of. That is right for everything made of planes, cylinders, cones, spheres and tori with
straight and round edges, but 0.3 % off on a plain extruded spline outline, several percent on some freeform parts, and
useless for the small difference between two such volumes.

volume(shape) keeps the kernel's answer for the simple faces and integrates the others itself, piece by piece:
a face adds the integral of P . (Su x Sv) / 3 over its area in (u, v), which by Green's theorem is an integral along its
outline of G(u, v) dv, with G the integral over u from the left side of the surface. No triangles are involved."""
import logging
import math

import numpy as np

import FreeCAD as App
import Part

import progress

SIMPLE = {"Part::GeomPlane", "Part::GeomCylinder", "Part::GeomCone", "Part::GeomSphere", "Part::GeomToroid"}
EASY = {"Part::GeomLine", "Part::GeomLineSegment", "Part::GeomCircle", "Part::GeomEllipse"}
MOST = 20_000_000          # points on one face: more than this is left to the kernel
BATCH = 400_000
LARGEST = 1000             # so many faces of a part are integrated here, the largest ones (about 3 ms each)


def _gauss(n, _kept={}):
    if n not in _kept:
        _kept[n] = np.polynomial.legendre.leggauss(n)
    return _kept[n]


def _slope(n, _kept={}):
    """Matrix: values at the Gauss points of -1..1 -> slopes there"""
    if n not in _kept:
        x = _gauss(n)[0]
        P = np.polynomial.polynomial
        _kept[n] = np.stack([P.polyval(x, P.polyder(c)) for c in np.linalg.inv(np.vander(x, n, increasing=True)).T], 1)
    return _kept[n]


def _nodes(a, b, n):
    """Gauss points and weights on the intervals a[i]..b[i] -> two arrays (len(a), n)"""
    x, w = _gauss(n)
    h = (b - a) / 2
    return (a + b)[:, None] / 2 + h[:, None] * x, h[:, None] * w


def _basis(k, p, at):
    """Non-zero B-spline basis functions of degree p (knot sequence k) and their slopes at each point -> first index, B, D"""
    n = len(k) - p - 1
    i = np.clip(np.searchsorted(k, at, side="right") - 1, p, n - 1)
    B = np.zeros(at.shape + (p + 1,))
    D = np.zeros_like(B)
    B[..., 0] = 1
    for d in range(1, p + 1):
        N = np.zeros_like(B)
        for r in range(d):
            hi, lo = k[i + r + 1], k[i + 1 - d + r]
            q = B[..., r] / (hi - lo)
            N[..., r] += (hi - at) * q
            N[..., r + 1] += (at - lo) * q
            if d == p:
                D[..., r] -= p * q
                D[..., r + 1] += p * q
        B = N
    return i - p, B, D


def _knots(seq, lo, hi, period=0.0):
    """The different knots from lo to hi, both included; a periodic direction goes on in both directions"""
    k = np.unique(np.asarray(seq, float))
    if period:
        k = np.concatenate([k + i * period for i in range(math.floor((lo - k[-1]) / period), math.ceil((hi - k[0]) / period) + 1)])
    eps = 1e-9 * max(hi - lo, 1e-12)
    k = np.sort(k[(k > lo + eps) & (k < hi - eps)])
    return np.concatenate(([lo], k[np.concatenate(([True], np.diff(k) > eps))] if len(k) else k, [hi]))


def _of_curve(c, lo, hi):
    """The knots of a B-spline curve, in space or in (u, v)"""
    k = c.getKnots()
    return _knots(k, lo, hi, k[-1] - k[0] if c.isPeriodic() else 0.0)


def _halves(k):
    return np.sort(np.concatenate((k, (k[1:] + k[:-1]) / 2)))


class _Spline:
    """A B-spline surface, evaluated with numpy"""
    flat, fast = False, True
    def __init__(self, s):
        s = s.copy()
        self.pu = s.UPeriod() if s.isUPeriodic() else 0.0
        self.pv = s.VPeriod() if s.isVPeriodic() else 0.0
        if self.pu:
            s.setUNotPeriodic()
        if self.pv:
            s.setVNotPeriodic()
        self.p, self.q = s.UDegree, s.VDegree
        self.ku, self.kv = np.array(s.UKnotSequence), np.array(s.VKnotSequence)
        P = np.array([[tuple(x) for x in r] for r in s.getPoles()])
        W = np.array(s.getWeights()) if s.isURational() or s.isVRational() else np.ones(P.shape[:2])
        self.C = np.concatenate((P * W[..., None], W[..., None]), 2)
        self.rational = bool(np.ptp(W) > 1e-14)

    def breaks(self, u0, u1, v0, v1):
        return _knots(self.ku, u0, u1, self.pu), _knots(self.kv, v0, v1, self.pv)

    @staticmethod
    def _in(k, p, period, at):
        return k[p] + np.mod(at - k[p], period) if period else at          # (past its end a spline goes on as it was)

    def frame(self, U, v):
        """Points, Su and Sv at (U[i, j], v[i]), or (U[j], v[i])"""
        j, B, D = _basis(self.kv, self.q, self._in(self.kv, self.q, self.pv, v))
        take = self.C[:, j[:, None] + np.arange(self.q + 1)]               # poles u, point i, q + 1, 4
        R = np.einsum("aikc,ik->iac", take, B)                             # the curve v = v[i]: its poles, and their slope in v
        Rv = np.einsum("aikc,ik->iac", take, D)
        a, N, M = _basis(self.ku, self.p, self._in(self.ku, self.p, self.pu, U))
        a = a[..., None] + np.arange(self.p + 1)
        if U.ndim == 1:
            A, Av = R[:, a], Rv[:, a]
            f = lambda X, N: np.einsum("ijkc,jk->ijc", X, N)
        else:
            i = np.arange(len(v))[:, None, None]
            A, Av = R[i, a], Rv[i, a]
            f = lambda X, N: np.einsum("ijkc,ijk->ijc", X, N)
        S, Su, Sv = f(A, N), f(A, M), f(Av, N)
        if self.rational:
            w = S[..., 3:]
            S = S / w
            Su, Sv = (Su - S * Su[..., 3:]) / w, (Sv - S * Sv[..., 3:]) / w
        return S[..., :3], Su[..., :3], Sv[..., :3]

    def flux(self, U, v):
        """P . (Su x Sv) there"""
        S, Su, Sv = self.frame(U, v)
        return np.einsum("ijc,ijc->ij", S, np.cross(Su, Sv))


class _Offset:
    """An offset of a B-spline surface. Its slopes come from points close by (those of the kernel, getDN, are wrong)."""
    flat, fast = False, True
    def __init__(self, s):
        self.b, self.d = _Spline(s.BasisSurface), s.OffsetValue
        self.p, self.rational = 3, False
        b = s.bounds()
        u, v = b[0] + 0.37 * (b[1] - b[0]), b[2] + 0.41 * (b[3] - b[2])
        if np.abs(self.at(np.array([u]), np.array([v]))[0, 0] - tuple(s.value(u, v))).max() > 1e-4:
            raise ValueError("an offset surface that is not where it should be")

    def breaks(self, *r):
        return tuple(_halves(_halves(k) if len(k) < 9 else k) for k in self.b.breaks(*r))

    def at(self, U, v):
        S, Su, Sv = self.b.frame(U, v)
        n = np.cross(Su, Sv)
        return S + n * (self.d / np.linalg.norm(n, axis=2, keepdims=True))

    def flux(self, U, v):
        h = 1e-5
        Su = (self.at(U + h, v) - self.at(U - h, v)) / (2 * h)
        Sv = (self.at(U, v + h) - self.at(U, v - h)) / (2 * h)
        return np.einsum("ijc,ijc->ij", self.at(U, v), np.cross(Su, Sv))


class _Plane:
    p, rational, flat, fast = 1, False, True, True

    def __init__(self, s):
        self.g = s.value(0, 0).dot(s.getDN(0, 0, 1, 0).cross(s.getDN(0, 0, 0, 1)))

    def breaks(self, u0, u1, v0, v1):
        return np.array([u0, u1]), np.array([v0, v1])

    def flux(self, U, v):
        return np.full((len(v), U.shape[-1]), self.g)


class _Other:
    """Every other kind of surface: the kernel gives the points"""
    flat, fast = False, False          # flat: P . (Su x Sv) does not depend on v; fast: done with numpy
    def __init__(self, s):
        self.s = s
        self.p, self.rational = 3, False
        self.across = self.along = None          # curves whose knots count in u and in v
        t = s.TypeId
        if t == "Part::GeomSurfaceOfExtrusion":
            self.across, self.flat = s.BasisCurve, True
        elif t == "Part::GeomSurfaceOfRevolution":
            self.along = s.BasisCurve
        elif t != "Part::GeomBezierSurface" and t not in SIMPLE:
            raise ValueError("no rule for a " + t)

    def breaks(self, u0, u1, v0, v1):
        def of(c, lo, hi, n):
            c = getattr(c, "BasisCurve", c)          # a trimmed curve
            if c is not None and hasattr(c, "KnotSequence"):
                return _of_curve(c, lo, hi)
            return np.linspace(lo, hi, n + 1)
        return of(self.across, u0, u1, 8), of(self.along, v0, v1, 8)

    def flux(self, U, v):
        value, D = self.s.value, self.s.getDN
        out = np.empty((len(v), U.shape[-1]))
        for i, y in enumerate(v.tolist()):
            for j, x in enumerate((U if U.ndim == 1 else U[i]).tolist()):
                a, b, c = value(x, y), D(x, y, 1, 0), D(x, y, 0, 1)
                out[i, j] = a.dot(b.cross(c))
        return out


def _evaluator(s):
    return {"Part::GeomBSplineSurface": _Spline, "Part::GeomPlane": _Plane, "Part::GeomOffsetSurface": _Offset}.get(s.TypeId, _Other)(s)


def _outline(face, ub, vb, n):
    """Points along the face's outline in (u, v) -> u, v, dv (with the Gauss weight), all in the direction that keeps the
    face on the left."""
    n = 5
    U, Y, W = [], [], []
    gap, area = np.zeros(2), 0.0
    f = face.copy()
    f.Orientation = "Forward"
    for w in f.childShapes(False, True):
        for e in w.childShapes(False, True):
            back = (e.Orientation == "Reversed") != (w.Orientation == "Reversed")
            for rev in ((False, True) if e.isSeam(f) else (back,)):          # both sides of a seam
                e.Orientation = "Reversed" if rev else "Forward"
                got = f.curveOnSurface(e)
                if not got:
                    raise ValueError("an edge has no curve on its face")
                c, a, b = got
                value = lambda ts: np.array([(p.x, p.y) for p in map(c.value, ts.tolist())])
                ks = _of_curve(c, a, b) if hasattr(c, "KnotSequence") else np.array([a, b], float)
                line = type(c).__name__ == "Line2d"
                if line:
                    p, q = value(ks)
                    cuts = [ks]
                    for z, kn in ((0, ub), (1, vb)):
                        if abs(q[z] - p[z]) > 1e-12:
                            t = a + (b - a) * (kn - p[z]) / (q[z] - p[z])
                            cuts.append(t[(t > a) & (t < b)])
                    ts = np.unique(np.concatenate(cuts))
                else:          # so many pieces that each passes about one knot at most
                    ts = [ks[:1]]
                    for lo, hi in zip(ks, ks[1:]):
                        q = value(np.linspace(lo, hi, 9))
                        k = sum(np.abs(np.diff(np.searchsorted(kn, q[:, z]))).sum() for z, kn in ((0, ub), (1, vb)))
                        ts.append(np.linspace(lo, hi, int(k) + (2 if len(ks) > 12 else 5 if hasattr(c, "KnotSequence") else 17))[1:])          # a circle has no knots
                    ts = np.concatenate(ts)
                ends = value(np.array([a, b], float))
                sign = -1.0 if rev else 1.0
                gap += sign * (ends[1] - ends[0])
                if line and abs(ends[1][1] - ends[0][1]) < 1e-12:
                    continue
                t, wt = _nodes(ts[:-1], ts[1:], n)
                t, wt = t.ravel(), wt.ravel()
                q = value(t)
                if line:
                    d = np.full(len(t), (ends[1][1] - ends[0][1]) / (b - a))
                else:
                    d = (q[:, 1].reshape(-1, n) @ _slope(n).T / (ts[1:] - ts[:-1])[:, None] * 2).ravel()
                U.append(q[:, 0])
                Y.append(q[:, 1])
                W.append(sign * wt * d)
    if not U:
        raise ValueError("no outline")
    U, Y, W = (np.concatenate(x) for x in (U, Y, W))
    size = np.array([ub[-1] - ub[0], vb[-1] - vb[0]])
    if (np.abs(gap) > 1e-4 * size).any():
        raise ValueError("the outline is not closed")
    if not 0 < (U * W).sum() < 1.001 * size[0] * size[1]:
        raise ValueError("the outline runs the wrong way round")
    return U, Y, W


def face_flux(face):
    """The integral of P . n over a face, n pointing out of the part"""
    s = _evaluator(face.Surface)
    u0, u1, v0, v1 = face.ParameterRange
    ub, vb = s.breaks(u0, u1, v0, v1)
    U, Y, W = _outline(face, ub, vb, 8 if s.rational else 5)
    n = 8 if s.rational else min((3 * s.p + 1) // 2, 5) if len(ub) < 60 else 3
    lines = 1 if s.flat else min(len(U), 8 * len(vb))
    if lines * len(ub) * n + len(U) * n > (MOST if s.fast else MOST // 20):
        raise ValueError("too many points")
    # G is the integral over the whole pieces to the left of a point plus the rest of its own piece
    k = np.clip(np.searchsorted(ub, U, side="right") - 1, 0, len(ub) - 2)
    most = int(k.max())
    G = np.zeros(len(U))
    if most:
        x, wx = _nodes(ub[:most], ub[1:most + 1], n)

        def whole(v):          # row i: the integral up to ub[0], ub[1], ... ub[most] at v[i]
            out = np.zeros((len(v), most + 1))
            step = max(1, BATCH // x.size)
            for i in range(0, len(v), step):
                part = (s.flux(x.ravel(), v[i:i + step]) * wx.ravel()).reshape(-1, most, n).sum(2)
                np.cumsum(part, axis=1, out=out[i:i + step, 1:])
            return out
        cell = np.clip(np.searchsorted(vb, Y, side="right") - 1, 0, len(vb) - 2)
        used, cell = np.unique(cell, return_inverse=True)
        if s.flat:          # the same for every v
            G += whole(Y[:1])[0, k]
        elif len(used) * 8 < len(Y):          # many points: work it out at 8 places per piece in v, and the points from those
            lo, hi = vb[used], vb[used + 1]
            at = whole(_nodes(lo, hi, 8)[0].ravel()).reshape(len(used), 8, most + 1)
            t = (2 * Y - lo[cell] - hi[cell]) / (hi[cell] - lo[cell])
            L = np.vander(t, 8, increasing=True) @ np.linalg.inv(np.vander(_gauss(8)[0], 8, increasing=True))
            G += (at[cell, :, k] * L).sum(1)
        else:
            G += whole(Y)[np.arange(len(Y)), k]
    step = BATCH // n
    for i in range(0, len(U), step):
        j = slice(i, i + step)
        xs, ws = _nodes(ub[k[j]], U[j], n)
        G[j] += (s.flux(xs, Y[j]) * ws).sum(1)
    total = float((G * W).sum())
    return -total if face.Orientation == "Reversed" else total


def _simple(face):
    """Does the kernel integrate this face right?"""
    if face.Surface.TypeId not in SIMPLE:
        return False
    for e in face.Edges:
        try:
            if e.Curve.TypeId not in EASY:
                return False
        except Exception:          # the point of a cone or sphere: an edge without a curve
            pass
    return True


def _solid(solid):
    kernel = solid.Volume
    rest, odd = [], []
    for f in solid.Faces:
        (rest if _simple(f) else odd).append(f)
    if not odd:
        return kernel
    if len(odd) > LARGEST:          # a big imported part: the small rest matters little, and the kernel is not that wrong
        odd.sort(key=lambda f: -f.BoundBox.DiagonalLength)
        rest += odd[LARGEST:]
        del odd[LARGEST:]
    try:
        v = 0.0
        for i, f in enumerate(odd):
            progress.report(i, len(odd), "volume")
            v += face_flux(f) / 3
        if rest:
            # The kernel measures open faces from a point of its own choice. Together with their image through the origin
            # (every face has an opposite one) that point cancels out, and what is left is twice the value from the origin.
            c = Part.makeCompound(rest)
            m = c.mirror(App.Vector(0, 0, 0), App.Vector(0, 0, 1))
            m.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 180)
            v += Part.makeCompound([c, m]).Volume / 2
        if abs(v - kernel) > 0.05 * abs(kernel):          # that far apart: triangles tell which of the two it is
            P, T = solid.tessellate(solid.BoundBox.DiagonalLength / 1000)
            P, T = np.array([tuple(p) for p in P]), np.array(T)
            mesh = np.einsum("ij,ij->", P[T[:, 0]], np.cross(P[T[:, 1]], P[T[:, 2]])) / 6
            if abs(abs(mesh) - abs(v)) > abs(abs(mesh) - abs(kernel)):
                raise ValueError("%.6g mm3 does not fit its triangles (%.6g)" % (v, mesh))
        return v
    except Exception as e:          # an unusual face: the kernel's number is still close
        logging.getLogger("groma").info("volume: %s, the kernel's own number is used", e)
        return kernel


def volume(shape):
    """The volume of a part in mm3, also right when it has spline faces or edges"""
    solids = shape.Solids
    return sum(_solid(s) for s in solids) if solids else shape.Volume
