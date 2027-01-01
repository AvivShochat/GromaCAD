"""The sketch spline's maths, without FreeCAD: regen.py builds the curve from it and dxf.py fits one to an imported curve."""
import math


def spline_derivs(pts, closed):
    """Twin of ui/js/viewport.js splineDerivs: C2 cubic spline, chord-length parameters, natural or periodic.
    -> (the length of each span, the derivative at each point)"""
    n = len(pts)
    dim = len(pts[0])
    m = n if closed else n - 1
    h = [max(math.sqrt(sum((pts[(i + 1) % n][k] - pts[i][k]) ** 2 for k in range(dim))), 1e-9) for i in range(m)]
    if n == 2 and not closed:
        dv = [(pts[1][k] - pts[0][k]) / h[0] for k in range(dim)]
        return h, [dv, dv]
    lo, di, up, R = [0.0] * n, [0.0] * n, [0.0] * n, []
    for i in range(n):
        if not closed and i in (0, n - 1):
            a = 0 if i == 0 else n - 2
            lo[i], di[i], up[i] = (0.0, 2.0, 1.0) if i == 0 else (1.0, 2.0, 0.0)
            R.append([3 * (pts[a + 1][k] - pts[a][k]) / h[a] for k in range(dim)])
            continue
        im, ip, hm, hp = (i - 1) % n, (i + 1) % n, h[(i - 1) % m], h[i]
        lo[i], di[i], up[i] = 1 / hm, 2 / hm + 2 / hp, 1 / hp
        R.append([3 * ((pts[i][k] - pts[im][k]) / (hm * hm) + (pts[ip][k] - pts[i][k]) / (hp * hp)) for k in range(dim)])
    if not closed:
        return h, _tridiagonal(lo, di, up, R)
    # periodic: the two corners of the matrix come in by Sherman-Morrison
    g = -di[0]
    di[0] -= g
    di[-1] -= lo[0] * up[-1] / g
    u = [[0.0] for _ in range(n)]
    u[0][0], u[-1][0] = g, up[-1]
    both = _tridiagonal(lo, di, up, [r + q for r, q in zip(R, u)])
    w = lo[0] / g
    k = [(both[0][j] + w * both[-1][j]) / (1 + both[0][dim] + w * both[-1][dim]) for j in range(dim)]
    return h, [[b[j] - k[j] * b[dim] for j in range(dim)] for b in both]


def _tridiagonal(lo, di, up, R):
    """(diagonally dominant here, so no pivots are needed)"""
    n = len(di)
    c, d = [0.0] * n, [None] * n
    for i in range(n):
        q = di[i] - (lo[i] * c[i - 1] if i else 0.0)
        c[i] = up[i] / q
        d[i] = [(r - (lo[i] * d[i - 1][j] if i else 0.0)) / q for j, r in enumerate(R[i])]
    for i in range(n - 2, -1, -1):
        d[i] = [a - c[i] * b for a, b in zip(d[i], d[i + 1])]
    return d
