"""Reverse fillet: finds the rounded edges of a part and takes them off again, so the faces beside them meet in a corner.

Works from the shape alone (no record of how a fillet was made), so also on STEP files and on meshes whose faces were
found (meshfaces.py). How it is done: docs/ARCHITECTURE.md, "Reverse fillet".
"""
import atexit
import collections
import hashlib
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import FreeCAD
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

    def __init__(self, shape, before=None):
        """before: what was known about the shape this one was made from. Faces that are still the same aren't looked at again."""
        if before is None:
            try:
                whole = drop_names(shape.removeSplitter())
                shape = whole if whole.isValid() and len(whole.Solids) == len(shape.Solids) else shape
            except Exception:
                pass
        self.shape, self.faces = shape, shape.Faces
        self.size = shape.BoundBox.DiagonalLength
        self.volume = shape.Volume
        self.specks = _specks(shape)          # faces without any size, that were there before
        self._known = {f.hashCode(): i for i, f in enumerate(self.faces)}
        self.boxes = [f.BoundBox for f in self.faces]
        self._exact = [(x, x.Tolerance) for x in shape.Vertexes + shape.Edges]
        self.loosest = max((t for _, t in self._exact), default=0.0)
        self._inner, self._hollow, self._made = {}, {}, {}
        self._clean = None                         # a copy, for restore()
        self._edge_smooth = {}
        self._edges(before)
        self.blends, self.slots = {}, set()        # slots: rounded ends between parallel sides
        self._mates = {}                           # round pieces of a chamfer that runs around a fillet
        for i, f in enumerate(self.faces):
            k = before._known.get(f.hashCode(), -1) if before else -1
            if k >= 0 and before.faces[k].isSame(f):
                if k in before.slots:
                    self.slots.add(i)
                b = self._moved(before.blends.get(k), i)
            else:
                b = self._blend(i)
            if b:
                self.blends[i] = b

    def restore(self):
        """A failed try can spoil the part itself: the kernel makes its corners and edges far less exact, and then
        everything after it fails too, because they are shared, not copied. This goes on with a copy from before."""
        if self._clean is None or not any(x.Tolerance > t * 1.01 for x, t in self._exact):
            return
        new = self._clean
        edges = {e.hashCode(): n for e, n in zip(self.shape.Edges, new.Edges)}
        self.shape, self.faces, self._clean = new, new.Faces, None
        self._known = {f.hashCode(): i for i, f in enumerate(self.faces)}
        self._exact = [(x, x.Tolerance) for x in new.Vertexes + new.Edges]
        self._made.clear()
        self._edge_smooth = {edges[h].hashCode(): (edges[h], v[1]) for h, v in self._edge_smooth.items()}
        self.sides = [[(edges[e.hashCode()], j, s) for e, j, s in side] for side in self.sides]
        for b in list(self.blends.values()) + [m for m in self._mates.values() if m]:
            b.springs = [(edges[e.hashCode()], j) for e, j in b.springs]
            b.ends = [(edges[e.hashCode()], j) for e, j in b.ends]

    def _moved(self, b, i):
        """A fillet face known from before, with today's numbers"""
        if b is None:
            return None
        now = {e.hashCode(): j for e, j, _ in self.sides[i]}
        new = Blend(i, b.r, b.ball)
        new.turn, new.bow = b.turn, b.bow
        new.springs = [(e, now[e.hashCode()]) for e, _ in b.springs if e.hashCode() in now]
        new.ends = [(e, now[e.hashCode()]) for e, _ in b.ends if e.hashCode() in now]
        return new

    def find(self, surface_type, p):
        """The face with this kind of surface at point p -> its number, or -1"""
        v = Part.Vertex(p)
        for i, f in enumerate(self.faces):
            if _near(self.boxes[i], p) and f.Surface.TypeId == surface_type and f.distToShape(v)[0] < 1e-3:
                return i
        return -1

    def about(self, i):
        return self.blends.get(i) or self._mates.get(i)

    def mates(self, ids):
        """The round pieces of chamfers that run around the ends of these fillets. They go when the fillet goes: the flat
        pieces of the chamfer then meet in a corner too."""
        out = []
        for i in ids:
            if self.faces[i].Surface.TypeId != "Part::GeomCylinder":
                continue
            for e, j, smooth in self.sides[i]:
                if smooth or j in ids or j in out or self.faces[j].Surface.TypeId != "Part::GeomCone" or not hasattr(e.Curve, "Radius"):
                    continue
                if j not in self._mates:
                    self._mates[j] = self._mate(j)
                if self._mates[j]:
                    out.append(j)
        return sorted(out)

    def _mate(self, j):
        b = Blend(j, 0.0, False)
        for e, k, smooth in self.sides[j]:
            if smooth and e.Curve.TypeId == "Part::GeomLine":
                b.springs.append((e, k))
            elif hasattr(e.Curve, "Radius"):
                b.r = max(b.r, e.Curve.Radius)
        if len({k for _, k in b.springs}) != 2:
            return None
        b.turn = self._turn(self.faces[j], b.springs)
        return b if math.radians(5) < b.turn < math.radians(150) else None

    def inner(self, i):
        """A point well inside face i"""
        if i not in self._inner:
            self._inner[i] = _inner(self.faces[i])
        return self._inner[i]

    def hollow(self, i):
        if i not in self._hollow:
            self._hollow[i] = hollow(self.faces[i], self.inner(i))
        return self._hollow[i]

    def radius(self, face):
        b = self.blends.get(self.find(face.Surface.TypeId, _inner(face)))
        return b.r if b else 0.0

    def _edges(self, before):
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
                was = before._edge_smooth.get(e.hashCode()) if before else None
                smooth = was[1] if was and was[0].isSame(e) else self._smooth(e, self.faces[a], self.faces[b])
                self._edge_smooth[e.hashCode()] = (e, smooth)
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


