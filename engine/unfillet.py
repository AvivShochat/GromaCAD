"""Reverse fillet: finds the rounded edges of a part and takes them off again, so the faces beside them meet in a corner.

Works from the shape alone (no record of how a fillet was made), so also on STEP files and on meshes whose faces were
found (meshfaces.py). How it is done: docs/ARCHITECTURE.md, "Reverse fillet".
"""
import json
import math
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

import Part

import hostos
import progress
from elementnames import drop_names

TANGENT = math.radians(3.0)        # faces that meet at less than this angle run on smoothly
SAME_SIZE = 0.03                   # radii this close (relative) belong to one fillet


def _uv(face, p):
    return face.Surface.parameter(p)


def _normal(face, p):
    return face.normalAt(*_uv(face, p))


def _steep(face, p):
    """(signed curvature with the largest size, its direction) of a face at a point."""
    s = face.Surface
    u, v = _uv(face, p)
    a, b = s.curvature(u, v, "Max"), s.curvature(u, v, "Min")
    d = s.curvatureDirections(u, v)
    return (a, d[0]) if abs(a) >= abs(b) else (b, d[1])


class Blend:
    """One face of a fillet: its radius and the edges it has with other faces."""
    __slots__ = ("i", "r", "ball", "springs", "ends", "turn", "bow")

    def __init__(self, i, r, ball):
        self.i, self.r, self.ball, self.springs, self.ends, self.turn = i, r, ball, [], [], 0.0
        self.bow = False


