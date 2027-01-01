"""Builds the "photo" feature: a picture file put on a part. ctx is the rebuild (regen.Studio). Imported only by the
FreeCAD engine.

Feature fields: file (a PNG in documents/_files), aspect (its width / height), faces (the faces it goes on), at (the point
of a curved face that was clicked), direction (optional: what it is projected along), style ("project": straight on,
"wrap": rolled around a cylinder or cone), width, x, y (from the middle of the face), angle, mirror,
look ("picture": only seen on the surface, "relief": shades become heights, "cut": a sharp shape), op (add / remove),
depth, base (the height of the lowest shade), invert, contrast, smooth (mm), detail (cells along the longer side, 0:
chosen from the size), outline ("full", "oval"), threshold (cut), colours (show the picture on a relief too).

Everything is laid out in the picture's own plane, in mm from its centre. Map turns that into places on the part: flat
along a direction, or unrolled from a cylinder or cone. A relief is one smooth spline surface over a grid of heights,
closed into a solid that starts a little inside the part, so joining it to the part only ever cuts its side walls."""
import functools
import math
import os

import numpy as np
import FreeCAD  # noqa: F401  (before Part)
import Part
from groma_sdk import FeatureError, UserError, V, files_dir, is_planar, report_progress

from . import raster

Vec2 = FreeCAD.Base.Vector2d
CYL, CONE = "Part::GeomCylinder", "Part::GeomCone"
INSET = 0.05              # mm, see _inset
AUTO_CELL = 0.4           # mm: about what a 3D printer's nozzle can show
CELLS = (60, 200, 320)    # fewest and most that are chosen automatically, and the most that can be asked for
TRACE = 360               # grid lines along the longer side when an outline is traced
MAX_SHAPES = 300          # outlines of a cut-out; the smallest ones beyond that are left out
STEEP = 0.15              # a surface turned further away than this (cosine) gets nothing when projecting


def xyz(v):
    return np.array((v.x, v.y, v.z))


def unit(a):
    return a / max(np.linalg.norm(a), 1e-12)


@functools.lru_cache(maxsize=4)
def _picture(path, stamp, contrast):
    with open(path, "rb") as fh:
        return raster.shades(raster.read_png(fh.read()), contrast)


def num(f, key, default=0.0):
    v = f.get(key)
    return float(default if v is None else v)


