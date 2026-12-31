"""The sculpted grid of an organic face, in numpy (no FreeCAD).

The window sculpts a grid of (nu, nv) control points laid over the face's bounding rectangle, as displacements from the
flat face in mm: x and y along the face, z out of it. The same numbers are the control points of one bicubic B-spline
surface, so what is sculpted is both a mesh and an exact, smooth (C2) surface. nu - 3 by nv - 3 cells; the knots are
0, 1, 2 ... cells, clamped at the ends, so the first and last rows lie on the rectangle's sides.

A control point only shapes the 4 x 4 cells around it. Locking every point that shapes a cell the outline runs through
keeps the outline exactly flat and in place, which is what lets the sculpted face replace the flat one in the solid."""
import base64

import numpy as np

MIN_CELLS, MAX_CELLS = 4, 160
EASE = 4            # cells over which an old sculpt is eased back to flat next to points that became locked


def cells_for(length, width, cells):
    """(cells along u, cells along v): about square cells, `cells` along the longer side."""
    cells = int(min(MAX_CELLS, max(8, cells)))
    big = max(length, width)
    return tuple(int(max(MIN_CELLS, round(cells * s / big))) for s in (length, width))


def greville(n):
    """Where each of n clamped cubic control points sits, in cells: a flat net there is the flat face."""
    s = n - 3
    k = np.r_[[0.0] * 3, np.arange(s + 1, dtype=float), [float(s)] * 3]
    return (k[1:n + 1] + k[2:n + 2] + k[3:n + 3]) / 3.0


def inside(points, loops):
    """Even-odd test: which of the points (n, 2) are inside the closed loops, a list of (m, 2) arrays."""
    odd = np.zeros(len(points), bool)
    x, y = points[:, 0], points[:, 1]
    for lp in loops:
        a, b = lp, np.roll(lp, -1, axis=0)
        for k in range(0, len(a), 512):
            p, q = a[k:k + 512], b[k:k + 512]
            up = (p[:, 1] > y[:, None]) != (q[:, 1] > y[:, None])
            dy = q[:, 1] - p[:, 1]
            t = (y[:, None] - p[:, 1]) / np.where(dy == 0, 1.0, dy)
            odd ^= (np.sum(up & (x[:, None] < p[:, 0] + t * (q[:, 0] - p[:, 0])), axis=1) % 2).astype(bool)
    return odd


def lock_mask(loops, su, sv, flat_rim=False):
    """(nu, nv) bool: the control points that must not move. loops: the outline in cells, sampled finer than a cell.
    Straight outline along the rectangle's sides only locks the outer row (two rows with flat_rim, so that the sculpt
    leaves the outline level); anywhere else every point that shapes a cell the outline touches is locked."""
    nu, nv = su + 3, sv + 3
    eps = 1e-6
    held = np.zeros((su, sv), bool)              # cells that must stay flat
    for lp in loops:
        on_side = lambda p: np.stack([p[:, 0] < eps, p[:, 0] > su - eps, p[:, 1] < eps, p[:, 1] > sv - eps])
        a, b = lp, np.roll(lp, -1, axis=0)
        side = (on_side(a) & on_side(b)).any(axis=0)     # this step of the outline runs along a side
        for p in (a[~side], b[~side], (a[~side] + b[~side]) / 2):
            for du in (-eps, eps):
                for dv in (-eps, eps):
                    i, j = np.floor(p[:, 0] + du).astype(int), np.floor(p[:, 1] + dv).astype(int)
                    ok = (i >= 0) & (i < su) & (j >= 0) & (j < sv)
                    held[i[ok], j[ok]] = True
    I, J = np.meshgrid(np.arange(su) + 0.5, np.arange(sv) + 0.5, indexing="ij")
    held |= ~inside(np.c_[I.ravel(), J.ravel()], loops).reshape(su, sv)
    lock = np.zeros((nu, nv), bool)
    for a in range(4):
        for b in range(4):
            lock[a:a + su, b:b + sv] |= held
    r = 2 if flat_rim else 1
    lock[:r], lock[-r:], lock[:, :r], lock[:, -r:] = True, True, True, True
    return lock


def decode(text, scale, nu, nv):
    """The displacements (nu, nv, 3) from the document: int16 little endian, base64, times scale (mm per step)."""
    if not text:
        return np.zeros((nu, nv, 3))
    a = np.frombuffer(base64.b64decode(text), "<i2")
    if a.size != nu * nv * 3:
        raise ValueError("the sculpted grid does not have %d x %d points" % (nu, nv))
    return a.reshape(nu, nv, 3).astype(float) * float(scale)


def encode(disp):
    """-> (text, scale), the inverse of decode (and what the window writes)."""
    m = float(np.abs(disp).max()) if disp.size else 0.0
    if m < 1e-9:
        return "", 0.0
    scale = m / 32767.0
    return base64.b64encode(np.round(disp / scale).astype("<i2").tobytes()).decode(), scale


def hold(disp, lock):
    """Apply the locks to a sculpt. -> (displacements, how many sculpted points became locked). When the outline moved
    over a sculpted area, the sculpt around the newly locked points is eased back to flat instead of ending in a step."""
    moved = lock & (np.abs(disp).max(axis=2) > 1e-6)
    out = np.where(lock[..., None], 0.0, disp)
    n = int(moved.sum())
    if n:
        w = np.ones(lock.shape)
        near = moved
        for k in range(1, EASE + 1):
            p = np.pad(near, 1)
            grown = np.zeros_like(near)
            for a in range(3):
                for b in range(3):
                    grown |= p[a:a + near.shape[0], b:b + near.shape[1]]
            t = k / float(EASE + 1)
            w[grown & ~near] = t * t * (3 - 2 * t)
            near = grown
        out = out * w[..., None]
    return out, n


def net(disp, length, width):
    """The control points in the face's own frame, in mm."""
    nu, nv = disp.shape[:2]
    p = disp.copy()
    p[..., 0] += (greville(nu) / (nu - 3) * length)[:, None]
    p[..., 1] += (greville(nv) / (nv - 3) * width)[None, :]
    return p
