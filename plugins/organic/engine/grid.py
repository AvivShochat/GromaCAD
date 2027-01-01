"""The sculpted grids of an organic feature, in numpy (no FreeCAD).

Each sculpted face gets a grid of control points laid over its parameter range. The control points of one bicubic
B-spline surface that follows the face (interpolate) are the base; the window stores what was sculpted as displacements
from that base in mm, in each point's own frame: along the grid's u direction, across it, and out of the face. So what is
sculpted is both a mesh and an exact, smooth (C2) surface, and it follows the face when an earlier dimension changes.

s cells in a direction have s + 3 control points with knots 0, 1, 2 ... s, clamped at the ends, so the first and last rows
lie on the face's sides. Around a closed direction (a tube) there are s points, point i sitting at knot i, and the grid
wraps, so there is no seam.

A control point only shapes the 4 x 4 cells around it. Locking every point that shapes a cell the outline runs through
keeps the outline where it is, which is what lets the sculpted face replace the old one in the solid."""
import base64

import numpy as np

MIN_CELLS, MAX_CELLS = 4, 640
EASE = 4            # cells over which an old sculpt is eased back next to points that became locked


def cells_for(length, width, cells):
    """(cells along u, cells along v): about square cells, `cells` along the longer side."""
    cells = int(min(MAX_CELLS, max(8, cells)))
    big = max(length, width)
    return tuple(int(max(MIN_CELLS, round(cells * s / big))) for s in (length, width))


def points(s, wrap=False):
    """How many control points s cells have."""
    return s if wrap else s + 3


def cells_of(n, wrap=False):
    return n if wrap else n - 3


def greville(n, wrap=False):
    """Where each of n control points sits, in cells: a flat net there is a flat face."""
    if wrap:
        return np.arange(n, dtype=float)
    s = n - 3
    k = _knots(s)
    return (k[1:n + 1] + k[2:n + 2] + k[3:n + 3]) / 3.0


def _knots(s):
    return np.r_[[0.0] * 3, np.arange(s + 1, dtype=float), [float(s)] * 3]


def matrix(t, s, wrap=False, slope=False):
    """(len(t), n): the weight of each control point (or its slope) at the parameters t, in cells."""
    t = np.asarray(t, float)
    n = points(s, wrap)
    out = np.zeros((len(t), n))
    rows = np.arange(len(t))
    i = np.clip(np.floor(t).astype(int), 0, s - 1)
    if wrap:
        x = t - i
        w = ([-(1 - x) ** 2 / 2, (3 * x * x - 4 * x) / 2, (-3 * x * x + 2 * x + 1) / 2, x * x / 2] if slope else
             [(1 - x) ** 3 / 6, (3 * x ** 3 - 6 * x * x + 4) / 6, (-3 * x ** 3 + 3 * x * x + 3 * x + 1) / 6, x ** 3 / 6])
        for a in range(4):
            np.add.at(out, (rows, (i - 1 + a) % s), w[a])
        return out
    k = _knots(s)
    N = np.zeros((len(t), n + 3))
    N[rows, i + 3] = 1.0
    for p in range(1, 4):
        if p == 3 and slope:
            low = N
        M = np.zeros_like(N)
        for j in range(n + 3 - p):
            a, b = k[j + p] - k[j], (k[j + p + 1] - k[j + 1]) if j + p + 1 < len(k) else 0
            if p == 3 and slope:
                M[:, j] = 3 * ((low[:, j] / a if a > 0 else 0) - (low[:, j + 1] / b if b > 0 else 0))
            else:
                M[:, j] = ((t - k[j]) / a * N[:, j] if a > 0 else 0) + ((k[j + p + 1] - t) / b * N[:, j + 1] if b > 0 else 0)
        N = M
    return N[:, :n]


def interpolate(ev, cells, wrap):
    """The control points (nu, nv, 3) of the bicubic surface through ev(a, b), a and b in cells. ev takes two lists and
    returns (len(a), len(b), 3)."""
    g = [greville(points(s, w), w) for s, w in zip(cells, wrap)]
    A, B = (np.linalg.inv(matrix(x, s, w)) for x, s, w in zip(g, cells, wrap))
    return np.einsum("ij,jkl,mk->iml", A, ev(*g), B, optimize=True)


