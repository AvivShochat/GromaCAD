"""Builds the "organic" feature: the flat face is swapped for the sculpted surface, and the part stays an exact solid.
ctx is the rebuild (regen.Studio). Imported only by the FreeCAD engine.

Feature fields: face (the flat face), cells (detail: cells along the longer side), flatRim, and what the window sculpted:
grid [nu, nv], disp + scale (grid.py decode), dir (the grid's u direction in the world) and size (the face's size when it
was sculpted, so that a resized face stretches the sculpt with it). live: the dialog is open; the shape is checked but the
part is left as it was, because the window draws the sculpted face itself."""
import math

import numpy as np
import FreeCAD  # noqa: F401  (before Part)
import Part
from groma_sdk import FeatureError, V, is_planar, plane_frame_from_face

from . import grid

SIDE_TOL = 1e-6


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


def _loops(face, u, v, step):
    """The outline as loops of points (x along u, y along v), curves sampled every `step` mm. -> (loops, straight sides)"""
    loops, lines = [], []
    for w in face.Wires:
        pts = []
        for e in w.OrderedEdges:
            if _straight(e):
                q = e.discretize(max(2, int(math.ceil(e.Length / step)) + 1))
            else:
                q = e.discretize(max(17, int(math.ceil(e.Length / step)) + 1))
            xy = np.array([(p.dot(u), p.dot(v)) for p in q])
            if e.Orientation == "Reversed":
                xy = xy[::-1]
            if pts and np.hypot(*(xy[0] - pts[-1][-1])) > np.hypot(*(xy[-1] - pts[-1][-1])):
                xy = xy[::-1]
            if len(pts) == 1 and np.hypot(*(xy[0] - pts[0][-1])) > 1e-4:       # the first edge ran the wrong way
                pts[0] = pts[0][::-1]
                if np.hypot(*(xy[0] - pts[0][-1])) > np.hypot(*(xy[-1] - pts[0][-1])):
                    xy = xy[::-1]
            pts.append(xy)
            if _straight(e):
                lines.append(xy)
        loops.append(np.concatenate([p[:-1] for p in pts]))
    return loops, lines


def layout(face, f):
    """Where the grid lies on the face: frame, size, cells and locked points."""
    n = face.normalAt(*[sum(face.ParameterRange[k:k + 2]) / 2.0 for k in (0, 2)])
    n.normalize()
    d = f.get("dir")
    u = _u_direction(face, n, V(*d) if d else None)
    v = n.cross(u)
    diag = face.BoundBox.DiagonalLength
    cells = int(f.get("cells") or 64)
    loops, lines = _loops(face, u, v, max(diag / 1000.0, diag / cells / 6.0))
    every = np.concatenate(loops)
    lo, hi = every.min(axis=0), every.max(axis=0)
    # a side made by a straight edge is exact; one that a curve bulges out to gets a little room
    for k in (0, 1):
        for side, sign in ((lo, -1), (hi, 1)):
            if not any(np.abs(xy[:, k] - side[k]).max() < SIDE_TOL for xy in lines):
                side[k] += sign * 0.01 * diag
    size = hi - lo
    if size.min() < 0.05:
        raise FeatureError("This face is too narrow to sculpt")
    g = f.get("grid")
    su, sv = (int(g[0]) - 3, int(g[1]) - 3) if g and f.get("disp") else grid.cells_for(size[0], size[1], cells)
    if not (grid.MIN_CELLS <= su <= grid.MAX_CELLS and grid.MIN_CELLS <= sv <= grid.MAX_CELLS):
        raise FeatureError("The sculpted grid has a wrong size")
    unit = np.array([su, sv]) / size
    in_cells = [(lp - lo) * unit for lp in loops]
    # snap to the sides, so that rounding can't put a straight side a hair inside
    for lp in in_cells:
        for k, s in ((0, su), (1, sv)):
            lp[np.abs(lp[:, k]) < 1e-5, k] = 0.0
            lp[np.abs(lp[:, k] - s) < 1e-5, k] = float(s)
    lock = grid.lock_mask(in_cells, su, sv, bool(f.get("flatRim")))
    h = face.CenterOfMass.dot(n)
    o = u * float(lo[0]) + v * float(lo[1]) + n * h
    plain = all((((lp == 0) | (lp == [su, sv])).any(axis=1)).all() for lp in in_cells)
    return dict(o=o, u=u, v=v, n=n, size=size, cells=(su, sv), loops=in_cells, lock=lock, plain=plain)