def hollow(face, p=None):
    """Is the fillet on an inside corner (it adds material), not on an outside edge?"""
    p = p or _inner(face)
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
    sides = {fl.hollow(i) for i in ids}
    if len(sides) != 1:
        return None
    inside = sides.pop()
    bb = faces[0].BoundBox
    for f in faces[1:]:
        bb.add(f.BoundBox)
    bb.enlarge(max(fl.about(i).r for i in ids) * grow + 0.01)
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
    return _tidy(fl, fl.shape.cut(pick) if inside else fl.shape.fuse(pick))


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


def _blocks(fl, i, ids, apart=0.0, lean=False, stub=False, room=1.0):
    """The corner blocks for fillet face i: what has to be added (outside edge) or cut away (inside corner) and a bit of
    what is behind the fillet. None when its neighbours don't close a corner. apart: how far outside the two sides of the
    fillet the block reaches, so that it swallows the fillet without touching it. lean: a curved face beside the fillet is
    not carried on as it is but straight on from where the fillet starts, so the new corner runs smoothly into the curve. stub: where something round caps the end of the fillet (a chamfer or a
    ball that can't be carried on), the corner ends flat in front of it."""
    import advanced as A
    f, b = fl.faces[i], fl.about(i)
    srf, r, inside = f.Surface, b.r, fl.hollow(i)
    out = -1.0 if inside else 1.0         # from the fillet towards the sharp corner, along the face's normal
    cutters, beside = [], set()
    if b.ball:
        t = math.radians(110)
        high = 0.73 * r
        tips = f.Vertexes
        for j, g in enumerate(fl.faces):
            if j not in ids and any(_near(fl.boxes[j], v.Point) and g.distToShape(v)[0] < 2e-3 for v in tips):
                beside.add(j)
        pts = [v.Point for v in tips]
        if len(pts) < 3 or len(beside) < 2:
            return None
        m = (pts[1] - pts[0]).cross(pts[2] - pts[0]).normalize()
        up = (fl.inner(i) - pts[0]).dot(m)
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
        push = 0.0 if lean else 0.1 * r * (1 - math.cos(t / 2)) + 1e-3
        if lean:
            beside -= {j for _, _, j in rows}
            for p, n, j in (one, two):
                if fl.faces[j].Surface.TypeId == "Part::GeomPlane" and fl.faces[j].Area > f.Area:       # a small one is only known roughly
                    cutters.append(fl.faces[j].Surface)
                elif srf.TypeId == "Part::GeomCone" or _straight(srf, b):
                    cutters.append(Part.Plane(p, n))
                elif srf.TypeId == "Part::GeomToroid":
                    cutters.append(_cone_at(srf, p, n, 3 * r * math.tan(t / 2)))
        ax = srf.Axis if hasattr(srf, "Axis") else None
        run = _straight(srf, b)
        if run or srf.TypeId == "Part::GeomCone":
            m = (run or one[0] - srf.Apex).cross(two[0] - one[0]).normalize()
            m = m * (1 if (fl.inner(i) - one[0]).dot(m) > 0 else -1)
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
            p0 = fl.inner(i)
            z0 = (p0 - srf.Center).dot(ax)
            side = (p0 - srf.Center - ax * z0).normalize()
            at = lambda k: srf.Center + side * max(x1 + dx * k, 0.0) + ax * (z1 + dz * k)
            chord = Part.makeLine(at(k0), at(k1)).revolve(srf.Center, ax, 360)
        else:
            return None
    bb = f.BoundBox
    bb.enlarge((1.15 * max(high, r * math.tan(t / 2)) + 0.05 + 2 * apart) * room)
    size = bb.DiagonalLength * 2
    c0 = f.CenterOfMass
    over, stops = {}, []
    for e, j in b.ends:
        over.setdefault(j, []).append(e)
    for e, j, smooth in fl.sides[i]:
        if not smooth and j in ids:          # a chamfer's round piece and the fillet it runs around
            over.setdefault(j, []).append(e)
        elif not smooth and stub and fl.faces[j].Surface.TypeId != "Part::GeomPlane" and hasattr(e.Curve, "Radius") and abs(e.Curve.Radius - r) < 0.05 * r:
            over.setdefault(j, []).append(e)
    along = {j for _, j in b.springs}
    for j, edges in sorted(over.items()):
        pair = {fl.faces[k].Surface.TypeId: fl.faces[k].Surface for k in (i, j)}
        if len(pair) == 2 and "Part::GeomCone" in pair and "Part::GeomCylinder" in pair:
            pl = (_mid(edges[0]), pair["Part::GeomCylinder"].Axis)
        else:
            pl = _end_plane(fl, i, j, edges)
        if pl:
            stops.append((pl[0], pl[1] * (1 if (c0 - pl[0]).dot(pl[1]) > 0 else -1)))
            cutters.append(Part.Plane(*pl))
    beside.update(j for _, j, smooth in fl.sides[i] if j not in ids and j not in over and (j in along and not lean or not smooth))
    for j in sorted(beside):
        x = A.flat_or_own(fl.faces[j])
        if apart and (b.ball or j in along):
            x = _shifted(x, fl.faces[j], apart * out)
            if x is None:
                return None
        cutters.append(x)
    sheets, seen = [], []
    for x in cutters + ([chord] if chord.__class__.__name__ == "Plane" else []):
        if isinstance(x, Part.Shape):
            sheets.append(x)
            continue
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
        p = fl.inner(i)
        probes = [p + _normal(f, p) * (out * 0.1 * high)]
    else:
        round_u = srf.TypeId in ("Part::GeomCylinder", "Part::GeomCone")       # which way the fillet bends: u around a cylinder, v around a ring's tube
        probes = []
        free = srf.TypeId not in ("Part::GeomCylinder", "Part::GeomCone", "Part::GeomToroid")
        for across in (0.2, 0.35, 0.5, 0.65, 0.8) if free else (0.35, 0.5, 0.65):
            for k in range(6):
                along = (k + 0.5) / 6
                if srf.TypeId == "Part::GeomCone":       # its normals lean over the ends
                    along = 0.35 + 0.3 * along
                a, c = (across, along) if round_u else (along, across)
                u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * c
                if f.isPartOfDomain(u, v):
                    p, far = f.valueAt(u, v), 1.0
                    if srf.TypeId == "Part::GeomCone":         # it gets narrower
                        far = (p - srf.Apex).cross(ax).Length / r
                        if far < 0.05:
                            continue
                    probes.append(p + f.normalAt(u, v) * (out * 0.15 * high * far))
        inner = [p for p in probes if all((p - q).dot(n) > 0.02 * r for q, n in stops)]
        probes = inner or probes
    walls = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    votes = []
    for c in cells:
        box = c.BoundBox
        votes.append((sum(_near(box, p) and c.isInside(p, 1e-7, False) for p in probes), c))
    most, pick = max((n for n, _ in votes), default=0), []
    for n, c in votes:
        if not n:
            continue
        q = c.BoundBox
        if any(abs(x - y) < 1e-4 for x, y in zip((q.XMin, q.YMin, q.ZMin, q.XMax, q.YMax, q.ZMax), walls)):
            if n < 0.3 * most:
                continue            # a probe that came out on the far side of a neighbour
            return _blocks(fl, i, ids, apart, lean, stub, 3.0) if room == 1.0 else None       # the corner may just be farther out
        pick.append(c)
    return pick or None


