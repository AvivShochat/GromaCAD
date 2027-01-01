"""Builds the "organic" feature: the sculpted part of each face is swapped for a sculpted surface, and the part stays an
exact solid. ctx is the rebuild (regen.Studio). Imported only by the FreeCAD engine.

Feature fields: faces (the sculpted faces), patches (one per face: what the window sculpted), cells (detail: cells along
the longer side of the first face), flatRim, softEdges (edges between two sculpted faces may move). A patch has
grid [nu, nv], wrap [closed around u, around v], disp + scale (grid.py decode), size (the face's size when it was sculpted,
so that a resized face stretches the sculpt with it) and, on a flat face, dir (the grid's u direction in the world).
Version 0.1 had one flat face: face, and the patch's fields on the feature itself.

live: the dialog is open. The shape is checked but the part is left as it was, because the window draws the sculpted faces
itself. live.have: keys of the grids the window already has, whose points are not sent again."""
import base64
import hashlib
import math
import re
from collections import Counter

import numpy as np
import FreeCAD  # noqa: F401  (before Part)
import Part
from groma_sdk import FeatureError, V, is_planar, plane_frame_from_face

from . import grid, trimesh

SIDE_TOL = 1e-6
FIT_TOL = 0.02          # how far (mm) the grid's own surface may be from a curved face before it is refused
CROSSES = "The sculpted surface runs through itself or another face of the part. Undo the last stroke or smooth it there"
LOOSE_TOL = 1e-3        # second try on parts whose edges don't lie exactly on their faces
MOVED = 1e-6


# ------------------------------------------------------------------ where a grid lies
def _straight(e):
    return e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment")


def _u_direction(face, n, want):
    """The grid's u direction: along a straight side of the face, so that a rectangle's sides are the grid's sides.
    want: the direction it was sculpted with; the side nearest to it is kept when the face is resized."""
    sides = []
    for e in face.OuterWire.Edges:
        if _straight(e):
            d = e.Vertexes[-1].Point - e.Vertexes[0].Point
            if d.Length > 1e-6:
                sides.append((d.Length, d.normalize()))
    if want is not None:
        want = want - n * want.dot(n)
        want = want.normalize() if want.Length > 0.1 else None
    if want is not None:
        near = max((abs(d.dot(want)) for _, d in sides), default=0)
        if near > math.cos(math.radians(10)):
            d = next(d for _, d in sides if abs(d.dot(want)) > near - 1e-9)
            return d if d.dot(want) > 0 else d * -1.0
        return want
    if not sides:
        return plane_frame_from_face(face)[1]
    d = max(sides, key=lambda s: round(s[0], 4))[1]
    k = max(range(3), key=lambda i: round(abs(d[i]), 6))       # the same direction whichever way the edge runs
    return d if d[k] > 0 else d * -1.0


def _join(parts):
    """The sampled edges of a wire as one loop; each piece is turned around where it was sampled the wrong way."""
    out = []
    for xy in parts:
        gap = lambda p, q: np.hypot(*(p - q))
        if out and gap(xy[0], out[-1][-1]) > gap(xy[-1], out[-1][-1]):
            xy = xy[::-1]
        if len(out) == 1 and gap(xy[0], out[0][-1]) > 1e-4:       # the first edge ran the wrong way
            out[0] = out[0][::-1]
            if gap(xy[0], out[0][-1]) > gap(xy[-1], out[0][-1]):
                xy = xy[::-1]
        out.append(xy)
    return np.concatenate([p[:-1] for p in out])


def _samples(e, step):
    return max(2 if _straight(e) else 17, int(math.ceil(e.Length / step)) + 1)


