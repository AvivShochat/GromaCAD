"""The exact volume, surface area and centre of mass of a part.

The kernel's Shape.Volume, Shape.Area and CenterOfGravity integrate over a face as if its surface and its outline were smooth in one piece, however many
pieces (knots) a spline is made of. That is right for everything made of planes, cylinders, cones, spheres and tori with
straight and round edges, but 0.3 % off on a plain extruded spline outline, several percent on some freeform parts, and
useless for the small difference between two such volumes.

volume(shape) keeps the kernel's answer for the simple faces and integrates the others itself, piece by piece:
a face adds the integral of P . (Su x Sv) / 3 over its area in (u, v), which by Green's theorem is an integral along its
outline of G(u, v) dv, with G the integral over u from the left side of the surface. No triangles are involved.
The area (of |Su x Sv|) comes from the same points, and so does the centre: the integral of x over a part is that of
x P . (Su x Sv) / 4 over its faces."""
import logging
import math

import numpy as np

import FreeCAD as App
import Part

import progress

LOG = logging.getLogger("groma")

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

    def normals(self, U, v):
        """The points P and Su x Sv there"""
        S, Su, Sv = self.frame(U, v)
        return S, np.cross(Su, Sv)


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

    def normals(self, U, v):
        h = 1e-5
        Su = (self.at(U + h, v) - self.at(U - h, v)) / (2 * h)
        Sv = (self.at(U, v + h) - self.at(U, v - h)) / (2 * h)
        return self.at(U, v), np.cross(Su, Sv)


class _Plane:
    p, rational, flat, fast = 1, False, True, True

    def __init__(self, s):
        self.o, self.x, self.y = (np.array(tuple(p)) for p in (s.value(0, 0), s.getDN(0, 0, 1, 0), s.getDN(0, 0, 0, 1)))

    def breaks(self, u0, u1, v0, v1):
        return np.array([u0, u1]), np.array([v0, v1])

    def normals(self, U, v):
        S = self.o + np.broadcast_to(U, (len(v), U.shape[-1]))[..., None] * self.x + v[:, None, None] * self.y
        return S, np.broadcast_to(np.cross(self.x, self.y), S.shape)


class _Round:
    """Cylinder, cone, sphere, torus: a line or circle (r, h)(v) turned around an axis"""
    p, rational, flat, fast = 3, False, False, True

    def __init__(self, s):
        t = s.TypeId
        vec = lambda p: np.array(tuple(p))
        R = s.MajorRadius if t == "Part::GeomToroid" else s.Radius
        if t == "Part::GeomCylinder":
            self.line = lambda v: (R + 0 * v, v, 0 * v, 1 + 0 * v)          # r, h and their slopes
        elif t == "Part::GeomCone":
            a, b = math.sin(s.SemiAngle), math.cos(s.SemiAngle)
            self.line = lambda v: (R + a * v, b * v, a + 0 * v, b + 0 * v)
        else:
            a, b = (0, R) if t == "Part::GeomSphere" else (R, s.MinorRadius)
            self.line = lambda v: (a + b * np.cos(v), b * np.sin(v), -b * np.sin(v), b * np.cos(v))
        self.c, self.z = vec(s.Center), vec(s.Axis)
        r, h = self.line(np.array([0.3]))[:2]
        self.x, self.y = ((vec(s.value(u, 0.3)) - self.c - h * self.z) / r for u in (0, math.pi / 2))
        if np.abs(self.normals(np.array([1.1]), np.array([0.7]))[0][0, 0] - vec(s.value(1.1, 0.7))).max() > 1e-6 * (1 + abs(R)):
            raise ValueError("a round surface that is not where it should be")

    def breaks(self, u0, u1, v0, v1):
        return np.linspace(u0, u1, 9), np.linspace(v0, v1, 5)

    def normals(self, U, v):
        r, h, dr, dh = (q[:, None, None] for q in self.line(v))
        U = np.broadcast_to(U, (len(v), U.shape[-1]))[..., None]
        out, on = np.cos(U) * self.x + np.sin(U) * self.y, np.cos(U) * self.y - np.sin(U) * self.x
        return self.c + r * out + h * self.z, np.cross(r * on, dr * out + dh * self.z)


class _Other:
    """Every other kind of surface: the kernel gives the points"""
    flat, fast = False, False          # flat: P . (Su x Sv) and |Su x Sv| do not depend on v; fast: done with numpy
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

    def normals(self, U, v):
        value, D = self.s.value, self.s.getDN
        S, N = np.empty((len(v), U.shape[-1], 3)), np.empty((len(v), U.shape[-1], 3))
        for i, y in enumerate(v.tolist()):
            for j, x in enumerate((U if U.ndim == 1 else U[i]).tolist()):
                S[i, j], N[i, j] = tuple(value(x, y)), tuple(D(x, y, 1, 0).cross(D(x, y, 0, 1)))
        return S, N