class Fillets:
    """The fillets of a shape. blends: {face index: Blend}. Faces split without need are joined first (STEP files often
    hold a round face in two halves), so look faces up with find()."""

    def __init__(self, shape):
        try:
            whole = drop_names(shape.removeSplitter())
            shape = whole if whole.isValid() and len(whole.Solids) == len(shape.Solids) else shape
        except Exception:
            pass
        self.shape, self.faces = shape, shape.Faces
        self.size = shape.BoundBox.DiagonalLength
        self._edges()
        self.blends, self.slots = {}, set()        # slots: rounded ends between parallel sides
        for i in range(len(self.faces)):
            b = self._blend(i)
            if b:
                self.blends[i] = b

    def find(self, surface_type, p):
        """The face with this kind of surface at point p -> its number, or -1"""
        v = Part.Vertex(p)
        for i, f in enumerate(self.faces):
            if f.Surface.TypeId == surface_type and _near(f.BoundBox, p) and f.distToShape(v)[0] < 1e-3:
                return i
        return -1

    def radius(self, face):
        b = self.blends.get(self.find(face.Surface.TypeId, _inner(face)))
        return b.r if b else 0.0

    def _edges(self):
        """self.sides[i]: [(edge, other face index, smooth)] for every face i"""
        at = {}
        for i, f in enumerate(self.faces):
            for e in f.Edges:
                at.setdefault(e.hashCode(), []).append((i, e))
        self.sides = [[] for _ in self.faces]
        for same in at.values():
            while same:
                i, e = same[0]
                mine = [x for x in same if x[1].isSame(e)]
                same = [x for x in same if not x[1].isSame(e)]
                who = sorted({x[0] for x in mine})
                if len(who) != 2 or e.Degenerated:
                    continue
                a, b = who
                smooth = self._smooth(e, self.faces[a], self.faces[b])
                self.sides[a].append((e, b, smooth))
                self.sides[b].append((e, a, smooth))

    @staticmethod
    def _smooth(e, f, g):
        t0, t1 = e.FirstParameter, e.LastParameter
        try:
            return all(_normal(f, p).getAngle(_normal(g, p)) < TANGENT for p in (e.valueAt(t0 + (t1 - t0) * k) for k in (0.25, 0.5, 0.75)))
        except Exception:
            return False

    def _blend(self, i):
        f = self.faces[i]
        t = f.Surface.TypeId[10:]
        if t == "Plane" or not any(s for _, _, s in self.sides[i]):
            return None
        try:
            if t == "Sphere":
                return self._ball(i, f.Surface.Radius)
            if t == "Cylinder":
                r = f.Surface.Radius
            elif t == "Toroid":
                r = f.Surface.MinorRadius
            elif t == "Cone":
                return None
            else:
                r = self._bend(f)
                if r is None:
                    return None
        except Exception:
            return None
        b = Blend(i, r, False)
        got = {}                  # other face -> ([edges along the fillet], [edges across it])
        for e, j, smooth in self.sides[i]:
            if not smooth:
                continue
            p = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
            try:
                d = _steep(f, p)[1]
                along = abs(e.tangentAt((e.FirstParameter + e.LastParameter) / 2).dot(d))
            except Exception:
                continue
            got.setdefault(j, ([], []))[along >= 0.5].append(e)
        for j, (along, across) in got.items():       # found faces of a mesh can share a ragged border: what most of it does counts
            if sum(e.Length for e in along) > sum(e.Length for e in across):
                b.springs += [(e, j) for e in along]
            else:
                b.ends += [(e, j) for e in across]
        if len({j for _, j in b.springs}) < 2 and not (t not in ("Cylinder", "Toroid") and len(b.springs) + len(b.ends) >= 3):
            return None
        b.turn = self._turn(f, b.springs)
        b.bow = any(self._bows(e, j, r) for e, j in b.springs)
        if b.turn > math.radians(170):
            self.slots.add(i)
            return None
        return b

    def _ball(self, i, r):
        b = Blend(i, r, True)
        b.ends = [(e, j) for e, j, s in self.sides[i] if s]
        whole = sum(e.Length for e, _, _ in self.sides[i]) or 1.0
        return b if sum(e.Length for e, _ in b.ends) > 0.6 * whole else None

    @staticmethod
    def _turn(f, springs):
        """How far the surface turns from one side of the fillet to the other. Near half a turn the two sides are
        parallel and never meet: the rounded end of a slot, not a fillet."""
        ns = [_normal(f, e.valueAt((e.FirstParameter + e.LastParameter) / 2)) for e, _ in springs]
        return max((a.getAngle(b) for a in ns for b in ns), default=0.0)

    def _bows(self, e, j, r):
        """Does the face beside a fillet bend on the same way? Then both are pieces of a curved outline, and there is no corner."""
        g = self.faces[j]
        if g.Surface.TypeId == "Part::GeomPlane":
            return False
        p = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
        try:
            k, d = _steep(g, p)
            return abs(k) * r > 0.1 and abs(e.tangentAt((e.FirstParameter + e.LastParameter) / 2).dot(d)) < 0.5
        except Exception:
            return False

    @staticmethod
    def _bend(f):
        """The radius of a free-form fillet: how sharply it bends, when that is about the same all over."""
        u0, u1, v0, v1 = f.ParameterRange
        ks = []
        for a in (0.15, 0.5, 0.85):
            for b in (0.15, 0.5, 0.85):
                u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
                if f.isPartOfDomain(u, v):
                    ks.append(max(abs(f.Surface.curvature(u, v, "Max")), abs(f.Surface.curvature(u, v, "Min"))))
        ks.sort()
        if len(ks) < 3 or ks[-1] < 1e-6:
            return None
        k = ks[len(ks) // 2]
        return 1 / k if k > 1e-6 and ks[-1] < 1.25 * ks[0] else None

    def chain(self, i, everything=False):
        """The faces of the whole fillet that face i is a piece of: same radius, on along the edge. Stops where three or more
        fillets meet in a corner. everything: every rounded face it is connected to."""
        r = self.blends[i].r
        got, todo = {i}, [i]
        while todo:
            x = self.blends[todo.pop()]
            if not everything and x.i != i and self._meeting(x):
                got.discard(x.i)
                continue
            for _, j in x.ends + (x.springs if everything else []):
                y = self.blends.get(j)
                if y and j not in got and (everything or abs(y.r - r) <= SAME_SIZE * r):
                    got.add(j)
                    todo.append(j)
        return sorted(got)

    def _meeting(self, b):
        return len({j for _, j in b.ends if j in self.blends}) > 2

    def joined(self, ids):
        """Other fillets that end at these (a small one around the rim of a big one, or the ones meeting it in a corner)"""
        out, ids = set(), set(ids)
        todo = list(ids)
        while todo:
            x = todo.pop()
            for _, j in self.blends[x].ends:
                if j in self.blends and j not in ids and j not in out:
                    c = self.chain(j)
                    if ids & set(c):
                        c = [j]
                    new = set(c) - out - ids
                    out |= new
                    # a corner patch takes its other fillets along, and putting back works best for all of one size at once
                    todo += [k for k in new if self._meeting(self.blends[k]) or abs(self.blends[k].r - self.blends[x].r) <= SAME_SIZE * self.blends[x].r]
        return sorted(out)


# ---------------------------------------------------------------- taking them off

def _inner(face):
    import advanced
    return advanced.inner_point(face)


def hollow(face):
    """Is the fillet on an inside corner (it adds material), not on an outside edge?"""
    p = _inner(face)
    k, d = _steep(face, p)
    s, (u, v) = face.Surface, _uv(face, p)
    # the centre of the bend: step along the bend and see to which side the surface turns away
    n = face.normalAt(u, v)
    r = 1 / abs(k)
    step = min(r * 0.2, 1.0)
    best = None
    for q in (p + d * step, p - d * step):
        a, b = s.parameter(q)
        w = s.value(a, b) - p
        best = w.dot(n) if best is None or abs(w.dot(n)) > abs(best) else best
    return best > 0


def fill_corner(fl, ids, grow=0.5):
    """The part without fillet faces ids: the corner between the carried-on neighbours is filled (or cut free).
    None when the neighbours don't close it off."""
    import advanced as A
    faces = [fl.faces[i] for i in ids]
    sides = {hollow(f) for f in faces}
    if len(sides) != 1:
        return None
    inside = sides.pop()
    bb = faces[0].BoundBox
    for f in faces[1:]:
        bb.add(f.BoundBox)
    bb.enlarge(max(fl.blends[i].r for i in ids) * grow + 0.01)
    box = Part.makeBox(bb.XLength, bb.YLength, bb.ZLength, A.V(bb.XMin, bb.YMin, bb.ZMin))
    near = []
    for j in sorted({j for i in ids for _, j, _ in fl.sides[i] if j not in ids}):
        srf = A.flat_or_own(fl.faces[j])
        if any(_same_plane(srf, x) for x, _ in near):
            continue
        whole = A.surface_whole(srf, bb.DiagonalLength * 2, faces[0].CenterOfMass)
        if whole is None:
            return None
        near.append((srf, whole))
    walls = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    pick = []
    for c in box.generalFuse(faces + [w for _, w in near], 1e-5)[0].Solids:
        if not any(_on(g, f) and _fills(g, f, inside) for g in c.Faces for f in faces if g.Surface.TypeId == f.Surface.TypeId):
            continue
        b = c.BoundBox
        if any(abs(x - y) < 1e-4 for x, y in zip((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax), walls)):
            return None            # open on a side: nothing closes the corner there
        pick.append(c)
    if not pick:
        return None
    return (fl.shape.cut(pick) if inside else fl.shape.fuse(pick)).removeSplitter()


def _same_plane(a, b):
    return a.TypeId == b.TypeId == "Part::GeomPlane" and a.Axis.cross(b.Axis).Length < 1e-7 and abs((a.Position - b.Position).dot(a.Axis)) < 1e-5


def _on(g, f):
    return f.distToShape(Part.Vertex(_inner(g)))[0] < 1e-4


def _fills(g, f, inside):
    """Is the cell with face g on the side of fillet f that has to change: the air (outside edge) or the part (inside corner)?"""
    p = _inner(g)
    return (_normal(g, p).dot(_normal(f, p)) > 0) == inside


# -- piece by piece: every fillet face gets its own corner block, made from surfaces that cross each other clearly.
# (fill_corner works with the fillet faces themselves. They only touch their neighbours, and on models that are a little
# inexact, like meshes whose faces were found, such touching surfaces may miss each other.)

def _mid(e):
    return e.valueAt((e.FirstParameter + e.LastParameter) / 2)


def _end_plane(fl, i, j, edges):
    """The flat plane where fillet face i goes over into face j, as (point, normal). Both sides get the same one."""
    if len(edges) == 1:
        return _plane_of(edges[0])
    p = sum((_mid(e) * e.Length for e in edges), edges[0].valueAt(0) * 0) * (1 / sum(e.Length for e in edges))
    for k in sorted((i, j)):        # square to the way the fillet runs
        s = fl.faces[k].Surface
        if s.TypeId == "Part::GeomCylinder":
            return p, s.Axis
        if s.TypeId == "Part::GeomToroid":
            return p, s.Axis.cross(p - s.Center).normalize()
    return None


def _plane_of(e):
    """The flat plane an arc lies in, as (point, normal)"""
    a, b, c = (e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * k) for k in (0.0, 0.5, 1.0))
    n = (b - a).cross(c - a)
    if n.Length < 1e-12:
        return None
    return b, n.normalize()


