"""Real faces from a triangle mesh (STL, OBJ, 3MF...), so an imported mesh can be edited like any other part.

A mesh made by a CAD program has its corners exactly on the original surfaces. recognise() finds those surfaces again:
triangles in one plane are grouped, then groups lying on one cylinder, cone, sphere or torus become one round face.
build() works out the corners and edges where the found faces meet and hands the result to the kernel as a STEP
file, which gives a solid whose faces share their edges exactly. Triangles that fit nothing stay flat triangle faces.

Only numpy and Part are used. Lengths are mm. Nothing here depends on time or chance: the same file gives the same faces."""
import math
import os
import re
import tempfile

import numpy as np

SMOOTH = math.cos(math.radians(35))     # neighbours turning more than this are separated by a real edge
FLAT_SIN = 0.002                        # triangles turning less than this can share a plane
NAMES = {"plane": "flat", "cyl": "cylindrical", "cone": "conical", "sphere": "spherical", "torus": "ring-shaped"}


class MeshProblem(Exception):
    """This mesh can't be turned into faces; the caller keeps its triangles."""


# The search calls these on thousands of small arrays, where numpy's own versions spend most of their time on checks.
def lengths(v):
    return np.sqrt(np.einsum("ij,ij->i", v, v))


def unit(v):
    if v.ndim == 1:
        return v / max(math.sqrt(v.dot(v)), 1e-300)
    return v / np.maximum(np.sqrt(np.einsum("...i,...i->...", v, v)), 1e-300)[..., None]


def cross(a, b):
    x, y, z = a[..., 0], a[..., 1], a[..., 2]
    u, v, w = b[..., 0], b[..., 1], b[..., 2]
    c = y * w - z * v
    out = np.empty(c.shape + (3,))
    out[..., 0], out[..., 1], out[..., 2] = c, z * u - x * w, x * v - y * u
    return out


def distinct(x):
    """np.unique for whole numbers."""
    if len(x) < 2:
        return x
    x = np.sort(x)
    m = np.empty(len(x), bool)
    m[0] = True
    np.not_equal(x[1:], x[:-1], out=m[1:])
    return x[m]