def evaluate(P, a, b, cells, wrap, du=False, dv=False):
    return np.einsum("ij,jkl,mk->iml", matrix(a, cells[0], wrap[0], du), P, matrix(b, cells[1], wrap[1], dv), optimize=True)


def frames(P, cells, wrap):
    """(tu, tv, n), each (nu, nv, 3): the directions a control point's displacement is measured in."""
    g = [greville(points(s, w), w) for s, w in zip(cells, wrap)]
    unit = lambda x: x / np.maximum(np.linalg.norm(x, axis=2, keepdims=True), 1e-12)
    a = unit(evaluate(P, *g, cells, wrap, du=True))
    n = unit(np.cross(a, evaluate(P, *g, cells, wrap, dv=True)))
    return a, np.cross(n, a), n


def reach(moved, wrap):
    """The cells (su, sv) that the control points marked in moved (nu, nv) shape."""
    for ax in (0, 1):
        m = np.moveaxis(moved, ax, 0)
        if wrap[ax]:
            m = m | np.roll(m, 1, 0) | np.roll(m, -1, 0) | np.roll(m, -2, 0)
        else:
            m = m[:-3] | m[1:-2] | m[2:-1] | m[3:]
        moved = np.moveaxis(m, 0, ax)
    return moved


def span(used, wrap):
    """(first, last) of the shortest run of cells that holds all the used ones. Around a closed direction it may run past
    the end. used: (s,) bool."""
    k = np.flatnonzero(used)
    s = len(used)
    if not wrap:
        return int(k[0]), int(k[-1]) + 1
    gaps = np.diff(np.r_[k, k[0] + s])
    g = int(np.argmax(gaps))
    if gaps[g] <= 1:
        return 0, s
    a = int(k[(g + 1) % len(k)])
    return a, a + s - int(gaps[g]) + 1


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


def cells_inside(loops, cells):
    """(su, sv) bool: which cells have their middle inside the loops. The same test as inside, one row of cells at a time,
    for grids of any size."""
    su, sv = cells
    turn = np.zeros((su + 1, sv), bool)           # [i, j]: cells from i on change sides, in row j
    for lp in loops:
        p, q = lp, np.roll(lp, -1, axis=0)
        p, q = np.where((p[:, 1] <= q[:, 1])[:, None], p, q), np.where((p[:, 1] <= q[:, 1])[:, None], q, p)
        # the rows whose middle j + 0.5 is in [p.y, q.y)
        a, b = (np.clip(np.ceil(x[:, 1] - 0.5), 0, sv).astype(int) for x in (p, q))
        n = b - a
        k = np.repeat(np.arange(len(lp)), n)
        j = np.arange(len(k)) - np.repeat(np.cumsum(n) - n, n) + a[k]
        t = (j + 0.5 - p[k, 1]) / (q[k, 1] - p[k, 1])
        x = p[k, 0] + t * (q[k, 0] - p[k, 0])
        i = np.clip(np.ceil(x - 0.5), 0, su).astype(int)
        np.logical_xor.at(turn, (i, j), True)
    return np.logical_xor.accumulate(turn[:-1], axis=0)


def on_sides(p, cells):
    """(4, n) bool: which points lie on the grid's sides u = 0, u = end, v = 0, v = end."""
    eps = 1e-6
    return np.stack([p[:, 0] < eps, p[:, 0] > cells[0] - eps, p[:, 1] < eps, p[:, 1] > cells[1] - eps])


def side_cover(loops, cells):
    """How much of each side (0..1) the outline runs along."""
    out = np.zeros(4)
    for lp in loops:
        a, b = lp, np.roll(lp, -1, axis=0)
        both = on_sides(a, cells) & on_sides(b, cells)
        for k in range(4):
            out[k] += np.abs((b - a)[both[k], 1 if k < 2 else 0]).sum()
    return out / np.array([cells[1], cells[1], cells[0], cells[0]], float)