def _cone_at(ring, p, n, reach):
    """The sheet that touches a ring-shaped fillet all around at point p, where its normal is n"""
    ax = ring.Axis
    z = (p - ring.Center).dot(ax)
    out = p - ring.Center - ax * z
    far = out.Length
    out.normalize()
    d = ax * n.dot(out) - out * n.dot(ax)
    d.normalize()
    k = [-reach, reach]
    for i in (0, 1):
        run = d.dot(out) * k[i]
        if far + run < 1e-3:            # stay on one side of the axis
            k[i] *= (far - 1e-3) / -run
    return Part.makeLine(p + d * k[0], p + d * k[1]).revolve(ring.Center, ax, 360)


def _straight(srf, b):
    """The direction a fillet runs in, when it is straight: a cylinder, or a free-form surface between two parallel lines"""
    if srf.TypeId == "Part::GeomCylinder":
        return srf.Axis
    if srf.TypeId in ("Part::GeomCone", "Part::GeomToroid") or any(e.Curve.TypeId != "Part::GeomLine" for e, _ in b.springs):
        return None
    ds = [e.tangentAt(e.FirstParameter) for e, _ in b.springs]
    return ds[0] if ds and all(d.cross(ds[0]).Length < 1e-4 for d in ds) else None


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
    kinds = {fl.hollow(i) for i in ids}
    if len(kinds) != 1:
        return None
    large, exact = [], []
    for i in ids:
        a = _blocks(fl, i, set(ids), apart * fl.about(i).r)
        b = a and _blocks(fl, i, set(ids))
        if not b:
            return None
        large += a
        exact += b
    exact = exact[0].fuse(exact[1:], 2e-3) if len(exact) > 1 else exact[0]
    if kinds.pop():
        return _tidy(fl, fl.shape.fuse(large, 1e-3).cut(exact))
    rest = sorted(fl.shape.cut(large, 1e-3).Solids, key=lambda x: -x.Volume)[:len(fl.shape.Solids)]      # without slivers
    return _tidy(fl, rest[0].fuse(rest[1:] + [exact])) if rest else None