def _blocks(fl, i, ids, apart=0.0):
    """The corner blocks for fillet face i: what has to be added (outside edge) or cut away (inside corner) and a bit of
    what is behind the fillet. None when its neighbours don't close a corner. apart: how far outside the two sides of the
    fillet the block reaches, so that it swallows the fillet without touching it."""
    import advanced as A
    f, b = fl.faces[i], fl.blends[i]
    srf, r, inside = f.Surface, b.r, hollow(f)
    out = -1.0 if inside else 1.0         # from the fillet towards the sharp corner, along the face's normal
    cutters, beside = [], set()
    if b.ball:
        t = math.radians(110)
        high = 0.73 * r
        tips = f.Vertexes
        for j, g in enumerate(fl.faces):
            if j not in ids and any(_near(g.BoundBox, v.Point) and g.distToShape(v)[0] < 2e-3 for v in tips):
                beside.add(j)
        pts = [v.Point for v in tips]
        if len(pts) < 3 or len(beside) < 2:
            return None
        m = (pts[1] - pts[0]).cross(pts[2] - pts[0]).normalize()
        up = (_inner(f) - pts[0]).dot(m)
        m = m * (1 if up > 0 else -1)
        chord = Part.Plane(pts[0] - m * (0.1 * abs(up) + 1e-3), m)
    else:
        if len(b.springs) < 2:
            return None
        t = b.turn
        high = r * (1 / math.cos(t / 2) - 1)
        rows = [(_mid(e), _normal(f, _mid(e)), j) for e, j in b.springs]
        one, two = max(((x, y) for x in rows for y in rows), key=lambda q: q[0][1].getAngle(q[1][1]))
        beside.update(j for _, _, j in rows if j not in ids)
        push = 0.1 * r * (1 - math.cos(t / 2)) + 1e-3
        ax = srf.Axis if hasattr(srf, "Axis") else None
        if srf.TypeId == "Part::GeomCylinder":
            m = ax.cross(two[0] - one[0]).normalize()
            m = m * (1 if (_inner(f) - one[0]).dot(m) > 0 else -1)
            chord = Part.Plane(one[0] - m * push, m)
        elif srf.TypeId == "Part::GeomToroid":
            def flat(p):        # distance from the axis, height along it
                z = (p - srf.Center).dot(ax)
                return (p - srf.Center - ax * z).Length, z
            (x1, z1), (x2, z2) = flat(one[0]), flat(two[0])
            xs, zs = flat(_on_bend(f, one[0], two[0]))
            dx, dz = x2 - x1, z2 - z1
            L = math.hypot(dx, dz)
            nx, nz = dz / L, -dx / L
            if (xs - x1) * nx + (zs - z1) * nz < 0:
                nx, nz = -nx, -nz
            x1, z1, x2, z2 = x1 - nx * push, z1 - nz * push, x2 - nx * push, z2 - nz * push
            k0, k1 = -0.5 * r / L, 1 + 0.5 * r / L
            for _ in range(8):       # stay on one side of the axis
                if x1 + dx * k0 < 1e-3:
                    k0 *= 0.5
                if x1 + dx * k1 < 1e-3:
                    k1 = 1 + (k1 - 1) * 0.5
            p0 = _inner(f)
            z0 = (p0 - srf.Center).dot(ax)
            side = (p0 - srf.Center - ax * z0).normalize()
            at = lambda k: srf.Center + side * max(x1 + dx * k, 0.0) + ax * (z1 + dz * k)
            chord = Part.makeLine(at(k0), at(k1)).revolve(srf.Center, ax, 360)
        else:
            return None
    bb = f.BoundBox
    bb.enlarge(1.15 * max(high, r * math.tan(t / 2)) + 0.05 + 2 * apart)
    size = bb.DiagonalLength * 2
    c0 = f.CenterOfMass
    over = {}
    for e, j in b.ends:
        over.setdefault(j, []).append(e)
    along = {j for _, j in b.springs}
    for j, edges in sorted(over.items()):
        pl = _end_plane(fl, i, j, edges)
        if pl:
            cutters.append(Part.Plane(*pl))
    beside.update(j for _, j, smooth in fl.sides[i] if j not in ids and j not in over and (j in along or not smooth))
    for j in sorted(beside):
        x = A.flat_or_own(fl.faces[j])
        if apart and (b.ball or j in along):
            x = _shifted(x, fl.faces[j], apart * out)
            if x is None:
                return None
        cutters.append(x)
    sheets, seen = [], []
    for x in cutters + ([chord] if chord.__class__.__name__ == "Plane" else []):
        if any(_same_plane(x, y) for y in seen):
            continue
        seen.append(x)
        w = A.surface_whole(x, size, c0)
        if w is None:
            return None
        sheets.append(w)
    if chord.__class__.__name__ != "Plane":
        sheets.append(chord)
    box = Part.makeBox(bb.XLength, bb.YLength, bb.ZLength, A.V(bb.XMin, bb.YMin, bb.ZMin))
    cells = box.generalFuse(sheets, 1e-6)[0].Solids
    u0, u1, v0, v1 = f.ParameterRange
    if b.ball:
        p = _inner(f)
        probes = [p + _normal(f, p) * (out * 0.1 * high)]
    else:
        round_u = srf.TypeId == "Part::GeomCylinder"       # which way the fillet bends: u around a cylinder, v around a ring's tube
        probes = []
        for across in (0.35, 0.5, 0.65):
            for k in range(12):
                along = (k + 0.5) / 12
                a, c = (across, along) if round_u else (along, across)
                u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * c
                if f.isPartOfDomain(u, v):
                    probes.append(f.valueAt(u, v) + f.normalAt(u, v) * (out * 0.15 * high))
    walls = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    pick = []
    for c in cells:
        if any(_near(c.BoundBox, p) and c.isInside(p, 1e-7, False) for p in probes):
            q = c.BoundBox
            if any(abs(x - y) < 1e-4 for x, y in zip((q.XMin, q.YMin, q.ZMin, q.XMax, q.YMax, q.ZMax), walls)):
                return None
            pick.append(c)
    return pick or None


