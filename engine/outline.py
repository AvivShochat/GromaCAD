"""The outline a tangent mate rolls along: the smooth chain of side faces around a picked face (a cam, a slot, a
rounded block), cut square to the direction they are extruded in and sampled as points with tangents. The mate solver
(matesolver.py, ui/js/matesolver.js) puts a cubic through them, so an arc of 100 mm radius is within 0.00001 mm.

Runs in FreeCAD's Python."""
import math

import FreeCAD
import Part

STEP = math.radians(3)      # turn between two samples
SMOOTH = math.cos(math.radians(1.5))      # faces that meet within this angle count as one smooth outline
MAX_POINTS = 900


def _normal(face, p):
    u, v = face.Surface.parameter(p)
    return face.normalAt(u, v)


def _swept_along(face, d):
    """is the face an extrusion along d (its normal square to d everywhere)?"""
    u0, u1, v0, v1 = face.ParameterRange
    for i in range(9):
        for j in range(3):
            try:
                n = face.normalAt(u0 + (u1 - u0) * (i + 0.5) / 9, v0 + (v1 - v0) * (j + 0.5) / 3)
            except Exception:
                continue
            if abs(n.dot(d)) > 1e-4:
                return False
    return True


def _line_dir(edge):
    try:
        if edge.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment"):
            d = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
            return d.normalize() if d.Length > 1e-7 else None
    except Exception:
        pass
    return None


def _directions(face):
    """directions the face may be extruded along, most likely first"""
    out = []
    srf = face.Surface
    if srf.TypeId == "Part::GeomCylinder":
        out.append(FreeCAD.Vector(srf.Axis))
    elif srf.TypeId == "Part::GeomSurfaceOfExtrusion":
        out.append(FreeCAD.Vector(srf.Direction))
    if srf.TypeId != "Part::GeomCylinder":
        for e in sorted(face.Edges, key=lambda e: e.Length):
            d = _line_dir(e)
            if d is not None and all(abs(d.dot(q)) < 0.9999 for q in out):
                out.append(d)
    return [d for d in out if _swept_along(face, d)]


def _chain(shape, fi, d, edge_faces):
    """[face indices] of the smooth run of side faces through face fi, in order, and whether it closes"""
    faces = shape.Faces

    def nexts(i):
        out = []
        for e in faces[i].Edges:
            ed = _line_dir(e)
            if ed is None or abs(ed.dot(d)) < 0.9999:
                continue
            for k in edge_faces.get(e.hashCode(), ()):
                if k == i or not any(e.isSame(q) for q in faces[k].Edges) or not _swept_along(faces[k], d):
                    continue
                p = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
                if _normal(faces[i], p).dot(_normal(faces[k], p)) > SMOOTH and k not in out:
                    out.append(k)
        return out

    chain = [fi]
    for back in (False, True):
        while True:
            more = [k for k in nexts(chain[0] if back else chain[-1]) if k not in chain]
            if not more:
                break
            chain.insert(0, more[0]) if back else chain.append(more[0])
    return chain


def _cut(face, d):
    """the face's cross-section edges square to d, at a height where they run from side to side in one piece"""
    pts = [v.Point.dot(d) for v in face.Vertexes] + [p.dot(d) for e in face.Edges for p in e.discretize(8)]
    lo, hi = min(pts), max(pts)
    best = None
    for f in (0.5, 0.37, 0.63, 0.2, 0.8, 0.08, 0.92):
        try:
            ws = face.slice(d, lo + (hi - lo) * f)
        except Exception:
            continue
        if not ws:
            continue
        if best is None or len(ws) < len(best) or (len(ws) == len(best) and sum(w.Length for w in ws) > sum(w.Length for w in best) + 1e-6):
            best = ws
        if len(ws) == 1:
            break
    return [e for w in (best or []) for e in w.Edges]


def _sample(edge, face, d, flat):
    """[x, y, tx, ty] along one cross-section edge, the free side on the right"""
    if _line_dir(edge) is not None:
        ts = [edge.FirstParameter, edge.LastParameter]
    else:
        ps = edge.discretize(Angular=STEP, Curvature=1e-3, Minimum=5)
        ts = [edge.Curve.parameter(p) for p in ps]
        ts[0], ts[-1] = edge.FirstParameter, edge.LastParameter
        if any(b <= a for a, b in zip(ts, ts[1:])):
            n = max(8, len(ps))
            ts = [edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * i / n for i in range(n + 1)]
    # the cut itself is only good to about 0.0001 mm, so take the points back to the surface, and the tangents from it
    out = []
    for t in ts:
        u, v = face.Surface.parameter(edge.valueAt(t))
        g = d.cross(face.normalAt(u, v))
        out.append(list(flat(face.Surface.value(u, v))) + [g.dot(flat.x), g.dot(flat.y)])
    a, b = out[0], out[1]
    return out if (b[0] - a[0]) * a[2] + (b[1] - a[1]) * a[3] > 0 else out[::-1]


class _Flat:
    def __init__(self, o, x, y):
        self.o, self.x, self.y = o, x, y

    def __call__(self, p):
        q = p - self.o
        return q.dot(self.x), q.dot(self.y)


def face_outline(shape, fi):
    """The smooth outline through face fi of a part: {o, z, surf: {t: 'prof', x, pts, closed}, faces}, or None when the
    face is not the side of an extrusion."""
    faces = shape.Faces
    face = faces[fi]
    edge_faces = {}
    for i, f in enumerate(faces):
        for e in f.Edges:
            edge_faces.setdefault(e.hashCode(), []).append(i)
    best = None
    for d in _directions(face):
        ch = _chain(shape, fi, d, edge_faces)
        if best is None or len(ch) > len(best[1]):
            best = (d, ch)
    if best is None:
        return None
    d, chain = best
    d = FreeCAD.Vector(d).normalize()
    x = d.cross(FreeCAD.Vector(1, 0, 0) if abs(d.x) < 0.9 else FreeCAD.Vector(0, 1, 0)).normalize()
    c = face.CenterOfMass
    flat = _Flat(c, x, d.cross(x))
    runs = [r for i in chain for e in _cut(faces[i], d) for r in [_sample(e, faces[i], d, flat)] if len(r) > 1]
    if not runs:
        return None
    # join the runs end to end, starting from the picked face's
    near = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1]) < 2e-3
    pts = runs.pop(0)
    joined = True
    while joined and runs:
        joined = False
        for r in runs:
            if near(pts[-1], r[0]):
                pts, joined = pts + r[1:], True
            elif near(pts[0], r[-1]):
                pts, joined = r[:-1] + pts, True
            if joined:
                runs.remove(r)
                break
    closed = len(pts) > 3 and near(pts[0], pts[-1])
    if closed:
        pts = pts[:-1]
    if len(pts) > MAX_POINTS:
        k = int(math.ceil(len(pts) / float(MAX_POINTS)))
        pts = [p for i, p in enumerate(pts) if i % k == 0 or i == len(pts) - 1]
    r = lambda v, n: [round(q, n) + 0.0 for q in v]
    return {"o": r(c, 5), "z": r(d, 9), "faces": sorted(chain),
            "surf": {"t": "prof", "x": r(x, 9), "closed": closed, "pts": [r(p[:2], 6) + r(p[2:], 7) for p in pts]}}