def build_corner(fl, ids, tol=0.0, lean=False, stub=False):
    add, cut = [], []
    for i in ids:
        key = (i, tuple(ids), lean, stub)
        if key not in fl._made:
            fl._made[key] = _blocks(fl, i, set(ids), lean=lean, stub=stub)
        got = fl._made[key]
        if not got:
            return None
        (cut if fl.hollow(i) else add).extend(got)
    res = fl.shape
    if add:
        res = res.fuse(add, tol)
    if cut:
        res = res.cut(cut, tol)
    return _tidy(fl, res) if plausible(fl, ids, res) else None        # a look at the size spares the slow part


# -- joining the pieces a cut or a join leaves. removeSplitter does that for the whole part, but gives up when any edge of it
# is awkward, also one far away from the fillet. Then only the faces that changed are joined, here.

def _tidy(fl, res):
    """A new shape with its split faces and edges joined again"""
    for again in (False, True):
        try:
            new = res.removeSplitter()
            if new.isValid():
                return new
        except Exception:
            pass
        if again or len(res.Faces) > 1000 or res.isValid():
            break
        mended = res.copy()
        mended.fix(1e-6, 1e-7, 1e-3)
        if not mended.isValid():
            break
        res = mended
    old = {f.hashCode() for f in fl.faces}
    new = [f for f in res.Faces if f.hashCode() not in old]
    at = {}
    for k, f in enumerate(new):
        for e in f.Edges:
            at.setdefault(e.hashCode(), set()).add(k)
    team = list(range(len(new)))

    def head(k):
        while team[k] != k:
            k = team[k]
        return k
    for ks in at.values():
        ks = sorted(ks)
        for k in ks[1:]:
            if head(k) != head(ks[0]) and (_same_plane(new[k].Surface, new[ks[0]].Surface) or _same_surface(new[k], new[ks[0]])):
                team[head(k)] = head(ks[0])
    groups = {}
    for k in range(len(new)):
        groups.setdefault(head(k), []).append(new[k])
    swap, gone = [], []
    for g in groups.values():
        if len(g) > 1:
            one = _joined_face(g)
            if one:
                swap.append((g[0], one))
                gone += g[1:]
    if not swap:
        return res
    out = res.replaceShape(swap).removeShape(gone)
    if not out.isValid():
        return res
    return _joined_lines(out, {v.hashCode() for g in groups.values() if len(g) > 1 for f in g for v in f.Vertexes})


def _rings(edges):
    """The closed rings these edges form, by the corners they share (Part.sortEdges would make new edges)"""
    at = {}
    for e in edges:
        for v in e.Vertexes:
            at.setdefault(v.hashCode(), []).append(e)
    left, out = {e.hashCode(): e for e in edges}, []
    while left:
        _, e = left.popitem()
        ring, v = [e], e.Vertexes[-1].hashCode()
        while True:
            e = next((x for x in at[v] if x.hashCode() in left), None)
            if e is None:
                break
            del left[e.hashCode()]
            ring.append(e)
            v = next((w.hashCode() for w in e.Vertexes if w.hashCode() != v), v)
        out.append(ring)
    return out


def _joined_face(group):
    """One face in place of faces that lie on one surface"""
    seen = {}
    for f in group:
        for e in f.Edges:
            seen.setdefault(e.hashCode(), []).append(e)
    rim = [es[0] for es in seen.values() if len(es) == 1]
    try:
        if group[0].Surface.TypeId == "Part::GeomPlane":
            f = Part.Face([Part.Wire(w) for w in _rings(rim)], "Part::FaceMakerBullseye")
        else:
            f = Part.Shell(group).removeSplitter().Faces
            if len(f) != 1:
                return None
            f = f[0]
        kept = {e.hashCode() for e in f.Edges}
        if any(e.hashCode() not in kept for e in rim) or not f.isValid() or abs(f.Area - sum(g.Area for g in group)) > 1e-3 * f.Area:
            return None             # with new edges it would no longer hang together with the faces around it
        p = _inner(group[0])
        if _normal(f, p).dot(_normal(group[0], p)) < 0:
            f.reverse()
        return f
    except Exception:
        return None


def _joined_lines(shape, touched):
    """The shape with straight edges that run on into each other joined, at the corners given. Only between flat faces."""
    at, flat = {}, {}
    for f in shape.Faces:
        for e in f.Edges:
            h = e.hashCode()
            flat[h] = flat.get(h, True) and f.Surface.TypeId == "Part::GeomPlane"
            for v in e.Vertexes:
                if v.hashCode() in touched:
                    at.setdefault(v.hashCode(), (v, {}))[1][h] = e
    done, swap, gone = set(), [], []
    for h, (v, es) in at.items():
        if len(es) != 2 or done & set(es) or not all(flat[k] and e.Curve.TypeId == "Part::GeomLine" for k, e in es.items()):
            continue
        a, b = es.values()
        if a.tangentAt(a.FirstParameter).cross(b.tangentAt(b.FirstParameter)).Length > 1e-5:
            continue
        ends = [next((w for w in e.Vertexes if not w.isSame(v)), None) for e in (a, b)]
        if None in ends:
            continue
        e = Part.Edge(*ends)
        if e.tangentAt(e.FirstParameter).dot(a.tangentAt(a.FirstParameter)) < 0:
            e = Part.Edge(*reversed(ends))
        done |= set(es)
        swap.append((a, e))
        gone.append(b)
    if not swap:
        return shape
    try:
        new = shape.replaceShape(swap).removeShape(gone)
        return new if new.isValid() else shape
    except Exception:
        return shape