def _shifted(srf, face, d):
    """A surface moved by d along the outward normal of its face"""
    p = _inner(face)
    n = _normal(face, p)
    if srf.TypeId == "Part::GeomPlane":
        return Part.Plane(p + n * d, n)
    if srf.TypeId == "Part::GeomCylinder":
        c = srf.Center + srf.Axis * (p - srf.Center).dot(srf.Axis)
        new = srf.copy()
        new.Radius = srf.Radius + (d if (p - c).dot(n) > 0 else -d)
        return new if new.Radius > 1e-3 else None
    return None


def _on_bend(f, p, q):
    """A point of the fillet about halfway between its two sides"""
    s = f.Surface
    a, b = s.parameter(p), s.parameter(q)
    v0, v1 = f.ParameterRange[2:]
    return s.value(a[0], (v0 + v1) / 2)


def swap_corner(fl, ids, apart):
    """Like build_corner, in two steps: a slightly larger block swallows the fillet whole, then the exact corner goes in. So
    nothing ever has to touch the fillet, which is where inexact models go wrong."""
    kinds = {hollow(fl.faces[i]) for i in ids}
    if len(kinds) != 1:
        return None
    large, exact = [], []
    for i in ids:
        a = _blocks(fl, i, set(ids), apart * fl.blends[i].r)
        b = a and _blocks(fl, i, set(ids))
        if not b:
            return None
        large += a
        exact += b
    exact = exact[0].fuse(exact[1:], 2e-3) if len(exact) > 1 else exact[0]
    if kinds.pop():
        return fl.shape.fuse(large, 1e-3).cut(exact).removeSplitter()
    rest = sorted(fl.shape.cut(large, 1e-3).Solids, key=lambda x: -x.Volume)[:len(fl.shape.Solids)]      # without slivers
    return rest[0].fuse(rest[1:] + [exact]).removeSplitter() if rest else None