class Sheet:
    """A face as the grid sees it: a map from the unit square to the face, its outline there, and its size in mm."""

    def __init__(self, face, want, step):
        self.face = face
        self.flat = is_planar(face)
        self.wrap = (False, False)
        (self._plane if self.flat else self._curved)(want, step)
        if self.size.min() < 0.05:
            raise FeatureError("This face is too narrow to sculpt")

    def _plane(self, want, step):
        face = self.face
        n = face.normalAt(*[sum(face.ParameterRange[k:k + 2]) / 2.0 for k in (0, 2)])
        n.normalize()
        u = _u_direction(face, n, want)
        v = n.cross(u)
        xy = lambda e: np.array([(p.dot(u), p.dot(v)) for p in e.discretize(_samples(e, step))])
        loops, lines = [], []
        for w in face.Wires:
            parts = []
            for e in w.OrderedEdges:
                q = xy(e)
                parts.append(q[::-1] if e.Orientation == "Reversed" else q)
                if _straight(e):
                    lines.append(q)
            loops.append(_join(parts))
        every = np.concatenate(loops)
        lo, hi = every.min(axis=0), every.max(axis=0)
        diag = face.BoundBox.DiagonalLength
        # a side made by a straight edge is exact; one that a curve bulges out to gets a little room
        for k in (0, 1):
            for side, sign in ((lo, -1), (hi, 1)):
                if not any(np.abs(q[:, k] - side[k]).max() < SIDE_TOL for q in lines):
                    side[k] += sign * 0.01 * diag
        self.size = hi - lo
        o = u * float(lo[0]) + v * float(lo[1]) + n * face.CenterOfMass.dot(n)
        self.dir = [u.x, u.y, u.z]
        self.loops = [(lp - lo) / self.size for lp in loops]
        self.edges = [(e, (xy(e) - lo) / self.size) for e in face.Edges]
        O, U, W = (np.array([p.x, p.y, p.z]) for p in (o, u * float(self.size[0]), v * float(self.size[1])))
        self.param = lambda p: (np.array([p.dot(u), p.dot(v)]) - lo) / self.size
        self.at = lambda a, b: O + np.asarray(a)[:, None, None] * U + np.asarray(b)[None, :, None] * W

    def _curved(self, want, step):
        face = self.face
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = (u0 + u1) / 2, (v0 + v1) / 2
        S = face.Surface
        d = S.normal(um, vm) if hasattr(S, "normal") else face.normalAt(um, vm)
        self.dir = None
        turn = d.dot(face.normalAt(um, vm)) < 0          # the grid's normal must point out of the part
        lo, span = np.array([u0, v1 if turn else v0]), np.array([u1 - u0, v0 - v1 if turn else v1 - v0])
        val = face.valueAt

        def at(a, b):
            U, W = lo[0] + np.asarray(a) * span[0], lo[1] + np.asarray(b) * span[1]
            return np.array([[tuple(val(float(x), float(y))) for y in W] for x in U])
        self.at = at
        # where a point of the face is in the unit square (a closed direction may answer a turn off)
        per = [S.UPeriod() if getattr(S, "isUPeriodic", lambda: False)() else 0, S.VPeriod() if getattr(S, "isVPeriodic", lambda: False)() else 0]

        def param(p):
            q = np.array(S.parameter(p))
            for k, (a, b) in enumerate(((u0, u1), (v0, v1))):
                if per[k]:
                    q[k] = a + (q[k] - a) % per[k]
            return (q - lo) / span
        self.param = param
        m = np.linspace(0, 1, 25)
        q = at(m, m)
        self.size = np.array([np.linalg.norm(np.diff(q, axis=0), axis=2).sum(0).max(), np.linalg.norm(np.diff(q, axis=1), axis=2).sum(1).max()])
        self.wrap = tuple(self._closed(k) for k in (0, 1))

        def uv(e):
            c = face.curveOnSurface(e)
            if not c:
                raise FeatureError("This face's outline can't be read, so it can't be sculpted")
            k = 17 if e.Length < 1e-9 else _samples(e, step)
            return (np.array([(q.x, q.y) for q in (c[0].value(float(t)) for t in np.linspace(c[1], c[2], max(k, 9)))]) - lo) / span
        self.loops = []
        self.edges = [(e, uv(e)) for e in face.Edges]
        for w in face.Wires:
            self.loops.append(_join([uv(e)[::-1] if e.Orientation == "Reversed" else uv(e) for e in w.OrderedEdges]))

    def _closed(self, k):
        """Closed around direction k, and smooth across the seam."""
        m, h = np.linspace(0.05, 0.95, 7), 1e-4
        ends = lambda *t: (lambda q: q if k == 0 else q.swapaxes(0, 1))(self.at(t, m) if k == 0 else self.at(m, t))
        a, b, y, z = ends(0, h, 1 - h, 1)
        tol = 1e-5 + 1e-6 * self.size.max()
        if np.abs(a - z).max() > tol:
            return False
        d0, d1 = b - a, z - y
        big = max(np.linalg.norm(d0, axis=1).max(), 1e-12)
        return bool(np.linalg.norm(d0 - d1, axis=1).max() < 0.02 * big)