def _evaluator(s):
    return {"Part::GeomBSplineSurface": _Spline, "Part::GeomPlane": _Plane, "Part::GeomOffsetSurface": _Offset}.get(s.TypeId, _Round if s.TypeId in SIMPLE else _Other)(s)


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


def face_sums(face, about=None):
    """[the integral of P . n over a face, n pointing out of the part; its area]. With about (a point, which P is then counted
    from) also the integrals of P (P . n) and of P: eight numbers."""
    s = _evaluator(face.Surface)
    u0, u1, v0, v1 = face.ParameterRange
    ub, vb = s.breaks(u0, u1, v0, v1)
    U, Y, W = _outline(face, ub, vb, 8 if s.rational else 5)
    # P . n is a polynomial of degree 3p - 1 on a piece, times P one of 4p - 1; the area is none, but smooth
    n = 8 if s.rational else min(max((3 * s.p + 1) // 2 if about is None else 2 * s.p, 1 if type(s) is _Plane else 4), 5 if about is None else 6) if len(ub) < 60 else 3
    flat = s.flat and about is None
    lines = 1 if flat else min(len(U), 8 * len(vb))
    if lines * len(ub) * n + len(U) * n > (MOST if s.fast else MOST // 20):
        raise ValueError("too many points")

    def what(at, v, w):
        """The things to integrate, times the weights w"""
        S, N = s.normals(at, v)
        if about is not None:
            S = S - about
        d = np.stack([np.einsum("ijc,ijc->ij", S, N), np.sqrt(np.einsum("ijc,ijc->ij", N, N))], 2) * w[..., None]
        return d if about is None else np.concatenate((d, d[..., :1] * S, d[..., 1:] * S), 2)
    # G is the integral over the whole pieces to the left of a point plus the rest of its own piece
    k = np.clip(np.searchsorted(ub, U, side="right") - 1, 0, len(ub) - 2)
    most, m = int(k.max()), 2 if about is None else 8
    G = np.zeros((len(U), m))
    if most:
        x, wx = _nodes(ub[:most], ub[1:most + 1], n)

        def whole(v):          # row i: the integral up to ub[0], ub[1], ... ub[most] at v[i]
            out = np.zeros((len(v), most + 1, m))
            step = max(1, BATCH // x.size)
            for i in range(0, len(v), step):
                part = what(x.ravel(), v[i:i + step], wx.ravel()).reshape(-1, most, n, m).sum(2)
                np.cumsum(part, axis=1, out=out[i:i + step, 1:])
            return out
        cell = np.clip(np.searchsorted(vb, Y, side="right") - 1, 0, len(vb) - 2)
        used, cell = np.unique(cell, return_inverse=True)
        if flat:          # the same for every v
            G += whole(Y[:1])[0, k]
        elif len(used) * 8 < len(Y):          # many points: work it out at 8 places per piece in v, and the points from those
            lo, hi = vb[used], vb[used + 1]
            at = whole(_nodes(lo, hi, 8)[0].ravel()).reshape(len(used), 8, most + 1, m)
            t = (2 * Y - lo[cell] - hi[cell]) / (hi[cell] - lo[cell])
            L = np.vander(t, 8, increasing=True) @ np.linalg.inv(np.vander(_gauss(8)[0], 8, increasing=True))
            G += (at[cell, :, k] * L[..., None]).sum(1)
        else:
            G += whole(Y)[np.arange(len(Y)), k]
    step = BATCH // n
    for i in range(0, len(U), step):
        j = slice(i, i + step)
        xs, ws = _nodes(ub[k[j]], U[j], n)
        G[j] += what(xs, Y[j], ws).sum(1)
    out = W @ G
    if face.Orientation == "Reversed":
        out[0] *= -1
        out[2:5] *= -1
    return out


def face_flux(face):
    """The integral of P . n over a face, n pointing out of the part"""
    return float(face_sums(face)[0])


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


def _mesh_sums(shape):
    """The volume and area of its triangles: rough, but never far off"""
    P, T = shape.copy().tessellate(shape.BoundBox.DiagonalLength / 1000)
    P, T = np.array([tuple(p) for p in P]), np.array(T)
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    return np.einsum("ij,ij->", a, np.cross(b, c)) / 6, np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2


def _area(face, got):
    """got: the area worked out here. Where it is far from the kernel's, triangles tell which of the two it is."""
    kernel = face.Area
    if abs(got - kernel) > 0.05 * abs(kernel):
        mesh = _mesh_sums(face)[1]
        if not abs(mesh - got) <= abs(mesh - kernel):
            return kernel
    return float(got)


def _largest(faces):
    """-> the faces that are integrated here, the others. In a big imported part the small ones matter little, and the
    kernel is not that wrong."""
    rest, odd = [], []
    for f in faces:
        (rest if _simple(f) else odd).append(f)
    if len(odd) > LARGEST:
        odd.sort(key=lambda f: -f.BoundBox.DiagonalLength)
        rest += odd[LARGEST:]
        del odd[LARGEST:]
    return odd, rest


def _solid(solid, areas=None):
    """areas: {hash of a face: [(face, its area)]}, filled with those worked out here"""
    kernel = solid.Volume
    odd, rest = _largest(solid.Faces)
    if not odd:
        return kernel
    sums, odd_one = [], None
    for i, f in enumerate(odd):
        progress.report(i, len(odd), "volume")
        try:
            flux, area = face_sums(f)
            sums.append(flux)
            if areas is not None:
                areas.setdefault(f.hashCode(), []).append((f, _area(f, area)))
        except Exception as e:
            odd_one = odd_one or e
            if areas is None:
                break
    try:
        if odd_one:
            raise odd_one
        v = float(sum(sums)) / 3
        if rest:
            # The kernel measures open faces from a point of its own choice. Together with their image through the origin
            # (every face has an opposite one) that point cancels out, and what is left is twice the value from the origin.
            c = Part.makeCompound(rest)
            m = c.mirror(App.Vector(0, 0, 0), App.Vector(0, 0, 1))
            m.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 180)
            v += Part.makeCompound([c, m]).Volume / 2
        if abs(v - kernel) > 0.05 * abs(kernel):          # that far apart: triangles tell which of the two it is
            mesh = _mesh_sums(solid)[0]
            if abs(abs(mesh) - abs(v)) > abs(abs(mesh) - abs(kernel)):
                raise ValueError("%.6g mm3 does not fit its triangles (%.6g)" % (v, mesh))
        return v
    except Exception as e:          # an unusual face: the kernel's number is still close
        LOG.info("volume: %s, the kernel's own number is used", e)
        return kernel


def volume(shape):
    """The volume of a part in mm3, also right when it has spline faces or edges"""
    solids = shape.Solids
    return sum(_solid(s) for s in solids) if solids else shape.Volume


def face_area(face):
    """The area of a face in mm2 (a compound: of its faces), also right when it is a spline or has spline edges"""
    if face.ShapeType != "Face":
        return area(face)
    if _simple(face):
        return face.Area
    try:
        return _area(face, face_sums(face)[1])
    except Exception as e:
        LOG.info("area: %s, the kernel's own number is used", e)
        return face.Area


def measure(shape):
    """-> the volume, [the area of every face of shape.Faces]: both from one pass over the faces"""
    known, faces = {}, shape.Faces
    v = sum(_solid(s, known) for s in shape.Solids) if shape.Solids else shape.Volume
    odd = () if shape.Solids else {id(f) for f in _largest(faces)[0]}
    out = []
    for f in faces:
        got = next((a for g, a in known.get(f.hashCode(), ()) if g.isSame(f)), None)
        out.append(got if got is not None else face_area(f) if id(f) in odd else f.Area)
    return v, out


def area(shape):
    """The surface area in mm2"""
    faces = shape.Faces
    odd, rest = _largest(faces)
    return sum(face_area(f) for f in odd) + sum(f.Area for f in rest)


def center(shape):
    """The centre of mass of a part (of a surface: of its skin), as a FreeCAD vector"""
    solids = shape.Solids
    kernel = shape.CenterOfGravity
    if all(map(_simple, shape.Faces)):
        return kernel
    try:
        b = shape.BoundBox
        about = np.array(tuple(b.Center))
        if len(shape.Faces) > 3 * LARGEST:
            raise ValueError("very many faces")
        total, sums = 0.0, np.zeros(3)
        for s in solids or [shape]:
            faces = s.Faces
            t = np.zeros(8)
            for i, f in enumerate(faces):
                progress.report(i, len(faces), "centre of mass")
                t += face_sums(f, about)
            if solids:
                v = volume(s)
                if abs(t[0] / 3 - v) > 1e-3 * abs(v):
                    raise ValueError("%.6g mm3 is not the volume (%.6g)" % (t[0] / 3, v))
                total, sums = total + t[0] / 3, sums + t[2:5] / 4
            else:
                total, sums = total + t[1], sums + t[5:8]
        c = about + sums / total
        half = np.array([b.XLength, b.YLength, b.ZLength]) / 2
        if not (np.abs(c - about) <= half * (1 + 1e-6) + 1e-6).all():
            raise ValueError("a centre outside of the part")
        return App.Vector(*c.tolist())
    except Exception as e:
        LOG.info("centre of mass: %s, the kernel's own one is used", e)
        return kernel