# ------------------------------------------------------------------ where the picture lies
class Map:
    """Places the picture on the part. ab: mm from the picture's centre (a to its right, b up); lift: mm out of the part."""

    def __init__(self, faces, f, direction=None):
        face = faces[0]
        srf = face.Surface
        at = V(*f["at"]) if f.get("at") and not is_planar(face) else None
        self.kind = "plane"
        if is_planar(face):
            u0, u1, v0, v1 = face.ParameterRange
            n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            o = face.CenterOfMass
        else:
            uv = srf.parameter(at) if at else None
            if uv is None or srf.TypeId not in (CYL, CONE) and not face.isPartOfDomain(*uv):
                u0, u1, v0, v1 = face.ParameterRange
                uv = ((u0 + u1) / 2, (v0 + v1) / 2)
            if srf.TypeId in (CYL, CONE):       # the click says which way round; along the axis it starts in the middle
                uv = (uv[0], sum(face.ParameterRange[2:]) / 2)
            o, n = face.valueAt(*uv), face.normalAt(*uv)
            if srf.TypeId in (CYL, CONE) and f.get("style", "wrap") == "wrap":
                self.kind = "cylinder" if srf.TypeId == CYL else "cone"
        if direction is not None and self.kind == "plane":
            n = direction if direction.dot(n) >= 0 else direction * -1.0
        self.o, self.n = xyz(o), unit(xyz(n))
        up = np.array((0.0, 0.0, 1.0)) if abs(self.n[2]) < 0.9 else np.array((0.0, 1.0, 0.0))
        self.y = unit(up - self.n * up.dot(self.n))
        self.x = np.cross(self.y, self.n)
        self.dx, self.dy = num(f, "x"), num(f, "y")
        self.angle = num(f, "angle")
        c, s = math.cos(math.radians(self.angle)), math.sin(math.radians(self.angle))
        self.a = self.x * c + self.y * s         # the picture's right and up, and its centre, in the picture plane
        self.b = self.y * c - self.x * s
        self.c = self.x * self.dx + self.y * self.dy
        if self.kind != "plane":
            self.axis = unit(xyz(srf.Axis))
            base = xyz(srf.Center if self.kind == "cylinder" else srf.Apex)
            foot = base + self.axis * (self.o - base).dot(self.axis)
            self.R = float(np.linalg.norm(self.o - foot))
            if self.kind == "cone" and (foot - base).dot(self.axis) < 0:
                self.axis = -self.axis                 # from the tip to the wide end
            self.r0 = unit(self.o - foot)
            self.s = np.cross(self.axis, self.r0)
            self.out = 1.0 if self.n.dot(self.r0) > 0 else -1.0
            self.foot, self.tip = foot, base
            self.half = abs(srf.SemiAngle) if self.kind == "cone" else 0.0
            if self.kind == "cone":
                self.gen = self.axis * math.cos(self.half) + self.r0 * math.sin(self.half)
                self.rho = float((self.o - self.tip).dot(self.gen))

    def turned(self, ab):
        """(how far round the axis in radians, where along it, distance from the tip) of a wrapped point"""
        q = self.c + ab[..., :1] * self.a + ab[..., 1:] * self.b
        if self.kind == "cylinder":
            return q @ self.s / self.R, q @ self.axis, None
        g, d = self.rho + q @ self.gen, q @ self.s
        return np.arctan2(d, g) / math.sin(self.half), None, np.hypot(g, d)

    def at(self, ab, lift=0.0):
        """Points in space. For a flat map lift may be an array of heights above the picture plane."""
        lift = np.broadcast_to(lift, ab.shape[:-1])[..., None]
        if self.kind == "plane":
            return self.o + self.c + ab[..., :1] * self.a + ab[..., 1:] * self.b + lift * self.n
        t, h, rho = self.turned(ab)
        rad = np.cos(t)[..., None] * self.r0 + np.sin(t)[..., None] * self.s
        if self.kind == "cylinder":
            return self.foot + h[..., None] * self.axis + (self.R + self.out * lift) * rad
        ch, sh = math.cos(self.half), math.sin(self.half)
        return self.tip + rho[..., None] * (ch * self.axis + sh * rad) + self.out * lift * (ch * rad - sh * self.axis)

    def room(self, faces):
        """How far the faces reach to each side of the middle, in the picture's plane: [x0, x1, y0, y1]"""
        P = np.array([tuple(p) for fc in faces for p in fc.tessellate(max(0.05, fc.BoundBox.DiagonalLength * 2e-3))[0]])
        if self.kind == "plane":
            q = P - self.o
        else:
            p = P - self.tip
            h = p @ self.axis
            rad = p - np.outer(h, self.axis)
            t, r = np.arctan2(rad @ self.s, rad @ self.r0), np.linalg.norm(rad, axis=1)
            if self.kind == "cylinder":
                q = np.outer(t * self.R, self.s) + np.outer((P - self.o) @ self.axis, self.axis)
            else:
                rho, phi = h * math.cos(self.half) + r * math.sin(self.half), t * math.sin(self.half)
                q = np.outer(rho * np.sin(phi), self.s) + np.outer(rho * np.cos(phi) - self.rho, self.gen)
        X, Y = q @ self.x, q @ self.y
        return [round(float(v), 4) for v in (X.min(), X.max(), Y.min(), Y.max())]

    def region(self, faces):
        """Flat faces drawn in (a, b) -> the same in space, in the picture's plane"""
        o = self.o + self.c
        m = FreeCAD.Matrix(*[float(v) for v in (self.a[0], self.b[0], self.n[0], o[0], self.a[1], self.b[1], self.n[1], o[1],
                                                self.a[2], self.b[2], self.n[2], o[2], 0, 0, 0, 1)])
        out = []
        for fc in faces:
            g = fc.copy()
            g.Placement = FreeCAD.Placement(m).multiply(g.Placement)
            out.append(g)
        return out

    def for_window(self):
        r = lambda v: [round(float(x), 6) for x in v]
        d = {"map": self.kind, "o": r(self.o), "x": r(self.x), "y": r(self.y), "n": r(self.n), "dx": self.dx, "dy": self.dy, "angle": self.angle}
        if self.kind != "plane":
            d.update(axis=r(self.axis), r0=r(self.r0), R=self.R, out=self.out, tip=r(self.tip), half=self.half)
        return d