def _expected(fl, ids):
    """About how much a sharp corner adds or takes away. Only its size matters: it tells a corner from a wrecked part."""
    v = 0.0
    for i in ids:
        b = fl.about(i)
        t = b.turn or math.radians(90)
        v += fl.faces[i].Area / t * b.r * (math.tan(t / 2) - t / 2)
        if b.ball:
            v += b.r ** 3
    return v


def _specks(shape):
    return sum(f.Area < 1e-9 for f in shape.Faces)


def plausible(fl, ids, res):
    """Is res in one piece, as exact as before and bigger or smaller by about what a corner takes?"""
    if res is None or len(res.Solids) != len(fl.shape.Solids):
        return False
    if max(res.getTolerance(1, Part.Vertex), res.getTolerance(1, Part.Edge)) > max(0.05, 1.5 * fl.loosest):
        return False                    # "valid" only because a corner now counts as being anywhere near
    d = res.Volume - fl.volume
    want = _expected(fl, ids)
    slack = 1e-6 * abs(fl.volume)       # how well the kernel knows a volume
    signs = {fl.hollow(i) for i in ids}
    return not (abs(d) > (5 if any(fl.about(i).ball for i in ids) else 3) * want + slack or abs(d) < 0.25 * want - slack
                or len(signs) == 1 and (d if signs.pop() else -d) > slack)


def good(fl, ids, res):
    """Is res the part with these fillets gone, and nothing else changed?"""
    if not plausible(fl, ids, res) or _specks(res) > fl.specks or not res.isValid():
        return False
    faces = [(g, g.BoundBox) for g in res.Faces]
    for i in ids:
        v = Part.Vertex(fl.inner(i))
        if any(_near(box, v.Point) and g.distToShape(v)[0] < 1e-5 for g, box in faces):
            return False
    return True


def _near(bb, p):
    return bb.XMin - 1e-3 <= p.x <= bb.XMax + 1e-3 and bb.YMin - 1e-3 <= p.y <= bb.YMax + 1e-3 and bb.ZMin - 1e-3 <= p.z <= bb.ZMax + 1e-3


# The number is how far apart things may be and still count as touching: models differ in how exact they are.
QUICK = ("build 1e-5", "lean 1e-4", "build 1e-3", "lean 1e-3")
WAYS = QUICK + ("stub 1e-4", "swap 0.1", "build 0", "fill", "kernel")       # quickest first; the kernel's own way can run on for minutes


KNOWN = ("Part::GeomPlane", "Part::GeomCylinder", "Part::GeomCone", "Part::GeomToroid", "Part::GeomSphere")
KERNEL_PATIENCE = 5.0     # seconds: when the kernel's own way works, it does so within about two


def may_hang(seconds):
    """Called before a step that often gets stuck. The helper process passes it on, so that it is stopped sooner."""


def attempt(fl, ids, way):
    """One way of taking fillet faces off -> the new part, or None"""
    if fl._clean is None:
        fl._clean = fl.shape.copy()
    try:
        if way == "kernel":
            if all(fl.faces[j].Surface.TypeId in KNOWN for i in ids for j in [i, *(k for _, k, _ in fl.sides[i])]):
                return None           # only ever gets further than the others next to free-form faces
            may_hang(KERNEL_PATIENCE)
            res = fl.shape.defeaturing([fl.faces[i] for i in ids])
        elif way.startswith("swap"):
            res = swap_corner(fl, ids, float(way[5:]))
        elif way.startswith(("build", "lean", "stub")):
            kind, near = way.split()
            res = build_corner(fl, ids, float(near), kind != "build", kind == "stub")
        else:
            res = fill_corner(fl, ids, 0.5 if way == "fill" else 2.5)
        if good(fl, ids, res):
            return res.Solids[0] if res.ShapeType != "Solid" and len(res.Solids) == 1 else res
    except Exception:
        pass
    fl.restore()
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
    if b.bow and face.Surface.TypeId not in KNOWN and _straight(face.Surface, b) and all(fl.faces[j].Surface.TypeId not in KNOWN for _, j in b.springs):
        return "This face is a piece of a curved outline, like the edge of a letter, so there is no corner to bring back"
    return None


FIRST = [None, None]      # the way to try first (it worked here before), and the one that worked last