def build_corner(fl, ids, tol=0.0):
    add, cut = [], []
    for i in ids:
        got = _blocks(fl, i, set(ids))
        if not got:
            return None
        (cut if hollow(fl.faces[i]) else add).extend(got)
    res = fl.shape
    if add:
        res = res.fuse(add, tol)
    if cut:
        res = res.cut(cut, tol)
    return res.removeSplitter()


def _expected(fl, ids):
    """About how much a sharp corner adds or takes away. Only its size matters: it tells a corner from a wrecked part."""
    v = 0.0
    for i in ids:
        b = fl.blends[i]
        t = b.turn or math.radians(90)
        v += fl.faces[i].Area / t * b.r * (math.tan(t / 2) - t / 2)
        if b.ball:
            v += b.r ** 3
    return v


def good(fl, ids, res):
    """Is res the part with these fillets gone, and nothing else changed?"""
    s = fl.shape
    if res is None or len(res.Solids) != len(s.Solids) or not res.isValid() or any(g.Area < 1e-9 for g in res.Faces):
        return False
    d = res.Volume - s.Volume
    want = _expected(fl, ids)
    slack = 1e-6 * abs(s.Volume)       # how well the kernel knows a volume
    signs = {hollow(fl.faces[i]) for i in ids}
    if abs(d) > 5 * want + slack or len(signs) == 1 and (d if signs.pop() else -d) > slack:
        return False
    for i in ids:
        v = Part.Vertex(_inner(fl.faces[i]))
        if any(_near(g.BoundBox, v.Point) and g.distToShape(v)[0] < 1e-5 for g in res.Faces):
            return False
    return True


