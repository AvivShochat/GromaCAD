"""Triangles for a fine spline net (a sculpted face), straight from its control points.

The kernel's mesher needs half a minute for a face with a few hundred thousand points. Such a face is smooth inside each
cell of its net, so its points at the knots, or at every 2nd, 4th ... one where that is close enough, already are a good
mesh. Only for a face that fills its net: one cut by a hole or a fillet goes to the kernel's mesher as before."""
import numpy as np

LEAST = 2500            # control points; the kernel is quick enough below this
MOST = 400000           # triangles


def _basis(t, knots, deg, slope=False):
    """(len(t), number of points): the weight of each control point (or its slope) at the parameters t."""
    k = np.asarray(knots, float)
    n = len(k) - deg - 1
    i = np.clip(np.searchsorted(k, t, side="right") - 1, deg, n - 1)
    rows = np.arange(len(t))
    N = np.zeros((len(t), len(k) - 1))
    N[rows, i] = 1.0
    for p in range(1, deg + 1):
        a, b = k[p:-1] - k[:-p - 1], k[p + 1:] - k[1:-p]
        ia, ib = (np.divide(1.0, x, out=np.zeros_like(x), where=x > 0) for x in (a, b))
        low, up = N[:, :-1], N[:, 1:]
        if slope and p == deg:
            N = deg * (low * ia - up * ib)
        else:
            N = (t[:, None] - k[:-p - 1]) * ia * low + (k[p + 1:] - t[:, None]) * ib * up
    return N


def _fills(face, box, eps):
    """Does every edge of the face run along a side of its parameter range?"""
    lo, hi = np.array(box[::2]), np.array(box[1::2])
    for e in face.Edges:
        if e.Length < 1e-9:
            continue
        c = face.curveOnSurface(e)
        if not c:
            return False
        q = np.array([(p.x, p.y) for p in (c[0].value(float(t)) for t in np.linspace(c[1], c[2], 5))])
        if not ((np.abs(q - lo) < eps).all(0) | (np.abs(q - hi) < eps).all(0)).any():
            return False
    return True


def _every(n, s):
    k = np.arange(0, n, s)
    return k if k[-1] == n - 1 else np.append(k, n - 1)


def _miss(P, a, b):
    """How far the points P (n, m, 3) are from a mesh that only has the rows a and columns b."""
    def fill(Q, k, n):
        x = np.arange(n)
        i = np.clip(np.searchsorted(k, x, side="right") - 1, 0, len(k) - 2)
        t = ((x - k[i]) / (k[i + 1] - k[i]))[:, None, None]
        return Q[i] * (1 - t) + Q[i + 1] * t
    Q = fill(P[np.ix_(a, b)], a, P.shape[0]).swapaxes(0, 1)
    return float(np.linalg.norm(fill(Q, b, P.shape[1]).swapaxes(0, 1) - P, axis=2).max())


def triangles(face, tol, out):
    """(points, normals, triangles) within about tol, or None when this face is not for us. out: a normal that points out
    of the part at the middle of the face's parameter range."""
    S = face.Surface
    if S.TypeId != "Part::GeomBSplineSurface" or S.NbUPoles * S.NbVPoles < LEAST or S.isURational() or S.isVRational():
        return None
    box = face.ParameterRange
    if not _fills(face, box, 1e-6 * max(box[1] - box[0], box[3] - box[2])):
        return None
    if S.isUPeriodic() or S.isVPeriodic():
        S = S.copy()
        if S.isUPeriodic():
            S.setUNotPeriodic()
        if S.isVPeriodic():
            S.setVNotPeriodic()
    ku, kv = np.array(S.UKnotSequence), np.array(S.VKnotSequence)
    P = np.array([[(p.x, p.y, p.z) for p in r] for r in S.getPoles()])

    def params(k, a, b):
        k = np.unique(k)
        return np.concatenate(([a], k[(k > a + 1e-7) & (k < b - 1e-7)], [b]))
    u, v = params(ku, box[0], box[1]), params(kv, box[2], box[3])
    Bu, Bv = _basis(u, ku, S.UDegree), _basis(v, kv, S.VDegree)
    at = lambda A, B: np.einsum("ij,jkl,mk->iml", A, P, B, optimize=True)
    X = at(Bu, Bv)
    a, b = np.arange(len(u)), np.arange(len(v))
    for s in (32, 16, 8, 4, 2, 1):
        a, b = _every(len(u), s), _every(len(v), s)
        if s == 1 or 8 * len(a) * len(b) > 2 * MOST or _miss(X, a, b) <= tol / 2:      # a cell split in two triangles can miss by twice as much
            break
    n = np.cross(at(_basis(u[a], ku, S.UDegree, True), Bv[b]), at(Bu[a], _basis(v[b], kv, S.VDegree, True)))
    n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-300)
    mid = lambda k, r: _basis(np.array([(r[0] + r[1]) / 2]), *k)
    mu, mv = (ku, S.UDegree), (kv, S.VDegree)
    um, vm = np.array([(box[0] + box[1]) / 2]), np.array([(box[2] + box[3]) / 2])
    c = np.cross(at(_basis(um, *mu, True), mid(mv, box[2:]))[0, 0], at(mid(mu, box[:2]), _basis(vm, *mv, True))[0, 0])
    X, m = X[np.ix_(a, b)], len(b)
    i, j = np.meshgrid(np.arange(len(a) - 1), np.arange(m - 1), indexing="ij")
    p = (i * m + j).ravel()
    q, r, s = p + m, p + m + 1, p + 1
    # split each cell along its shorter diagonal
    X, n = X.reshape(-1, 3), n.reshape(-1, 3)
    short = (np.linalg.norm(X[p] - X[r], axis=1) <= np.linalg.norm(X[q] - X[s], axis=1))[:, None]
    T = np.concatenate((np.where(short, np.c_[p, q, r], np.c_[p, q, s]), np.where(short, np.c_[p, r, s], np.c_[q, r, s])))
    if c @ np.asarray(out, float) < 0:
        n, T = -n, T[:, (0, 2, 1)]
    return X, n, T