class Patch:
    """A sculpted face: its sheet, the grid on it, the locked points and the sculpt."""

    def __init__(self, sheet, cells, data):
        self.sheet, self.cells, self.wrap, self.data = sheet, cells, sheet.wrap, data
        self.size = sheet.size
        unit = np.array(cells, float)
        self.loops = [self._snap(lp * unit) for lp in sheet.loops]
        self.edges = [(e, self._snap(q * unit)) for e, q in sheet.edges]
        ev = lambda a, b: sheet.at(np.asarray(a) / cells[0], np.asarray(b) / cells[1])
        self.base = grid.interpolate(ev, cells, self.wrap)
        if not sheet.flat:
            self.base_error(ev)
        else:
            self.err = 0.0
        self.frame = grid.frames(self.base, cells, self.wrap)
        self.cover = grid.side_cover(self.loops, cells)
        self.free = {}           # side -> (other patch, its side, runs the other way), where the edge may move
        self.plain = all(grid.on_sides(lp, cells).any(axis=0).all() for lp in self.loops)
        self.disp = np.zeros(self.base.shape)

    def base_error(self, ev):
        a, b = (np.unique(np.round(np.linspace(0.5, s - 0.5, min(s, 40)) * 2) / 2) for s in self.cells)
        self.err = float(np.abs(grid.evaluate(self.base, a, b, self.cells, self.wrap) - ev(a, b)).max())

    def _snap(self, lp):
        """Rounding must not put an outline along a side a hair inside it."""
        for k, s in enumerate(self.cells):
            lp[np.abs(lp[:, k]) < 1e-5, k] = 0.0
            lp[np.abs(lp[:, k] - s) < 1e-5, k] = float(s)
        return lp

    def lock_points(self, flat_rim):
        self.lock = grid.lock_mask(self.loops, *self.cells, flat_rim, self.wrap, self.free)

    def row(self, side, A):
        """The outer row of points at a side."""
        return A[(0, -1)[side % 2]] if side < 2 else A[:, (0, -1)[side % 2]]

    def load(self):
        """The sculpt from the document, stretched to the face's present size. -> how many points had to be eased back"""
        d = self.data
        try:
            disp = grid.decode(d.get("disp"), d.get("scale") or 0, *self.lock.shape)
        except ValueError as e:
            raise FeatureError(str(e))
        was = d.get("size")
        if was and min(was) > 0:
            disp = disp * [self.size[0] / was[0], self.size[1] / was[1], 1.0]
        self.disp, lost = grid.hold(disp, self.lock, self.wrap)
        return lost

    def surface(self, P):
        S = Part.BSplineSurface()
        knots, mults = [], []
        for ax, s in enumerate(self.cells):
            knots.append([float(i) for i in range(s + 1)])
            mults.append([1] * (s + 1) if self.wrap[ax] else [4] + [1] * (s - 1) + [4])
            if self.wrap[ax]:
                P = np.roll(P, 1, axis=ax)       # the kernel's first point sits at knot -1
        S.buildFromPolesMultsKnots([[V(*p) for p in r] for r in P.tolist()], *mults, *knots, *map(bool, self.wrap), 3, 3)
        return S

    def key(self):
        h = hashlib.sha1(np.round(self.base, 4).tobytes() + self.lock.tobytes())
        return h.hexdigest()[:16]


def _patches_of(f):
    """[(face ref, data)] from the feature, also as version 0.1 wrote it."""
    if f.get("faces") is None and f.get("face"):
        return [(f["face"], f)]
    data = f.get("patches") or []
    return [(r, (data[k] if k < len(data) else None) or {}) for k, r in enumerate(f.get("faces") or [])]


def _corners(sh):
    q = sh.at((0, 0.5, 1), (0, 0.5, 1))
    return [q[0], q[2], q[:, 0], q[:, 2]]        # start, middle and end of each side