def _near(bb, p):
    return bb.XMin - 1e-3 <= p.x <= bb.XMax + 1e-3 and bb.YMin - 1e-3 <= p.y <= bb.YMax + 1e-3 and bb.ZMin - 1e-3 <= p.z <= bb.ZMax + 1e-3


WAYS = ("build", "swap 0.1", "swap 0.03", "swap 0.2", "loose", "fill", "wide", "kernel")       # quickest first; the kernel's own way can run on for minutes


def attempt(fl, ids, way):
    """One way of taking fillet faces off -> the new part, or None"""
    try:
        if way == "kernel":
            res = fl.shape.defeaturing([fl.faces[i] for i in ids])
        elif way.startswith("swap"):
            res = swap_corner(fl, ids, float(way[5:]))
        elif way in ("build", "loose"):
            res = build_corner(fl, ids, 0.0 if way == "build" else 2e-3)
        else:
            res = fill_corner(fl, ids, 0.5 if way == "fill" else 2.5)
        if not good(fl, ids, res):
            return None
        return res.Solids[0] if res.ShapeType != "Solid" and len(res.Solids) == 1 else res
    except Exception:
        return None


def why_not(fl, face):
    """None when the face is a fillet that can come off, else what it is instead, in words"""
    i = fl.find(face.Surface.TypeId, _inner(face))
    b = fl.blends.get(i)
    if face.Surface.TypeId == "Part::GeomPlane":
        return "This face is flat, so it isn't a fillet"
    if i in fl.slots or b is not None and b.turn > math.radians(150):
        return "This is a rounded end: the sides next to it run (almost) parallel, so they never meet in a corner"
    if b is None:
        return "This face isn't a fillet: it doesn't run smoothly into the faces on both sides. To remove a hole, use Delete face"
    if b.bow:
        return "This face runs on into another curve, so there is no corner to bring back"
    return None