# ------------------------------------------------------------------ the surface under a straight projection
def heights(m, faces, ab):
    """How far the faces lie above the picture plane at the points ab [n, m, 2] (NaN: nothing there, or too steep)."""
    shape = ab.shape[:2]
    Z = np.full(shape, np.nan)
    A = m.a, m.b, m.n
    o = m.o + m.c
    da, db = ab[1, 0, 0] - ab[0, 0, 0], ab[0, 1, 1] - ab[0, 0, 1]
    a0, b0 = ab[0, 0]
    for fc in faces:
        tol = max(0.002, min(0.02, fc.BoundBox.DiagonalLength * 1e-4))
        P, T = fc.tessellate(tol)
        if not T:
            continue
        P = np.array([tuple(p) for p in P]) - o
        Q = np.stack([P @ v for v in A], 1)
        Q[:, 0], Q[:, 1] = (Q[:, 0] - a0) / da, (Q[:, 1] - b0) / db
        tri = Q[np.array(T)]
        e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
        nz = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        # the slope, in mm; a triangle's own direction says whether it looks at the picture or away
        w1, w2 = e1 * (da, db, 1), e2 * (da, db, 1)
        nn = np.cross(w1, w2)
        k = int(np.abs(nn).sum(1).argmax())
        mid = V(*[float(x) for x in P[np.array(T[k])].mean(0) + o])
        seen = xyz(fc.normalAt(*fc.Surface.parameter(mid)))
        flip = 1.0 if nn[k] @ [seen @ v for v in A] > 0 else -1.0
        cosine = flip * nn[:, 2] / np.maximum(np.linalg.norm(nn, axis=1), 1e-15)
        lo, hi = np.ceil(tri[:, :, :2].min(1) - 1e-7).astype(int), np.floor(tri[:, :, :2].max(1) + 1e-7).astype(int)
        for k in np.nonzero((cosine > STEEP) & (np.abs(nz) > 1e-12))[0]:
            i0, j0 = max(lo[k, 0], 0), max(lo[k, 1], 0)
            i1, j1 = min(hi[k, 0], shape[0] - 1), min(hi[k, 1], shape[1] - 1)
            if i1 < i0 or j1 < j0:
                continue
            I, J = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
            x, y = I - tri[k, 0, 0], J - tri[k, 0, 1]
            u = (x * e2[k, 1] - y * e2[k, 0]) / nz[k]
            v = (y * e1[k, 0] - x * e1[k, 1]) / nz[k]
            ok = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
            if ok.any():
                z = tri[k, 0, 2] + u * e1[k, 2] + v * e2[k, 2]
                cur = Z[i0:i1 + 1, j0:j1 + 1]
                np.copyto(cur, z, where=ok & ~(cur >= z))
    _exact(m, faces, ab, Z)
    return Z


def _exact(m, faces, ab, Z):
    """The mesh is a few hundredths of a mm off a round face, which shows as flat spots: take a single face's own surface."""
    if len(faces) != 1 or is_planar(faces[0]):
        return
    srf, ok = faces[0].Surface, ~np.isnan(Z)
    Q = m.at(ab)[ok]
    z0 = Z[ok]
    if srf.TypeId in ("Part::GeomSphere", CYL):
        w, d = Q - xyz(srf.Center), m.n
        if srf.TypeId == CYL:
            ax = unit(xyz(srf.Axis))
            w, d = w - np.outer(w @ ax, ax), d - ax * d.dot(ax)
        a, b, c = d.dot(d), w @ d, (w * w).sum(1) - srf.Radius ** 2
        r = np.sqrt(np.maximum(b * b - a * c, 0))
        s = np.stack(((-b - r) / a, (-b + r) / a), 1)
        z = np.take_along_axis(s, np.abs(s - z0[:, None]).argmin(1)[:, None], 1)[:, 0]
        Z[ok] = np.where(np.abs(z - z0) < 0.1, z, z0)
        return
    # any other surface: on a coarse grid by Newton steps along the line, and a smooth correction in between
    step = max(1, max(Z.shape) // 40)
    corr = np.zeros(Z.shape)
    have = np.zeros(Z.shape)
    for i in range(0, Z.shape[0], step):
        for j in range(0, Z.shape[1], step):
            if not ok[i, j]:
                continue
            z, p0 = Z[i, j], m.at(ab[i, j])
            try:
                for _ in range(2):
                    q = V(*(p0 + m.n * z))
                    uv = srf.parameter(q)
                    N = xyz(srf.normal(*uv))
                    z += (xyz(srf.value(*uv)) - xyz(q)).dot(N) / (m.n.dot(N) or 1e9)
            except Exception:
                continue
            if abs(z - Z[i, j]) < 0.1:
                corr[i, j], have[i, j] = z - Z[i, j], 1
    if have.any():
        w = raster.blur(have, step)
        Z += np.where(w > 1e-6, raster.blur(corr, step) / np.maximum(w, 1e-6), 0)


def _fill(Z):
    """Carry the nearest heights on into the empty places, so the surface runs on past the outline it is cut off at."""
    Z = Z.copy()
    if np.isnan(Z).all():
        return np.zeros(Z.shape)
    while np.isnan(Z).any():
        p = np.pad(Z, 1, constant_values=np.nan)
        near = np.stack((p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:], p[:-2, :-2], p[2:, 2:], p[:-2, 2:], p[2:, :-2]))
        n = (~np.isnan(near)).sum(0)
        mean = np.nansum(near, axis=0) / np.maximum(n, 1)
        Z = np.where(np.isnan(Z) & (n > 0), mean, Z)
    return Z