def _take(fl, ids, ways=WAYS, until=None):
    both = sorted(set(ids) | set(fl.mates(ids)))
    tries = [(both, w) for w in sorted(ways, key=lambda w: w != FIRST[0])]
    if len(both) > len(set(ids)):           # or the chamfer stays round at the end
        tries += [(sorted(set(ids)), w) for w in ways if w.startswith(("stub", "fill"))]
    for which, way in tries:
        if until and time.time() > until:
            return None
        res = attempt(fl, which, way)
        if res is not None:
            FIRST[1] = way
            return drop_names(res)
    return None


def _marks(fl, ids):
    return [(fl.faces[i].Surface.TypeId, fl.inner(i)) for i in ids]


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
    at, edges = {}, []
    for f in shape.Faces:
        for e in f.Edges:
            at.setdefault(e.hashCode(), (e, []))[1].append(f)
    spots = {}              # a few points of every face that is looked at

    def same(f, g, surface):
        if f.Surface.TypeId != surface.TypeId:
            return False
        h = f.hashCode()
        if h not in spots:
            spots[h] = [_inner(f)] + [_mid(e) for e in f.Edges[:3]]
        try:
            return all((surface.value(*surface.parameter(p)) - p).Length <= 2e-3 for p in spots[h])
        except Exception:
            return False
    wanted = []
    for a, b, near in pairs:
        box = near.BoundBox
        box.enlarge(2.5 * r)
        wanted.append((a, a.Surface, b, b.Surface, near, box))
    for e, fs in at.values():
        if len(fs) != 2 or e.Degenerated:
            continue
        for a, sa, b, sb, near, box in wanted:
            if not box.intersect(e.BoundBox):
                continue
            if (same(fs[0], a, sa) and same(fs[1], b, sb)) or (same(fs[0], b, sb) and same(fs[1], a, sa)):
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


BUDGET = 10.0           # seconds for the quick ways, and again for the slow ones


def remove_one(shape, marks, everything=False, fl=None, quick=False, keep=None, tried=False):
    """Takes the fillet with the given points on it off (or several at once) -> (new shape or None, {"r", "faces",
    "lost": other fillets that stayed off, "flat": it ends flat where other fillets meet it}). quick: only the quick ways; tried: these failed already, so only
    the others. keep(shape, info): is told of a result that is good enough, before a last step that may get stuck."""
    fl = fl or Fillets(shape)
    first = _again(fl, marks)
    if not first:
        return shape, {"r": 0, "faces": 0, "lost": 0, "flat": False}        # it went with the one before
    ids = sorted(set().union(*(fl.chain(i, everything) for i in first)))
    info = {"r": fl.blends[first[0]].r, "faces": len(ids), "lost": 0, "flat": False}
    others = [] if everything else fl.joined(ids)
    if not others:
        new = _in_turns(fl, ids, QUICK[::2] if quick and len(first) > 1 else QUICK if quick else WAYS[len(QUICK):] if tried else WAYS, time.time() + BUDGET, split=not quick)
        return new and new.shape, info
    res = None if tried else _with_others(fl, ids, others, info, time.time() + BUDGET, keep)
    if res is None and not quick:
        # the sharp corner can at least run up to where the others begin
        info["lost"] = 0
        res = _take(fl, ids, ("stub 1e-4",) if tried else QUICK + ("stub 1e-4",), time.time() + BUDGET)
        info["flat"] = res is not None
        if res is None:
            res = _take(fl, sorted(set(ids) | set(others)), ("fill", "kernel"))
            info["lost"] = 1
    return res, info


def _groups(fl, ids):
    """These fillet faces as whole fillets: [(radius, faces)], the smallest first"""
    out, left = [], set(ids)
    while left:
        c = set(fl.chain(min(left))) & left | {min(left)}
        left -= c
        out.append((fl.blends[min(c)].r, sorted(c)))
    return sorted(out, key=lambda g: g[0])


def _in_turns(fl, ids, ways, until=None, split=True):
    """Takes all these fillets off, every size in one go and the small ones first, because they run around the bigger ones
    -> what is left as Fillets, or None. split: when a size doesn't come off in one go, try its fillets one by one."""
    sizes = []
    for r, c in _groups(fl, ids):
        if sizes and abs(sizes[-1][0] - r) <= SAME_SIZE * r:
            sizes[-1][1].append(c)
        else:
            sizes.append((r, [c]))
    touch = any(j in ids and abs(fl.blends[j].r - fl.blends[i].r) > SAME_SIZE * fl.blends[i].r for i in ids for _, j, _ in fl.sides[i])
    alone = sum(len(cs) for _, cs in sizes) == 1
    if not touch:
        res = _take(fl, ids, ways if alone else ways[::2][:2], until)
        if res is not None or alone or not split and len(sizes) == 1:
            return None if res is None else Fillets(res, fl)
    todo, cur = [(_marks(fl, [i for c in cs for i in c]), [_marks(fl, c) for c in cs]) for _, cs in sizes], fl
    for together, apart in todo:
        one_go = len(apart) == 1 or not split
        for marks in [together] if one_go else apart if len(todo) == 1 and not touch else [together, *apart]:
            now = _again(cur, marks)
            if not now:
                continue
            res = _take(cur, now, ways if marks is not together or one_go else ways[::2][:2], until)
            if res is not None:
                cur = Fillets(res, cur)
            elif marks is not together or one_go:
                return None
    return cur