def _take(fl, ids):
    for way in WAYS:
        res = attempt(fl, ids, way)
        if res is not None:
            return drop_names(res)
    return None


def _marks(fl, ids):
    return [(fl.faces[i].Surface.TypeId, _inner(fl.faces[i])) for i in ids]


def _again(fl, marks):
    return sorted({i for i in (fl.find(t, p) for t, p in marks) if i in fl.blends})


def _same_surface(a, b):
    """Are two faces pieces of one surface? (Checked at a few points of a.)"""
    try:
        for p in [_inner(a)] + [_mid(e) for e in a.Edges[:3]]:
            if (b.Surface.value(*b.Surface.parameter(p)) - p).Length > 2e-3:
                return False
        return a.Surface.TypeId == b.Surface.TypeId
    except Exception:
        return False


def _put_back(shape, r, pairs):
    """Round the edges between the given pairs of faces again. None when that fails."""
    edges = []
    for e in shape.Edges:
        fs = shape.ancestorsOfType(e, Part.Face)
        if len(fs) != 2 or e.Degenerated:
            continue
        for a, b, near in pairs:
            if (_same_surface(fs[0], a) and _same_surface(fs[1], b)) or (_same_surface(fs[0], b) and _same_surface(fs[1], a)):
                if e.distToShape(near)[0] < 2.5 * r:
                    edges.append(e)
                    break
    if not edges:
        return None
    try:
        res = shape.makeFillet(r, edges)
        if res.isValid() and len(res.Solids) == len(shape.Solids) and not any(g.Area < 1e-9 for g in res.Faces) and 0 < abs(res.Volume - shape.Volume) < 0.5 * abs(shape.Volume):
            res = drop_names(res.removeSplitter())
            return res.Solids[0] if len(res.Solids) == 1 else res
    except Exception:
        pass
    return None


def _pairs(fl, ids):
    out = []
    for i in ids:
        b = fl.blends[i]
        js = [j for _, j in b.springs if j not in ids]
        if len(js) >= 2:
            a, c = max(((x, y) for x in js for y in js), key=lambda q: _normal(fl.faces[q[0]], _near_point(fl, i, q[0])).getAngle(
                _normal(fl.faces[q[1]], _near_point(fl, i, q[1]))))
            out.append((fl.faces[a], fl.faces[c], fl.faces[i]))
    return out


def _near_point(fl, i, j):
    return next(_mid(e) for e, k, _ in fl.sides[i] if k == j)


def remove_one(shape, marks, everything=False, fl=None):
    """Takes one fillet off, given points on it -> (new shape or None, {"r", "faces", "lost": other fillets that stayed off})"""
    fl = fl or Fillets(shape)
    first = _again(fl, marks)
    if not first:
        return shape, {"r": 0, "faces": 0, "lost": 0}        # it went with the one before
    ids = sorted(set().union(*(fl.chain(i, everything) for i in first)))
    info = {"r": fl.blends[first[0]].r, "faces": len(ids), "lost": 0}
    others = [] if everything else fl.joined(ids)
    if not others:
        return _take(fl, ids), info
    # Other fillets run into this one, so its corner can't be sharp while they are there: they come off first, smallest
    # first, and go back on along the new edges.
    marks = _marks(fl, ids)
    groups, left = [], set(others)
    while left:
        c = set(fl.chain(min(left))) & left | {min(left)}
        left -= c
        groups.append((fl.blends[min(c)].r, sorted(c)))
    groups.sort(key=lambda g: g[0])
    small = [g for g in groups if g[0] < info["r"] * (1 - SAME_SIZE)]
    same = [g for g in groups if g not in small]
    back = {}                 # the ones of one size go back together: they meet in the corners
    for r, c in groups:
        r = next((x for x in back if abs(x - r) <= SAME_SIZE * r), r)
        back[r] = back.get(r, []) + _pairs(fl, c)
    res, cur = None, fl
    for r, c in small:
        res = _take(cur, _again(cur, _marks(fl, c)))
        if res is None:
            return None, info
        cur = Fillets(res)
    mine = _again(cur, marks)
    extra = _again(cur, [m for _, c in same for m in _marks(fl, c)])
    if not mine:
        return None, info
    res = _take(cur, sorted(set(mine) | set(extra)))
    if res is None:
        return None, info
    for r, pairs in sorted(back.items(), reverse=True):
        new = _put_back(res, r, pairs) if pairs else res
        if new is None:
            info["lost"] += 1
        else:
            res = new
    return res, info