def median(x):
    x, n = np.sort(x), len(x)
    return 0.5 * float(x[n // 2] + x[(n - 1) // 2])


def spread_of(P):
    """The longest side of the box around the points."""
    return float((P.max(0) - P.min(0)).max())


def groups_of(n, a, b):
    """Labels 0..k-1 of the connected groups of n things joined by the pairs a[i]-b[i]."""
    lab = np.arange(n)
    while len(a):
        la, lb = lab[a], lab[b]
        m = la != lb
        if not m.any():
            break
        a, b, la, lb = a[m], b[m], la[m], lb[m]
        np.minimum.at(lab, np.maximum(la, lb), np.minimum(la, lb))
        while True:
            l2 = lab[lab]
            if (l2 == lab).all():
                break
            lab = l2
    return np.unique(lab, return_inverse=True)[1]


class Rows:
    """Lists of different lengths, stored end to end: row i is data[start[i]:start[i + 1]]."""

    def __init__(self, n, key, val):
        o = np.argsort(key, kind="stable")
        self.data = val[o]
        self.start = np.concatenate(([0], np.cumsum(np.bincount(key, minlength=n))))

    def __getitem__(self, i):
        return self.data[self.start[i]:self.start[i + 1]]

    def take(self, ids):
        """The rows ids end to end, and where each begins."""
        lo = self.start[ids]
        cnt = self.start[ids + 1] - lo
        if not len(ids):
            return self.data[:0], np.zeros(0, int), cnt
        end = cnt.cumsum()
        first = end - cnt
        idx = (lo - first).repeat(cnt)
        idx += np.arange(int(end[-1]))
        return self.data[idx], first, cnt


# ------------------------------------------------------------------------------------------------ surfaces
class Surf:
    """plane (c, a = normal), cyl (c, a, r), cone (c, a, r at c, k = growth of the radius along a), sphere (c, r) or
    torus (c, a, R, r)."""

    def __init__(self, kind, c, a=None, r=0.0, k=0.0, R=0.0):
        self.kind, self.c, self.r, self.k, self.R = kind, np.asarray(c, float), float(r), float(k), float(R)
        self.a = None if a is None else unit(np.asarray(a, float))

    def copy(self):
        return Surf(self.kind, self.c, self.a, self.r, self.k, self.R)

    def _polar(self, P):
        d = P - self.c
        z = d @ self.a
        q = d - z[:, None] * self.a
        rho = lengths(q)
        return z, rho, q / np.maximum(rho, 1e-12)[:, None]

    def dist(self, P):
        """Signed distance of points, positive outside (along normal())."""
        if self.kind == "plane":
            return (P - self.c) @ self.a
        if self.kind == "sphere":
            return lengths(P - self.c) - self.r
        d = P - self.c
        z = d @ self.a
        rho = lengths(d - z[:, None] * self.a)
        if self.kind == "cyl":
            return rho - self.r
        if self.kind == "cone":
            return (rho - self.r - self.k * z) / math.hypot(1, self.k)
        return np.hypot(rho - self.R, z) - self.r

    def normal(self, P):
        if self.kind == "plane":
            return np.repeat(self.a[None], len(P), 0)
        if self.kind == "sphere":
            return unit(P - self.c)
        z, rho, q = self._polar(P)
        if self.kind == "cyl":
            return q
        if self.kind == "cone":
            return (q - self.k * self.a) / math.hypot(1, self.k)
        return unit(q * (rho - self.R)[:, None] + self.a * z[:, None])

    def refine(self, P, steps=4, hopeless=None):
        """Least-squares fit to the points, starting from here. hopeless: give up when still this far off after two steps."""
        if len(P) > 600:
            P = P[np.linspace(0, len(P) - 1, 600).astype(int)]
        s = self
        m = len(P)
        L = max(spread_of(P), 1e-9)
        A = np.empty((m, {"plane": 6, "sphere": 4, "cyl": 7, "cone": 8, "torus": 8}[s.kind]))
        diag = np.arange(A.shape[1])
        for step in range(steps):
            e = P - s.c
            if s.kind == "plane":
                n, d = np.repeat(s.a[None], m, 0), e @ s.a
            elif s.kind == "sphere":
                rho = lengths(e)
                n, d = e / np.maximum(rho, 1e-300)[:, None], rho - s.r
            else:
                z = e @ s.a
                q = e - z[:, None] * s.a
                rho = lengths(q)
                q /= np.maximum(rho, 1e-12)[:, None]
                if s.kind == "cyl":
                    n, d = q, rho - s.r
                elif s.kind == "cone":
                    h = math.hypot(1, s.k)
                    n, d = (q - s.k * s.a) / h, (rho - s.r - s.k * z) / h
                else:
                    n = q * (rho - s.R)[:, None] + s.a * z[:, None]
                    rho = lengths(n)
                    n /= np.maximum(rho, 1e-300)[:, None]
                    d = rho - s.r
            if hopeless and step >= 2 and np.abs(d).max() > hopeless:
                return s
            np.negative(n, out=A[:, :3])
            if s.kind == "sphere":
                A[:, 3] = -1
            else:
                A[:, 3:6] = cross(e, n) / -L
                if s.kind == "cyl":
                    A[:, 6] = -1
                elif s.kind == "cone":
                    A[:, 6] = -1 / h
                    A[:, 7] = -z / h / L - d * s.k / h ** 2 / L
                elif s.kind == "torus":
                    A[:, 6] = -np.einsum("ij,ij->i", n, q)
                    A[:, 7] = -1
            M = A.T @ A
            M[diag, diag] += 1e-11 * float(M[diag, diag].sum())       # moving a cylinder along itself changes nothing
            try:
                x = np.linalg.solve(M, -A.T @ d)
            except np.linalg.LinAlgError:
                return s
            if not np.isfinite(x).all():
                return s
            c, a, r, k, R = s.c + x[:3], s.a, s.r, s.k, s.R
            if s.kind == "sphere":
                r += x[3]
            else:
                a = unit(a + cross(x[3:6] / L, a))
                if s.kind == "cone":
                    r, k = r + x[6], k + x[7] / L
                elif s.kind == "torus":
                    R, r = R + x[6], r + x[7]
                elif s.kind == "cyl":
                    r += x[6]
            s = Surf(s.kind, c, a, r, k, R)
            if np.abs(x[:3]).max() < 1e-10 * L:
                break
        return s

    def sane(self, size):
        ok = all(map(math.isfinite, (*self.c.tolist(), self.r, self.k, self.R)))
        if not ok or self.kind == "plane":
            return ok
        if self.kind == "torus":
            # R < r is the round corner of a wall whose fillet is larger than half its corner radius
            return 1e-6 < self.r < 4 * size and 0.02 * self.r < self.R < 4 * size and abs(self.R - self.r) > 1e-3 * self.r
        if self.kind == "cone":
            return 0.01 < abs(self.k) < 60
        return 1e-6 < self.r < 20 * size


class Pipe(Surf):
    """A ball of radius r rolled along a smooth curve through the points Q: the fillet along a curved edge."""

    def __init__(self, Q, r):
        super().__init__("pipe", Q.mean(0), None, r)
        self.Q = Q
        h = lengths(Q[1:] - Q[:-1])
        self.t = np.concatenate(([0], np.cumsum(h)))
        n = len(Q)
        # the cubic spline through Q; its third derivative doesn't jump at the second and the last but one point
        A, b = np.zeros((n, n)), np.zeros((n, 3))
        sl = (Q[1:] - Q[:-1]) / h[:, None]
        for i in range(1, n - 1):
            A[i, i - 1:i + 2] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
            b[i] = 6 * (sl[i] - sl[i - 1])
        A[0, :3] = h[1], -h[0] - h[1], h[0]
        A[-1, -3:] = h[-1], -h[-2] - h[-1], h[-2]
        m = np.linalg.solve(A, b)
        self.co = (Q[:-1], sl - h[:, None] * (2 * m[:-1] + m[1:]) / 6, m[:-1] / 2, (m[1:] - m[:-1]) / (6 * h[:, None]))

    def copy(self):
        return Pipe(self.Q, self.r)

    def at(self, t):
        """Point, first and second derivative of the curve; straight on beyond its ends."""
        u = np.clip(t, 0, self.t[-1])
        i = np.clip(np.searchsorted(self.t, u, side="right") - 1, 0, len(self.t) - 2)
        x = (u - self.t[i])[:, None]
        a, b, c, d = (k[i] for k in self.co)
        D = b + x * (2 * c + 3 * d * x)
        out = (t - u)[:, None]
        return a + x * (b + x * (c + d * x)) + out * D, D, np.where(out == 0, 2 * c + 6 * d * x, 0)

    def spine(self, P):
        """Where on the curve each point is nearest."""
        g = np.linspace(0, self.t[-1], 4 * len(self.t))
        C = self.at(g)[0]
        t = np.empty(len(P))
        for i in range(0, len(P), 2000):
            X = P[i:i + 2000]
            t[i:i + 2000] = g[np.argmin(((X[:, None] - C[None]) ** 2).sum(2), axis=1)]
        step = g[1]
        for _ in range(8):
            c, d, e = self.at(t)
            w = P - c
            f, den = np.einsum("ij,ij->i", w, d), np.einsum("ij,ij->i", d, d)
            den = np.maximum(den - np.einsum("ij,ij->i", w, e), 0.2 * den)
            x = np.clip(f / den, -step, step)
            t = t + x
            if np.abs(x).max() < 1e-12 * self.t[-1]:
                break
        return t

    def dist(self, P):
        return lengths(P - self.at(self.spine(P))[0]) - self.r

    def normal(self, P):
        return unit(P - self.at(self.spine(P))[0])

    def patch(self, P):
        """A spline surface over the stretch the points P take up: poles, and knots and multiplicities both ways."""
        import FreeCAD
        import Part
        t = self.spine(P)
        pad = 0.05 * self.t[-1] / len(self.t) + 0.02 * self.r
        ts = np.linspace(min(0, t.min()) - pad, max(self.t[-1], t.max()) + pad, min(160, 2 * len(self.t) + 6))
        C, D, _ = self.at(ts)
        D = unit(D)
        # carry one direction along the curve without twisting it
        x = P[len(P) // 2] - C[0]
        X = [unit(x - (x @ D[0]) * D[0])]
        for i in range(1, len(ts)):
            y = X[-1] - (X[-1] @ D[i]) * D[i]
            X.append(unit(y))
        X = np.array(X)
        Y = cross(D, X)
        q = P - self.at(t)[0]
        i = np.clip(np.searchsorted(ts, t), 0, len(ts) - 1)
        ang = np.arctan2((q * Y[i]).sum(1), (q * X[i]).sum(1))
        o = np.sort(ang)
        gap = np.append(o[1:] - o[:-1], o[0] + 2 * math.pi - o[-1])
        j = int(np.argmax(gap))
        if gap[j] < 0.6:
            raise MeshProblem("a pipe all the way round")
        lo = o[(j + 1) % len(o)]
        span = 2 * math.pi - gap[j]
        pa = min(0.1, gap[j] / 4)
        an = np.linspace(lo - pa, lo + span + pa, max(8, int(span / 0.12) + 4))
        b = Part.BSplineSurface()
        b.interpolate([[FreeCAD.Vector(*(C[k] + self.r * (math.cos(v) * X[k] + math.sin(v) * Y[k])).tolist()) for v in an]
                       for k in range(len(ts))])
        return b


def spline_basis(k, u):
    """Cubic B-splines on the knots k at u: the number of the first of the four that count, their values and slopes."""
    n = len(k) - 4
    i = np.clip(np.searchsorted(k, u, side="right") - 1, 3, n - 1)
    N = np.zeros((len(u), 4))
    N[:, 0] = 1
    for p in range(1, 4):
        if p == 3:
            two = N.copy()
        add = np.zeros(len(u))
        for r in range(p):
            hi, lo = k[i + r + 1], k[i + 1 - p + r]
            t = N[:, r] / (hi - lo)
            N[:, r] = add + (hi - u) * t
            add = (u - lo) * t
        N[:, p] = add
    D = np.zeros_like(N)
    for r in range(3):
        t = 3 * two[:, r] / (k[i + r + 1] - k[i + r - 2])
        D[:, r] -= t
        D[:, r + 1] += t
    return i - 3, N, D


class Sheet(Surf):
    """A smooth free-form face, as heights over a plane: a cubic spline surface. Written the way a pipe is."""

    def __init__(self, c, x, y, ku, kv, H):
        super().__init__("pipe", c, None, float(ku[-1] - ku[0] + kv[-1] - kv[0]))
        self.x, self.y, self.n = x, y, cross(x, y)
        self.ku, self.kv, self.H = ku, kv, H

    def copy(self):
        return Sheet(self.c, self.x, self.y, self.ku, self.kv, self.H)

    def _height(self, P):
        """Height of each point over the plane, that of the surface there, and its two slopes; straight on outside."""
        d = P - self.c
        u, v = d @ self.x, d @ self.y
        a, b = np.clip(u, self.ku[0], self.ku[-1]), np.clip(v, self.kv[0], self.kv[-1])
        i, N, D = spline_basis(self.ku, a)
        j, M, E = spline_basis(self.kv, b)
        H = self.H[(i[:, None] + np.arange(4))[:, :, None], (j[:, None] + np.arange(4))[:, None, :]]
        h = np.einsum("ij,ijk,ik->i", N, H, M)
        hu, hv = np.einsum("ij,ijk,ik->i", D, H, M), np.einsum("ij,ijk,ik->i", N, H, E)
        return d @ self.n, h + hu * (u - a) + hv * (v - b), hu, hv

    def dist(self, P):
        z, h, hu, hv = self._height(P)
        return (z - h) / np.sqrt(1 + hu * hu + hv * hv)

    def normal(self, P):
        _, _, hu, hv = self._height(P)
        return unit(self.n - hu[:, None] * self.x - hv[:, None] * self.y)

    def patch(self, P):
        import types
        gu, gv = ((k[1:-3] + k[2:-2] + k[3:-1]) / 3 for k in (self.ku, self.kv))
        poles = self.c + gu[:, None, None] * self.x + gv[None, :, None] * self.y + self.H[:, :, None] * self.n
        knots = lambda k: (k[3:-3].tolist(), [4] + [1] * (len(k) - 8) + [4])
        (a, m), (b, q) = knots(self.ku), knots(self.kv)
        return types.SimpleNamespace(UDegree=3, VDegree=3, getPoles=lambda: poles, getUKnots=lambda: a, getVKnots=lambda: b,
                                     getUMultiplicities=lambda: m, getVMultiplicities=lambda: q)


def sheet_fit(P, N, w, E, tol):
    """The smoothest-looking Sheet through the points P within tol, or None. N, w: normals and areas of its facets.
    E: the ends of the edges between them, which the surface has to follow as well, if less closely."""
    n = unit((N * w[:, None]).sum(0))
    for _ in range(40):           # the direction from which the steepest facet is least steep
        c = N @ n
        i = int(np.argmin(c))
        if c[i] > 0.8:
            break
        n = unit(n + 0.1 * N[i])
    if (N @ n).min() < 0.34:
        return None
    c = P.mean(0)
    q = P - c
    flat = Surf("plane", c, n).refine(P)
    if np.abs(flat.dist(P)).max() <= tol and (N @ flat.a * np.sign(flat.a @ n)).min() > 0.95:
        flat.a = flat.a * np.sign(flat.a @ n)
        return flat
    e = np.linalg.eigh(q.T @ q)[1][:, 2]
    x = unit(e - (e @ n) * n)
    y = cross(n, x)
    L = lengths(E[1] - E[0])
    some = np.argsort(-L, kind="stable")[:4000]
    E, L = E[:, some], L[some]
    X = np.concatenate([E[0] + f * (E[1] - E[0]) for f in (0.25, 0.5, 0.75)])
    near = np.tile(2 * tol + 0.02 * L, 3)
    q = np.concatenate((q, X - c))
    wt = np.ones(len(q))
    wt[len(P):] = 0.05
    u, v, z = q @ x, q @ y, q @ n
    su, sv = float(np.ptp(u)), float(np.ptp(v))
    if min(su, sv) < 4 * tol:
        return None
    for cells in (3, 6, 12, 24, 40):
        h = max(su, sv) / cells
        nu, nv = max(1, round(su / h)), max(1, round(sv / h))
        m = (nu + 3) * (nv + 3)
        if m > 1500 or cells > 6 and m > 2 * len(P):
            break
        ks = []
        for t, k in ((u, nu), (v, nv)):
            pad = 0.03 * max(su, sv) / 3
            g = np.linspace(t.min() - pad, t.max() + pad, k + 1)
            ks.append(np.concatenate((np.repeat(g[0], 3), g, np.repeat(g[-1], 3))))
        ku, kv = ks
        i, A, _ = spline_basis(ku, u)
        j, B, _ = spline_basis(kv, v)
        at = ((i[:, None] + np.arange(4))[:, :, None] * (nv + 3) + (j[:, None] + np.arange(4))[:, None, :]).reshape(-1, 16)
        val = (A[:, :, None] * B[:, None, :]).reshape(-1, 16) * wt[:, None]
        M = np.bincount((at[:, :, None] * m + at[:, None, :]).ravel(), (val[:, :, None] * val[:, None, :]).ravel(), m * m).reshape(m, m)
        rhs = np.bincount(at.ravel(), (val * (z * wt)[:, None]).ravel(), m)
        # where no point says anything: as little bending as possible
        def bend(k):
            g = (k[1:-3] + k[2:-2] + k[3:-1]) / 3
            d = g[1:] - g[:-1]
            R = np.zeros((len(g) - 2, len(g)))
            for r in range(len(g) - 2):
                R[r, r:r + 3] = h / d[r], -h / d[r] - h / d[r + 1], h / d[r + 1]
            return R.T @ R
        M += 1e-5 * (1 + len(P) / m) * (np.kron(bend(ku), np.eye(nv + 3)) + np.kron(np.eye(nu + 3), bend(kv)))
        M[np.arange(m), np.arange(m)] += 1e-12 * (1 + len(P) / m)
        s = Sheet(c, x, y, ku, kv, np.linalg.solve(M, rhs).reshape(nu + 3, nv + 3))
        d = np.abs(s.dist(P))
        if d.max() <= 2 * tol and np.quantile(d, 0.99) <= tol and (np.abs(s.dist(X)) <= near).all():
            return s
    return None


def sphere_fit(P):
    m = P.mean(0)
    Q = P - m
    A = np.concatenate((2 * Q, np.ones((len(P), 1))), 1)
    x = np.linalg.lstsq(A, (Q ** 2).sum(1), rcond=1e-9)[0]
    return Surf("sphere", m + x[:3], r=math.sqrt(max(x[3] + x[:3] @ x[:3], 0)))


def cylinder_fit(P, N):
    """Cylinder through the points P, from flat facets with normals N: they are all square to the axis."""
    a = np.linalg.eigh(N.T @ N)[1][:, 0]
    m = P.mean(0)
    Q = P - m
    Q = Q - (Q @ a)[:, None] * a
    A = np.concatenate((2 * Q, np.ones((len(P), 1))), 1)
    x = np.linalg.lstsq(A, (Q ** 2).sum(1), rcond=1e-9)[0]
    return Surf("cyl", m + x[:3], a, math.sqrt(max(x[3] + x[:3] @ x[:3], 0)))


def cone_fit(P, C, N):
    """Cone through the points P, from flat facets with centres C and normals N: the facets' planes meet in the tip."""
    w, v = np.linalg.eigh(np.cov(N.T))
    a = v[:, 0]
    m = C.mean(0)
    s = max(spread_of(P), 1e-9)
    tip = m + s * np.linalg.lstsq(N, ((C - m) / s * N).sum(1), rcond=1e-7)[0]
    if (m - tip) @ a < 0:
        a = -a
    q = P - tip
    z = q @ a
    rho = lengths(q - z[:, None] * a)
    k = float(rho.sum() / max(z.sum(), 1e-12))
    z0 = float((m - tip) @ a)
    return Surf("cone", tip + a * z0, a, k * z0, k)


def torus_fit(P, C, N):
    """Torus through the points P, from flat facets with centres C and normals N: every normal of a surface of
    revolution meets its axis, which is a linear condition on the axis."""
    m = C.mean(0)
    s = max(spread_of(P), 1e-9)
    M = np.concatenate((cross((C - m) / s, N), N), 1)
    Q = M.T @ M
    A, B, D = Q[:3, :3], Q[:3, 3:], Q[3:, 3:]
    Di = np.linalg.pinv(D, rcond=1e-7)
    w, vec = np.linalg.eigh(A - B @ Di @ B.T)
    out = []
    for j in (0, 1):      # a nearly flat patch can prefer the wrong one of two
        a = vec[:, j]
        cbar = -Di @ B.T @ a
        o = m + s * cross(a, cbar)
        d = P - o
        z = d @ a
        rho = lengths(d - z[:, None] * a)
        X = np.stack((2 * (rho - rho.mean()), 2 * (z - z.mean()), np.ones(len(P))), 1)
        x = np.linalg.lstsq(X, (rho - rho.mean()) ** 2 + (z - z.mean()) ** 2, rcond=1e-9)[0]
        r = math.sqrt(max(x[2] + x[0] ** 2 + x[1] ** 2, 0))
        out.append(Surf("torus", o + a * (x[1] + z.mean()), a, r, 0, x[0] + rho.mean()))
    return out


# ------------------------------------------------------------------------------------------------ the mesh
def twins(P, T):
    """For each half edge 3 t + k (from corner k of triangle t to the next) the same edge in its neighbour, -1 at a border.
    Where two parts of a mesh touch along an edge, four triangles meet there: each goes with the one across the material."""
    a, b = T.ravel(), np.roll(T, -1, axis=1).ravel()
    key = np.minimum(a, b) * len(P) + np.maximum(a, b)
    o = np.argsort(key, kind="stable")
    k = key[o]
    first = np.nonzero(np.concatenate(([True], k[1:] != k[:-1])))[0]
    cnt = np.diff(np.concatenate((first, [len(k)])))
    twin = np.full(len(a), -1)
    i = first[cnt == 2]
    h, g = o[i], o[i + 1]
    if (a[h] == a[g]).any():
        raise MeshProblem("some triangles face the wrong way")
    twin[h], twin[g] = g, h
    for i, c in zip(first[cnt > 2].tolist(), cnt[cnt > 2].tolist()):
        hs = o[i:i + c]
        lo = int(min(a[hs[0]], b[hs[0]]))
        out, back = hs[a[hs] == lo], hs[a[hs] != lo]
        if len(out) != len(back):
            raise MeshProblem("more than two triangles share an edge")
        e = unit(P[b[out[0]]] - P[lo])
        def side(h):
            d = P[T[h // 3, (h % 3 + 2) % 3]] - P[lo]
            return unit(d - (d @ e) * e)
        u = side(out[0])
        w = np.cross(e, u)
        ang = lambda h: math.atan2(float(side(h) @ w), float(side(h) @ u)) % (2 * math.pi)
        A, B = [ang(h) for h in out], [ang(h) for h in back]
        # a triangle that runs along e has its material on the clockwise side seen against e
        left = list(range(len(back)))
        for x in np.argsort(A, kind="stable").tolist():
            j = min(left, key=lambda j: ((A[x] - B[j]) % (2 * math.pi) or 2 * math.pi))
            left.remove(j)
            twin[out[x]], twin[back[j]] = back[j], out[x]
    return twin


class Net:
    """The triangles of one piece and how they touch."""

    def __init__(self, P, T):
        self.P, self.T = P, T
        n = len(T)
        A, B, C = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
        cr = cross(B - A, C - A)
        L = np.linalg.norm(cr, axis=1)
        self.area = L / 2
        self.N = cr / np.maximum(L, 1e-300)[:, None]
        edge = np.stack((np.linalg.norm(B - A, axis=1), np.linalg.norm(C - B, axis=1), np.linalg.norm(A - C, axis=1)), 1)
        self.height = L / np.maximum(edge.max(1), 1e-300)
        # half edge 3 t + k runs from corner k of triangle t to the next one; twin = the same edge in its neighbour
        a, b = T.ravel(), np.roll(T, -1, axis=1).ravel()
        self.org, self.dst = a, b
        self.twin = twins(P, T)
        h = np.nonzero(self.twin > np.arange(3 * n))[0]
        self.pairs = np.stack((h, self.twin[h]), 1)
        self.volume = float((A * cr).sum() / 6)


def precision_of(P):
    """How exactly the file gives its points: 32-bit floats, or text with few decimals."""
    eps = float(np.abs(P).max()) * 1.2e-7 + 1e-9
    for k in range(1, 6):
        q = P * 10 ** k
        if np.abs(q - np.round(q)).max() < 0.02 + float(np.abs(q).max()) * 1.2e-7:
            return max(eps, 0.6 * 10.0 ** -k)
    return eps


class Watch:
    """Told how a search goes, often: someone may be looking (engine/mesh_worker.py). This one ignores it all."""

    def stage(self, name, **figures):
        """before the search: "read", "simplify" (before, to), "repair" """

    def pieces(self, P, tris):
        """tris: the triangles of each piece, the order in which the rest speaks of them"""

    def finding(self, piece, find):
        """find.region grows"""

    def building(self, piece, body, good, of):
        """good: how many of its faces the kernel took so far"""

    def working(self, what, i, n):
        """inside a long step: i of n things done"""


WATCH = [Watch()]        # the one of the conversion that runs


def watched(what, things):
    """Goes through things, telling the watcher now and then."""
    n = len(things)
    for i, x in enumerate(things):
        if i % 64 == 0:
            WATCH[0].working(what, i, n)
        yield x


class Finder:
    """Groups the triangles of a Net into regions, one per surface."""

    def __init__(self, net, tol, tight, eps, tick=None, auto=False, most=None):
        # tol: the most any corner may miss its surface; tight: what most corners of a surface must reach
        self.net, self.tol, self.tight, self.eps = net, tol, tight, eps
        self.tick = (lambda: tick(self)) if tick else (lambda: None)
        self.size = float(np.linalg.norm(np.ptp(net.P, axis=0)))
        self.flats()
        self.links()
        self.region = np.full(self.nf, -1)      # facet -> index in self.surfs
        self.surfs = []
        self.planed = {}                        # facet -> its plane and width, kept by Body from one try to the next
        self.turn = 0                           # how many times it went over the mesh
        self.parts = {}
        self.tick()
        self.sculpture = auto and self.sculpted()
        if self.sculpture:      # only what can be found at a glance
            if most and int(self.ntri[self.free()].sum()) > 1.1 * most:
                raise TooMany("too many triangles left")
            self.turn = 1
            self.fail_most = 60
            self.exact()
            self.absorb()
            self.prune()
            return
        # exact finds first; then once or twice looser on what is left, since many programs round off their points
        for loose in (0, 1e-5, 3e-5) if auto else (0,):
            if loose:
                if not self.free().any():
                    break
                self.tight = max(tight, loose * self.size)
                self.tol = max(tol, 2.5 * self.tight)
            self.turn += 1
            self.rounds()
            self.absorb()
            if not auto:
                self.rough_flats()
            self.prune()
        self.pipes()
        self.swallow()
        self.sheets()
        if auto:
            self.pairs_of_left()
        else:
            self.slivers()

    # -- triangles in one plane -> facets
    def flats(self):
        net, P, T = self.net, self.net.P, self.net.T
        h, g = net.pairs[:, 0], net.pairs[:, 1]
        t, u = h // 3, g // 3
        opp = lambda e: P[T[e // 3, (e % 3 + 2) % 3]]
        on = P[net.org[h]]
        du = np.abs(((opp(g) - on) * net.N[t]).sum(1))
        dt = np.abs(((opp(h) - on) * net.N[u]).sum(1))
        cos = (net.N[t] * net.N[u]).sum(1)
        sin = np.linalg.norm(cross(net.N[t], net.N[u]), axis=1)
        low = np.minimum(net.height[t], net.height[u])
        tolp = max(self.tight, 4 * self.eps)
        needle = low < 8 * self.eps
        flat = (np.minimum(du, dt) <= tolp) & (((sin <= FLAT_SIN + 4 * self.eps / np.maximum(low, 1e-300)) & (cos > 0)) | needle)
        fid = groups_of(len(T), t[flat], u[flat])
        for _ in range(2):
            c, n = self.planes(fid)
            bad = np.zeros(len(c), bool)
            for k in range(3):
                d = np.abs(((P[T[:, k]] - c[fid]) * n[fid]).sum(1))
                bad[fid[d > max(self.tol, 6 * self.eps)]] = True
            if not bad.any():
                break
            # a gently curved area joined up triangle by triangle: take it apart again, but for a wall that makes up most of it
            b = bad[fid]
            rows = Rows(len(c), fid, np.arange(len(T)))
            wall = np.zeros(len(T), bool)
            for x in np.nonzero(bad)[0].tolist():
                q = rows[x]
                i = q[np.argmax(net.area[q])]
                on = q[np.abs((P[T[q]] - P[T[i, 0]]) @ net.N[i]).max(1) <= 2 * tolp]
                if len(on) > 2 and net.area[on].sum() > 0.5 * net.area[q].sum():
                    wall[on] = True
            if wall.any():
                m = flat & wall[t] & wall[u] & (fid[t] == fid[u])
                part = groups_of(len(T), t[m], u[m])
                big = np.bincount(part, net.area)[part] > 0.5 * np.bincount(fid, net.area)[fid]
                wall &= big
                b &= ~wall
            fid = np.where(b, fid.max() + 1 + np.arange(len(T)), fid)
            fid = np.unique(fid, return_inverse=True)[1]
        self.fid = fid
        self.nf = int(fid.max()) + 1
        self.fc, self.fn = self.planes(fid)
        self.farea = np.bincount(fid, net.area, self.nf)
        self.ntri = np.bincount(fid, minlength=self.nf)

    def planes(self, fid):
        net, P, T = self.net, self.net.P, self.net.T
        k = int(fid.max()) + 1
        w = np.maximum(net.area, 1e-30)
        W = np.bincount(fid, w, k)
        m = P[T].mean(1)
        c = np.stack([np.bincount(fid, w * m[:, j], k) for j in range(3)], 1) / W[:, None]
        n = unit(np.stack([np.bincount(fid, w * net.N[:, j], k) for j in range(3)], 1))
        return c, n

    def links(self):
        net = self.net
        fid, T = self.fid, net.T
        nP = len(net.P)
        key = np.unique(np.repeat(fid, 3) * nP + T.ravel())
        self.verts = Rows(self.nf, key // nP, key % nP)             # corners of each facet
        self.tris = Rows(self.nf, fid, np.arange(len(T)))
        h, g = net.pairs[:, 0], net.pairs[:, 1]
        a, b = fid[h // 3], fid[g // 3]
        m = a != b
        a, b, h = a[m], b[m], h[m]
        # the longest shared edge stands for the pair
        ln = np.linalg.norm(net.P[net.org[h]] - net.P[net.dst[h]], axis=1)
        k = np.minimum(a, b) * self.nf + np.maximum(a, b)
        o = np.lexsort((-ln, k))
        first = np.concatenate(([True], k[o][1:] != k[o][:-1])) if len(o) else np.zeros(0, bool)
        o = o[first]
        a, b, h = a[o], b[o], h[o]
        cos = (self.fn[a] * self.fn[b]).sum(1)
        thin = 4 * self.eps * 4
        ht = np.full(self.nf, 0.0)
        np.maximum.at(ht, fid, net.height)
        self.thin, self.width = ht < thin, ht
        s = (cos > SMOOTH) | self.thin[a] | self.thin[b]
        self.la, self.lb, self.lh = a[s], b[s], h[s]
        self.lang = np.arccos(np.clip(cos[s], -1, 1))
        self.llen = np.linalg.norm(net.P[net.org[self.lh]] - net.P[net.dst[self.lh]], axis=1)
        n = len(self.la)
        self.nb = Rows(self.nf, np.concatenate((self.la, self.lb)), np.concatenate((self.lb, self.la)))
        self.nbl = Rows(self.nf, np.concatenate((self.la, self.lb)), np.concatenate((np.arange(n), np.arange(n))))
        # facets with a sharp edge along most of their border, and no narrow strips of something round: a chamfer, say
        allh = np.nonzero(net.twin >= 0)[0]
        f, g = fid[allh // 3], fid[net.twin[allh] // 3]
        out = f != g
        f, g = f[out], g[out]
        ln = np.linalg.norm(net.P[net.org[allh[out]]] - net.P[net.dst[allh[out]]], axis=1)
        self.ends = f, g, ln
        sharp = (self.fn[f] * self.fn[g]).sum(1) < SMOOTH
        whole = np.bincount(f, ln, self.nf)
        self.edged = np.bincount(f, ln * sharp, self.nf) > 0.6 * np.maximum(whole, 1e-300)
        self.reach = np.zeros(self.nf)          # longest edge
        np.maximum.at(self.reach, fid[np.arange(len(net.org)) // 3], np.linalg.norm(net.P[net.org] - net.P[net.dst], axis=1))
        d = net.P[net.org] - net.P[net.dst]
        o = np.argsort(lengths(d), kind="stable")
        self.along = np.zeros((self.nf, 3))     # and its direction
        self.along[fid[o // 3]] = unit(d[o])
        # middles of the triangle edges show how far a facet cuts across a curve
        P = net.P
        mid = (P[T] + P[np.roll(T, -1, axis=1)]) / 2
        self.mid = mid

    # -- growing
    def points(self, facets):
        return self.net.P[distinct(self.verts.take(facets)[0])]

    def fits(self, s, facets, sag):
        """Which facets lie on s: every corner on it, facing the same way, and not cutting far across it."""
        v, first, _ = self.verts.take(facets)
        d = np.maximum.reduceat(np.abs(s.dist(self.net.P[v])), first)
        ok = d <= self.tol
        if ok.any():
            i = np.nonzero(ok)[0]
            f = facets[i]
            cs = np.abs(np.einsum("ij,ij->i", s.normal(self.fc[f]), self.fn[f]))
            sg = self.sagitta(s, f)
            if s.kind not in ("cone", "plane"):
                sag = min(sag, 0.08 * s.r + self.tol)
            ok[i] = ((cs > (0.95 if s.kind == "plane" else SMOOTH)) | self.thin[f]) & (sg <= sag)
        return ok

    def sagitta(self, s, facets):
        t, first, _ = self.tris.take(facets)
        return np.maximum.reduceat(np.abs(s.dist(self.mid[t].reshape(-1, 3))), 3 * first)

    def grow(self, s, seed, free=None):
        """The connected facets around seed that lie on s, with s refitted to them; None when it doesn't hold up."""
        free = self.region < 0 if free is None else free
        got = None
        for turn in range(6):
            most = 24 * 8 ** turn       # a rough start is refitted before it goes far
            sg = self.sagitta(s, seed)
            sag = 4.5 * float(median(sg) if turn else np.sort(sg)[len(sg) // 5]) + self.tol
            start = seed[self.fits(s, seed, sag)]
            if len(start) < min(2, len(seed)):
                return None
            seen = ~free
            seen[start] = True
            parts, front, count = [start], start, len(start)
            while len(front) and count < most:
                q = self.nb.take(front)[0]
                q = distinct(q[~seen[q]])
                if not len(q):
                    break
                seen[q] = True
                front = q[self.fits(s, q, sag)]
                if len(front):
                    parts.append(front)
                    count += len(front)
            mem = np.sort(np.concatenate(parts))
            done = count < most and got is not None and len(mem) <= len(got[1])
            if got is None or len(mem) > len(got[1]):
                P = self.points(mem)
                s2 = s.refine(P)
                was, d = s.dist(P), s2.dist(P)
                if s2.sane(self.size) and np.abs(d).max() <= self.tol:
                    s = s2
                    # hardly moved: another round would find the same
                    done = done or (turn > 0 and count < most and np.abs(d - was).max() < 0.02 * self.tol)
                else:
                    d = was
                if median(np.abs(d)) > self.tight:
                    return None
                got = (s, mem)
            if done:
                break
            seed = mem
        return got

    def holds(self, s, mem):
        """Enough evidence for a round face: several facets, more corners than the surface has freedom, clearly not flat."""
        if len(mem) < 3:
            return False
        P = self.points(mem)
        if np.mean(np.abs(s.dist(P)) <= 2 * self.tight) < 0.7:
            return False
        if len(P) < {"cyl": 8, "cone": 8, "sphere": 9, "torus": 12}[s.kind]:
            return False
        c = P.mean(0)
        w, v = np.linalg.eigh((P - c).T @ (P - c))
        if np.ptp((P - c) @ v[:, 0]) < 6 * self.tol:
            return False
        return s.sane(self.size)

    def accept(self, s, mem):
        self.region[mem] = len(self.surfs)
        self.surfs.append(s)

    def better(self, s, mem):
        """A few facets of a cone, sphere or torus also fit a simpler surface: when the area goes on smoothly past the
        border with facets of about the same size, see if another surface covers more."""
        for _ in range(3):
            inside = np.zeros(self.nf, bool)
            inside[mem] = True
            nb = distinct(self.nb.take(mem)[0])
            size = float(np.median(self.farea[mem]))
            nb = nb[~inside[nb] & (self.region[nb] < 0) & ~self.thin[nb] & (self.farea[nb] < 8 * size)]
            if not len(nb):
                return s, mem
            sets = [nb]
            if s.a is not None:       # the two sides apart: one may already belong to the next surface
                P = self.points(mem)
                zc = (self.fc[nb] - P.mean(0)) @ s.a
                sets += [x for x in (nb[zc > 0], nb[zc <= 0]) if 0 < len(x) < len(nb)]
            best = (s, mem)
            for extra in sets:
                near = lengths(self.fc[mem] - self.fc[extra[0]])
                own = mem[np.argsort(near, kind="stable")[:40]]
                if len(extra) > 30:       # a piece of the ring is enough to find the surface
                    near = lengths(self.fc[extra] - self.fc[extra[0]])
                    extra = extra[np.argsort(near, kind="stable")[:30]]
                r = self.rounded(np.concatenate((own, extra)), cone=s.kind == "cyl")
                if r and len(r[1]) > 1.3 * len(best[1]):
                    best = r
            if best[1] is mem:
                break
            s, mem = best
        return s, mem

    def rounded(self, seed, cone=False, cylinder=False):
        """The sphere or torus (or cone, or cylinder) around the seed facets that covers the most, or None."""
        P = self.points(seed)
        best = None
        tries = [cylinder_fit(P, self.fn[seed])] if cylinder else []
        if cone and len(seed) >= 3:
            tries.append(cone_fit(P, self.fc[seed], self.fn[seed]))
        if len(P) >= 5:
            tries.append(sphere_fit(P))
        if len(P) >= 8:
            tries += torus_fit(P, self.fc[seed], self.fn[seed])
        far = 0.3 * float(np.ptp(P, axis=0).max())
        rank = []
        for i, s in enumerate(tries):
            if s.sane(self.size):
                d = np.abs(s.dist(P))
                if d.max() <= far and median(d) < 40 * self.tol:
                    rank.append((median(d), i, s))
        for _, _, s in rank:
            s = s.refine(P, 6, 30 * self.tol)
            if not s.sane(self.size) or np.abs(s.dist(P)).max() > 1.5 * self.tol:
                continue
            g = self.grow(s, seed)
            if g and self.holds(*g) and (best is None or len(g[1]) > 1.1 * len(best[1])):
                best = g
        return best

    def try_seed(self, s, seed):
        """True to go on; False once hundreds of seeds, taken largest first, led to nothing of any size."""
        if (self.region[seed] >= 0).any():
            return True
        g = self.grow(s, seed)
        if g and self.holds(*g):
            g = self.better(*g)
            self.accept(*g)
            if len(g[1]) >= 12:
                self.fails = max(0, self.fails - 40)
                return True
        self.fails += 1
        self.tick()
        return self.fails < self.fail_most

    fail_most = 300

    # -- round surfaces
    def rounds(self):
        self.exact()
        self.patches()

    def sculpted(self):
        """Is most of it a free-form surface? Then a search takes minutes and finds next to nothing. Looks at some places
        spread over the surface: on a part made of cylinders, balls and fillets most of them lie on one."""
        if self.nf < 3000:
            return False
        free = self.free()
        whole = float(self.farea.sum())
        if self.farea[free].sum() < 0.6 * whole:
            return False
        at = np.nonzero(free)[0]
        cum = np.cumsum(self.farea[at])
        picks = at[np.searchsorted(cum, (np.arange(60) + 0.5) / 60 * cum[-1])]
        hits = 0
        for n, f in enumerate(picks.tolist(), start=1):
            self.tick()
            seen = np.array([f])
            for _ in range(3):
                q = distinct(np.concatenate((seen, self.nb.take(seen)[0])))
                seen = q[free[q] & (self.farea[q] < 30 * self.farea[f])]
                if len(seen) > 40:
                    break
            if len(seen) >= 6:
                g = self.patch(seen)
                # any smooth area looks like a torus from close by: only a find that goes on well past the patch counts
                hits += bool(g and len(g[1]) > 3 * len(seen))
            else:
                hits += 1           # nothing smooth around it after all
            if hits > 6:
                return False
        return True

    def exact(self):
        if not len(self.la):
            return
        self.spheres()
        self.tick()
        self.fails = 0
        self.cylinders()
        self.tick()
        self.fails = 0
        self.cones()
        self.tick()

    def absorb(self):
        """Neighbouring finds that are one surface become one; facets left at a border join the surface they lie on."""
        if not self.surfs:
            return
        a, b = np.concatenate((self.la, self.lb)), np.concatenate((self.lb, self.la))
        ra, rb = self.region[a], self.region[b]
        for x, y in np.unique(np.stack((ra, rb), 1)[(ra >= 0) & (rb > ra)], axis=0):
            if self.surfs[x].kind != self.surfs[y].kind or self.surfs[x].kind == "pipe":
                continue
            mx, my = np.nonzero(self.region == x)[0], np.nonzero(self.region == y)[0]
            if not len(mx) or not len(my):
                continue
            for s in (self.surfs[x], self.surfs[y]):
                P = self.points(np.concatenate((mx, my)))
                if np.abs(s.dist(P)).max() <= self.tol:
                    s2 = s.refine(P)
                    self.surfs[x] = s2 if np.abs(s2.dist(P)).max() <= self.tol else s
                    self.region[my] = x
                    break
        for _ in range(3):
            m = (self.region[a] < 0) & (self.region[b] >= 0) & (self.farea[a] < 0.2 * self.size ** 2)
            f, r = a[m], self.region[b[m]]
            if not len(f):
                return
            hit = False
            for k in np.unique(r):
                q = np.unique(f[r == k])
                q = q[self.region[q] < 0]
                s = self.surfs[k]
                own = np.nonzero(self.region == k)[0]
                if len(q):
                    q = q[self.fits(s, q, 2.5 * float(self.sagitta(s, own).max()) + self.tol)]
                    self.region[q] = k
                    hit |= len(q) > 0
            if not hit:
                return

    def free(self):
        """Facets of areas that are neither flat nor round: they turn gently into others of about their own size."""
        a, b = self.la, self.lb
        m = (self.region[a] < 0) & (self.region[b] < 0) & ~self.thin[a] & ~self.thin[b]
        a, b = a[m], b[m]
        near = np.maximum(self.farea[a], self.farea[b]) < 20 * np.minimum(self.farea[a], self.farea[b])
        n = np.bincount(np.concatenate((a[near], b[near])), minlength=self.nf)
        return (n >= 2) & (self.region < 0) & ~self.edged

    def prune(self):
        """On a free-form area a few facets can fit a round surface by accident. Take back small finds that run on
        smoothly into such an area."""
        for _ in range(4):
            free = self.free()
            n = len(self.surfs)
            if not n or not free.any():
                return
            a, b = np.concatenate((self.la, self.lb)), np.concatenate((self.lb, self.la))
            m = (self.region[a] >= 0) & free[b]
            loose = np.bincount(self.region[a[m]], minlength=n)
            count = np.bincount(self.region[self.region >= 0], minlength=n)
            tr = self.region[self.fid]
            net = self.net
            h = np.nonzero(tr[np.arange(3 * len(net.T)) // 3] >= 0)[0]
            h = h[net.twin[h] >= 0]
            mine, them = tr[h // 3], self.fid[net.twin[h] // 3]
            ln = np.linalg.norm(net.P[net.org[h]] - net.P[net.dst[h]], axis=1)
            edge = self.region[them] != mine
            rest = edge & (self.region[them] < 0) & (free[them] | (self.ntri[them] == 1))
            ragged = np.bincount(mine[rest], ln[rest], n) > 0.3 * np.maximum(np.bincount(mine[edge], ln[edge], n), 1e-12)
            drop = (count > 0) & (loose > 0) & ((loose * 40 > count * np.minimum(count, 40) * 0.25) | (ragged & (count < 300)))
            for r in np.nonzero(drop)[0].tolist():
                drop[r] = not self.sure(r)
            if not drop.any():
                return
            self.region[(self.region >= 0) & drop[self.region]] = -1

    def sure(self, r):
        """No accident: many corners, most of them far closer to the surface than its facets cut across it, and turning
        further than a small patch of something gently wavy does (or an all but exact fit)."""
        mem = np.nonzero(self.region == r)[0]
        if len(mem) < 6:
            return False
        s, P = self.surfs[r], self.points(mem)
        if len(P) < 14:
            return False
        off = float(np.median(np.abs(s.dist(P)))) / max(float(np.median(self.sagitta(s, mem))), 1e-30)
        n = self.fn[mem]
        turn = float((n @ unit(n.mean(0))).min())
        if off < 0.1 and turn < math.cos(math.radians(12)) or off < 0.001:
            return True
        # long strips side by side along the axis, as no free-form area has
        return s.kind == "cyl" and off < 0.5 and turn < math.cos(math.radians(5)) and np.abs(n @ s.a).max() < 0.01 \
            and float(np.median(self.reach[mem])) > 4 * float(np.median(self.width[mem]))

    def spread(self, s, facets_of, k):
        """max |distance| of the corners of k seeds; facets_of: (seed index, facet) arrays; s(i, P) -> distance."""
        si, f = facets_of
        v, _, cnt = self.verts.take(f)
        i = np.repeat(si, cnt)
        out = np.zeros(k)
        np.maximum.at(out, i, np.abs(s(i, self.net.P[v])))
        return out

    def cylinders(self):
        """Two neighbouring strips of a cylinder give its axis (their edge) and centre (where their middle normals cross)."""
        a, b = self.la, self.lb
        ok = (self.lang > 1e-3) & ~self.thin[a] & ~self.thin[b]
        a, b = a[ok], b[ok]
        if not len(a):
            return
        ax = unit(cross(self.fn[a], self.fn[b]))
        k = len(a)

        def middle(f):      # the point halfway across the strip
            side = cross(ax, self.fn[f])
            v, first, cnt = self.verts.take(f)
            i = np.repeat(np.arange(k), cnt)
            x = ((self.net.P[v] - self.fc[f][i]) * side[i]).sum(1)
            return self.fc[f] + side * ((np.maximum.reduceat(x, first) + np.minimum.reduceat(x, first)) / 2)[:, None]

        m1, m2, n1, n2 = middle(a), middle(b), self.fn[a], self.fn[b]
        d = m2 - m1
        d = d - (d * ax).sum(1)[:, None] * ax
        t = (cross(d, n2) * ax).sum(1) / (cross(n1, n2) * ax).sum(1)
        c = m1 + n1 * t[:, None]

        def rad(i, Q):
            q = Q - c[i]
            return lengths(q - (q * ax[i]).sum(1)[:, None] * ax[i])

        v, first, cnt = self.verts.take(a)
        r = np.add.reduceat(rad(np.repeat(np.arange(k), cnt), self.net.P[v]), first) / cnt
        si = np.concatenate((np.arange(k), np.arange(k)))
        err = self.spread(lambda i, Q: rad(i, Q) - r[i], (si, np.concatenate((a, b))), k)
        good = np.nonzero((err <= 4 * self.tight) & (r < 20 * self.size))[0]
        # a third strip must agree before it is worth growing
        n = len(good)
        ga, gb = a[good], b[good]
        ends = Rows(self.nf, np.concatenate((ga, gb)), np.concatenate((np.arange(n), np.arange(n))))
        f0, own = np.concatenate((ga, gb)), np.concatenate((np.arange(n), np.arange(n)))
        q, _, cnt = ends.take(f0)
        own = np.repeat(own, cnt)
        same = (q != own) & (np.abs(r[good][q] - r[good][own]) < 0.03 * r[good][own]) & (np.abs((ax[good][q] * ax[good][own]).sum(1)) > 0.9998)
        agree = np.zeros(n, bool)
        agree[own[same]] = True
        good = good[agree]
        for j in good[np.lexsort((good, -np.minimum(self.farea[a[good]], self.farea[b[good]])))]:
            if not self.try_seed(Surf("cyl", c[j], ax[j], r[j]), np.array([a[j], b[j]])):
                break

    def cones(self):
        """Three strips in a row: their planes meet in the tip, and their normals make one angle with the axis."""
        rows, mids = [], []
        cnt = np.diff(self.nb.start)
        for n in range(2, 6):      # facets with n smooth neighbours: every pair of them
            f = np.nonzero((cnt == n) & (self.region < 0) & ~self.thin)[0]
            if not len(f):
                continue
            q = self.nb.data[self.nb.start[f][:, None] + np.arange(n)]
            for i in range(n):
                for j in range(i):
                    rows.append(np.stack((q[:, i], f, q[:, j]), 1))
        if not rows:
            return
        S = np.concatenate(rows)
        S = S[(self.region[S] < 0).all(1) & ~self.thin[S].any(1)]
        n0, n1, n2 = (self.fn[S[:, i]] for i in range(3))
        det = (cross(n0, n1) * n2).sum(1)
        ax = cross(n0 - n1, n2 - n1)
        la = np.linalg.norm(ax, axis=1)
        ok = (np.abs(det) > 1e-9) & (la > 1e-9)
        S, n0, n1, n2, det, ax = S[ok], n0[ok], n1[ok], n2[ok], det[ok], unit(ax[ok])
        if not len(S):
            return
        d = [(n * self.fc[S[:, i]]).sum(1) for i, n in enumerate((n0, n1, n2))]
        tip = (cross(n1, n2) * d[0][:, None] + cross(n2, n0) * d[1][:, None] + cross(n0, n1) * d[2][:, None]) / det[:, None]
        side = np.sign(((self.fc[S[:, 1]] - tip) * ax).sum(1))
        ax = ax * np.where(side == 0, 1, side)[:, None]
        k = len(S)
        si, f = np.repeat(np.arange(k), 3), S.ravel()

        def polar(i, Q):
            q = Q - tip[i]
            z = (q * ax[i]).sum(1)
            return z, lengths(q - z[:, None] * ax[i])

        v, _, c = self.verts.take(f)
        i = np.repeat(si, c)
        z, rho = polar(i, self.net.P[v])
        slope = np.bincount(i, rho, k) / np.where(np.abs(np.bincount(i, z, k)) < 1e-12, 1e-12, np.bincount(i, z, k))
        err = np.zeros(k)
        np.maximum.at(err, i, np.abs(rho - slope[i] * z) / np.hypot(1, slope[i]))
        good = np.nonzero((err <= 4 * self.tight) & (np.abs(slope) > 0.01) & (np.abs(slope) < 60) & (np.linalg.norm(tip - self.fc[S[:, 1]], axis=1) < 50 * self.size))[0]
        for j in good[np.lexsort((good, -self.farea[S[good]].min(1)))]:
            c0 = tip[j] + ax[j] * float((self.fc[S[j, 1]] - tip[j]) @ ax[j])
            if not self.try_seed(Surf("cone", c0, ax[j], slope[j] * float((c0 - tip[j]) @ ax[j]), slope[j]), S[j]):
                break

    def slivers(self):
        """Narrow triangles left along a border, all their corners on the face beside them, go to that face."""
        net = self.net
        ht = np.zeros(self.nf)
        np.maximum.at(ht, self.fid, net.height)
        for _ in range(4):
            h = np.concatenate((net.pairs[:, 0], net.pairs[:, 1]))
            g = np.concatenate((net.pairs[:, 1], net.pairs[:, 0]))
            f, r = self.fid[h // 3], self.region[self.fid[g // 3]]
            m = (self.region[f] < 0) & (r >= 0) & (ht[f] < 8 * self.tol) & (self.ntri[f] <= 4)
            f, r, h = f[m], r[m], h[m]
            if not len(f):
                return
            ln = np.linalg.norm(net.P[net.org[h]] - net.P[net.dst[h]], axis=1)
            hit = False
            for i in np.argsort(-ln, kind="stable").tolist():
                if self.region[f[i]] < 0:
                    s = self.surfs[r[i]]
                    if np.abs(s.dist(net.P[self.verts[f[i]]])).max() <= 1.2 * self.tol:
                        self.region[f[i]] = r[i]
                        hit = True
            if not hit:
                return

    def pipes(self):
        """A fillet along a curved edge comes out as a row of short cylinders of one radius: make those one surface."""
        self.parts = {}          # surface -> (its facets, the surfaces they were before)
        if not self.surfs:
            return
        a, b = self.region[self.la], self.region[self.lb]
        m = (a >= 0) & (b >= 0) & (a != b)
        pairs = np.unique(np.sort(np.stack((a[m], b[m]), 1), axis=1), axis=0).tolist()
        room = lambda s: 3 * self.tol + 0.004 * s.r
        next_to = {}
        for x, y in pairs:
            s, t = self.surfs[x], self.surfs[y]
            if s.kind == t.kind == "cyl" and abs(s.r - t.r) < room(s) and 1e-4 < 1 - abs(float(s.a @ t.a)) < 0.06:
                # the axes must meet
                n = cross(s.a, t.a)
                if abs(float((t.c - s.c) @ unit(n))) < room(s):
                    next_to.setdefault(x, set()).add(y)
                    next_to.setdefault(y, set()).add(x)
        seen = set()
        for first in sorted(next_to):
            if first in seen:
                continue
            todo, comp = [first], {first}
            while todo:
                for y in next_to[todo.pop()]:
                    if y not in comp:
                        comp.add(y)
                        todo.append(y)
            seen |= comp
            comp = {x for x in comp if (self.region == x).any()}       # a pipe beside it can have taken one
            if len(comp) < 3:
                continue
            # long ones are straight fillets, which are right as they are
            long = {}
            for x in comp:
                z = self.points(np.nonzero(self.region == x)[0]) @ self.surfs[x].a
                long[x] = float(z.max() - z.min())
            mid = median(np.array(list(long.values())))
            comp = {x for x in comp if long[x] < 4 * mid}
            near = {x: sorted(next_to[x] & comp) for x in comp}
            while comp:
                ends = sorted(x for x in comp if len(near[x]) <= 1)
                x = ends[0] if ends else min(comp)
                row, was = [x], None
                while True:
                    nxt = [y for y in near[row[-1]] if y in comp and y not in row]
                    if len(nxt) != 1 and not (len(row) == 1 and nxt and not ends):
                        break
                    row.append(nxt[0])
                comp -= set(row)
                half = len(row) // 2
                for part in ([row] if ends else [row[:half], row[half:]]):       # a ring becomes two halves
                    self.pipe(part)

    def pipe(self, row):
        """One surface for the cylinders in row, if their corners agree; else for the ones on either side of the worst."""
        if len(row) < 3:
            return
        ss = [self.surfs[x] for x in row]
        mem = [np.nonzero(self.region == x)[0] for x in row]
        Q = []
        for s, t in zip(ss, ss[1:]):       # where neighbouring axes meet
            c = float(s.a @ t.a)
            w = t.c - s.c
            u = (float(w @ s.a) - c * float(w @ t.a)) / (1 - c * c)
            v = (c * float(w @ s.a) - float(w @ t.a)) / (1 - c * c)
            Q.append((s.c + u * s.a + t.c + v * t.a) / 2)
        for s, m, q, at in ((ss[0], mem[0], Q[0], 0), (ss[-1], mem[-1], Q[-1], len(Q) + 1)):
            z = (self.points(m) - q) @ s.a
            Q.insert(at, q + s.a * float(z[np.argmax(np.abs(z))]))
        Q = np.array(Q)
        if len(Q) < 4 or lengths(Q[1:] - Q[:-1]).min() < 1e-3 * ss[0].r:
            return
        d = unit(Q[1:] - Q[:-1])
        if (d[1:] * d[:-1]).sum(1).min() < 0.85:
            return
        each, mem = mem, np.concatenate(mem)
        P = self.points(mem)
        s = Pipe(Q, median(np.array([s.r for s in ss])))
        for _ in range(4):          # move the curve's points so that the corners fit best
            t = s.spine(P)
            off = P - s.at(t)[0]
            d = lengths(off) - s.r
            if np.abs(d).max() > 20 * self.tol:
                break
            i = np.clip(np.searchsorted(s.t, t) - 1, 0, len(Q) - 2)
            w = np.clip((t - s.t[i]) / (s.t[i + 1] - s.t[i]), 0, 1)
            n = unit(off)
            A = np.zeros((len(P) + 3 * len(Q), 3 * len(Q) + 1))
            at = np.arange(len(P))
            for k in range(3):
                A[at, 3 * i + k] = n[:, k] * (1 - w)
                A[at, 3 * i + 3 + k] = n[:, k] * w
            A[at, -1] = 1
            A[len(P) + np.arange(3 * len(Q)), np.arange(3 * len(Q))] = 0.05       # along itself nothing says where
            x = np.linalg.lstsq(A, np.concatenate((d, np.zeros(3 * len(Q)))), rcond=None)[0]
            s = Pipe(s.Q + x[:-1].reshape(-1, 3), s.r + float(x[-1]))
            if np.abs(x).max() < 0.01 * self.tol:
                break
        if np.abs(s.dist(P)).max() > self.tol:
            # (the first guess tells best: a fit spreads the error)
            s = Pipe(Q, s.r)
            i = int(np.argmax([np.abs(s.dist(self.points(m))).max() for m in each]))
            self.pipe(row[:i])
            self.pipe(row[i + 1:])
            return
        k = len(self.surfs)
        self.surfs.append(s)
        # facets beside it that lie on it too, whatever they were taken for
        for _ in range(4):
            q = distinct(self.nb.take(mem)[0])
            r = self.region[q]
            q = q[~np.isin(q, mem)]
            r = self.region[q]
            size = np.bincount(self.region[self.region >= 0], minlength=k + 1)
            q = q[(r < 0) | (size[r] < 12)]
            if not len(q):
                break
            t = s.spine(self.fc[q])
            q = q[(t > 0) & (t < s.t[-1])]
            if len(q):
                q = q[self.fits(s, q, 0.05 * s.r)]
            if not len(q):
                break
            mem = np.concatenate((mem, q))
        self.parts[k] = (mem, self.region[mem].copy())
        self.region[mem] = k

    def sheets(self):
        """A smooth area that is none of the simple surfaces, such as where fillets run together, becomes one spline face.
        The small round finds inside it, which only happen to fit, go with it."""
        n = len(self.surfs)
        core = self.free()
        # a huge ring that only a few facets lie on is a wall along some curve
        for r, s in enumerate(self.surfs):
            if s.kind == "torus" and r not in self.parts:
                mem = np.nonzero(self.region == r)[0]
                if len(mem) and s.r > 4 * spread_of(self.points(mem)):
                    core[mem] = True
        if not core.any() or self.farea[core].sum() > 0.6 * self.farea.sum():       # (a sculpture: patches here and there are no help)
            return
        a, b = np.concatenate((self.la, self.lb)), np.concatenate((self.lb, self.la))
        ln = np.concatenate((self.llen, self.llen))
        part = core.copy()
        loose = [r for r in range(n) if r not in self.parts and self.surfs[r].kind != "plane" and (self.region == r).any()]
        weak = {r for r in loose if not self.sure(r)}
        f, g, l = self.ends
        m = (self.region[f] >= 0) & (self.region[f] != self.region[g])
        self.beside = Rows(self.nf, f, g)
        around = np.bincount(self.region[f[m]], l[m], n)        # length of each one's border
        for _ in range(12):
            ra = self.region[a]
            m = (ra >= 0) & part[b] & (self.region[b] != ra)
            touch = np.bincount(ra[m], ln[m], n)
            new = [r for r in loose if touch[r] > (0.15 if r in weak else 0.6) * around[r]]
            if not new:
                break
            part |= np.isin(self.region, new)
            loose = [r for r in loose if r not in new]
        m = part[self.la] & part[self.lb]
        # strips that run different ways belong to two faces, though they may meet almost smoothly
        way, slim = self.along, self.reach > 4 * self.width
        m &= ~(slim[self.la] & slim[self.lb]) | (np.abs((way[self.la] * way[self.lb]).sum(1)) > 0.9)
        lab = groups_of(self.nf, self.la[m], self.lb[m])
        todo = [(np.nonzero(part & (lab == g))[0], 0) for g in np.unique(lab[core]).tolist()][::-1]
        small = (0.005 * float(np.linalg.norm(np.ptp(self.net.P, axis=0)))) ** 2
        while todo:
            mem, cuts = todo.pop()
            long = self.reach[mem] > 5 * float(np.median(self.reach[mem]))       # long triangles are of something else
            if long.any():
                x = np.zeros(self.nf, bool)
                x[mem[long]] = True
                m = x[self.la] & x[self.lb]
                each = groups_of(self.nf, self.la[m], self.lb[m])[mem[long]]
                if cuts < 3:
                    todo += [(mem[long][each == g], cuts + 1) for g in np.unique(each).tolist()]
                mem = mem[~long]
            P = self.points(mem)
            if len(mem) < 5 or len(P) < 12 or len(P) > 30000 or self.farea[mem].sum() < small:     # (bits of a thread, say)
                continue
            inside = np.zeros(self.nf, bool)
            inside[mem] = True
            e = self.lh[inside[self.la] & inside[self.lb]]
            s = sheet_fit(P, self.fn[mem], self.farea[mem], self.net.P[np.stack((self.net.org[e], self.net.dst[e]))], self.tol)
            if s is None:
                if cuts < 3:
                    todo += [(x, cuts + 1) for x in self.halves(mem)]
                continue
            k = len(self.surfs)
            self.surfs.append(s)
            # what is left over at its border and inside
            whole = float(self.farea[mem].sum())
            own = np.bincount(self.region[self.region >= 0], self.farea[self.region >= 0], len(self.surfs))
            far = 2 * float(np.median(self.reach[mem]))
            for _ in range(5):
                q = distinct(self.beside.take(mem)[0])
                r = self.region[q]
                q = q[((r < 0) | (own[r] < 0.02 * whole)) & ~np.isin(r, list(self.parts)) & ~np.isin(q, mem) & (self.reach[q] < far)]
                if len(q):
                    v, first, _ = self.verts.take(q)
                    d = np.maximum.reduceat(np.abs(s.dist(self.net.P[v])), first)
                    q = q[(d < 2 * self.tol) & (((s.normal(self.fc[q]) * self.fn[q]).sum(1) > 0.9) | (self.width[q] < 4 * self.tol))]
                if not len(q):
                    break
                mem = np.concatenate((mem, q))
            self.parts[k] = (mem, self.region[mem].copy())
            self.region[mem] = k

    def halves(self, mem):
        """A smooth area that turns too far for one face, cut in two across the way it turns, where the cut is shortest."""
        N, w = self.fn[mem], self.farea[mem]
        m = (N * w[:, None]).sum(0) / w.sum()
        d = np.linalg.eigh(((N - m) * w[:, None]).T @ (N - m))[1][:, 2]
        t = np.full(self.nf, np.nan)
        t[mem] = N @ d
        a, b = t[self.la], t[self.lb]
        ok = ~np.isnan(a) & ~np.isnan(b)
        a, b, ln = a[ok], b[ok], self.llen[ok]
        lo, hi = float(np.nanmin(t)), float(np.nanmax(t))
        best = min((float(ln[(a < c) != (b < c)].sum()), c) for c in np.linspace(lo + 0.3 * (hi - lo), hi - 0.3 * (hi - lo), 21).tolist())[1]
        low = t < best
        fa, fb = self.la[ok], self.lb[ok]
        for _ in range(6):            # a straighter cut: who has more border with the other side goes there
            other = low[fa] != low[fb]
            x = np.bincount(fa[other], ln[other], self.nf) + np.bincount(fb[other], ln[other], self.nf)
            y = np.bincount(fa[~other], ln[~other], self.nf) + np.bincount(fb[~other], ln[~other], self.nf)
            turn = (x > y) & ~np.isnan(t)
            if not turn.any():
                break
            low[turn] = ~low[turn]
        out = []
        for side in (low & ~np.isnan(t), ~low & ~np.isnan(t)):
            m = side[self.la] & side[self.lb]
            lab = groups_of(self.nf, self.la[m], self.lb[m])[side]
            f = np.nonzero(side)[0]
            out += [f[lab == g] for g in np.unique(lab).tolist()]
        return out

    def swallow(self):
        """A small find that lies on the larger round surface beside it as well belongs to that one."""
        n = len(self.surfs)
        if not n:
            return
        count = np.bincount(self.region[self.region >= 0], minlength=n)
        a, b = self.region[self.la], self.region[self.lb]
        m = (a >= 0) & (b >= 0) & (a != b)
        near = {}
        for x, y in np.unique(np.sort(np.stack((a[m], b[m]), 1), axis=1), axis=0).tolist():
            near.setdefault(x, []).append(y)
            near.setdefault(y, []).append(x)
        for x in sorted(near, key=lambda x: (count[x], x)):
            if count[x] > 40 or x in self.parts:
                continue
            mem = np.nonzero(self.region == x)[0]
            for y in sorted(near[x], key=lambda y: (-count[y], y)):
                own = np.nonzero(self.region == y)[0]
                s = self.surfs[y]
                if len(own) < 2 * len(mem) or s.kind == "plane" or y in self.parts:
                    continue
                if self.fits(s, mem, 4 * float(self.sagitta(s, own).max()) + self.tol).all():
                    self.region[mem] = y
                    break

    def pairs_of_left(self):
        """Single triangles left beside each other outside free-form areas: one flat face when they nearly share a plane."""
        left = (self.region < 0) & ~self.thin
        m = left[self.la] & left[self.lb] & (self.lang < 0.06) & (self.farea[self.free()].sum() < 0.6 * self.farea.sum())
        lab = groups_of(self.nf, self.la[m], self.lb[m])
        # those with found faces around most of them, or made of long triangles: in the middle of a sculpted area they mean nothing
        f, g, l = self.ends
        edge = left[f] & (~left[g] | (lab[f] != lab[g]))
        rim = np.bincount(lab[f[edge]], l[edge], self.nf)
        edge &= left[g]
        rough = np.bincount(lab[f[edge]], l[edge], self.nf)
        for g in np.unique(lab[self.la[m]]).tolist():       # a flat face whose corners were rounded off a little too far
            mem = np.nonzero(left & (lab == g))[0]
            if rough[g] > 0.5 * rim[g] and np.median(self.reach[mem] / np.maximum(self.width[mem], 1e-9)) < 4:
                continue
            P, w = self.points(mem), self.farea[mem]
            s = Surf("plane", P.mean(0), (self.fn[mem] * w[:, None]).sum(0)).refine(P)
            if np.abs(s.dist(P)).max() <= 2 * self.tol and np.abs(self.fn[mem] @ s.a).min() > 0.99:
                if s.a @ self.fn[mem[0]] < 0:
                    s.a = -s.a
                self.accept(s, mem)
        left &= (self.region < 0) & (self.ntri == 1) & ~self.free()
        for f in np.nonzero(left)[0][np.argsort(-self.farea[left], kind="stable")].tolist():
            if left[f] and left[self.nb[f]].any():
                g = self.grow(Surf("plane", self.fc[f], self.fn[f]), np.array([f]), left & (self.region < 0))
                if g and len(g[1]) > 1:
                    if g[0].a @ self.fn[f] < 0:
                        g[0].a = -g[0].a
                    self.accept(*g)
                    left[g[1]] = False

    def rough_flats(self):
        """Flat areas of a rough mesh: triangles that turn a little but stay within the tolerance of one plane."""
        fails = 0
        for f in np.argsort(-self.farea, kind="stable").tolist():
            if self.region[f] >= 0 or self.thin[f]:
                continue
            g = self.grow(Surf("plane", self.fc[f], self.fn[f]), np.array([f]))
            if g and len(g[1]) > 1:
                P = self.points(g[1])
                w, v = np.linalg.eigh(np.cov(P.T))
                if np.ptp(P @ v[:, 1]) > 12 * self.tol:
                    if g[0].a @ self.fn[f] < 0:
                        g[0].a = -g[0].a
                    self.accept(*g)
                    continue
            fails += 1
            if fails > 400:
                break

    def spheres(self):
        """A corner of the mesh with the corners around it, all at one distance from a centre."""
        net = self.net
        reg = self.region[self.fid]
        e = np.concatenate((net.org, net.dst)), np.concatenate((net.dst, net.org))
        free = np.zeros(len(net.P), bool)
        free[net.T[reg < 0].ravel()] = True
        busy = np.zeros(len(net.P), bool)
        busy[net.T[reg >= 0].ravel()] = True
        # corners inside a smooth area only
        sharp = np.ones(len(net.org), bool)
        a, b = self.fid[net.pairs[:, 0] // 3], self.fid[net.pairs[:, 1] // 3]
        sm = (self.fn[a] * self.fn[b]).sum(1) > SMOOTH
        sharp[net.pairs[sm].ravel()] = False
        rim = np.zeros(len(net.P), bool)
        rim[net.org[sharp]] = rim[net.dst[sharp]] = True
        free &= ~busy & ~rim
        m = free[e[0]]
        if not m.any():
            return
        key = np.unique(e[0][m] * len(net.P) + e[1][m])
        i, j = key // len(net.P), key % len(net.P)
        ids, i = np.unique(i, return_inverse=True)
        k = len(ids)
        q = net.P[j] - net.P[ids[i]]              # the corner itself is the origin: |c|^2 = r^2, so 2 q.c = |q|^2
        w = np.maximum(np.sqrt(np.bincount(i, (q ** 2).sum(1), k) / np.bincount(i, minlength=k)), 1e-12)
        q = q / w[i][:, None]
        M, rhs = np.zeros((k, 3, 3)), np.zeros((k, 3))
        sq = (q ** 2).sum(1)
        for x in range(3):
            rhs[:, x] = np.bincount(i, q[:, x] * sq, k)
            for y in range(3):
                M[:, x, y] = np.bincount(i, 2 * q[:, x] * q[:, y], k)
        det = np.linalg.det(M)
        ok = np.abs(det) > 1e-12
        cen = np.zeros((k, 3))
        cen[ok] = np.linalg.solve(M[ok], rhs[ok][:, :, None])[:, :, 0]
        r = np.linalg.norm(cen, axis=1)
        err = np.zeros(k)
        np.maximum.at(err, i, np.abs(np.linalg.norm(q - cen[i], axis=1) - r[i]) * w[i])
        num = np.bincount(i, minlength=k)
        good = np.nonzero(ok & (num >= 5) & (err <= 2 * self.tight) & (r * w < 5 * self.size))[0]
        around = Rows(len(net.P), net.T.ravel(), np.repeat(self.fid, 3))
        fails = 0
        for j in good:
            seed = np.unique(around[ids[j]])
            if (self.region[seed] >= 0).any():
                continue
            g = self.grow(Surf("sphere", net.P[ids[j]] + cen[j] * w[j], r=r[j] * w[j]), seed)
            if g and self.holds(*g) and len(g[1]) >= 6:
                self.accept(*g)
            else:
                fails += 1
                if fails > 400:
                    break

    def patches(self):
        """No exact test finds a torus, or a cylinder whose strips are cut up, from two or three triangles: fit them to
        patches of what is left."""
        tried = self.region >= 0
        cnt = np.diff(self.nb.start)
        order = np.nonzero(~tried & (cnt >= 2))[0]
        order = order[np.random.RandomState(1).permutation(len(order))]       # spread out, the same every time
        fails = 0
        for f in order:
            if tried[f] or self.region[f] >= 0:
                continue
            seen = np.array([f])
            for _ in range(3):
                q = distinct(np.concatenate((seen, self.nb.take(seen)[0])))
                seen = q[(self.region[q] < 0) & ~self.thin[q] & (self.farea[q] < 30 * self.farea[f])]
                if len(seen) > 40:
                    break
            tried[f] = True
            if len(seen) < 6:
                continue
            self.tick()
            g = self.patch(seen)
            if g:
                self.accept(*g)
                # any smooth area looks like a torus from close by: only a find that goes on well past the patch counts
                fails = max(0, fails - 6) if len(g[1]) > 3 * len(seen) else fails + 1
                if fails > 80:
                    break
            else:
                tried[seen] = True
                fails += 1
                if fails > 80:
                    break

    def patch(self, seed):
        """rounded(), letting go of the facets that fit worst (a patch can reach over the border of its surface)."""
        for _ in range(2):
            r = self.rounded(seed, True, True)
            if r:
                return self.better(*r)
            P = self.points(seed)
            s = min([cylinder_fit(P, self.fn[seed])] + torus_fit(P, self.fc[seed], self.fn[seed]), key=lambda s: float(np.abs(s.dist(P)).max()))
            v, first, _ = self.verts.take(seed)
            d = np.maximum.reduceat(np.abs(s.dist(self.net.P[v])), first)
            seed = seed[d <= np.sort(d)[int(len(d) * 0.65)]]
            if len(seed) < 6:
                return None
        return None


# ------------------------------------------------------------------------------------------------ tidy numbers
def nice(x, room):
    """x rounded to a round number when one is within room."""
    for q in (1.0, 0.5, 0.1, 0.05, 0.01, 0.005, 0.001):
        y = round(x / q) * q
        if abs(y - x) <= room and room < q / 4:
            return y
    return x


def tidy(surfs, spans, sizes, room):
    """Pull directions, axes and radii that agree within the mesh's precision onto each other: parallel and square
    faces become exactly so, holes exactly round their screw's axis. spans: size of each region; sizes: its area."""
    dirs = [np.eye(3)[i] for i in range(3)]
    for i in sorted(range(len(surfs)), key=lambda i: -sizes[i]):
        s = surfs[i]
        if s.a is None:
            continue
        lim = room / max(spans[i], 1e-9)
        D = np.array(dirs)
        c = D @ s.a
        off = np.linalg.norm(s.a - np.sign(c)[:, None] * D, axis=1)
        j = int(np.argmin(off))
        if off[j] <= lim:
            s.a = D[j] * np.sign(c[j])
        elif len(dirs) < 400:
            for d in dirs[:3]:         # square to a main direction at least
                x = float(s.a @ d)
                if 0 < abs(x) <= lim:
                    s.a = unit(s.a - x * d)
            dirs.append(s.a)
    axes = []
    for i in sorted(range(len(surfs)), key=lambda i: -sizes[i]):
        s = surfs[i]
        if s.kind in ("plane", "pipe"):
            continue
        s.r = nice(s.r, room) if s.kind != "cone" else s.r
        if s.kind == "torus":
            s.R = nice(s.R, room)
        if s.a is None:
            s.c = np.array([nice(x, room) for x in s.c])
            continue
        for c, a in axes:
            if abs(abs(a @ s.a) - 1) < 1e-12:
                d = c - s.c
                d = d - (d @ s.a) * s.a
                if np.linalg.norm(d) <= room:
                    s.c = s.c + d
                    break
        else:
            q = np.array([nice(x, room) for x in s.c]) - s.c
            q = q - (q @ s.a) * s.a
            if np.linalg.norm(q) <= room:
                s.c = s.c + q
            if len(axes) < 400:
                axes.append((s.c, s.a))


# ------------------------------------------------------------------------------------------------ faces with shared edges
class Step:
    """Writes the faces as STEP text: every corner and edge once, used by the faces on both sides."""

    def __init__(self, tol):
        self.lines = []
        self.verts, self.spots = {}, {}
        self.dirs = {}
        self.tol = tol

    def add(self, s):
        self.lines.append(s)
        return len(self.lines)

    def point(self, p):
        return self.add("CARTESIAN_POINT('',(%.12G,%.12G,%.12G))" % tuple(p))

    def dir(self, d):
        t = tuple(round(float(x), 15) + 0.0 for x in d)
        if t not in self.dirs:
            self.dirs[t] = self.add("DIRECTION('',(%.15G,%.15G,%.15G))" % t)
        return self.dirs[t]

    def vertex(self, key, p):
        if key not in self.verts:
            self.spots[key] = self.point(p)
            self.verts[key] = self.add("VERTEX_POINT('',#%d)" % self.spots[key])
        return self.verts[key]

    def axes(self, c, a, x=None):
        if x is None:
            x = np.eye(3)[int(np.argmin(np.abs(a)))]
        x = unit(x - (x @ a) * a)
        return self.add("AXIS2_PLACEMENT_3D('',#%d,#%d,#%d)" % (self.point(c), self.dir(a), self.dir(x)))

    def edge(self, k1, p1, k2, p2, curve):
        kind = curve[0]
        v1, v2 = self.vertex(k1, p1), self.vertex(k2, p2)
        if kind == "line":
            L = float(np.linalg.norm(p2 - p1))
            v = self.add("VECTOR('',#%d,1.)" % self.dir((p2 - p1) / L))
            g = self.add("LINE('',#%d,#%d)" % (self.spots[k1], v))
        elif kind == "circle":
            _, c, a, r = curve
            g = self.add("CIRCLE('',#%d,%.12G)" % (self.axes(c, a, p1 - c), r))
        else:
            _, poles, knots, mults, deg = curve
            ps = ",".join("#%d" % self.point(p) for p in poles)
            g = self.add("B_SPLINE_CURVE_WITH_KNOTS('',%d,(%s),.UNSPECIFIED.,.F.,.F.,(%s),(%s),.UNSPECIFIED.)"
                         % (deg, ps, ",".join("%d" % m for m in mults), ",".join("%.12G" % k for k in knots)))
        return self.add("EDGE_CURVE('',#%d,#%d,#%d,.T.)" % (v1, v2, g))

    def surface(self, s, P=None):
        if s.kind == "pipe":
            b = s.patch(P)
            rows = ",".join("(%s)" % ",".join("#%d" % self.point(tuple(p)) for p in row) for row in b.getPoles())
            num = lambda v, f: ",".join(f % x for x in v)
            return self.add("B_SPLINE_SURFACE_WITH_KNOTS('',%d,%d,(%s),.UNSPECIFIED.,.F.,.F.,.F.,(%s),(%s),(%s),(%s),.UNSPECIFIED.)"
                            % (b.UDegree, b.VDegree, rows, num(b.getUMultiplicities(), "%d"), num(b.getVMultiplicities(), "%d"),
                               num(b.getUKnots(), "%.12G"), num(b.getVKnots(), "%.12G")))
        if s.kind == "plane":
            return self.add("PLANE('',#%d)" % self.axes(s.c, s.a))
        # the kernel cuts round surfaces open along a seam, and often stumbles where a border crosses it: turn the seam
        # (and a sphere's poles) to where the face is not
        a, x = s.a, None
        if s.kind == "sphere":
            a = np.array([0, 0, 1.0])
            if P is not None and len(P):
                m = unit(P - s.c).mean(0)
                if np.linalg.norm(m) > 0.1:
                    m = unit(m)
                    e = np.eye(3)[int(np.argmin(np.abs(m)))]
                    a, x = unit(e - (e @ m) * m), -m
        elif P is not None and len(P):
            e = np.eye(3)[int(np.argmin(np.abs(a)))]
            e = unit(e - (e @ a) * a)
            f = cross(a, e)
            o = np.sort(np.arctan2((P - s.c) @ f, (P - s.c) @ e))
            gap = np.append(o[1:] - o[:-1], o[0] + 2 * math.pi - o[-1])
            j = int(np.argmax(gap))
            if gap[j] > 0.3:
                u = o[j] + gap[j] / 2
                x = math.cos(u) * e + math.sin(u) * f
        if s.kind == "cyl":
            return self.add("CYLINDRICAL_SURFACE('',#%d,%.12G)" % (self.axes(s.c, a, x), s.r))
        if s.kind == "sphere":
            return self.add("SPHERICAL_SURFACE('',#%d,%.12G)" % (self.axes(s.c, a, x), s.r))
        if s.kind == "torus":
            if s.R < s.r:
                return self.add("DEGENERATE_TOROIDAL_SURFACE('',#%d,%.12G,%.12G,.T.)" % (self.axes(s.c, a, x), s.R, s.r))
            return self.add("TOROIDAL_SURFACE('',#%d,%.12G,%.12G)" % (self.axes(s.c, a, x), s.R, s.r))
        return self.add("CONICAL_SURFACE('',#%d,%.12G,%.12G)" % (self.axes(s.c, a if s.k > 0 else -a, x), s.r, math.atan(abs(s.k))))

    def text(self, shells, closed):
        ctx = self.add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
        ang = self.add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
        sr = self.add("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
        unc = self.add("UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(%.3E),#%d,'distance_accuracy_value','')" % (self.tol, ctx))
        g = self.add("(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#%d))"
                     "GLOBAL_UNIT_ASSIGNED_CONTEXT((#%d,#%d,#%d))REPRESENTATION_CONTEXT('',''))" % (unc, ctx, ang, sr))
        items = []
        lists = ["(%s)" % ",".join("#%d" % f for f in fs) for fs in shells]
        if closed:
            sh = [self.add("CLOSED_SHELL('',%s)" % x) for x in lists]
            if len(sh) == 1:
                items.append(self.add("MANIFOLD_SOLID_BREP('',#%d)" % sh[0]))
            else:
                voids = [self.add("ORIENTED_CLOSED_SHELL('',*,#%d,.T.)" % x) for x in sh[1:]]
                items.append(self.add("BREP_WITH_VOIDS('',#%d,(%s))" % (sh[0], ",".join("#%d" % v for v in voids))))
        else:
            sh = [self.add("OPEN_SHELL('',%s)" % x) for x in lists]
            items.append(self.add("SHELL_BASED_SURFACE_MODEL('',(%s))" % ",".join("#%d" % x for x in sh)))
        kind = "ADVANCED_BREP_SHAPE_REPRESENTATION" if closed else "MANIFOLD_SURFACE_SHAPE_REPRESENTATION"
        rep = self.add("%s('',(%s),#%d)" % (kind, ",".join("#%d" % i for i in items), g))
        app = self.add("APPLICATION_CONTEXT('automotive design')")
        pc = self.add("PRODUCT_CONTEXT('',#%d,'mechanical')" % app)
        pr = self.add("PRODUCT('mesh','mesh','',(#%d))" % pc)
        fo = self.add("PRODUCT_DEFINITION_FORMATION('','',#%d)" % pr)
        dc = self.add("PRODUCT_DEFINITION_CONTEXT('part definition',#%d,'design')" % app)
        pd = self.add("PRODUCT_DEFINITION('design','',#%d,#%d)" % (fo, dc))
        ps = self.add("PRODUCT_DEFINITION_SHAPE('','',#%d)" % pd)
        self.add("SHAPE_DEFINITION_REPRESENTATION(#%d,#%d)" % (ps, rep))
        return ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
                "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
                + "".join("#%d=%s;\n" % (i + 1, s) for i, s in enumerate(self.lines)) + "ENDSEC;\nEND-ISO-10303-21;\n")


def settle(P, vids, lists, surfs):
    """Move each corner onto all the surfaces that meet there, by the shortest way."""
    P = P.copy()
    by = {}
    for v, l in zip(vids, lists):
        if l:
            by.setdefault(len(l), []).append((v, l))
    for n, items in by.items():
        ids = np.array([v for v, _ in items])
        L = np.array([l for _, l in items])
        X = P[ids]
        for _ in range(6):
            D, G = np.zeros((len(ids), n)), np.zeros((len(ids), n, 3))
            for c in range(n):
                o = np.argsort(L[:, c], kind="stable")
                col = L[o, c]
                cut = np.nonzero(np.diff(col))[0] + 1
                for part in np.split(o, cut):
                    s = surfs[L[part[0], c]]
                    D[part, c], G[part, c] = s.dist(X[part]), s.normal(X[part])
            step = (np.linalg.pinv(G, rcond=0.02) @ D[:, :, None])[:, :, 0]
            X = X - step
            if np.abs(step).max() < 1e-11:
                break
        P[ids] = X
    return P


def on_both(X, ss, steps=8):
    """Points moved onto one or two surfaces."""
    for _ in range(steps):
        D = np.stack([s.dist(X) for s in ss], 1)
        G = np.stack([s.normal(X) for s in ss], 1)
        st = (np.linalg.pinv(G, rcond=0.02) @ D[:, :, None])[:, :, 0]
        X = X - st
        if np.abs(st).max() < 1e-11:
            break
    return X


def off_by(X, ss):
    return max((float(np.abs(s.dist(X)).max()) for s in ss), default=0.0)


def curve_for(X, ss, closed, tol):
    """The curve through the points X along the border of the surfaces ss: a line, circle, or spline; None = keep the
    straight pieces."""
    mids = (X[1:] + X[:-1]) / 2
    if not closed:
        d = X[-1] - X[0]
        L = float(np.linalg.norm(d))
        if L < 1e-9:
            return None
        u = d / L
        dev = np.linalg.norm((X - X[0]) - ((X - X[0]) @ u)[:, None] * u, axis=1).max()
        if dev <= tol and off_by(mids, ss) <= tol:
            return ("line",)
    tries = []
    for s in ss:       # round about the axis of one of the surfaces
        if s.kind in ("cyl", "cone", "torus"):
            z, rho, _ = s._polar(X)
            if np.ptp(z) <= tol and np.ptp(rho) <= tol and rho.mean() > 10 * tol:
                tries.append((s.c + s.a * z.mean(), s.a, float(rho.mean())))
    if len(X) >= 3 + (1 if closed else 0):
        m = X.mean(0)
        w, v = np.linalg.eigh((X - m).T @ (X - m))
        a, x, y = v[:, 0], v[:, 1], v[:, 2]
        p = np.stack(((X - m) @ x, (X - m) @ y), 1)
        A = np.concatenate((2 * p, np.ones((len(p), 1))), 1)
        q = np.linalg.lstsq(A, (p ** 2).sum(1), rcond=1e-12)[0]
        r = math.sqrt(max(q[2] + q[0] ** 2 + q[1] ** 2, 0))
        tries.append((m + x * q[0] + y * q[1], a, r))
    for c, a, r in tries:
        if not math.isfinite(r) or r <= 10 * tol:
            continue
        d = X - c
        if np.abs(d @ a).max() > tol or np.abs(np.linalg.norm(d, axis=1) - r).max() > tol:
            continue
        turn = np.arctan2((cross(d[:-1], d[1:]) @ a), (d[:-1] * d[1:]).sum(1))
        if turn.sum() < 0:
            a, turn = -a, -turn
        if (turn < -1e-6).any() or turn.max() > 2.2:
            continue
        half = np.cumsum(turn) - turn / 2
        x = unit(d[0] - (d[0] @ a) * a)
        S = c + r * (np.cos(half)[:, None] * x + np.sin(half)[:, None] * cross(a, x))
        if off_by(S, ss) <= 2 * tol:
            return ("circle", c, a, r)
    if len(ss) < 2 or len(X) < 2:
        return None
    Y = X
    for _ in range(4):
        # split until the pieces turn gently, each new point on both surfaces
        M = on_both((Y[1:] + Y[:-1]) / 2, ss)
        ln = np.linalg.norm(Y[1:] - Y[:-1], axis=1)
        if off_by(M, ss) > tol or (np.linalg.norm(M - (Y[1:] + Y[:-1]) / 2, axis=1) > 0.6 * ln).any():
            return None
        Z = np.empty((len(Y) + len(M), 3))
        Z[::2], Z[1::2] = Y, M
        Y = Z
        d = unit(Y[1:] - Y[:-1])
        if len(Y) > 400 or (d[1:] * d[:-1]).sum(1).min() > math.cos(math.radians(6)):
            break
    d = unit(Y[1:] - Y[:-1])
    if (d[1:] * d[:-1]).sum(1).min() < 0.8:
        return None
    import FreeCAD
    import Part
    b = Part.BSplineCurve()
    pts = [FreeCAD.Vector(*p) for p in Y]
    if closed:
        b.interpolate(Points=pts[:-1], PeriodicFlag=True)
        b.setNotPeriodic()
    else:
        b.interpolate(Points=pts)
    par = np.linspace(b.FirstParameter, b.LastParameter, 3 * len(Y) + 1)
    S = np.array([tuple(b.value(t)) for t in par])
    if off_by(S, ss) > 2 * tol:
        return None
    return ("spline", np.array([tuple(p) for p in b.getPoles()]), b.getKnots(), b.getMultiplicities(), b.Degree)


class Body:
    """The found regions of one piece, ready to be written."""

    def __init__(self, net, find, room, drop=(), leave=()):
        self.net = net
        reg = find.region.copy()
        for r in drop:
            reg[reg == r] = -1
        keep = reg < 0
        keep &= find.free() | (find.ntri == 1) | np.isin(find.region, list(drop))
        # a lone triangle between found faces is a face of its own, not part of a free-form area. So is one much larger
        # than the triangles of such an area around it: a flat wall with a fillet beside it
        a, b = np.concatenate((find.la, find.lb)), np.concatenate((find.lb, find.la))
        m = keep[b]
        near = np.bincount(a[m], minlength=find.nf)
        around = np.exp(np.bincount(a[m], np.log(find.farea[b[m]] + 1e-12), find.nf) / np.maximum(near, 1))
        keep &= (near > 0) & ((find.farea < 20 * around) | (find.region >= 0))
        left = np.fromiter(leave, int, len(leave))
        keep[left[reg[left] < 0]] = True
        loose = reg < 0
        nr = len(find.surfs)
        reg[loose] = nr + np.arange(int(loose.sum()))
        used, reg = np.unique(reg, return_inverse=True)
        self.reg = reg[find.fid]          # triangle -> region
        self.keep = np.zeros(len(used), bool)      # regions that stay as triangles
        self.keep[reg[keep]] = True
        self.source = used                 # region -> index in find.surfs (or beyond: a flat facet)
        k = len(used)
        corners = np.unique(self.reg.repeat(3) * len(net.P) + net.T.ravel())
        self.ncorner = np.bincount(corners // len(net.P), minlength=k)
        facet = np.full(k, -1)
        facet[reg] = np.arange(len(reg))
        self.facet = facet                 # region -> its facet, for a flat one
        area = np.bincount(self.reg, net.area, k)
        self.surfs, spans = [], []
        kept = self.keep.tolist()
        rows = Rows(k, corners // len(net.P), corners % len(net.P))
        for i, u in enumerate(used.tolist()):
            if kept[i] and self.ncorner[i] == 3:
                spans.append(0.0)
                self.surfs.append(Surf("plane", find.fc[facet[i]], find.fn[facet[i]]))
                continue
            if u >= nr and facet[i] in find.planed:      # worked out in an earlier try
                s, span = find.planed[facet[i]]
                spans.append(span)
                self.surfs.append(s.copy())
                continue
            Q = net.P[rows[i]]
            spans.append(spread_of(Q))
            if u < nr:
                self.surfs.append(find.surfs[u].copy())
            else:
                s = Surf("plane", find.fc[facet[i]], find.fn[facet[i]])
                if len(Q) > 3:
                    s = s.refine(Q, 2)
                    if s.a @ find.fn[facet[i]] < 0:
                        s.a = -s.a
                find.planed[facet[i]] = s.copy(), spans[-1]
                self.surfs.append(s)
        strong = [i for i in range(k) if self.ncorner[i] > 3 and not self.keep[i]]
        tidy([self.surfs[i] for i in strong], [spans[i] for i in strong], [area[i] for i in strong], room)
        for i in strong:
            s = self.surfs[i]
            if s.kind == "plane":
                Q = net.P[rows[i]]
                m = float(((Q - s.c) @ s.a).mean())
                s.c = s.c + s.a * m
                if np.abs(s.a).max() == 1.0:
                    j = int(np.argmax(np.abs(s.a)))
                    s.c[j] = nice(s.c[j], room)
        self.k, self.area, self.rows = k, area, rows

    def names(self):
        """A name for each found region that stays the same from one try to the next while the region and the ones
        around it do."""
        net, reg = self.net, self.reg
        n = len(reg)
        low = np.full(self.k, n)
        np.minimum.at(low, reg, np.arange(n))
        own = (low * 2 + self.keep) * (n + 1) + np.bincount(reg, minlength=self.k)
        h = np.nonzero(net.twin >= 0)[0]
        a, b = reg[h // 3], reg[net.twin[h] // 3]
        m = a != b
        pair = np.unique(a[m] * self.k + b[m])
        near = Rows(self.k, pair // self.k, own[pair % self.k])
        return {r: (int(own[r]), np.sort(near[r]).tobytes()) for r in np.nonzero(~self.keep)[0].tolist()}

    def write(self, tol, shell_of, only=None):
        """The STEP text of the found faces, and their numbers by shell. only: just these regions."""
        net, reg = self.net, self.reg
        tri = np.arange(3 * len(net.T)) // 3
        tw = net.twin
        other = np.where(tw >= 0, reg[tri[tw]], -1)
        border = other != reg[tri]
        B = np.nonzero(border)[0]
        # corners: where other than two border edges meet
        once = B[(tw[B] < 0) | (B < tw[B])]
        deg = np.bincount(net.org[once], minlength=len(net.P)) + np.bincount(net.dst[once], minlength=len(net.P))
        corner = (deg != 2) & (deg > 0)
        key = np.unique(np.concatenate((net.org[B], net.dst[B])) * self.k + np.concatenate((reg[tri[B]], reg[tri[B]])))
        inc = Rows(len(net.P), key // self.k, key % self.k)
        loose = np.zeros(len(net.P), bool)
        e = B[self.keep[reg[tri[B]]]]
        loose[net.org[e]] = loose[net.dst[e]] = True
        corner |= loose                 # borders of kept triangles stay as they are, piece by piece
        vids = np.nonzero(deg > 0)[0]
        strong = (self.ncorner > 3) & ~self.keep
        if only is not None:
            mine = np.zeros(len(net.P), bool)
            for r in only:
                mine[self.rows[r]] = True
            vids = vids[mine[vids]]
        P = settle(net.P, vids, [[int(r) for r in inc[v] if strong[r]] for v in vids], self.surfs)
        self.P = P
        for i in np.nonzero(~strong & ~self.keep)[0]:
            q = self.rows[i]
            if len(q) == 3:
                n = cross(P[q[1]] - P[q[0]], P[q[2]] - P[q[0]])
                if np.linalg.norm(n) < 1e-14:
                    raise MeshProblem("a triangle has no area")
                n = unit(n)
                self.surfs[i] = Surf("plane", P[q].mean(0), n if n @ self.surfs[i].normal(P[q].mean(0)[None])[0] > 0 else -n)
        wanted = ~self.keep
        if only is not None:
            wanted = np.zeros(self.k, bool)
            wanted[only] = True
        B = B[wanted[reg[tri[B]]]]
        nxt = {}
        org, dst = net.org, net.dst
        twl, bl = tw.tolist(), border.tolist()
        for h in B.tolist():       # the border edge of the same region that follows h: turn around h's end
            g = h - 2 if h % 3 == 2 else h + 1
            while not bl[g]:
                g = twl[g]
                g = g - 2 if g % 3 == 2 else g + 1
            nxt[h] = g
        step = Step(1e-6 * max(1.0, float(np.ptp(net.P, axis=0).max()) / 100))
        done, faces = set(), {}
        way = {}                   # half edge -> (chain, position)

        def chain(start):
            hs = [start]
            g = nxt[start]
            while not corner[org[g]] and g != start:
                hs.append(g)
                g = nxt[g]
            return hs

        def make(hs):
            closed = org[hs[0]] == dst[hs[-1]]
            vs = [int(org[h]) for h in hs] + [int(dst[hs[-1]])]
            X = P[vs]
            ra = int(reg[hs[0] // 3])
            rb = int(other[hs[0]])
            ss = [self.surfs[ra]] + ([self.surfs[rb]] if rb >= 0 else [])
            c = None
            if len(hs) == 1 and (not strong[ra] or (rb >= 0 and not strong[rb]) or all(s.kind == "plane" for s in ss)):
                c = ("line",)          # the straight side of a triangle that stays
            elif not (closed and len(hs) < 3):
                c = curve_for(X, ss, closed, tol)
            if c:
                return [step.edge(vs[0], X[0], vs[-1], X[-1], c)]
            return [step.edge(vs[i], X[i], vs[i + 1], X[i + 1], ("line",)) for i in range(len(hs))]

        for h0 in B.tolist():
            if h0 in done:
                continue
            # walk to a corner first, so that chains start there
            h = h0
            if not corner[org[h]]:
                g = nxt[h]
                while g != h0 and not corner[org[g]]:
                    g = nxt[g]
                h = g if corner[org[g]] else min(self.around(nxt, h0))
            loop, g = [], h
            while True:
                hs = chain(g)
                done.update(hs)
                t = twl[hs[-1]]
                if t >= 0 and t in way:
                    ids = [(e, not s) for e, s in reversed(way[t])]
                elif t >= 0 and not corner[org[hs[0]]]:      # a closed ring seen from the other side, begun elsewhere
                    hit = next((twl[x] for x in hs if twl[x] in way), None)
                    if hit is None:
                        ids = [(e, True) for e in make(hs)]
                        way[hs[0]] = ids
                    else:
                        ids = [(e, not s) for e, s in reversed(way[hit])]
                else:
                    ids = [(e, True) for e in make(hs)]
                    way[hs[0]] = ids
                loop += ids
                g = nxt[hs[-1]]
                if g == h:
                    break
            r = int(reg[h // 3])
            es = ",".join("#%d" % step.add("ORIENTED_EDGE('',*,*,#%d,.%s.)" % (e, "T" if s else "F")) for e, s in loop)
            faces.setdefault(r, []).append(step.add("EDGE_LOOP('',(%s))" % es))
        shells, self.written = {}, {}
        for r in watched("faces", np.nonzero(wanted)[0].tolist()):
            s = self.surfs[r]
            loops = faces.get(r)
            if not loops:        # a whole sphere or torus has no border
                pole = s.c + np.array([0, 0, s.r]) if s.kind == "sphere" else None
                if pole is None:
                    raise MeshProblem("a closed ring without borders")
                loops = [step.add("VERTEX_LOOP('',#%d)" % step.vertex(("pole", r), pole))]
            t0 = self.first[r]
            c = net.P[net.T[t0]].mean(1)
            same = float(((s.normal(c) * net.N[t0]).sum(1) * net.area[t0]).sum()) > 0
            bs = [step.add("%s('',#%d,.T.)" % ("FACE_OUTER_BOUND" if len(loops) == 1 else "FACE_BOUND", l)) for l in loops]
            f = step.add("ADVANCED_FACE('r%d',(%s),#%d,.%s.)" % (r, ",".join("#%d" % b for b in bs), step.surface(s, P[self.rows[r]]), "T" if same else "F"))
            shells.setdefault(int(shell_of[t0[0]]), []).append(f)
            self.written.setdefault(int(shell_of[t0[0]]), []).append(r)
        return step, shells

    @staticmethod
    def around(nxt, h):
        out, g = [h], nxt[h]
        while g != h:
            out.append(g)
            g = nxt[g]
        return out

    @property
    def first(self):
        if not hasattr(self, "_first"):
            self._first = Rows(self.k, self.reg, np.arange(len(self.reg)))
        return self._first


def read_shape(text):
    import Part
    s = Part.Shape()
    s.importBrepFromString(text)
    return s


def cut_short(e):
    """The kernel's repairs while reading sometimes cut a good edge short and let a corner cover the rest."""
    vs = e.Vertexes
    return len(vs) == 2 and max(vs[0].Tolerance, vs[1].Tolerance) > 0.1 and e.Length < 0.9 * vs[0].Point.distanceToPoint(vs[1].Point)


def read_step(text):
    """The shape in a STEP text. The same text comes out with an edge cut short now and then (the kernel goes by memory
    addresses), and right the next time: so look, and read again."""
    for _ in range(5):
        shape = read_step_once(text)
        if not any(cut_short(e) for e in shape.Edges):
            break
    return shape


def read_step_once(text):
    import Part
    fd, path = tempfile.mkstemp(suffix=".step", prefix="groma_mesh_")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        s = Part.Shape()
        s.read(path)
        return s
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ------------------------------------------------------------------------------------------------ triangles
_FLAGS = re.compile(r"^[01]{7}$")


class Old:
    """The faces the kernel made from the STEP text, taken apart so that triangles can be added to the same edges."""

    def __init__(self, shape):
        text = shape.exportBrepToString()
        i = text.index("\nTShapes ")
        head, rest = text[:i], text[i + 1:]
        if not re.search(r"^Locations 0\s*$", head, re.M):
            raise MeshProblem("placed faces")
        k = head.index("\nSurfaces ")
        c = re.search(r"\nCurves (\d+)[^\n]*\n", head)
        p = head.index("\nPolygon3D ")
        self.lead, self.curves, self.ncurve = head[:c.start()], head[c.end():p + 1], int(c.group(1))
        self.poly = head[p + 1:k]
        m = re.match(r"\nSurfaces (\d+)[^\n]*\n", head[k:])
        t = head.index("\nTriangulations ")
        self.surfs, self.nsurf, self.tris = head[k + m.end():t + 1], int(m.group(1)), head[t + 1:]
        lines = rest.split("\n")
        self.n = int(lines[0].split()[1])
        self.out = []              # (is a list of references, text)
        self.faces = []
        self.edge = {}             # (corner, corner) -> edge number (from 0), by position
        self.vert = {}
        self.pts, self.refs, self.code = {}, {}, {}
        codes, skip, edges = [], 0, {}
        for ln in self.surfs.split("\n"):
            w = ln.split()
            if skip > 0:
                skip -= len(w)
            elif w and w[0] != "10":     # (10: a part of the surface on the next line)
                codes.append(w[0])
                if w[0] == "3":
                    skip = 1             # the cone's angle has a line of its own
                if w[0] == "9":      # a spline goes on over many lines: its poles, then its knots
                    n = [int(x) for x in w[1:11]]
                    skip = n[6] * n[7] * (4 if n[0] or n[1] else 3) + 2 * (n[8] + n[9]) - (len(w) - 11)
        pts, kind, idx, body, refs = self.pts, None, -1, [], None
        for ln in lines[1:]:
            if idx == self.n - 1 and refs is None and kind is None:
                break
            if kind is None:
                if not ln.strip():
                    self.out.append((False, ln))
                    continue
                kind, idx, body = ln.strip()[:2], idx + 1, []
                self.out.append((False, ln))
            elif refs is None:
                self.out.append((False, ln))
                body.append(ln)
                if _FLAGS.match(ln.strip()):
                    refs = []
            else:
                self.out.append((True, ln))
                refs += ln.split()
                if refs and refs[-1] == "*":
                    ids = [(x[0], self.n - int(x[1:])) for x in refs[:-1:2]]
                    if any(x != "0" for x in refs[1:-1:2]):
                        raise MeshProblem("placed faces")
                    self.refs[idx] = ids
                    if kind == "Fa" and len(codes) == self.nsurf:
                        self.code[idx] = codes[int(body[0].split()[2]) - 1]
                    if kind == "Ve":
                        pts[idx] = tuple(float(x) for x in body[1].split())
                        self.vert[self.at(pts[idx])] = idx
                    elif kind == "Ed" and len(ids) >= 2:
                        a = next((pts[j] for o, j in ids if o == "+" and j in pts), None)
                        b = next((pts[j] for o, j in ids if o == "-" and j in pts), None)
                        if a and b:
                            edges.setdefault((self.at(a), self.at(b)), []).append(idx)
                    elif kind == "Sh":
                        self.faces += ids
                    kind = refs = None
        # two edges can join the same corners: the one that has only one face yet is where a triangle goes
        uses = {}
        for _, f in self.faces:
            for _, w in self.refs[f]:
                for _, e in self.refs[w]:
                    uses[e] = uses.get(e, 0) + 1
        for (a, b), ids in edges.items():
            if (b, a) in self.edge:
                continue
            both = [(uses.get(e, 0) != 1, e, k) for k in ((a, b), (b, a)) for e in edges.get(k, ())]
            _, e, k = min(both, key=lambda x: (x[0], x[2] != (a, b), x[1]))
            self.edge[k] = e

    def corners(self, idx):
        """Positions of the corners of face number idx."""
        out = set()
        for _, w in self.refs[idx]:
            for _, e in self.refs[w]:
                out |= {self.at(self.pts[v]) for _, v in self.refs[e] if v in self.pts}
        return out

    @staticmethod
    def at(p):
        return tuple(round(x * 1e5) for x in p)


def with_triangles(old, P, polys, shell_of_old, closed):
    """Kernel shape of the faces in old (may be None) plus flat polygons. polys: (shell, [loops of corner numbers], c, n)."""
    base = old.n if old else 0
    curves, surfs, shapes = [], [], []
    vert, edge = {}, {}
    f12 = "%.12g %.12g %.12g"
    f15 = "%.15g %.15g %.15g"

    def corner(v):
        if v not in vert:
            p = tuple(P[v].tolist())
            j = old.vert.get(old.at(p)) if old else None
            if j is None:
                j = base + len(shapes)
                shapes.append(("Ve\n1e-07\n" + f12 % p + "\n0 0\n\n0101101\n", []))
            vert[v] = j
        return vert[v]

    def side(a, b):
        if (a, b) in edge:
            return "+", edge[a, b]
        if (b, a) in edge:
            return "-", edge[b, a]
        if old:
            pa, pb = old.at(P[a]), old.at(P[b])
            if (pa, pb) in old.edge:
                edge[a, b] = old.edge[pa, pb]
                return "+", edge[a, b]
            if (pb, pa) in old.edge:
                edge[b, a] = old.edge[pb, pa]
                return "-", edge[b, a]
        i, j = corner(a), corner(b)
        d = P[b] - P[a]
        L = math.sqrt(float(d @ d))
        curves.append("1 " + f12 % tuple(P[a].tolist()) + " " + f15 % tuple((d / L).tolist()) + " \n")
        edge[a, b] = base + len(shapes)
        shapes.append(("Ed\n 1e-07 1 1 0\n1  %d 0 0 %.12g\n0\n\n0101000\n" % ((old.ncurve if old else 0) + len(curves), L), [("+", i), ("-", j)]))
        return "+", edge[a, b]

    shells = {}
    if old:
        for f, sh in zip(old.faces, shell_of_old):
            shells.setdefault(sh, []).append(list(f))
    for sh, loops, c, n in watched("triangles", polys):
        wires = []
        for lp in loops:
            es = [side(lp[i], lp[(i + 1) % len(lp)]) for i in range(len(lp))]
            wires.append(("+", base + len(shapes)))
            shapes.append(("Wi\n\n0101100\n", es))
        x = P[loops[0][1]] - P[loops[0][0]]
        x = unit(x - (x @ n) * n)
        y = np.cross(n, x)
        surfs.append("1 " + f12 % tuple(c.tolist()) + " " + " ".join(f15 % tuple(v.tolist()) for v in (n, x, y)) + " \n")
        shells.setdefault(sh, []).append(["+", base + len(shapes)])
        shapes.append(("Fa\n0  1e-07 %d 0\n\n0101000\n" % ((old.nsurf if old else 0) + len(surfs)), wires))
    if old:
        clash = face_outward(old, shells, shapes, base)
        if clash and closed:
            raise Clash(clash)
    top = []
    for sh in sorted(shells):
        top.append(("+", base + len(shapes)))
        shapes.append(("Sh\n\n0101%d00\n" % (1 if closed else 0), shells[sh]))
    shapes.append(("So\n\n0100000\n" if closed else "Co\n\n1100000\n", top))
    total = base + len(shapes)
    refs = lambda ids: "".join("%s%d 0 " % (o, total - j) for o, j in ids) + "*\n"
    lead = old.lead if old else "\nCASCADE Topology V1, (c) Matra-Datavision\nLocations 0\nCurve2ds 0"
    out = [lead, "\nCurves %d\n" % ((old.ncurve if old else 0) + len(curves)), old.curves if old else "", "".join(curves),
           old.poly if old else "Polygon3D 0\nPolygonOnTriangulations 0", "\nSurfaces %d\n" % ((old.nsurf if old else 0) + len(surfs)),
           old.surfs if old else "", "".join(surfs), old.tris if old else "Triangulations 0\n", "\nTShapes %d\n" % total]
    if old:
        add = len(shapes)
        fix = lambda m: "%s%d" % (m.group(1), int(m.group(2)) + add)
        out.append("\n".join(re.sub(r"([+-])(\d+)", fix, ln) if ref else ln for ref, ln in old.out).rstrip("\n") + "\n")
    out += [t + refs(ids) for t, ids in shapes]
    out.append("\n+1 0 ")
    return read_shape("".join(out))


KIND = {"Plane": "plane", "Cylinder": "cyl", "Cone": "cone", "Sphere": "sphere", "Toroid": "torus", "BSplineSurface": "pipe"}


def regions_of(shape, body):
    """The region each face of shape was written for, None where that can't be told: the one with most of its corners."""
    at = {}
    for k in body.written:
        for r in body.written[k]:
            for v in body.rows[r].tolist():
                at.setdefault(Old.at(body.P[v].tolist()), []).append(r)
    out = []
    for f in shape.Faces:
        k = KIND.get(f.Surface.TypeId[10:])
        hits = {}
        for c in {Old.at(v.Point) for v in f.Vertexes}:
            for r in at.get(c, ()):
                if body.surfs[r].kind == k:
                    hits[r] = hits.get(r, 0) + 1
        out.append(max(hits, key=lambda r: (hits[r], -len(body.rows[r]), -r)) if hits else None)
    return out


def check(shape, body, whole, only=None):
    """Raises Bad with everything that is wrong with the faces the kernel made; returns their Old."""
    bad = loosen(shape, whole)
    who = regions_of(shape, body)
    wrong = set(misfits(shape, body, who))
    if whole and not bad and not wrong:
        return None
    old = Old(shape)
    invalid = {who[i] for i in bad if i is not None}
    wrong |= lost_sides(old, body, only, invalid)
    if bad or wrong:
        raise Bad([(shape.Faces[i], who[i]) for i in bad if i is not None], body, wrong)
    return old


def misfits(shape, body, who):
    """Found regions whose kernel face covers a very different area than their triangles do: a border went the wrong way."""
    strip = 1e-3 * body.area.sum()       # a narrow strip that runs smoothly into a round face: its sides can move a lot
    area, cut = {}, set()
    for f, r in zip(shape.Faces, who):
        if r is None:
            continue
        area.setdefault(r, []).append(f.Area)
        if any(cut_short(e) for e in f.Edges):
            cut.add(r)

    def fits(r, a):
        whole = float(body.area[r])
        part = 0.02 if body.surfs[r].kind == "plane" and whole > strip else 0.2
        return abs(a - whole) <= part * whole + 0.01 * min(whole, 1) + 1e-3

    # (who can give a face with few corners to its neighbour, so one face with the right area is enough)
    return [r for r, a in area.items() if r in cut or not fits(r, sum(a)) and not any(fits(r, x) for x in a)]


def loosen(shape, whole=True):
    """Edges that should be tangent but miss by the mesh's rounding cross a second time right beside their corner. Let
    the corner cover that. Returns the numbers of the faces that stay invalid, None in the list for the whole."""
    if whole and shape.isValid():
        return []
    bad = []
    for i, f in enumerate(watched("checks", shape.Faces)):
        if f.isValid():
            continue
        room = {}
        for e in f.Edges:
            for v in e.Vertexes:
                k = v.hashCode()
                room[k] = (min(e.Length, room.get(k, (1e9,))[0]), v)
        for t in (0.003, 0.01, 0.03, 0.08):
            for L, v in room.values():
                v.Tolerance = max(v.Tolerance, min(t, 0.2 * L))
            if f.isValid():
                break
        else:
            bad.append(i)
    return bad if bad or not whole or shape.isValid() else [None]      # with triangles still to come, the faces need not touch yet


def face_outward(old, shells, shapes, base):
    """The kernel turns the found faces to agree with each other, but not across gaps. Two faces must run along a shared
    edge in opposite directions: starting from the triangles, turn the others to match. Returns the pairs of face numbers
    that can't both be right, None for a triangle."""
    sign = {"+": 1, "-": -1}
    refs = lambda j: old.refs[j] if j < base else shapes[j - base][1]
    uses, turn = {}, {}
    faces = [f for fs in shells.values() for f in fs]
    for o, j in faces:
        mine = {}
        for ow, w in refs(j):
            for oe, e in refs(w):
                mine.setdefault(e, []).append(sign[ow] * sign[oe])
        for e, d in mine.items():
            if len(d) == 1:                    # a seam runs both ways in one face
                uses.setdefault(e, []).append((j, d[0]))
    side = {}
    for u in uses.values():
        if len(u) == 2:
            (i, a), (j, b) = u
            side.setdefault(i, []).append((j, -a * b))
            side.setdefault(j, []).append((i, -a * b))
    todo = [j for o, j in faces if j >= base]
    turn = {j: 1 for j in todo}
    rest = [(j, sign[o]) for o, j in faces if j < base]
    while True:
        while todo:
            i = todo.pop()
            for j, same in side.get(i, ()):
                if j not in turn:
                    turn[j] = turn[i] * same
                    todo.append(j)
        nxt = next((x for x in rest if x[0] not in turn), None)
        if nxt is None:
            break
        turn[nxt[0]] = nxt[1]
        todo.append(nxt[0])
    for f in faces:
        f[0] = "+" if turn[f[1]] > 0 else "-"
    return {tuple(x if x < base else None for x in (i, j)) for i, to in side.items() for j, same in to
            if turn[i] * same != turn[j]}


def lost_sides(old, body, only=None, invalid=()):
    """The found regions that lack a side they share with a kept triangle or with each other. only: look just at these.
    invalid: regions known to be wrong, which can lack sides without their neighbours being at fault."""
    net = body.net
    h = np.nonzero(body.keep[body.reg[np.arange(3 * len(net.T)) // 3]] & (net.twin >= 0))[0]
    r = body.reg[net.twin[h] // 3]
    m = ~body.keep[r]
    if only is not None:
        m &= np.isin(r, only)
    at = {}
    def where(v):
        if v not in at:
            at[v] = old.at(body.P[v])
        return at[v]
    lost, slit = set(), {}
    for q, a, b in zip(r[m].tolist(), net.org[h[m]].tolist(), net.dst[h[m]].tolist()):
        a, b = where(a), where(b)
        if (b, a) not in old.edge and (a, b) not in old.edge:
            slit.setdefault((q, min(a, b), max(a, b)), set()).add(a < b)
    lost |= {k[0] for k, ways in slit.items() if len(ways) == 1}       # (a border that runs out and straight back needs no edge)
    # an edge that only one face uses, though the region across it was written too
    uses = {}
    for _, f in old.faces:
        for _, w in old.refs[f]:
            for _, e in old.refs[w]:
                uses.setdefault(e, []).append(f)
    single = [e for e, fs in uses.items() if len(fs) == 1]
    if not single:
        return lost
    ends = {}
    for v in np.unique(body.net.org).tolist():
        ends.setdefault(old.at(body.P[v].tolist()), []).append(v)
    if not hasattr(body, "_around"):
        T = body.net.T
        key = np.unique(T.ravel() * body.k + np.repeat(body.reg, 3))
        body._around = Rows(len(body.P), key // body.k, key % body.k)
    near = lambda c: {r for v in ends.get(c, ()) for r in body._around[v].tolist()}
    written = {r for rs in body.written.values() for r in rs}
    for e in single:
        cs = [old.at(old.pts[v]) for _, v in old.refs[e] if v in old.pts]
        if len(cs) < 2 or cs[0] == cs[-1]:
            continue
        rs = near(cs[0]) & near(cs[-1])
        if rs and rs <= written and not rs & lost and not rs & set(invalid):
            lost.add(min(rs, key=lambda r: (body.surfs[r].kind == "plane", body.area[r], r)))
    return lost


def try_out(body, tol, shell_of, only):
    """Raises Bad when the kernel doesn't take the regions in only. Much quicker than building everything."""
    step, shells = body.write(tol, shell_of, only)
    shape = read_step(step.text([shells[k] for k in sorted(shells)], False))
    if len(shape.Faces) < len(only):
        raise Bad([], body, set(only) - set(regions_of(shape, body)))
    check(shape, body, False, only)


def assemble(body, tol, shell_of, closed):
    """The kernel shape of a Body, and what each of its faces is: 'plane', 'cyl', ... or 'mesh' for a kept triangle."""
    net = body.net
    step, shells = body.write(tol, shell_of)
    order = sorted(shells)
    found = np.nonzero(~body.keep)[0]
    old = None
    if len(found):
        whole = closed and not body.keep.any()
        shape = read_step(step.text([shells[k] for k in order], whole))
        if len(shape.Faces) < len(found):
            raise MeshProblem("faces were lost")
        old = check(shape, body, whole)
        if not body.keep.any():
            if whole and not shape.Solids:
                raise MeshProblem("the faces make no solid")
            return (shape.Solids[0] if whole else shape), [{"Plane": "plane"}.get(f.Surface.TypeId[10:], "round") for f in shape.Faces]
    # each face's shell: ask one corner of it
    polys = []
    P = body.P
    fan = Rows(body.k, body.reg, np.arange(len(net.T)))
    for r in np.nonzero(body.keep)[0].tolist():
        t = fan[r]
        sh = int(shell_of[t[0]])
        s = body.surfs[r]
        todo = [t]
        if len(t) > 1:
            q = np.unique(net.T[t])
            pl = Surf("plane", P[q].mean(0), s.a).refine(P[q], 2)
            if pl.a @ s.a < 0:
                pl.a = -pl.a
            if np.abs(pl.dist(P[q])).max() < 1e-7:
                polys.append((sh, outline(net.T[t]), pl.c, pl.a))
                continue
            todo = t[:, None]
        for x in todo:
            c = net.T[int(x[0])]
            n = np.cross(P[c[1]] - P[c[0]], P[c[2]] - P[c[0]])
            if np.linalg.norm(n) < 1e-14:
                raise MeshProblem("a triangle has no area")
            polys.append((sh, [c.tolist()], P[c[0]], unit(n)))
    own, region = [], {}
    if old:
        # which region each face is: by its corners and kind of surface. That gives its shell and which
        code = {"plane": "1", "cyl": "2", "cone": "3", "sphere": "4", "torus": "5", "pipe": "9"}
        where = {}
        for r in found.tolist():
            for v in body.rows[r].tolist():
                where.setdefault(old.at(P[v]), []).append(r)
        drop_crumbs(old, 20 * tol)
        for _, j in old.faces:
            hits = {}
            cs = old.corners(j)
            for c in cs:
                for r in where.get(c, ()):
                    if code[body.surfs[r].kind] == old.code.get(j):
                        hits[r] = hits.get(r, 0) + 1
            r = max(hits, key=lambda r: (hits[r], -len(body.rows[r]), -r)) if hits else None
            region[j] = r
            if r is None:
                if len(order) > 1:
                    raise MeshProblem("a face could not be placed")
                own.append(order[0])
            else:
                own.append(int(shell_of[body.first[r][0]]))
    try:
        out = with_triangles(old, P, polys, own, closed)
    except Clash as e:
        pairs = [[r for r in map(region.get, x) if r is not None] for x in e.pairs]
        raise Bad([], body, {min(rs, key=lambda r: (body.surfs[r].kind == "plane", body.area[r], r)) for rs in pairs if rs})
    kinds = []
    for sh, shell in zip(sorted(set(own) | {p[0] for p in polys}), out.Shells):
        fs, n = shell.Faces, own.count(sh)
        kinds += ["plane" if f.Surface.TypeId.endswith("Plane") else "round" for f in fs[:n]] + ["mesh"] * (len(fs) - n)
    if closed and not all(x.isClosed() for x in out.Shells):
        raise Bad([], body, open_sides(out, body))
    return out, kinds


def drop_crumbs(old, size):
    """Where a border touches itself the kernel can split off slivers that hang together but not with the rest: away with
    those."""
    users = {}
    for _, f in old.faces:
        for _, w in old.refs[f]:
            for _, e in old.refs[w]:
                users.setdefault(e, []).append(f)
    away = set()
    for _, f in old.faces:
        todo, all_of, whole = [f], {f}, True
        while todo and whole and len(all_of) < 4:
            for _, w in old.refs[todo.pop()]:
                for _, e in old.refs[w]:
                    whole &= len(users[e]) > 1
                    for x in users[e]:
                        if x not in all_of:
                            all_of.add(x)
                            todo.append(x)
        if whole and len(all_of) < 4 and not todo:
            c = np.array([p for x in all_of for p in old.corners(x)]) / 1e5
            if len(c) and np.ptp(c, axis=0).max() < size:
                away |= all_of
    if away:
        old.faces = [x for x in old.faces if x[1] not in away]


def open_sides(shape, body):
    """The found faces at the edges of a shape that has only one face on them."""
    seen = {}
    for f in shape.Faces:
        for e in f.Edges:
            seen.setdefault(e.hashCode(), [0, e, f])[0] += 1
    out = set()
    for n, e, f in seen.values():
        if n == 1 and not e.Degenerated and not e.isSeam(f) and len(out) < 50:
            at = []
            for v in e.Vertexes:
                c = int(np.argmin(np.linalg.norm(body.P - np.array(tuple(v.Point)), axis=1)))
                at.append({i for i in np.nonzero(~body.keep)[0].tolist() if c in body.rows[i]})
            out |= set.intersection(*at) or set.union(*at)
    return out


def outline(T):
    """The border loops of a group of triangles, as corner numbers."""
    e = {(int(t[i]), int(t[(i + 1) % 3])) for t in T for i in range(3)}
    nxt = {a: b for a, b in e if (b, a) not in e}
    loops = []
    while nxt:
        a = min(nxt)
        lp = [a]
        b = nxt.pop(a)
        while b != a:
            lp.append(b)
            b = nxt.pop(b)
        loops.append(lp)
    return loops


class Clash(MeshProblem):
    """Pairs of faces that run along their shared edge the same way, so one of them is inside out."""

    def __init__(self, pairs):
        super().__init__("some faces are inside out")
        self.pairs = pairs


class Bad(MeshProblem):
    """The kernel found something wrong with some of the faces."""

    def __init__(self, invalid, body, beside=()):
        # invalid: (face, its region or None); beside: regions that came out wrong in another way
        super().__init__("some faces came out wrong")
        self.invalid, self.body, self.beside = invalid, body, set(beside)


# ------------------------------------------------------------------------------------------------ the whole job
def bodies_of(P, T):
    """The separate pieces of a mesh: [(triangles, shell number of each)], a hollow inside a piece counting as part of it."""
    tw = twins(P, T)
    h = np.nonzero(tw >= 0)[0]
    lab = groups_of(len(T), h // 3, tw[h] // 3)
    k = int(lab.max()) + 1
    vol = np.bincount(lab, (P[T[:, 0]] * np.cross(P[T[:, 1]], P[T[:, 2]])).sum(1) / 6, k)
    if vol.sum() < 0:
        T, vol = T[:, ::-1], -vol
    size = np.bincount(lab, minlength=k)
    rows = Rows(k, lab, np.arange(len(T)))
    box = [(P[T[rows[i]]].reshape(-1, 3).min(0), P[T[rows[i]]].reshape(-1, 3).max(0)) for i in range(k)] if k < 3000 else None
    inside = {}
    for i in np.nonzero(vol < 0)[0] if box else ():
        host = [j for j in np.nonzero(vol > -vol[i])[0] if (box[j][0] < box[i][0]).all() and (box[j][1] > box[i][1]).all()]
        if host:
            inside.setdefault(int(min(host, key=lambda j: vol[j])), []).append(int(i))
    taken = {i for v in inside.values() for i in v}
    out = []
    for i in range(k):
        if i in taken or size[i] < 4:
            continue
        t = T[rows[i]]
        if vol[i] < 0:
            t = t[:, ::-1]
        sh = [np.zeros(len(t), int)]
        ts = [t]
        for n, j in enumerate(inside.get(i, []), start=1):
            ts.append(T[rows[j]])
            sh.append(np.full(size[j], n))
        out.append((np.concatenate(ts), np.concatenate(sh)))
    return out


class TooMany(MeshProblem):
    """More free-form triangles than asked for."""


def convert(P, T, tol=0.0, most=None, watch=None):
    """[(shape, kinds, report)] for the pieces of a mesh. tol: how far a corner may be from its face, 0 = by the file's
    own precision. most: raise TooMany when a piece would keep more triangles than this. watch: a Watch. report: {flat,
    round, mesh (kept triangles), gap (largest distance corner to face), closed, sculpture, size (surface of the mesh)}."""
    eps = precision_of(P)
    WATCH[0] = watch or Watch()
    try:
        pieces = bodies_of(P, T)
        WATCH[0].pieces(P, [t for t, _ in pieces])
        out = []
        for k, (t, sh) in enumerate(pieces):
            used, t = np.unique(t, return_inverse=True)
            out.append(convert_piece(P[used], t.reshape(-1, 3), sh, tol, eps, most, k))
        return out
    finally:
        WATCH[0] = Watch()


def plain(P, t, sh, merge):
    """One piece made of its triangles."""
    net = Net(P, t)
    if not (net.area > 1e-14).all():
        raise MeshProblem("some triangles have no area")
    closed = bool((net.twin >= 0).all())
    polys = []
    if merge:
        h, g = net.pairs[:, 0], net.pairs[:, 1]
        a, b = h // 3, g // 3
        opp = P[t[b, (g % 3 + 2) % 3]]
        flat = (np.abs(((opp - P[net.org[h]]) * net.N[a]).sum(1)) < 1e-7) & ((net.N[a] * net.N[b]).sum(1) > 1 - 1e-10)
        lab = groups_of(len(t), a[flat], b[flat])
        rows = Rows(int(lab.max()) + 1, lab, np.arange(len(t)))
        groups = [rows[i] for i in range(int(lab.max()) + 1)]
    else:
        groups = np.arange(len(t))[:, None]
    tl, shl = t.tolist(), sh.tolist()
    joined = []             # of each polygon: its triangles
    for q in groups:
        f = int(q[0])
        if len(q) > 1:
            c, n = P[tl[f][0]], net.N[q[np.argmax(net.area[q])]]
            X = P[np.unique(t[q])]
            rim = np.concatenate([t[q][:, [0, 1]], t[q][:, [1, 2]], t[q][:, [2, 0]]])
            both = {(x, y) for x, y in rim.tolist()}
            starts = [x for x, y in both if (y, x) not in both]
            if np.abs((X - c) @ n).max() < 2e-7 and len(starts) == len(set(starts)):     # (no corner where its border touches itself)
                polys.append((shl[f], outline(t[q]), c, n))
                joined.append(q)
                continue
        polys += [(shl[x], [tl[x]], P[tl[x][0]], net.N[x]) for x in q.tolist()]
        joined += [None] * len(q)
    shape = with_triangles(None, P, polys, [], closed)
    order = sorted(range(len(polys)), key=lambda i: polys[i][0])          # faces come shell by shell
    wrong = {i for i, f in zip(order, shape.Faces) if joined[i] is not None and not f.isValid()}
    if wrong:               # a border that runs back over itself, say: those stay triangles
        more = [(shl[x], [tl[x]], P[tl[x][0]], net.N[x]) for i in sorted(wrong) for x in joined[i].tolist()]
        shape = with_triangles(None, P, [q for i, q in enumerate(polys) if i not in wrong] + more, [], closed)
    return shape.Solids[0] if closed and len(shape.Solids) == 1 else shape


def triangles(P, T, merge=True, watch=None):
    """[shape] for the pieces of a mesh, made of its triangles. merge: those in one plane become one face."""
    WATCH[0] = watch or Watch()
    try:
        pieces = bodies_of(P, T)
        WATCH[0].pieces(P, [t for t, _ in pieces])
        out = []
        for t, sh in pieces:
            out.append(plain(P, t, sh, merge))
        return out
    finally:
        WATCH[0] = Watch()


def loose_triangles(P, T):
    """A damaged mesh: its triangles side by side, sharing nothing."""
    T = T[np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1) > 1e-12]
    n = unit(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]))
    return with_triangles(None, P[T].reshape(-1, 3), [(0, [[3 * i, 3 * i + 1, 3 * i + 2]], P[c[0]], n[i]) for i, c in enumerate(T.tolist())], [], False)


def convert_piece(P, T, shell_of, tol, eps, most=None, piece=0):
    watch = WATCH[0]
    net = Net(P, T)
    ok = net.area > 1e-14
    if not ok.all():
        raise MeshProblem("some triangles have no area")
    size = float(np.linalg.norm(np.ptp(P, axis=0)))
    if tol:
        t, tight = max(tol, 6 * eps), max(tol * 0.6, 6 * eps)
    else:
        tight = max(6 * eps, 1e-6 * size)
        t = max(2e-5 * size, tight)
    find = Finder(net, t, tight, eps, lambda f: watch.finding(piece, f), auto=not tol, most=most)
    t = find.tol
    closed = bool((net.twin >= 0).all())
    if find.sculpture:       # a few small faces on a sculpture are no help, and triangles alone are much quicker to work with
        found = (find.region >= 0) | (find.farea > 0.002 * find.farea.sum())
        if find.farea[found].sum() < 0.03 * find.farea.sum():
            shape = plain(P, T, shell_of, False)
            n = len(shape.Faces)
            return shape, ["mesh"] * n, {"flat": 0, "round": 0, "mesh": n, "gap": 0.0, "closed": closed, "area": 0.0, "size": float(net.area.sum()), "sculpture": True}
    drop, leave = set(), set()       # round faces to do without, and flat ones that stay triangles
    fine = set()                     # names of the regions the kernel took
    full = tries = undone = 0
    again = set()                    # round faces that got their second chance
    while True:
        body = Body(net, find, 3 * tight, drop, leave)
        if most and int(body.keep[body.reg].sum()) > most:
            raise TooMany("too many triangles left")
        names = body.names()
        only = None
        watch.building(piece, body, sum(x in fine for x in names.values()), len(names))
        try:
            if full and fine and tries < 24:     # first see if what changed is right now, then build it all again
                only = [r for r, x in names.items() if x not in fine]
                if only:
                    tries += 1
                    try_out(body, t, shell_of, only)
                    fine |= {names[r] for r in only}
                    only = None
                    body = second_chance(body, net, find, 3 * tight, t, shell_of, drop, leave, fine, again)
                    names = body.names()
            full += 1
            shape, kinds = assemble(body, t, shell_of, closed)
            v = float(shape.Volume) if closed else 0.0
            slack = 0.02 * abs(net.volume) + float(net.area.sum()) * (0.02 * size if full >= 8 else 0.005 * size)
            if closed and (v <= 0 or abs(v - net.volume) > slack):
                raise MeshProblem("the volume came out wrong")
            if closed and full < 6:
                wrong = [f for f, k in zip(shape.Faces, kinds) if k != "mesh" and not f.isValid()]
                if wrong:
                    who = {f.hashCode(): r for f, r in zip(shape.Faces, regions_of(shape, body))}
                    wrong = [(f, who[f.hashCode()]) for f in wrong if who.get(f.hashCode()) is not None]
                    if wrong:
                        raise Bad(wrong, body)
            break
        except TooMany:
            raise
        except MeshProblem as e:
            n = len(drop) + len(leave) + undone
            if isinstance(e, Bad) and full < 7:      # leave out the round faces the kernel did not accept
                rounds, flats, hit = bad_regions(e, find, full > 4 or tries > 14)
                for r in sorted(rounds):
                    if r in find.parts:      # back to the cylinders it was made of
                        f, was = find.parts.pop(r)
                        find.region[f] = was
                        undone += 1
                    else:
                        drop.add(r)
                leave |= flats
                fine |= {x for r, x in names.items() if r not in hit and (only is None or r in only)}
                fine -= {names[r] for r in hit}
            if len(drop) + len(leave) + undone == n:
                if full >= 8 or len(drop) >= len(find.surfs) and full > 1:
                    raise
                drop = set(range(len(find.surfs)))
    regs = np.nonzero(~body.keep)[0]
    gap = 0.0
    for r in regs.tolist():
        gap = max(gap, float(np.abs(body.surfs[r].dist(P[body.rows[r]])).max()))
    report = {"flat": kinds.count("plane"), "round": kinds.count("round"), "mesh": kinds.count("mesh"), "gap": gap, "closed": closed,
              "area": float(body.area[regs].sum() / max(body.area.sum(), 1e-30)), "size": float(body.area.sum()), "sculpture": find.sculpture}
    return shape, kinds, report


def second_chance(body, net, find, tight, tol, shell_of, drop, leave, fine, again):
    """Several round faces are left out at once when one of them is wrong. See which large ones the kernel takes after
    all, now that the others are gone. Changes drop, fine and again; returns the Body to go on with."""
    area = np.bincount(find.region[find.region >= 0], find.farea[find.region >= 0], len(find.surfs))
    least = 1e-4 * net.area.sum()
    some = [(-area[r], 0, r) for r in drop if area[r] > least] + [(-find.farea[f], 1, f) for f in leave if find.farea[f] > least]
    for _, flat, r in sorted(x for x in some if x[1:] not in again)[:12]:
        again.add((flat, r))
        new = Body(net, find, tight, drop if flat else drop - {r}, leave - {r} if flat else leave)
        names = new.names()
        only = [i for i, x in names.items() if x not in fine]
        try:
            if only:
                try_out(new, tol, shell_of, only)
        except MeshProblem:
            continue
        (leave if flat else drop).discard(r)
        fine |= {names[i] for i in only}
        body = new
    return body


def bad_regions(e, find, all_beside=False):
    """The round surfaces (numbers in find.surfs) to do without: those of the invalid faces, and beside an invalid flat
    face the one that fits its corners worst. Also the facets of flat faces at fault with no round face beside them: those
    stay triangles. And all the regions at fault."""
    b = e.body
    net = b.net
    tri = np.arange(3 * len(net.T)) // 3
    ok = net.twin >= 0
    ra, rb = b.reg[tri[ok]], b.reg[tri[net.twin[ok]]]
    lost = {int(f) for f in np.nonzero(~b.keep)[0]}
    out, flats, hit = set(), set(), set(e.beside)
    err = lambda i: float(np.abs(b.surfs[i].dist(net.P[b.rows[i]])).max())
    is_round = lambda i: b.source[i] < len(find.surfs) and not b.keep[i]

    def blame(i):
        """The face to do without when region i is wrong: itself, or else the round ones beside it that fit worst."""
        hit.add(i)
        if is_round(i):
            out.add(int(b.source[i]))
            return
        side = [int(j) for j in np.unique(rb[ra == i]) if j != i and is_round(int(j))]
        most = max((b.area[j] for j in side), default=0.0)
        free = max((b.area[j] for j in side if int(b.source[j]) in find.parts), default=0.0)
        # a small flat one goes before a large curved one
        tiny = b.ncorner[i] == 3 and b.area[i] < 0.05 * most or not b.keep[i] and b.area[i] < 0.1 * free
        if not side or tiny and not all_beside:
            if not b.keep[i]:
                flats.add(int(b.facet[i]))
        elif not any(int(b.source[j]) in out for j in side) or all_beside:
            side.sort(key=lambda j: -err(j) / math.sqrt(b.area[j]))       # (rather a small one than a large one)
            out.update(int(b.source[j]) for j in side[:len(side) if all_beside else max(1, len(side) // 4)])

    for i in sorted(e.beside, key=lambda i: (not is_round(i), i)):
        blame(i)
    for f, i in e.invalid:
        if not f.Vertexes:
            continue
        if i is not None:
            blame(i)
            continue
        q = np.array([tuple(v.Point) for v in f.Vertexes])
        kind = KIND.get(f.Surface.TypeId[10:])
        near = [i for i in lost if b.surfs[i].kind == kind and np.abs(b.surfs[i].dist(q)).max() < 10 * find.tol + 1e-6
                and set(b.rows[i].tolist()) & {int(np.argmin(np.linalg.norm(b.P - p, axis=1))) for p in q[:3]}]
        if not near:       # a sliver, say: whatever round face has most of its corners
            ids = {int(np.argmin(np.linalg.norm(b.P - p, axis=1))) for p in q[:12]}
            hits = [(len(ids & set(b.rows[i].tolist())), -b.area[i], i) for i in lost if is_round(i)]
            hits = [x for x in hits if x[0] >= min(2, len(ids))]
            near = [max(hits)[2]] if hits else []
        for i in near:
            blame(i)
    if not all_beside:
        # a large face with a much smaller wrong one beside it may only suffer from that one: see without it first
        near = {}
        for i, j in np.unique(np.stack((ra, rb), 1)[np.isin(ra, list(hit)) & np.isin(rb, list(hit))], axis=0).tolist():
            near.setdefault(i, []).append(j)
        gone = lambda i: int(b.source[i]) in out or int(b.facet[i]) in flats
        for i in sorted(hit, key=lambda i: -b.area[i]):
            if int(b.source[i]) in out and any(gone(j) and b.area[j] < 0.1 * b.area[i] for j in near.get(i, ()) if j != i):
                out.discard(int(b.source[i]))
    return out, flats, hit
