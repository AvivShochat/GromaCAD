"""Triangles for faces that are one dense spline surface over a grid (a photo relief), for drawing them.

The kernel's mesher works through such a face knot by knot and takes 10 s and more for a fine one. Its points are already in
rows and columns, so the triangles can be read off the surface: face_mesh(face) gives points, normals and triangles in
about a tenth of a second, or None for every other kind of face. solid_mesh(shape) does the same for an STL of a whole part."""
import numpy as np

LEAST = 40          # spans each way from which it is worth it
MOST = {"export": 400, "fine": 260, "medium": 160, "coarse": 110, "draft": 60}


def _side(k, n, most):
    """The knots to put points on: all of them, or every second, third ... and always the last."""
    step = max(1, -(-n // most))
    at = np.arange(0, n + 1, step)
    return at if at[-1] == n else np.append(at, n)


def _rows(C, at, n):
    """Values and slopes of uniform clamped cubic splines at whole knots. C: control points along axis 0."""
    k = np.concatenate((np.zeros(3), np.arange(n + 1.0), np.full(3, float(n))))
    span = np.minimum(at, n - 1)
    x = at.astype(float)
    B = np.zeros((len(at), 4))
    B[:, 0] = 1
    D = None
    for p in (1, 2, 3):            # the basis functions that are not zero there, degree by degree
        if p == 3:
            D = np.zeros((len(at), 4))
        N = np.zeros_like(B)
        for r in range(p):
            hi, lo = k[span + 3 + r + 1], k[span + 3 + 1 - p + r]
            q = B[:, r] / (hi - lo)
            N[:, r] += (hi - x) * q
            N[:, r + 1] += (x - lo) * q
            if p == 3:
                D[:, r] -= 3 * q
                D[:, r + 1] += 3 * q
        B = N
    take = C[span[:, None] + np.arange(4)]
    return np.einsum("ij,ij...->i...", B, take), np.einsum("ij,ij...->i...", D, take)


def face_mesh(face, level="fine"):
    """-> (points, normals, triangles, (rows, columns)) of a face that is a whole dense grid surface, or None"""
    s = face.Surface
    if s.TypeId != "Part::GeomBSplineSurface" or s.UDegree != 3 or s.VDegree != 3 or len(face.Wires) != 1:
        return None
    n, m = s.NbUPoles - 3, s.NbVPoles - 3
    if min(n, m) < 12 or n * m < LEAST ** 2 or s.isURational() or s.isVRational() or s.isUPeriodic() or s.isVPeriodic():
        return None
    for got, k in ((s.getUKnots(), n), (s.getVKnots(), m)):
        if len(got) != k + 1 or abs(got[0]) > 1e-9 or abs(got[-1] - k) > 1e-9 or max(abs(a - i) for i, a in enumerate(got)) > 1e-9:
            return None
    u0, u1, v0, v1 = face.ParameterRange
    if max(abs(u0), abs(u1 - n), abs(v0), abs(v1 - m)) > 1e-6:
        return None
    for e in face.Edges:           # cut to an outline inside the surface: the kernel's mesher does that one
        c = face.curveOnSurface(e)
        if not c:
            return None
        q = [c[0].value(c[1] + (c[2] - c[1]) * t) for t in (0, 0.37, 1)]
        if min(max(abs(p.x) for p in q), max(abs(p.x - n) for p in q), max(abs(p.y) for p in q), max(abs(p.y - m) for p in q)) > 1e-4:
            return None
    P = np.array([[tuple(p) for p in r] for r in s.getPoles()])
    a, b = _side(0, n, MOST.get(level, 260)), _side(0, m, MOST.get(level, 260))
    A, dA = _rows(P, a, n)
    X, Xv = (q.swapaxes(0, 1) for q in _rows(A.swapaxes(0, 1), b, m))
    Xu = _rows(dA.swapaxes(0, 1), b, m)[0].swapaxes(0, 1)
    N = np.cross(Xu, Xv)
    N /= np.maximum(np.linalg.norm(N, axis=2, keepdims=True), 1e-15)
    k = np.arange(len(a) * len(b)).reshape(len(a), len(b))
    p, q, r, t = k[:-1, :-1].ravel(), k[1:, :-1].ravel(), k[1:, 1:].ravel(), k[:-1, 1:].ravel()
    X3 = X.reshape(-1, 3)
    short = ((X3[p] - X3[r]) ** 2).sum(1) <= ((X3[q] - X3[t]) ** 2).sum(1)        # split each cell along its shorter diagonal
    one = np.where(short[:, None], np.stack((p, q, r), 1), np.stack((p, q, t), 1))
    two = np.where(short[:, None], np.stack((p, r, t), 1), np.stack((q, r, t), 1))
    T = np.concatenate((one, two))
    N = N.reshape(-1, 3)
    if face.Orientation == "Reversed":
        N, T = -N, T[:, ::-1]
    return X3, N, T, (len(a), len(b))


# ---------------------------------------------------------------- a whole part, for STL
def _loops(T):
    """The open edges of a mesh as closed rings of points, in the direction its triangles run; None when they cross."""
    E = np.concatenate((T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]))
    n = int(T.max()) + 1
    key, back = E[:, 0] * n + E[:, 1], E[:, 1] * n + E[:, 0]
    nxt = {}
    for a, b in E[~np.isin(key, back)].tolist():
        if a in nxt:
            return None
        nxt[a] = b
    rings = []
    while nxt:
        a, b = nxt.popitem()
        ring = [a]
        while b != a:
            ring.append(b)
            if b not in nxt:
                return None
            b = nxt.pop(b)
        rings.append(ring)
    return rings


def _sides(ring, P, corners):
    """A closed ring cut at the points nearest to the corners -> one list of points per side"""
    at = [int(np.argmin(((P[ring] - c) ** 2).sum(1))) for c in corners]
    ring = ring[at[0]:] + ring[:at[0]]
    at = [(i - at[0]) % len(ring) for i in at] + [len(ring)]
    if any(b <= a for a, b in zip(at, at[1:])):
        return None
    ring = ring + ring[:1]
    return [ring[a:b + 1] for a, b in zip(at, at[1:])]


def _strip(O, I, P):
    """Triangles between two lines of points that run side by side"""
    def along(q):
        s = np.concatenate(([0], np.cumsum(np.linalg.norm(np.diff(P[q], axis=0), axis=1))))
        return s / max(s[-1], 1e-12)
    a, b, i, j, out = along(O), along(I), 0, 0, []
    while i < len(O) - 1 or j < len(I) - 1:
        if j == len(I) - 1 or (i < len(O) - 1 and a[i + 1] + a[i] <= b[j + 1] + b[j]):
            out.append((O[i], O[i + 1], I[j]))
            i += 1
        else:
            out.append((O[i], I[j + 1], I[j]))
            j += 1
    return out


def dense(face):
    """Is this a fine spline face (a photo relief), whole or cut to an outline?"""
    s = face.Surface
    return s.TypeId == "Part::GeomBSplineSurface" and s.NbUPoles * s.NbVPoles > 60 * 60


def angle(shape):
    """The angle for the kernel's mesher, for an STL: 0.2, but 0.5 when a fine spline face was cut to an outline. At 0.2 it
    would split such a face without end and run out of memory; the distance limit still keeps the shape to 0.05 mm."""
    return 0.5 if any(dense(f) for f in shape.Faces) else 0.2


def solid_mesh(shape, linear=0.05, angular=0.2):
    """(points, triangles) of a closed mesh of a part with dense grid faces: those are read off their grid, the rest goes
    through the kernel's mesher, and the two are stitched along the edges. None when the part has no such
    face or the result would not be closed."""
    import MeshPart
    import Part
    grids, rest = [], []
    for f in shape.Faces:
        g = face_mesh(f, "export")
        (grids if g else rest).append(g or f)
    if not grids or not rest:
        return None
    P, T = MeshPart.meshFromShape(Shape=Part.Compound(rest), LinearDeflection=linear, AngularDeflection=angular).Topology
    P, T = np.array([tuple(p) for p in P]), np.array(T)
    _, first, same = np.unique(np.round(P, 5), axis=0, return_index=True, return_inverse=True)
    P, T = P[first], same.reshape(-1)[T]
    T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])]
    rings = _loops(T)
    if rings is None or len(rings) != len(grids):
        return None
    allP, allT = [P], [T]
    n = len(P)
    for X, _, tri, (w, h) in grids:
        row, col = np.divmod(np.arange(w * h), h)
        inner = (row > 0) & (row < w - 1) & (col > 0) & (col < h - 1)
        tri = tri[inner[tri].all(1)]
        mine = _loops(tri)
        if not mine or len(mine) != 1:
            return None
        corner = [0, (w - 1) * h, w * h - 1, h - 1]
        incorner = [h + 1, (w - 2) * h + 1, (w - 1) * h - 2, 2 * h - 2]
        Q = np.concatenate((P, X))
        ring = min(rings, key=lambda r: sum(((P[r] - X[c]) ** 2).sum(1).min() for c in corner))
        rings.remove(ring)
        outer, ins = ring[::-1], [i + len(P) for i in mine[0]]
        if mine[0][(mine[0].index(incorner[0]) + 1) % len(mine[0])] != 2 * h + 1:       # the rings run the other way round
            corner, incorner = [corner[i] for i in (0, 3, 2, 1)], [incorner[i] for i in (0, 3, 2, 1)]
        a, b = _sides(outer, Q, X[corner]), _sides(ins, Q, X[incorner])
        if not a or not b:
            return None
        T2 = np.array([t for o, i in zip(a, b) for t in _strip(o, i, Q)])
        shift = n - len(P)
        allT += [tri + n, np.where(T2 >= len(P), T2 + shift, T2)]
        allP.append(X)
        n += len(X)
    P, T = np.concatenate(allP), np.concatenate(allT)
    return (P, T) if _loops(T) == [] else None


def stl(P, T, path):
    """Write a binary STL"""
    A, B, C = (P[T[:, i]] for i in range(3))
    N = np.cross(B - A, C - A)
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-15)
    rec = np.zeros(len(T), dtype=[("v", "<f4", (4, 3)), ("x", "<u2")])
    rec["v"] = np.stack((N, A, B, C), 1)
    with open(path, "wb") as fh:
        fh.write(b"GromaCAD".ljust(80) + np.uint32(len(T)).tobytes() + rec.tobytes())