def lock_mask(loops, su, sv, flat_rim=False, wrap=(False, False), free=()):
    """(nu, nv) bool: the control points that must not move. loops: the outline in cells, sampled finer than a cell.
    An outline along the grid's sides only locks the outer row (two rows with flat_rim, so that the sculpt leaves the
    outline level); anywhere else every point that shapes a cell the outline touches is locked. free: sides (0..3, see
    on_sides) whose row may move, except its two ends."""
    cells = (su, sv)
    eps = 1e-6
    held = np.zeros(cells, bool)              # cells that must stay as they are
    for lp in loops:
        a, b = lp, np.roll(lp, -1, axis=0)
        side = (on_sides(a, cells) & on_sides(b, cells)).any(axis=0)     # this step runs along a side (or a tube's seam)
        for p in (a[~side], b[~side], (a[~side] + b[~side]) / 2):
            for du in (-eps, eps):
                for dv in (-eps, eps):
                    i, j = np.floor(p[:, 0] + du).astype(int), np.floor(p[:, 1] + dv).astype(int)
                    if wrap[0]:
                        i %= su
                    if wrap[1]:
                        j %= sv
                    ok = (i >= 0) & (i < su) & (j >= 0) & (j < sv)
                    held[i[ok], j[ok]] = True
    held |= ~cells_inside(loops, cells)
    lock = np.zeros((points(su, wrap[0]), points(sv, wrap[1])), bool)
    I, J = np.nonzero(held)
    for a in range(4):
        for b in range(4):
            lock[(I + a - 1) % su if wrap[0] else I + a, (J + b - 1) % sv if wrap[1] else J + b] = True
    for k in range(4):
        ax = k // 2
        if wrap[ax]:
            continue
        rows = np.moveaxis(lock, ax, 0)
        r = 1 if k in free or not flat_rim else 2
        edge = rows[:r] if k % 2 == 0 else rows[-r:]
        if k not in free:
            edge[...] = True
        elif not wrap[1 - ax]:
            edge[:, [0, -1]] = True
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


def hold(disp, lock, wrap=(False, False)):
    """Apply the locks to a sculpt. -> (displacements, how many sculpted points became locked). When the outline moved
    over a sculpted area, the sculpt around the newly locked points is eased back instead of ending in a step."""
    moved = lock & (np.abs(disp).max(axis=2) > 1e-6)
    out = np.where(lock[..., None], 0.0, disp)
    n = int(moved.sum())
    if n:
        w = np.ones(lock.shape)
        near = moved
        for k in range(1, EASE + 1):
            p = np.pad(near, ((1, 1), (0, 0)), mode="wrap" if wrap[0] else "constant")
            p = np.pad(p, ((0, 0), (1, 1)), mode="wrap" if wrap[1] else "constant")
            grown = np.zeros_like(near)
            for a in range(3):
                for b in range(3):
                    grown |= p[a:a + near.shape[0], b:b + near.shape[1]]
            t = k / float(EASE + 1)
            w[grown & ~near] = t * t * (3 - 2 * t)
            near = grown
        out = out * w[..., None]
    return out, n


def mesh_patch(key, box, P, disp, edges):
    """The document's form of a sculpted region of triangles (see trimesh.py): only what has moved, and its neighbours."""
    m = np.abs(disp).max(axis=1) > 1e-6
    k = np.flatnonzero(m | np.isin(np.arange(len(m)), edges[m[edges].any(1)]))
    b64 = lambda a, t: base64.b64encode(np.asarray(a, t).tobytes()).decode()
    head = {"mesh": True, "key": key, "box": np.asarray(box).tolist()}
    if not len(k):
        return dict(head, disp="", scale=0)
    scale = float(np.abs(disp).max()) / 32767
    return dict(head, scale=scale, idx=b64(k, "<u4"), at=b64(P[k], "<f4"), disp=b64(np.round(disp[k] / scale), "<i2"))


def net(base, frame, disp):
    """The sculpted control points in the world, in mm."""
    return base + sum(disp[..., k:k + 1] * frame[k] for k in range(3))