def _with_others(fl, ids, others, info, until, keep):
    """Other fillets run into this one, so its corner can't be sharp while they are there: they come off first, the small
    ones before the rest, and go back on along the new edges."""
    marks = _marks(fl, ids)
    groups = _groups(fl, others)
    small = [g for g in groups if g[0] < info["r"] * (1 - SAME_SIZE)]
    same = [g for g in groups if g not in small]
    back = {}                 # the ones of one size go back together: they meet in the corners
    for r, c in groups:
        r = next((x for x in back if abs(x - r) <= SAME_SIZE * r), r)
        back[r] = back.get(r, []) + _pairs(fl, c)
    cur = _in_turns(fl, sorted({i for _, c in small for i in c}), QUICK, until) if small else fl
    if cur is None:
        return None
    mine = _again(cur, marks)
    extra = _again(cur, [m for _, c in same for m in _marks(fl, c)])
    if not mine:
        return None
    res = _take(cur, sorted(set(mine) | set(extra)), QUICK, until)
    if res is None:
        return None
    if keep:
        keep(res, dict(info, lost=len(back)))
    for r, pairs in sorted(back.items(), reverse=True):
        new = _put_back(res, r, pairs) if pairs else res
        if new is None:
            info["lost"] += 1
        else:
            res = new
    return res


def meet(fl, ids):
    """Do any two of these fillets touch, or run into the same third one?"""
    seen = {}
    for i in ids:
        c = set(fl.chain(i))
        for j in c | set(fl.joined(c)) | {k for q in c for _, k, _ in fl.sides[q] if k in fl.blends}:
            if seen.setdefault(j, min(c)) != min(c):
                return True
    return False


def nearby(fl, ids):
    """A name for the shape around these fillets. What came of a try depends on that, so it isn't tried again elsewhere on a
    part that only changed far away."""
    ids = set(ids) | set(fl.joined(ids))
    room = 3 * max(fl.blends[i].r for i in ids)
    box = FreeCAD.BoundBox()
    for i in ids:
        box.add(fl.boxes[i])
    box.enlarge(room)
    near, seen = [fl.faces[i].Surface.TypeId for i, b in enumerate(fl.boxes) if box.intersect(b)], set()
    for i, b in enumerate(fl.boxes):
        if not box.intersect(b):
            continue
        for e, _, smooth in fl.sides[i]:            # of an edge only what is near: the rest of it may change
            if e.hashCode() not in seen and box.intersect(e.BoundBox):
                seen.add(e.hashCode())
                near.append(repr((e.Curve.TypeId, smooth, sorted([round(x, 2) + 0.0 for x in v.Point] for v in e.Vertexes if box.isInside(v.Point)))))
    return hashlib.sha1(repr(sorted(near)).encode()).hexdigest()


# ---------------------------------------------------------------- in a process of its own
# The kernel can run on for minutes on a hard corner and can't be interrupted, so the work is done by unfillet_worker.py,
# which is stopped when a fillet takes too long. The engine stays free meanwhile.
#
# remove() goes step by step, one fillet at a time, and every step is kept: the same step from the same shape is never done
# twice, so with one more fillet picked only that one is worked on. The result is the same as doing it all at once, because
# that goes through the same steps. A step that is under way when the next click replaces the rebuild runs on for a moment,
# and is taken over if it is needed again.

PATIENCE = 20.0          # seconds for one step
RUN_ON = 5.0             # seconds a step may go on after its rebuild was stopped
KEPT = 80                # steps
_lock = threading.Lock()
_helper = [None, None]   # the process, and the timer that ends it when it has nothing to do
_going = [None]          # the step it is at: (key, its answers)
_steps = collections.OrderedDict()       # key of a step -> what came of it
_known = collections.OrderedDict()       # nearby() of a fillet -> the slow way that worked there, or ""
_bases = []              # the last shapes: (shape, key, file, Fillets)
_dir = [None]


def _folder():
    if _dir[0] is None or not os.path.isdir(_dir[0]):
        _dir[0] = tempfile.mkdtemp(prefix="groma-unfillet-", dir=os.environ.get("GROMA_WORKER_TMP") or None)
        _steps.clear()
        _bases.clear()
        atexit.register(shutil.rmtree, _dir[0], True)
    return _dir[0]


def _base(shape):
    d = _folder()
    for b in _bases:
        if b[0].isSame(shape):
            return b
    file = os.path.join(d, "base-%d.brep" % time.time_ns())
    shape.exportBrep(file)
    with open(file, "rb") as fh:
        key = hashlib.sha1(fh.read()).hexdigest()
    _bases.append((shape, key, file, Fillets(shape)))
    while len(_bases) > 3:
        _forget(_bases.pop(0)[2])
    return _bases[-1]


def look(shape):
    """Fillets of a shape, kept for the next click. Only to ask, never for tries: those change it."""
    with _lock:
        return _base(shape)[3]


def _forget(file):
    try:
        os.remove(file)
    except OSError:
        pass