def surface(lay, disp):
    su, sv = lay["cells"]
    P = grid.net(disp, *lay["size"])
    o, u, v, n = lay["o"], lay["u"], lay["v"], lay["n"]
    M = np.array([[u.x, u.y, u.z], [v.x, v.y, v.z], [n.x, n.y, n.z]])
    W = (P @ M + np.array([o.x, o.y, o.z])).tolist()
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots([[V(*p) for p in row] for row in W], [4] + [1] * (su - 1) + [4], [4] + [1] * (sv - 1) + [4],
                               [float(i) for i in range(su + 1)], [float(i) for i in range(sv + 1)], False, False, 3, 3)
    return s


def sculpted_face(flat, lay, disp):
    """The surface, trimmed to the flat face's outline (which lies exactly on it: its cells are locked flat)."""
    whole = surface(lay, disp).toShape()
    if lay["plain"]:
        return whole
    # split by the outline's edges, not by a prism: a sculpt may hang over the outline
    _, pieces = whole.generalFuse(flat.Edges, 1e-5)
    faces = [x for p in pieces[0] for x in p.Faces] if pieces else []
    # the piece that holds a cell in the middle of the face
    su, sv = lay["cells"]
    I, J = np.meshgrid(np.arange(su) + 0.5, np.arange(sv) + 0.5, indexing="ij")
    pts = np.c_[I.ravel(), J.ravel()]
    free = (~lay["lock"][1:-2, 1:-2]).ravel() & grid.inside(pts, lay["loops"])
    for x, y in pts[free][:1]:
        for fc in faces:
            if fc.isPartOfDomain(float(x), float(y)):
                return fc
    raise FeatureError("The sculpted surface could not be fitted to the face's outline")


def swap_face(solid, flat, new):
    """The solid with the flat face replaced by the new one, which has the same outline."""
    shells = []
    for sh in solid.Shells:
        if any(x.isSame(flat) for x in sh.Faces):
            c = Part.makeCompound([x for x in sh.Faces if not x.isSame(flat)] + [new])
            c.sewShape(1e-5)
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


def check(solid):
    """Refuse a sculpt that passes through itself or through the rest of the part."""
    bad = "The sculpted surface runs through itself or another face of the part. Undo the last stroke or smooth it there"
    if not solid.isValid() or solid.Volume < 1e-9:
        raise FeatureError(bad)
    try:
        solid.check(True)
    except Exception as e:
        if "SelfIntersect" in str(e):
            raise FeatureError(bad)
        raise FeatureError("The sculpted surface does not make a clean solid here. Undo the last stroke or smooth it a little")


def f_organic(ctx, f):
    ref = f.get("face")
    if not ref:
        raise FeatureError("Select a flat face to sculpt")
    flat = ctx.resolve_face(ref)
    if not is_planar(flat):
        raise FeatureError("Only flat faces can be sculpted for now")
    pid = ref["part"]
    part = ctx.parts[pid]
    solid = next((s for s in part.Solids if any(x.isSame(flat) for x in s.Faces)), None)
    if solid is None:
        raise FeatureError("Select a face of a solid part")
    lay = layout(flat, f)
    nu, nv = lay["cells"][0] + 3, lay["cells"][1] + 3
    if f.get("live"):          # what the window needs to draw and sculpt the grid
        c = flat.CenterOfMass
        ctx.tools["#" + f["id"]] = {
            "part": pid, "c": [c.x, c.y, c.z], "o": list(lay["o"]), "u": list(lay["u"]), "v": list(lay["v"]), "n": list(lay["n"]),
            "size": [float(x) for x in lay["size"]], "grid": [nu, nv], "lock": "".join("1" if x else "0" for x in lay["lock"].ravel()),
            "loops": [np.round(lp, 5).ravel().tolist() for lp in lay["loops"]]}
    if lay["lock"].all():
        raise FeatureError("The grid is too coarse for this face: choose a finer detail")
    try:
        disp = grid.decode(f.get("disp"), f.get("scale") or 0, nu, nv)
    except ValueError as e:
        raise FeatureError(str(e))
    was = f.get("size")
    if was and min(was) > 0:
        disp = disp * [lay["size"][0] / was[0], lay["size"][1] / was[1], 1.0]
    disp, lost = grid.hold(disp, lay["lock"])
    if lost and f.get("live"):          # the window goes on from the eased sculpt
        text, scale = grid.encode(disp)
        ctx.tools["#" + f["id"]] = dict(ctx.tools["#" + f["id"]], eased={"disp": text, "scale": scale, "grid": [nu, nv]})
    elif lost:
        ctx.notes[f["id"]] = "The face's outline changed, so the sculpt was eased back to flat next to it. Open it to touch it up"
    if not np.abs(disp).max() > 1e-6:
        return
    new = swap_face(solid, flat, sculpted_face(flat, lay, disp))
    check(new)
    if f.get("live"):
        return
    rest = [s for s in part.Solids if not s.isSame(solid)]
    ctx.set_part_result(pid, Part.makeCompound([new] + rest) if rest else new)