# ---------------------------------------------------------------- in a process of its own
# The kernel can run on for minutes on a hard corner and can't be interrupted, so the work is done by unfillet_worker.py,
# which is stopped when a fillet takes too long. The engine stays free meanwhile.

PATIENCE = 45.0          # seconds for one fillet
_lock = threading.Lock()
_helper = [None, None]   # the process, and the timer that ends it when it has nothing to do


def _start():
    env = dict(os.environ, GROMA_SYSPATH=json.dumps([p for p in sys.path if p]))
    p = subprocess.Popen([sys.executable, "-u", os.path.join(os.path.dirname(os.path.abspath(__file__)), "unfillet_worker.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                         text=True, encoding="utf-8", bufsize=1, **hostos.no_window())
    hostos.end_with_me(p)
    return p


def _end():
    p, _helper[0] = _helper[0], None
    if p:
        try:
            p.kill()
            p.wait(5)
        except Exception:
            pass


def _end_idle():
    with _lock:
        _end()


def _listen_one(p, lines):
    """Passes on the helper's answers to one request."""
    for line in p.stdout:
        if line.startswith("@@"):
            a = json.loads(line[2:])
            lines.put(a)
            if "done" in a:
                return
    lines.put(None)


def remove(shape, points, everything=False):
    """Takes the fillets at the given points [(surface type, point)] off a shape -> (new shape, one answer for each:
    {"ok", "r", "faces", "lost", "why"}). Runs in the helper process; what was done before it had to be stopped is kept."""
    with _lock:
        if _helper[1]:
            _helper[1].cancel()
        d = tempfile.mkdtemp(prefix="groma-unfillet-")
        src, out = os.path.join(d, "in.brep"), os.path.join(d, "out.brep")
        try:
            shape.exportBrep(src)
            if _helper[0] is None or _helper[0].poll() is not None:
                _helper[0] = _start()
            p = _helper[0]
            lines = queue.Queue()
            p.stdin.write(json.dumps({"in": src, "out": out, "points": [[t, [q.x, q.y, q.z]] for t, q in points], "everything": everything}) + "\n")
            p.stdin.flush()
            threading.Thread(target=_listen_one, args=(p, lines), daemon=True).start()
            answers, file = [], None
            while True:
                a, since = {"stop": "slow"}, time.time()
                while time.time() - since < PATIENCE:
                    progress.report(len(answers), len(points), "fillet")       # Stop takes effect here
                    try:
                        a = lines.get(timeout=0.2)
                        break
                    except queue.Empty:
                        pass
                if a is None or "stop" in a:
                    why = "slow" if a else "crash"
                    _end()
                    answers += [{"ok": False, "r": 0, "faces": 0, "lost": 0, "why": why}] * (len(points) - len(answers))
                    break
                if "done" in a:
                    break
                answers.append(a)
                file = a.get("file") or file
            if file:
                shape = Part.Shape()
                shape.importBrep(file)
            return shape, answers
        except progress.Stopped:
            _end()
            raise
        finally:
            for n in os.listdir(d):
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass
            try:
                os.rmdir(d)
            except OSError:
                pass
            _helper[1] = threading.Timer(60, _end_idle)
            _helper[1].daemon = True
            _helper[1].start()