def _start():
    env = dict(os.environ, GROMA_SYSPATH=json.dumps([p for p in sys.path if p]))
    p = subprocess.Popen([sys.executable, "-u", os.path.join(os.path.dirname(os.path.abspath(__file__)), "unfillet_worker.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                         text=True, encoding="utf-8", bufsize=1, **hostos.no_window())
    hostos.end_with_me(p)
    return p


def _end():
    p, _helper[0], _going[0] = _helper[0], None, None
    if p:
        try:
            p.kill()
            p.wait(5)
        except Exception:
            pass


def _end_later(seconds):
    def end():
        with _lock:
            if _helper[1] is me:
                _end()
    me = _helper[1] = threading.Timer(seconds, end)
    me.daemon = True
    me.start()


def _listen_one(p, lines):
    """Passes on the helper's answers to one request."""
    for line in p.stdout:
        if line.startswith("@@"):
            a = json.loads(line[2:])
            lines.put(a)
            if "done" in a:
                return
    lines.put(None)


NOTHING = {"ok": False, "r": 0, "faces": 0, "lost": 0, "flat": False, "file": None}


def remove(shape, points, everything=False, show=None):
    """Takes the fillets at the given points [(surface type, point)] off a shape -> (new shape, one answer for each:
    {"ok", "r", "faces", "lost", "flat", "why"}). The quick ways for every fillet first, then the slow ones for what is left: a
    hard fillet may come off clean once the ones next to it are gone. show(file): is told of the shape after each fillet."""
    points = [(t, tuple(q)) for t, q in points]
    with _lock:
        if _helper[1]:
            _helper[1].cancel()
            _helper[1] = None
        rest = 60
        try:
            _, at, file, _ = _base(shape)
            first, answers, shown = file, {}, file

            def step(kind, ks, tried=False):
                nonlocal at, file, shown
                key = hashlib.sha1(json.dumps([at, kind, [points[k] for k in ks], everything, tried]).encode()).hexdigest()
                got = _steps.get(key)
                if got is None:
                    if show and file != shown:          # what was known already, before the wait
                        show(file)
                        shown = file
                    got = _steps[key] = _run(key, {"at": at, "in": file, "out": os.path.join(_folder(), key + ".brep"), "kind": kind,
                                                   "points": [points[k] for k in ks], "everything": everything, "tried": tried}, len(answers), len(points))
                    while len(_steps) > KEPT:
                        old = _steps.popitem(last=False)[1]
                        if old["file"] and old["file"] != file:
                            _forget(old["file"])
                    if show and got["file"]:
                        show(got["file"])
                        shown = got["file"]
                else:
                    _steps.move_to_end(key)
                if got["file"]:
                    at, file = key, got["file"]
                return got

            seen = {}
            for k in range(len(points)):
                seen[k] = at
                a = step("quick", [k])
                if a["ok"] or a["why"] in ("slow", "crash"):
                    answers[k] = a
            left = [k for k in range(len(points)) if k not in answers]
            if len(left) > 1:                       # some only come off together, where they meet
                a = step("together", left)
                if a["ok"]:
                    answers.update({k: a if k == left[0] else dict(a, lost=0) for k in left})
            for k in left:
                if k not in answers:
                    answers[k] = step("slow", [k], seen[k] == at)
            if file != first:
                shape = Part.Shape()
                shape.importBrep(file)
            return shape, [answers[k] for k in range(len(points))]
        except progress.Stopped:
            rest = RUN_ON if _going[0] else 60
            raise
        finally:
            _end_later(rest)


def _run(key, job, done, total):
    """Has the helper do one step -> what came of it"""
    if _going[0] and _going[0][0] != key:
        _end()                         # busy with something nobody needs now
    if _going[0] is None:
        if _helper[0] is None or _helper[0].poll() is not None:
            _helper[0] = _start()
        p, lines = _helper[0], queue.Queue()
        try:
            p.stdin.write(json.dumps(dict(job, known=dict(_known))) + "\n")
            p.stdin.flush()
        except OSError:
            pass                # it is gone: the listener says so
        threading.Thread(target=_listen_one, args=(p, lines), daemon=True).start()
        _going[0] = (key, lines)
    lines, near, spare, limit, got = _going[0][1], None, None, None, None
    while True:
        a, since = {"stop": "slow"}, time.time()
        while time.time() - since < (limit or PATIENCE):
            progress.report(done, total, "fillet")       # Stop takes effect here
            try:
                a = lines.get(timeout=0.05)
                break
            except queue.Empty:
                pass
        if a is None or "stop" in a:
            _end()
            if near and not spare:
                _learn(near, "")
            return spare or dict(NOTHING, why="corner" if limit else "slow" if a else "crash")
        if "done" in a:
            _going[0] = None
            return got or dict(NOTHING, why="crash")
        limit = a.get("limit")
        if "near" in a:
            near = a["near"]
        elif a.get("spare"):
            spare = a
        elif "ok" in a:
            got = a
            if near:
                _learn(near, a.get("way") or "")


def _learn(near, way):
    _known[near] = way
    while len(_known) > 200:
        _known.popitem(last=False)