# ------------------------------------------------------------------ outlines
def _wire(P, tol):
    """A closed outline (mm) as a wire: straight pieces as lines, the rest as curves, split where it turns sharply."""
    n = len(P)
    sharp = raster.corners(P)
    cut = sharp or [0]
    edges, ends = [], [V(float(P[k][0]), float(P[k][1]), 0) for k in cut]
    for s, k in enumerate(cut):
        e = cut[(s + 1) % len(cut)]
        idx = np.arange(k, (e if e > k else e + n) + 1) % n
        edges.append(_edge(P[idx], ends[s], ends[(s + 1) % len(cut)], tol, not sharp))
    return Part.Wire(edges)


def _edge(Q, a, b, tol, ring):
    """The points Q, from a to b, as a straight or smooth edge. ring: smooth where the end meets the start, too."""
    d = Q[-1] - Q[0]
    L = np.hypot(*d)
    if L > tol and np.abs((Q[:, 0] - Q[0, 0]) * d[1] - (Q[:, 1] - Q[0, 1]) * d[0]).max() / L < 1.5 * tol:
        return Part.LineSegment(a, b).toShape()
    return _curve(Q, a, b, tol, ring).toShape()


def _curve(Q, a, b, tol, ring):
    """A smooth curve within tol of the points Q, through as few of them as that takes."""
    for step in (24, 12, 6, 3, 1):
        k = max(3 if a.isEqual(b, 1e-9) else 1, -(-(len(Q) - 1) // step))
        at = np.unique(np.rint(np.linspace(0, len(Q) - 1, k + 1)).astype(int))
        pts = [a] + [V(float(x), float(y), 0) for x, y in Q[at[1:-1]]] + [b]
        t = np.concatenate(([0], np.cumsum([max((q - p).Length, 1e-6) for p, q in zip(pts, pts[1:])])))
        c = Part.BSplineCurve()
        if ring:
            c.interpolate(Points=pts[:-1], PeriodicFlag=True)
        else:
            c.interpolate(Points=pts, Parameters=t.tolist())
        if step == 1:
            break
        # how far the points in between are from it (looking a little to both sides along the curve)
        t = np.array(c.getKnots())
        t = t[:len(at)] if len(t) >= len(at) else np.linspace(c.FirstParameter, c.LastParameter, len(at))
        u = np.interp(np.arange(len(Q)), at, t)
        fine = np.linspace(c.FirstParameter, c.LastParameter, 6 * len(Q) // max(1, step // 3) + 1)
        C = np.array([tuple(c.value(float(x)))[:2] for x in fine])
        i = np.clip(np.searchsorted(fine, u), 1, len(fine) - 1)
        d = np.full(len(Q), np.inf)
        for s in range(-8, 9):
            d = np.minimum(d, np.hypot(*(C[np.clip(i + s, 0, len(fine) - 1)] - Q).T))
        if d.max() < tol:
            break
    return c


def regions(field, w, h, tol_cells=0.25):
    """Flat faces in (a, b) where the field [i along a, j along b] over the picture is positive. -> (faces, how many were left out)"""
    n, k = field.shape
    step = np.array((w / (n - 1), h / (k - 1)))
    loops = []
    for L in raster.outlines(field):
        L = (np.roll(L, 1, 0) + 2 * L + np.roll(L, -1, 0)) / 4 if len(L) > 24 and not raster.corners(L) else L
        P = np.clip(L * step - (w / 2, h / 2), (-w / 2, -h / 2), (w / 2, h / 2))
        keep = np.linalg.norm(P - np.roll(P, 1, 0), axis=1) > 1e-4
        P = P[keep]
        A = raster.area(P) if len(P) > 2 else 0
        if len(P) >= 4 and abs(A) > max(0.05, 6 * step[0] * step[1]):
            loops.append((abs(A), P))
    loops.sort(key=lambda q: -q[0])
    wires = []
    for _, P in loops[:MAX_SHAPES]:
        wi = _wire(P, tol_cells * step.min())
        if wi.isClosed():
            wires.append(wi)
    if not wires:
        return [], 0
    face = Part.makeFace(wires, "Part::FaceMakerBullseye")
    return face.Faces, max(0, len(loops) - MAX_SHAPES)


def _grid(w, h, cells, margin=0.0):
    """Points of the picture plane [n, m, 2], evenly spread, `margin` mm past the picture."""
    big = max(w, h)
    n, m = (max(12, int(round(cells * s / big))) for s in (w, h))
    a, b = np.linspace(-w / 2 - margin, w / 2 + margin, n + 1), np.linspace(-h / 2 - margin, h / 2 + margin, m + 1)
    return np.stack(np.meshgrid(a, b, indexing="ij"), -1)


def _greville(n):
    """Where the control points of a clamped cubic spline with n spans lie: a flat grid of them gives a flat surface."""
    return np.concatenate(([0, 1 / 3], np.arange(1, n), [n - 1 / 3, n])) / n


# ------------------------------------------------------------------ solids
def _surface(P):
    n, m = P.shape[0] - 3, P.shape[1] - 3
    knots = lambda k: ([float(i) for i in range(k + 1)], [4] + [1] * (k - 1) + [4])
    (ku, mu), (kv, mv) = knots(n), knots(m)
    S = Part.BSplineSurface()
    S.buildFromPolesMultsKnots([[V(*p) for p in r] for r in P.tolist()], mu, mv, ku, kv, False, False, 3, 3)
    return S


def block(top, bottom, outline=None):
    """The solid between two grids of points: smooth surfaces above and below, straight walls round the sides.
    outline: wires (lists of 2D curves in the surfaces' own coordinates) it ends at instead of the grid's sides."""
    a, b = _surface(top), _surface(bottom)
    walls = []
    if outline is None:
        ends = [a.toShape(), b.toShape()]
        for iso, end in (("uIso", top.shape[0] - 3), ("vIso", top.shape[1] - 3)):
            for e in (0, end):
                walls.append((getattr(a, iso)(float(e)).toShape(), getattr(b, iso)(float(e)).toShape()))
    else:
        ends = [[], []]
        for wire in outline:
            pairs = [(c.toShape(a), c.toShape(b)) for c in wire]
            walls += pairs
            for k in (0, 1):
                ends[k].append(Part.Wire([p[k] for p in pairs]))
        ends = [Part.Face(s, ws[0]).cut([Part.Face(s, w) for w in ws[1:]]) if len(ws) > 1 else Part.Face(s, ws[0]) for s, ws in zip((a, b), ends)]
    sh = Part.Shell([f for e in ends for f in e.Faces] + [f for p in walls for f in Part.makeRuledSurface(*p).Faces])
    if not sh.isClosed():
        sh.sewShape()
    so = Part.Solid(sh)
    if so.Volume < 0:
        so.reverse()
    return so


def _outline2d(face, place):
    """The wires of a flat face in (a, b), outer one first, as 2D curves after place(ab [n, 2]) -> surface coordinates."""
    out = []
    for w in [face.OuterWire] + [w for w in face.Wires if not w.isSame(face.OuterWire)]:
        wire = []
        for e in w.OrderedEdges:
            straight = e.Curve.TypeId.startswith("Part::GeomLine")
            n = 2 if straight else max(9, min(600, 4 * getattr(e.Curve, "NbPoles", 16)))
            t = np.linspace(e.FirstParameter, e.LastParameter, n)
            Q = np.array([tuple(e.valueAt(float(x)))[:2] for x in t])
            uv = place(Q if e.Orientation != "Reversed" else Q[::-1])
            if straight:
                wire.append(Part.Geom2d.Line2dSegment(Vec2(*map(float, uv[0])), Vec2(*map(float, uv[1]))))
            else:
                c = Part.Geom2d.BSplineCurve2d()
                c.interpolate([Vec2(*map(float, q)) for q in uv])
                wire.append(c)
        out.append(wire)
    return out


# ------------------------------------------------------------------ the feature
def _open(f):
    d = files_dir()
    name = f.get("file")
    if not name or not d:
        raise FeatureError("Select a picture")
    path = os.path.join(d, os.path.basename(name))
    if not os.path.isfile(path):
        raise FeatureError("The picture file is missing (%s)" % name)
    try:
        return _picture(path, os.path.getmtime(path), f.get("contrast", True) is not False)
    except UserError as e:
        raise FeatureError(str(e))


def _inset(es, d):
    """A closed outline made of pieces, moved inwards by d. Walls of a relief that almost follow a curved edge of the part
    confuse the kernel, so around a cylinder the relief stops a hair before it."""
    P = np.concatenate([q[:-1] for q in es])
    t = np.roll(P, -1, 0) - np.roll(P, 1, 0)
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)
    P = P + np.stack((-t[:, 1], t[:, 0]), 1) * d * (1 if raster.area(P) > 0 else -1)
    at = np.cumsum([0] + [len(q) - 1 for q in es])
    return [P[np.arange(a, b + 1) % len(P)] for a, b in zip(at, at[1:])]


def _footprint(m, faces, w, h, base):
    """Where the picture lies on the faces. -> (flat faces in (a, b), or None, the same as a field like the outlines' or None)"""
    gone = FeatureError("The picture misses the face: move it, or make it smaller")
    if m.kind != "plane":
        face, srf = faces[0], faces[0].Surface
        try:
            return unrolled(m, face), None
        except FeatureError:
            raise
        except Exception:           # an outline that can't be followed: try the points one by one
            G = _grid(w, h, 160)
            ok = np.array([face.isPartOfDomain(*srf.parameter(V(*p))) for p in m.at(G).reshape(-1, 3)]).reshape(G.shape[:-1])
    else:
        ok = ~np.isnan(base)
    if not ok.any():
        raise gone
    return None, None if ok.all() else raster.blur(ok.astype(float), 3) - 0.62


def unrolled(m, face):
    """The outline of a cylinder's or cone's face, laid flat in the picture's plane, as flat faces in (a, b)."""
    seam = [e for e in face.Edges if e.Degenerated or sum(x.isSame(e) for w in face.Wires for x in w.OrderedEdges) > 1]
    edges = [e for e in face.Edges if not any(e.isSame(x) for x in seam)]
    base = m.foot if m.kind == "cylinder" else m.tip
    loops, rings = [], []
    for chain in Part.sortEdges(edges):
        parts = []
        for e in chain:
            n = 2 if e.Curve.TypeId.startswith("Part::GeomLine") else max(13, min(400, int(e.Length / 0.5)))
            Q = np.array([tuple(p) for p in e.discretize(n)]) - base
            if e.Orientation == "Reversed":
                Q = Q[::-1]
            t = np.unwrap(np.arctan2(Q @ m.s, Q @ m.r0))
            k = Q @ m.axis if m.kind == "cylinder" else np.linalg.norm(Q, axis=1)
            parts.append(np.stack((t, k), 1))
        for i in range(1, len(parts)):            # turned round where sampled the wrong way, and carried on past a full turn
            near = lambda p, q: abs((q[0, 0] - p[-1, 0] + math.pi) % (2 * math.pi) - math.pi) + abs(q[0, 1] - p[-1, 1])
            if i == 1 and min(near(parts[0][::-1], q) for q in (parts[1], parts[1][::-1])) < min(near(parts[0], q) for q in (parts[1], parts[1][::-1])) - 1e-9:
                parts[0] = parts[0][::-1]
            if near(parts[i - 1], parts[i][::-1]) < near(parts[i - 1], parts[i]) - 1e-9:
                parts[i] = parts[i][::-1]
            parts[i] = parts[i] + (2 * math.pi * np.round((parts[i - 1][-1, 0] - parts[i][0, 0]) / (2 * math.pi)), 0)
        turn = parts[-1][-1, 0] - parts[0][0, 0]
        if abs(turn) < 1e-3:
            mid = 2 * math.pi * round(float(np.concatenate(parts)[:, 0].mean()) / (2 * math.pi))
            loops.append([q - (mid, 0) for q in parts])
        elif abs(abs(turn) - 2 * math.pi) < 1e-3:
            Q = np.concatenate([q if i == 0 else q[1:] for i, q in enumerate(parts)])
            Q = Q if turn > 0 else Q[::-1]
            T = np.linspace(-math.pi, math.pi, 2 if np.ptp(Q[:, 1]) < 1e-6 and m.kind == "cylinder" else 241)
            rings.append(np.stack((T, np.interp(T, *(np.concatenate([Q + (2 * math.pi * j, 0) for j in (-2, -1, 0, 1, 2)])[:, i] for i in (0, 1)))), 1))
        else:
            raise ValueError("open outline")
    flat = []
    for lp in ([[rings[0], np.array((rings[0][-1], rings[1][-1])), rings[1][::-1], np.array((rings[1][0], rings[0][0]))]] if len(rings) == 2 else []) + loops:
        es = []
        for q in lp:
            if m.kind == "cylinder":
                P = np.outer(q[:, 0] * m.R, m.s) + np.outer(q[:, 1], m.axis)
            else:
                phi = q[:, 0] * math.sin(m.half)
                P = np.outer(q[:, 1] * np.cos(phi) - m.rho, m.gen) + np.outer(q[:, 1] * np.sin(phi), m.s)
            P = np.stack(((P - m.c) @ m.a, (P - m.c) @ m.b), 1)
            if m.kind == "cone" and len(P) == 2:
                P = np.stack([np.linspace(P[0, i], P[1, i], 2) for i in (0, 1)], 1)
            es.append(P)
        flat.append(es)
    if len(rings) == 1 or not flat:
        raise ValueError("no outline")
    wires = []
    outer = max(range(len(flat)), key=lambda i: abs(raster.area(np.concatenate([P[:-1] for P in flat[i]]))))
    for i, es in enumerate(flat):
        if any(len(P) > 2 for P in es):
            es = _inset(es, -INSET if i != outer else INSET)
        ends = [V(*(float(x) for x in P[0]), 0) for P in es]
        wires.append(Part.Wire([_edge(P, ends[i], ends[(i + 1) % len(ends)], 0.003, len(es) == 1) for i, P in enumerate(es)]))
    holes = [Part.Face(w) for i, w in enumerate(wires) if i != outer]
    face = Part.Face(wires[outer])
    return (face.cut(holes) if holes else face).Faces          # a hole at the back may reach past the cut there


def build(ctx, f):
    faces = [ctx.resolve_face(r) for r in f.get("faces") or []]
    if not f.get("file"):
        raise FeatureError("Select a picture to put on the part")
    if not faces:
        raise FeatureError("Select the face to put the picture on")
    pid = f["faces"][0].get("part")
    if any(r.get("part") != pid for r in f["faces"]):
        raise FeatureError("The faces must all be on one part")
    shade, alpha = _open(f)
    w = num(f, "width", 40)
    if w <= 0:
        raise FeatureError("The width must be greater than zero")
    h = w * shade.shape[0] / shade.shape[1]
    want = ctx.resolve_frame(f["direction"])[3] if (f.get("direction") or {}).get("kind") == "plane" else \
        ctx.resolve_direction(f["direction"])[1] if f.get("direction") else None
    m = Map(faces, f, want)
    if m.kind != "plane":
        if len(faces) > 1:
            raise FeatureError("Rolling around works on one face. Pick one, or put the picture straight on")
        t = m.turned(_grid(w, h, 24))[0]
        if np.ptp(t) > 2 * math.pi * 0.995 or np.abs(t).max() > math.pi * 0.995:
            raise FeatureError("The picture reaches all the way round the face: make it narrower than %.4g mm" % (2 * math.pi * m.R * 0.99))
    look = f.get("look", "relief")
    cut = f.get("op", "add") == "remove"
    # what the window needs to draw the picture, and to let it be moved with the mouse
    pic = dict(m.for_window(), part=pid, file=os.path.basename(f["file"]), w=w, h=h, mirror=bool(f.get("mirror")), oval=f.get("outline") == "oval",
               opacity=1.0, lo=-0.02, hi=0.02, room=m.room(faces), shown=look == "picture" or bool(f.get("colours")),
               # a side light on the relief; weak on a free-form face, whose own curve it would show as well
               shade=0 if look != "relief" or f.get("colours") else 1 if m.kind != "plane" or all(is_planar(q) for q in faces) else 0.35)
    if m.kind == "plane" and not all(is_planar(fc) for fc in faces):
        Z = heights(m, faces, _grid(w, h, 60))
        if np.isnan(Z).all():
            raise FeatureError("The picture misses the face: move it, or make it smaller")
        pic.update(lo=float(np.nanmin(Z)) - 0.05 - w * 0.02, hi=float(np.nanmax(Z)) + 0.05 + w * 0.02)
    if look != "picture":
        depth = num(f, "depth", 1)
        pic.update(lo=pic["lo"] - (depth if cut else 0), hi=pic["hi"] + (0 if cut else depth))
    ctx.pictures[f["id"]] = pic
    if look == "picture":
        return
    part = ctx.parts[pid]
    if not part.Solids:
        raise FeatureError("This works on solid parts. A surface can only show the picture")
    tools, left = _relief(ctx, m, f, faces, w, h, shade, alpha, look == "cut")
    res = part.cut(tools) if cut else part.fuse(tools)
    if not res.isValid() or not res.Solids or abs(res.Volume - part.Volume) < 1e-9:
        raise FeatureError("The picture could not be %s this face. Try another size or detail" % ("cut into" if cut else "raised on"))
    ctx.set_part_result(pid, res)
    ctx.note_tool(dict(f, targets=[pid], mergeAll=False), "remove" if cut else "add", tools)
    if left:
        ctx.notes[f["id"]] = "%d tiny shapes were left out" % left


def _each(shapes):
    for i, s in enumerate(shapes):
        report_progress(i, len(shapes), "shape")
        yield s


def _relief(ctx, m, f, faces, w, h, shade, alpha, sharp):
    """-> (solids to add or remove, how many tiny shapes were left out)"""
    cut = f.get("op", "add") == "remove"
    depth = num(f, "depth", 1)
    least = depth if sharp else num(f, "base", 0.2)
    if depth <= 0:
        raise FeatureError("The %s must be greater than zero" % ("depth" if cut else "height"))
    if not sharp and not 0 < least < depth:
        raise FeatureError("The lowest point must be above zero and below the full %s" % ("depth" if cut else "height"))
    if cut and m.kind != "plane" and m.out > 0 and depth >= m.R * (math.cos(m.half) if m.kind == "cone" else 1):
        raise FeatureError("The depth is larger than the radius")
    if not cut and m.kind != "plane" and m.out < 0 and depth >= m.R:
        raise FeatureError("The height is larger than the radius")
    flat = m.kind == "plane" and all(is_planar(fc) and abs(fc.normalAt(*fc.Surface.parameter(fc.CenterOfMass)).dot(V(*m.n))) > 1 - 1e-9
                                     and abs(xyz(fc.CenterOfMass - V(*m.o)).dot(m.n)) < 1e-5 for fc in faces)
    sink = 0.1 if flat or m.kind != "plane" else 0.3            # where the solid starts, on the other side of the surface
    px = shade.shape[1] / w                                     # picture pixels per mm
    grey = 1 - shade if f.get("invert") else shade
    uv = lambda ab: ((0.5 - ab[..., 0] / w) if f.get("mirror") else (ab[..., 0] / w + 0.5), ab[..., 1] / h + 0.5)

    # the outline: the picture's transparent parts, an oval, the sharp shape, and the edge of the face
    G = _grid(w, h, TRACE if sharp else 240)
    cell = max(w, h) / (TRACE if sharp else 240)
    soft = max(num(f, "smooth"), 0.5 * cell, 0.8 / px)
    fields = []
    cutout = alpha.min() < 0.5
    if cutout:
        fields.append(raster.sample(raster.blur(alpha, soft * px), *uv(G)) - 0.5)
    if f.get("outline") == "oval":
        r = np.hypot(G[..., 0] / (w / 2), G[..., 1] / (h / 2))
        fields.append((1 - r) * min(w, h) / (2 * cell))
    if sharp and not cutout:          # a picture with transparent parts is a shape already; others: dark on a light ground
        t = num(f, "threshold", 50) / 100.0
        fields.append((raster.sample(raster.blur(grey, soft * px), *uv(G)) - t) * -1.0)
    base = heights(m, faces, G) if m.kind == "plane" and not flat else None
    on = None                  # the faces themselves, laid in the picture's plane
    if flat:
        back = m.region([Part.Face(Part.makePlane(1, 1))])[0].Placement.inverse()
        on = [fc.copy() for fc in faces]
        for g in on:
            g.Placement = back.multiply(g.Placement)
    else:
        on, foot = _footprint(m, faces, w, h, base)
        if foot is not None:
            fields.append(raster.sample(foot.T[::-1], *_cells(G[..., 0] / w + 0.5, G[..., 1] / h + 0.5, foot.shape)))
    clip, left, trim = None, 0, None
    if fields:
        got, left = regions(functools.reduce(np.minimum, fields), w, h)
        if not got:
            raise FeatureError("Nothing of the picture is left: change the threshold" if sharp else "Nothing of the picture is left on the face")
        clip = got
    elif on or sharp:
        clip = [Part.Face(Part.makePolygon([V(x * w / 2, y * h / 2, 0) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]))]
    if on:                  # exactly the part of the picture that lies on the faces
        whole = sum(c.Area for c in clip)
        got = [g for c in clip for fc in on for g in c.common(fc).Faces]
        if not got:
            raise FeatureError("The picture misses the face: move it, or make it smaller")
        trimmed = abs(sum(g.Area for g in got) - whole) > 1e-6 * whole
        if flat and trimmed and not sharp and not all(e.Curve.TypeId.startswith("Part::GeomLine") for g in got for e in g.Edges):
            trim, got = faces, clip          # the part's own curved edge cuts the relief (see _inset)
        clip = got if fields or sharp or trimmed and not trim else None
    n = V(*m.n)
    if sharp and (flat or m.kind != "plane"):
        if flat:
            low, high = (-depth, sink) if cut else (-sink, depth)
            return [g.translated(n * low).extrude(n * (high - low)) for g in m.region(clip)], left
        return [s for c in _each(m.region(clip)) for s in ctx.wrap_region(c, n, faces[0], depth, cut)], left

    big = max(w, h)
    cells = int(num(f, "detail")) or int(min(CELLS[1], max(CELLS[0], big / AUTO_CELL)))
    cells = min(CELLS[2], max(20, cells))
    size = big / cells
    margin = 3 * size if clip and not trim else 0.0          # the outline cuts it off, not its own walls
    N = [max(12, int(round(s / size))) for s in (w + 2 * margin, h + 2 * margin)]
    a, b = (_greville(k) - 0.5 for k in N)
    P = np.stack(np.meshgrid(a * (w + 2 * margin), b * (h + 2 * margin), indexing="ij"), -1)
    if sharp:
        lift = np.full(P.shape[:2], depth)
    else:
        g = raster.sample(raster.blur(grey, max(num(f, "smooth"), 0.4 * size) * px), *uv(P))
        lift = least + (depth - least) * np.clip(g, 0, 1)
    under = 0.0
    if base is not None:
        x, y = P[..., 0] / w + 0.5, P[..., 1] / h + 0.5
        under = raster.sample(_fill(base).T[::-1], *_cells(x, y, base.shape))
    top, bottom = (sink, -lift) if cut else (lift, -sink)
    top, bottom = m.at(P, under + top), m.at(P, under + bottom)
    place = lambda q: (q / (w + 2 * margin, h + 2 * margin) + 0.5) * N
    tools = [block(top, bottom, _outline2d(c, place)) for c in _each(clip)] if clip else [block(top, bottom)]
    if trim:
        prisms = [fc.translated(n * -(depth + 1)).extrude(n * (2 * depth + 2)) for fc in trim]
        tools = [s for t in tools for q in prisms for s in t.common(q).Solids]
    return tools, left


def _cells(x, y, shape):
    """Places over grid points that sit on the picture's border, as places for raster.sample (whose pixels sit inside it)."""
    n, k = shape
    return (x * (n - 1) + 0.5) / n, (y * (k - 1) + 0.5) / k