def _same_side(a, b):
    """0: not the same edge, 1: the same, -1: the same, running the other way"""
    if np.abs(a - b).max() < 1e-4:
        return 1
    return -1 if np.abs(a - b[::-1]).max() < 1e-4 else 0


def lay_out(items, f):
    """The patches [Patch or FeatureError] for [(face, data)]. All grids have about the same cell size, and faces that share
    a whole side get the same number of cells along it, which is what lets that edge move."""
    detail = int(f.get("cells") or 64)
    sheets, out, cell = [], [], None
    for face, data in items:
        try:
            d = data.get("dir")
            sheets.append(Sheet(face, V(*d) if d else None, face.BoundBox.DiagonalLength / min(1000.0, detail * 6.0)))
        except FeatureError as e:
            sheets.append(e)
    done = []
    order = sorted(range(len(items)), key=lambda k: not (items[k][1].get("grid") and items[k][1].get("disp")))
    out = [None] * len(items)
    first = next((s for s in sheets if isinstance(s, Sheet)), None)
    if first is not None:
        cell = first.size.max() / min(grid.MAX_CELLS, max(8, detail))
    for k in order:
        sh, data = sheets[k], items[k][1]
        if not isinstance(sh, Sheet):
            out[k] = sh
            continue
        g, was = data.get("grid"), data.get("wrap") or [False, False]
        if g and data.get("disp"):
            if [bool(x) for x in was] != list(sh.wrap):
                out[k] = FeatureError("A sculpted face is no longer the same kind of face, so the sculpt can't be put on it")
                continue
            cells = [grid.cells_of(int(g[i]), sh.wrap[i]) for i in (0, 1)]
        else:
            cells = [int(min(grid.MAX_CELLS, max(8 if sh.wrap[i] else grid.MIN_CELLS, round(sh.size[i] / cell)))) for i in (0, 1)]
            mine = _corners(sh)
            for other, cs, theirs in done:
                for a in range(4):
                    for b in range(4):
                        if _same_side(mine[a], theirs[b]) and sh.wrap[1 - a // 2] == other.wrap[1 - b // 2]:
                            cells[1 - a // 2] = cs[1 - b // 2]
        if not all(grid.MIN_CELLS <= c <= grid.MAX_CELLS for c in cells):
            out[k] = FeatureError("The sculpted grid has a wrong size")
            continue
        done.append((sh, cells, _corners(sh)))
        p = Patch(sh, tuple(cells), data)
        if p.err > FIT_TOL:
            p = FeatureError("This face bends too sharply for the grid: choose a finer detail")
        out[k] = p
    good = [p for p in out if isinstance(p, Patch)]
    if f.get("softEdges"):
        for i, p in enumerate(good):
            for q in good[i + 1:]:
                _link(p, q)
    for p in good:
        p.lock_points(bool(f.get("flatRim")))
    # a shared edge moves only where both faces let it
    for p in good:
        for side, (q, qs, rev) in p.free.items():
            a, b = p.row(side, p.lock), q.row(qs, q.lock)
            a |= b[::-1] if rev else b
            b |= a[::-1] if rev else a
    return out


def _link(p, q):
    for a in range(4):
        for b in range(4):
            if a in p.free or b in q.free or min(p.cover[a], q.cover[b]) < 1 - 1e-6 or p.wrap[a // 2] or q.wrap[b // 2]:
                continue
            if p.wrap[1 - a // 2] != q.wrap[1 - b // 2]:
                continue
            x, y = p.row(a, p.base), q.row(b, q.base)
            if len(x) != len(y):
                continue
            # a closed row starts at the seam: turned around it is point 0, last, last but one ...
            for rev, z in ((False, y), (True, y[::-1])):
                if not (rev and p.wrap[1 - a // 2]) and np.abs(x - z).max() < 1e-4:
                    p.free[a], q.free[b] = (q, b, rev), (p, a, rev)
                    return


# ------------------------------------------------------------------ into the solid
def _pieces(face, edges, tol):
    """The face split by edges."""
    _, m = face.generalFuse(edges, tol)
    return [x for p in m[0] for x in p.Faces if _inner(x)] if m else []


def _inner(piece):
    """A point well inside a piece of a face, None for a speck: the middle of its parameter range or, where that is outside
    or near the outline, the middle of its biggest triangle (slow on a detailed sculpt)."""
    a, b, c, d = piece.ParameterRange
    at = [(a + (b - a) * x, c + (d - c) * y) for x, y in ((0.5, 0.5), (0.47, 0.5), (0.53, 0.5), (0.5, 0.47), (0.5, 0.53))]
    if all(piece.isPartOfDomain(*q) for q in at):
        return piece.valueAt(*at[0])
    # of a copy: a coarse mesh left on the face itself would make its bounding box rough
    pts, tri = piece.copy().tessellate(max(piece.BoundBox.DiagonalLength / 200.0, 1e-4))
    if not tri:
        return None
    best = max(tri, key=lambda t: (pts[t[1]] - pts[t[0]]).cross(pts[t[2]] - pts[t[0]]).Length)
    return (pts[best[0]] + pts[best[1]] + pts[best[2]]) * (1 / 3.0)


def _in_grid(S, pt):
    return np.array(S.parameter(pt))


def new_faces(p, P, box, tol):
    """The faces that replace p's face. box: (a0, a1, b0, b1) in cells, the part to swap; the rest of the face stays as it
    is. None: swap the whole face."""
    face, (su, sv) = p.sheet.face, p.cells
    moving = [k for k in p.free if np.abs(p.row(k, p.disp)).max() > MOVED]
    S = p.surface(P)
    keep = []
    # edges of the outline that the sculpt leaves alone; the seam of a tube is no outline
    seam = lambda q: any(p.wrap[k // 2] and on.all() for k, on in enumerate(grid.on_sides(q, p.cells)))
    fixed = [(e, q) for e, q in p.edges if e.Length > 1e-7 and not seam(q) and not any(grid.on_sides(q, p.cells)[k].all() for k in moving)]
    if box is not None:
        a0, a1, b0, b1 = box
        S.segment(float(a0), float(a1), float(b0), float(b1))
        whole = S.toShape()
        base = p.surface(p.base)
        base.segment(float(a0), float(a1), float(b0), float(b1))
        on_side = [a0 == 0 and not p.wrap[0], a1 == su and not p.wrap[0], b0 == 0 and not p.wrap[1], b1 == sv and not p.wrap[1]]
        iso = [base.uIso(float(a0)), base.uIso(float(a1)), base.vIso(float(b0)), base.vIso(float(b1))]
        full = [p.wrap[k] and (b - a) == s for k, (a, b, s) in enumerate(((a0, a1, su), (b0, b1, sv)))]
        cuts = [c.toShape() for k, c in enumerate(iso) if not full[k // 2] and not (on_side[k] and p.cover[k] > 1 - 1e-6)]
        if not cuts:
            return new_faces(p, P, None, tol)
        cut = _pieces(face, cuts, tol)
        for x in cut:
            a, b = p.sheet.param(_inner(x)) * [su, sv]
            a, b = (a0 + (a - a0) % su if p.wrap[0] else a), (b0 + (b - b0) % sv if p.wrap[1] else b)
            if not (a0 < a < a1 and b0 < b < b1):
                keep.append(x)
        if not keep or len(keep) == len(cut):    # nothing cut out: the sculpt would be lost without a word
            raise FeatureError("The sculpted area could not be cut out of the face")
        if len(keep) > 1 + any(full):            # it would leave the face in crumbs
            return new_faces(p, P, None, tol)
        near = lambda q: ((((q[:, 0] - a0) % su if p.wrap[0] else q[:, 0] - a0) < a1 - a0 - 1e-6) & (((q[:, 0] - a0) % su if p.wrap[0] else q[:, 0] - a0) > 1e-6)
                          & (((q[:, 1] - b0) % sv if p.wrap[1] else q[:, 1] - b0) < b1 - b0 - 1e-6) & (((q[:, 1] - b0) % sv if p.wrap[1] else q[:, 1] - b0) > 1e-6)).any()
        trim = [e for e, q in fixed if near(q)]
    else:
        whole = S.toShape()
        trim = [] if p.plain else [e for e, _ in fixed]
    if not trim:
        return keep + whole.Faces
    # split by the outline's edges, not by a prism: a sculpt may hang over the outline
    got = []
    for x in _pieces(whole.Faces[0], trim, tol):
        a, b = _in_grid(S, _inner(x))
        if grid.inside(np.array([[a % su if p.wrap[0] else a, b % sv if p.wrap[1] else b]]), p.loops)[0]:
            got.append(x)
    if not got:
        raise FeatureError("The sculpted surface could not be fitted to the face's outline")
    return keep + got


def swap_faces(solid, swaps, tol, fuse=True):
    """The solid with faces replaced: swaps = [(face, its new faces)], which have the same outlines.
    fuse: when sewing leaves it open, spend the time on a general fuse."""
    shells = []
    for sh in solid.Shells:
        rest, new = list(sh.Faces), []
        for old, faces in swaps:
            n = len(rest)
            rest = [x for x in rest if not x.isSame(old)]
            if len(rest) < n:
                new += faces
        if new:
            c = Part.makeCompound(rest + new)
            c.sewShape(tol)
            if fuse and (len(c.Shells) != 1 or not c.Shells[0].isClosed()):
                # sewing can't join two rims that are each one closed edge (the end of a tube); a general fuse can
                c, pieces = new[0].generalFuse(new[1:] + rest, tol)
                if any(len(m) != 1 for m in pieces):        # faces that cross come out cut up, and sew into a broken solid
                    raise FeatureError(CROSSES)
                c = Part.makeCompound(c.Faces)
                c.sewShape(tol)
            if len(c.Shells) != 1 or not c.Shells[0].isClosed():
                raise FeatureError("The sculpted surface does not close the part")
            shells.append(c.Shells[0])
        else:
            shells.append(sh)
    s = Part.makeSolid(Part.makeCompound(shells)) if len(shells) > 1 else Part.Solid(shells[0])
    if s.Volume < 0:
        s.reverse()
    s.limitTolerance(1e-6)       # an edge split from the surface can miss it by a hair more than the kernel's 1e-7
    return s


def _boxes(patches):
    """Which cells of each patch to swap: the sculpted ones. Two faces with a moved edge between them swap the same stretch
    of it. None where that is (nearly) the whole face."""
    use = []
    for p in patches:
        r = grid.reach(np.abs(p.disp).max(axis=2) > MOVED, p.wrap)
        use.append([r.any(axis=1), r.any(axis=0)])
    for _ in patches:
        for i, p in enumerate(patches):
            for side, (q, qs, rev) in p.free.items():
                j = next((j for j, x in enumerate(patches) if x is q), None)
                if j is None or not np.abs(p.row(side, p.disp)).max() > MOVED:
                    continue
                a, b = use[i][1 - side // 2], use[j][1 - qs // 2]
                a |= b[::-1] if rev else b
                b |= a[::-1] if rev else a
    out = []
    for p, u in zip(patches, use):
        (a0, a1), (b0, b1) = (grid.span(x, w) for x, w in zip(u, p.wrap))
        out.append(None if (a1 - a0) * (b1 - b0) > 0.8 * p.cells[0] * p.cells[1] else (a0, a1, b0, b1))
    return out


def sculpt(solid, patches):
    """The solid with the patches' sculpts."""
    nets = [grid.net(p.base, p.frame, p.disp) for p in patches]
    for i, p in enumerate(patches):              # both faces must have exactly the same moved edge
        for side, (q, qs, rev) in p.free.items():
            j = next((j for j, x in enumerate(patches) if x is q), None)
            if j is not None and j > i:
                a, b = p.row(side, nets[i]), q.row(qs, nets[j])
                m = (a + (b[::-1] if rev else b)) / 2
                a[...] = m
                b[...] = m[::-1] if rev else m
    tol = max([1e-5] + [3 * p.err for p in patches])
    whole = [None] * len(patches)
    boxes = _boxes(patches)
    tries = [(boxes, tol), (whole, tol)] if any(boxes) else [(whole, tol)]
    if tol < LOOSE_TOL:              # imported parts: a face's edges can lie further off it than that
        tries += [(bx, LOOSE_TOL) for bx, _ in tries]
    for k, (bx, t) in enumerate(tries):
        last = k == len(tries) - 1
        try:
            s = swap_faces(solid, [(p.sheet.face, new_faces(p, P, b, t)) for p, P, b in zip(patches, nets, bx)], t,
                           last or bx is whole or any(any(p.wrap) for p in patches))
            if s.isValid() or last:
                return s
        except Exception as e:       # the kernel could not cut the sculpted area out: swap the whole face
            if last:
                if isinstance(e, FeatureError):
                    raise
                raise FeatureError("The sculpted surface could not be fitted to the part here")


def _faults(solid, box):
    """{kind: how many} of what the kernel's checker finds on the faces that reach into the box."""
    fs = [f for f in solid.Faces if f.BoundBox.intersect(box)]
    try:
        Part.makeCompound(fs).check(True)
        return {}
    except Exception as e:
        return Counter(re.findall(r"BOPAlgo[_ ](\w+)", str(e))) or Counter(["other"])


def check(solid, was=None, patches=()):
    """Refuse a sculpt that passes through itself or through the rest of the part. Only the faces near the sculpted area are
    looked at, and imported parts often have faults of their own there: those don't count against the sculpt."""
    if not solid.isValid() or solid.Volume < 1e-9:
        raise FeatureError(CROSSES)
    box = solid.BoundBox
    if patches:
        box = FreeCAD.BoundBox()
        for p in patches:            # the surface stays inside the hull of its control points
            m = np.abs(p.disp).max(axis=2) > MOVED
            if not m.any():
                continue
            k = [np.flatnonzero(m.any(axis=1 - ax)) for ax in (0, 1)]
            a, b = (slice(None) if w else slice(max(x[0] - 3, 0), x[-1] + 4) for x, w in zip(k, p.wrap))
            pts = grid.net(p.base, p.frame, p.disp)[a, b].reshape(-1, 3)
            box.add(V(*pts.min(axis=0)))
            box.add(V(*pts.max(axis=0)))
        if not box.isValid():
            return
        box.enlarge(1e-3)
    for f in solid.Faces:            # a broken solid can pass for a valid one, but it has no inside next to its faces
        if f.Surface.TypeId == "Part::GeomBSplineSurface" and f.BoundBox.intersect(box):
            at = _inner(f)
            if at is None:                   # a speck of an imported part
                continue
            n = f.normalAt(*f.Surface.parameter(at)) * 2e-3
            at = f.Surface.value(*f.Surface.parameter(at))
            if solid.isInside(at + n, 1e-6, False) == solid.isInside(at - n, 1e-6, False):
                raise FeatureError(CROSSES)
    new = _faults(solid, box)
    if new and was is not None:
        old = _faults(was, box)
        new = {k: n for k, n in new.items() if n > old.get(k, 0)}
    if "SelfIntersect" in new:
        raise FeatureError(CROSSES)
    if new:
        raise FeatureError("The sculpted surface does not make a clean solid here. Undo the last stroke or smooth it a little")


# ------------------------------------------------------------------ the feature
def _packed(*arrays):
    return base64.b64encode(b"".join(np.asarray(a, "<f4").tobytes() for a in arrays)).decode()


def _for_window(p, ref, have):
    c = p.sheet.face.CenterOfMass
    nu, nv = p.lock.shape
    out = {"key": p.key(), "part": ref["part"], "c": [c.x, c.y, c.z], "size": [float(x) for x in p.size], "grid": [nu, nv],
           "wrap": [bool(x) for x in p.wrap], "dir": p.sheet.dir}
    if out["key"] not in have:
        out.update(lock="".join("1" if x else "0" for x in p.lock.ravel()), points=_packed(p.base, p.frame[0], p.frame[2]),
                   plain=p.plain, loops=[np.round(lp, 5).ravel().tolist() for lp in p.loops])
    return out


_LAST = []          # [(solid, what was sculpted on it, result)]: accepting the dialog reuses what the last check built


def _built(solid, patches):
    h = hashlib.sha1()
    for p in patches:
        h.update(p.key().encode() + p.disp.tobytes() + repr(sorted(p.free)).encode())
    for was, key, done in _LAST:
        if key == h.digest() and was.isSame(solid):
            return done
    s = sculpt(solid, patches)
    check(s, solid, patches)
    _LAST.append((solid, h.digest(), s))
    del _LAST[:-4]
    return s


def _meshed(solid, region):
    """The same for a region of triangles."""
    h = hashlib.sha1(region.key().encode() + region.disp.tobytes()).digest()
    for was, key, done in _LAST:
        if key == h and was.isSame(solid):
            return done
    s = trimesh.sculpt(region.on(solid))
    _LAST.append((solid, h, s))
    del _LAST[:-4]
    return s


def _regions(ctx, faces, items, f):
    """{item number: Region, or the number of the item that has the same region} for the faces that are triangles of a mesh."""
    out, had = {}, {}
    for k, (face, (ref, d)) in enumerate(zip(faces, items)):
        if not is_planar(face):
            continue
        start = 0
        for j, s in enumerate(ctx.parts[ref["part"]].Solids):
            number = trimesh.region_of(s, face)
            if number is not None:
                at = (ref["part"], j, number)
                if at in had:
                    out[k] = had[at]
                    break
                had[at] = k
                out[k] = r = trimesh.Region(s, number, d, int(f.get("cells") or 64))
                r.start = start
                r.load()
                break
            start += len(s.Faces)
    return out


def f_organic(ctx, f):
    items = _patches_of(f)
    if not items:
        if f.get("live"):
            ctx.tools["#" + f["id"]] = {"patches": [], "links": [], "cells": int(f.get("cells") or 64)}
            return
        raise FeatureError("Brush on a part to sculpt it")
    live = f.get("live")
    have = set(live.get("have") or []) if isinstance(live, dict) else set()
    faces = [ctx.resolve_face(ref) for ref, _ in items]
    for ref, _ in items:
        if not ctx.parts[ref["part"]].Solids:
            raise FeatureError("This part is an open surface, not a solid, so it can't be sculpted")
    regions = _regions(ctx, faces, items, f)
    at = [k for k in range(len(items)) if k not in regions]
    patches = [regions.get(k) for k in range(len(items))]
    for k, p in zip(at, lay_out([(faces[k], items[k][1]) for k in at], f)):
        patches[k] = p
    shown, eased = [], False
    for k, (p, (ref, d)) in enumerate(zip(patches, items)):
        if k in regions:
            if isinstance(p, int):
                shown.append({"same": p, "part": ref["part"]})
            else:
                shown.append(p.for_window(ref, have, p.start) if live else None)
            continue
        bad = str(p) if isinstance(p, FeatureError) else "The grid is too coarse for this face: choose a finer detail" if p.lock.all() else None
        if bad:
            if not live and (d.get("disp") or len(items) == 1):
                raise FeatureError(bad)
            shown.append({"error": bad, "part": ref["part"]})
            continue
        lost = p.load()
        w = _for_window(p, ref, have) if live else None
        if lost and live:                 # the window goes on from the eased sculpt
            text, scale = grid.encode(p.disp)
            w["eased"] = {"disp": text, "scale": scale, "grid": list(p.lock.shape), "size": w["size"]}
        eased |= bool(lost)
        shown.append(w)
    if live:
        num = {id(p): k for k, p in enumerate(patches)}
        links = [[k, a, num[id(q)], b, rev] for k, p in enumerate(patches) if isinstance(p, Patch) for a, (q, b, rev) in p.free.items() if num[id(q)] > k]
        ctx.tools["#" + f["id"]] = {"patches": shown, "links": links, "cells": int(f.get("cells") or 64)}
    elif eased:
        ctx.notes[f["id"]] = "The face's outline changed, so the sculpt was eased back next to it. Open it to touch it up"
    by_part = {}
    for p, (ref, _) in zip(patches, items):
        if isinstance(p, Patch) and np.abs(p.disp).max() > MOVED:
            by_part.setdefault(ref["part"], []).append(p)
        elif isinstance(p, trimesh.Region) and p.moved().any():
            by_part.setdefault(ref["part"], []).append(p)
    for pid, ps in by_part.items():
        part = ctx.parts[pid]
        solids, left = [], list(ps)
        for s in part.Solids:
            nets = [p for p in left if isinstance(p, trimesh.Region) and p.solid.isSame(s)]
            mine = [p for p in left if isinstance(p, Patch) and any(x.isSame(p.sheet.face) for x in s.Faces)]
            left = [p for p in left if p not in mine and p not in nets]
            if mine:
                s = _built(s, mine)
            for r in nets:
                s = _meshed(s, r)
            solids.append(s)
        if left:
            raise FeatureError("The sculpted face is no longer part of a solid")
        if not live:
            ctx.set_part_result(pid, solids[0] if len(solids) == 1 else Part.makeCompound(solids))
