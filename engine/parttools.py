"""Everyday part tools for a Part Design: extrude end options, Hole, Draft, Rib and variable-radius fillets.

regen.py adds these to its Studio class (install, at the end of this file). Hole, Rib and every solid extrude finish
in Studio.apply_boolean(f, tool), so a feature pattern can repeat their tool shape.

Up to a face, up to next and ribs work the same way: build the shape longer than needed, cut it with the
parts or the face, and keep the piece that starts at the sketch.
"""
import json
import math
import os

import progress
import Part

from elementnames import drop_names
from regen import (THROUGH_ALL, FeatureError, V, edge_mid, face_center, face_normal, is_planar, offset_thicken, vec)

STRAIGHT = ("Part::GeomLine", "Part::GeomLineSegment")
EPS = 1e-4          # mm: how far past the start to look for material


# ---------------------------------------------------------------- hole sizes (one table for the window and the engine)
_SIZES = None


def hole_sizes():
    global _SIZES
    if _SIZES is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "ui", "data", "hole_sizes.json"), encoding="utf-8") as fh:
            _SIZES = json.load(fh)
    return _SIZES


def hole_dims(f):
    """The numbers a Hole feature is built with. A standard size sets the diameter, and the counterbore or
    countersink too unless customHead is on. -> {d, cb, cbDepth, cs, csAngle}"""
    style, sizing = f.get("style") or "simple", f.get("sizing") or "clearance"
    if style not in ("simple", "counterbore", "countersink"):
        raise FeatureError("Unknown hole style: %s" % style)
    num = lambda k, d: float(f.get(k) if f.get(k) not in (None, "") else d)
    row = None
    if sizing in ("clearance", "tapped"):
        row = hole_sizes()["sizes"].get(f.get("size") or "M5")
        if row is None:
            raise FeatureError("Unknown hole size %s" % f.get("size"))
        fit = f.get("fit") or "normal"
        if sizing == "clearance" and fit not in ("close", "normal", "loose"):
            raise FeatureError("Unknown fit: %s" % fit)
        d = row["tap"] if sizing == "tapped" else row[fit]
    elif sizing == "custom":
        d = num("diameter", 5)
    else:
        raise FeatureError("Unknown hole type: %s" % sizing)
    own = row is None or f.get("customHead")
    out = {"d": d, "cb": num("cbDiameter", 2 * d) if own else row["cb"], "cbDepth": num("cbDepth", d) if own else row["cbDepth"],
           "cs": num("csDiameter", 2 * d) if own else row["cs"], "csAngle": num("csAngle", 90) if own else 90.0}
    if d <= 0:
        raise FeatureError("Diameter must be greater than zero")
    if style == "counterbore" and (out["cb"] <= d or out["cbDepth"] <= 0):
        raise FeatureError("The counterbore must be wider than the hole and have a depth")
    if style == "countersink" and (out["cs"] <= d or not 10 <= out["csAngle"] <= 170):
        raise FeatureError("The countersink must be wider than the hole, with an angle from 10 to 170 degrees")
    return out


# ---------------------------------------------------------------- shared geometry
def _solids(st):
    return [st.parts[p] for p in st.part_order if st.parts[p].Solids]


def _reach(shapes, points):
    """A length that takes any of the points past every shape, whatever the direction."""
    r = 0.0
    for sh in shapes:
        bb = sh.BoundBox
        c, d = bb.Center, bb.DiagonalLength
        r = max([r] + [(c - p).Length + d for p in points])
    return r * 1.05 + 10.0


def _samples(face):
    """A few points inside a flat face."""
    pts, tris = face.tessellate(0.1)
    tris = sorted(tris, key=lambda t: -(pts[t[1]] - pts[t[0]]).cross(pts[t[2]] - pts[t[0]]).Length)
    return [(pts[a] + pts[b] + pts[c]) * (1.0 / 3) for a, b, c in tris[:12]]


def _inside(shapes, p):
    return any(sh.BoundBox.isInside(p) and sh.isInside(p, 1e-7, False) for sh in shapes)


def _big_box(o, n, size):
    """The half space on the n side of the plane through o, as a big box."""
    n = V(n)
    n.normalize()
    ref = V(1, 0, 0) if abs(n.x) < 0.9 else V(0, 1, 0)
    x = ref - n * ref.dot(n)
    x.normalize()
    y = n.cross(x)
    return Part.makePlane(size * 2, size * 2, o - x * size - y * size, n, x).extrude(n * size)


def _one(shapes):
    if len(shapes) == 1:
        return shapes[0]
    return drop_names(shapes[0].fuse(shapes[1:]).removeSplitter())


def _touching(shape, other, tol=1e-6):
    return shape.distToShape(other)[0] < tol


def _holding(solids, points):
    return [s for s in solids if any(s.isInside(p, 1e-7, True) for p in points)]


# ---------------------------------------------------------------- draft
def _cone_solid(c, axis, r_at, z0, z1):
    """A solid cone (or cylinder) around axis through c, radius r_at(z) from height z0 to z1."""
    a, b = r_at(z0), r_at(z1)
    if min(a, b) <= 1e-6:
        raise FeatureError("The draft angle is too large: a round face would shrink to a point")
    base = c + axis * z0
    if abs(a - b) < 1e-9:
        return Part.makeCylinder(a, z1 - z0, base, axis)
    return Part.makeCone(a, b, z1 - z0, base, axis)


def draft_faces(solid, faces, o, d, angle):
    """Lean faces of a solid so they make `angle` degrees with the pull direction d, narrowing the part along d.
    Each face turns about where it meets the neutral plane (through o, square to d).

    The faces are first moved out past where they end up (neighbours follow, so corners stay sharp), then what
    lies outside each leaning face is cut away."""
    t = math.tan(math.radians(angle))
    d = V(d)
    d.normalize()
    faces = list(faces)
    # walls joined by round corners lean together, or the corners would no longer be smooth
    grew = True
    while grew:
        grew = False
        for fc in solid.Faces:
            if any(fc.isSame(g) for g in faces) or not (_leanable_round(fc, d) or _side_wall(fc, d)):
                continue
            if any(_smooth_neighbours(fc, g) for g in faces):
                faces.append(fc)
                grew = True
    plan = []
    for fc in faces:
        pts = [p for e in fc.Edges for p in e.discretize(9)]
        zs = [(p - o).dot(d) for p in pts]
        if is_planar(fc):
            n = face_normal(fc)
            m = n - d * n.dot(d)
            if m.Length < 0.05:
                raise FeatureError("A face square to the pull direction can't be drafted: pick the side faces")
            m.normalize()
            p0 = o + m * ((face_center(fc) - o).dot(n) / m.dot(n))
            n2 = m * math.cos(math.radians(angle)) + d * math.sin(math.radians(angle))
            move = [(p0 - p).dot(n2) / n2.dot(n) for p in pts]
            plan.append({"face": fc, "n": V(n), "p0": p0, "n2": n2, "move": move, "round": False})
        elif _leanable_round(fc, d):
            srf = fc.Surface
            axis_pt = V(srf.Center) if srf.TypeId == "Part::GeomCylinder" else V(srf.Apex)
            c = axis_pt + d * (o - axis_pt).dot(d)
            radial = lambda p: ((p - c) - d * (p - c).dot(d)).Length
            u, v = fc.ParameterRange[0], fc.ParameterRange[2]
            q = fc.valueAt((u + fc.ParameterRange[1]) / 2, (v + fc.ParameterRange[3]) / 2)
            nq = fc.normalAt((u + fc.ParameterRange[1]) / 2, (v + fc.ParameterRange[3]) / 2)
            out = 1.0 if nq.dot((q - c) - d * (q - c).dot(d)) > 0 else -1.0     # -1: the wall of a hole
            if srf.TypeId == "Part::GeomCylinder":
                r0 = srf.Radius
            else:      # the cone's radius where it meets the neutral plane
                r0 = abs((o - axis_pt).dot(d)) * math.tan(abs(srf.SemiAngle))
            r_at = lambda z, r0=r0, out=out: r0 - out * z * t
            move = [(r_at(z) - radial(p)) * out for z, p in zip(zs, pts)]
            plan.append({"face": fc, "c": c, "r_at": r_at, "out": out, "move": move, "round": True, "z": (min(zs), max(zs))})
        else:
            raise FeatureError("Only flat faces, and round faces along the pull direction, can be drafted")
    size = solid.BoundBox.DiagonalLength * 4 + 10
    grow = {}
    for it in plan:
        it["up"] = max(0.0, max(it["move"]))
        it["up"] = it["up"] * 1.05 + 0.01 if it["up"] > 1e-7 else 0.0
        if it["up"]:
            grow[it["face"]] = it["up"]
    if grow:
        try:
            big = solid.offsetFaces(grow)
        except Exception as e:
            raise FeatureError("Draft failed: these faces can't be moved out (%s)" % e)
        if not big.Solids or not big.isValid():
            raise FeatureError("Draft failed: draft these faces before adding fillets next to them")
        big = big.Solids[0]
    else:
        big = solid
    cutters = []
    for it in plan:
        fc = _moved_face(big, it) if it["up"] else it["face"]
        depth = it["up"] + max(0.0, -min(it["move"])) * 1.05 + 0.02
        if it["round"]:
            z0, z1 = it["z"]
            pad = 1.0 + (z1 - z0) * 0.05 + it["up"] * 2
            zlo, zhi = _z_range(fc, it["c"], d)
            cone = None
            for k in (pad, 0.05, 0.0):     # past the face's ends, but never past the cone's tip
                try:
                    cone = _cone_solid(it["c"], d, it["r_at"], zlo - k, zhi + k)
                    break
                except FeatureError:
                    if k == 0.0:
                        raise
            r = min(abs(it["r_at"](z0)), abs(it["r_at"](z1))) if it["out"] > 0 else None
            band = offset_thicken(fc, -min(depth, (r or depth) * 0.98 + it["up"]))
            cutters.append(band.cut(cone) if it["out"] > 0 else band.common(cone))
        else:
            prism = [fc.extrude(it["n"] * -depth)] + _corner_strips(big, fc, it["n"], depth)
            half = _big_box(it["p0"], it["n2"], size)
            cutters += [p.common(half) for p in prism]
    cutters = [s for c in cutters for s in c.Solids if s.Volume > 1e-9]
    if not cutters:
        return solid
    res = drop_names(big.cut(cutters).removeSplitter())
    if not res.Solids or not res.isValid():
        raise FeatureError("Draft failed: try a smaller angle")
    return res


def _z_range(fc, c, d):
    zs = [(p - c).dot(d) for e in fc.Edges for p in e.discretize(5)]
    return min(zs), max(zs)


def _leanable_round(fc, d):
    srf = fc.Surface
    return srf.TypeId in ("Part::GeomCylinder", "Part::GeomCone") and abs(abs(srf.Axis.dot(d)) - 1) < 1e-6


def _side_wall(fc, d):
    return is_planar(fc) and abs(face_normal(fc).dot(d)) < 0.99


def _smooth_neighbours(a, b):
    for e in a.Edges:
        if any(e.isSame(x) for x in b.Edges):
            p = edge_mid(e)
            try:
                na, nb = (f.normalAt(*f.Surface.parameter(p)) for f in (a, b))
            except Exception:
                continue
            if na.getAngle(nb) < 1e-3:
                return True
    return False


def _moved_face(big, it):
    """The face of the grown solid that `it`'s face became."""
    old, best = it["face"], None
    want = face_center(old)
    for fc in big.Faces:
        if it["round"]:
            srf = fc.Surface
            if srf.TypeId != old.Surface.TypeId or abs(abs(srf.Axis.dot(old.Surface.Axis)) - 1) > 1e-6:
                continue
            if srf.TypeId == "Part::GeomCylinder":
                off = srf.Center - old.Surface.Center
                if (off - srf.Axis * off.dot(srf.Axis)).Length > 1e-5 or abs(abs(srf.Radius - old.Surface.Radius) - it["up"]) > 1e-4:
                    continue
        else:
            if not is_planar(fc) or (face_normal(fc) - it["n"]).Length > 1e-5:
                continue
            if abs((face_center(fc) - want).dot(it["n"]) - it["up"]) > 1e-4:
                continue
        k = (face_center(fc) - want).Length
        if best is None or k < best[0]:
            best = (k, fc)
    if best is None:
        raise FeatureError("Draft failed: draft these faces before adding fillets next to them")
    return best[1]


def _corner_strips(solid, fc, n, depth):
    """Where a side of the part spreads out behind the face (a corner wider than 90 degrees), the cut has to
    reach past the face's own outline: thin prisms along those edges."""
    out = []
    for e in fc.Edges:
        if e.Curve.TypeId not in STRAIGHT:
            continue
        other = next((g for g in solid.Faces if not g.isSame(fc) and any(e.isSame(x) for x in g.Edges)), None)
        if other is None:
            continue
        p = edge_mid(e)
        try:
            n2 = other.normalAt(*other.Surface.parameter(p))
        except Exception:
            continue
        a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
        u = (b - a).cross(n)
        u.normalize()
        if fc.isInside(p + u * 1e-3, 1e-6, True):
            u = u * -1.0
        turn = n.getAngle(n2)                       # 0: flat, 90 degrees: a square corner
        if n2.dot(u) <= 1e-6 or not 0.09 < turn < math.pi / 2 - 1e-6:      # an inner corner, or no spreading
            continue
        w = depth / math.tan(turn)
        out.append(Part.Face(Part.makePolygon([a, b, b + u * w, a + u * w, a])).extrude(n * -depth))
    return out


def _tapered(face, d, length, angle):
    """Extrude a flat face along d with its walls leaning `angle` degrees (positive narrows, negative widens)."""
    d = V(d)
    d.normalize()
    if abs(angle) < 1e-9:
        return face.extrude(d * length)
    if all(e.Curve.TypeId in STRAIGHT + ("Part::GeomCircle",) for e in face.Edges):
        # lines and arcs: lean the walls exactly, so round corners become true cones
        off = length * math.tan(math.radians(angle))
        _offset_wire(face, face.OuterWire, -off)         # refuses an angle that closes the profile up
        for w in face.Wires:
            if not w.isSame(face.OuterWire):
                _offset_wire(face, w, off)
        body = face.extrude(d * length).Solids[0]
        sides = [f for f in body.Faces if not (is_planar(f) and abs(abs(face_normal(f).dot(d)) - 1) < 1e-6)]
        try:
            return draft_faces(body, sides, face_center(face), d, angle)
        except FeatureError:
            pass
    off = length * math.tan(math.radians(angle))
    solid = None
    for w in [face.OuterWire] + [w for w in face.Wires if not w.isSame(face.OuterWire)]:
        outer = solid is None
        end = _offset_wire(face, w, -off if outer else off)
        end.translate(d * length)
        part = Part.makeLoft([w, end], True, True)
        solid = part if outer else solid.cut(part)
    if not solid.Solids or not solid.isValid():
        raise FeatureError("The draft angle does not work for this profile: try a smaller angle")
    return solid


def _offset_wire(face, wire, off):
    """A closed flat wire moved outwards by off (inwards when negative) with sharp corners."""
    try:
        w = Part.Face(wire).makeOffset2D(off, 2).Faces[0]
        res = w.OuterWire
        # a spline's offset may come back in pieces; lines and arcs must all still be there
        plain = all(e.Curve.TypeId in STRAIGHT + ("Part::GeomCircle",) for e in wire.Edges)
        ok = w.Area > 1e-6 and (len(res.Edges) == len(wire.Edges) or not plain)
    except Exception:
        ok = False
    if not ok:
        raise FeatureError("The draft angle closes the profile before the end of the extrude: use a smaller angle or depth")
    return res.copy()


# ---------------------------------------------------------------- extrude
def _end(f, second):
    s = "2" if second else ""
    return {"type": f.get("endType" + s) or "blind", "depth": float(f.get("depth" + s, 25) or 0), "ref": f.get("endRef" + s),
            "offset": float(f.get("endOffset" + s, 0) or 0)}


def extrude_tool(st, f):
    """The solid of an Extrude feature with any of the end options."""
    ends = [_end(f, False)]
    if ends[0]["type"] != "symmetric" and f.get("second"):
        ends.append(_end(f, True))
    elif ends[0]["type"] == "throughAll" and f.get("bothSides"):
        ends.append(dict(ends[0]))
    angle = float(f.get("draftAngle", 0) or 0) * (-1.0 if f.get("draftFlip") else 1.0) if f.get("draft") else 0.0
    if not -80 < angle < 80:
        raise FeatureError("The draft angle must be less than 80 degrees")
    for e in ends:
        if e["type"] in ("blind", "symmetric") and e["depth"] <= 0:
            raise FeatureError("Depth must be greater than zero")
    start = float(f.get("startOffset", 0) or 0) if f.get("offsetStart") else 0.0
    tools = []
    for ref in f.get("regions") or []:
        if ref.get("kind") == "region":
            face, n = st.resolve_region(ref)
        else:
            face = st.resolve_face(ref)
            if not is_planar(face):
                raise FeatureError("Only planar faces can be extruded")
            n = face_normal(face)
        n = V(n.x, n.y, n.z)
        n.normalize()
        d = n * (-1.0 if f.get("flip") else 1.0)
        if start:
            face = face.copy()
            face.translate(d * start)
        if ends[0]["type"] == "symmetric":
            half = dict(ends[0], type="blind", depth=ends[0]["depth"] / 2.0)
            sides = [(d, half), (d * -1.0, half)]
        else:
            sides = [(d if k == 0 else d * -1.0, e) for k, e in enumerate(ends)]
        if not angle and all(e["type"] in ("blind", "throughAll") for _, e in sides):    # one plain prism
            lens = [THROUGH_ALL if e["type"] == "throughAll" else e["depth"] for _, e in sides]
            if len(lens) == 2:
                face = face.copy()
                face.translate(d * -lens[1])
            tools.append(face.extrude(d * sum(lens)))
        else:
            tools.append(_one([_extrude_side(st, f, face, sd, e, angle) for sd, e in sides]))
    return _one(tools)


def _extrude_side(st, f, face, d, end, angle):
    t = end["type"]
    if t == "blind":
        return _tapered(face, d, end["depth"], angle)
    solids = _solids(st)
    pts = _samples(face)
    rim = [p for e in face.Edges for p in e.discretize(9)]
    if t == "throughAll":
        return _tapered(face, d, _reach(solids, rim) if angle else THROUGH_ALL, angle)
    if t == "upToFace":
        if not end["ref"]:
            raise FeatureError("Select a face or plane to extrude up to")
        return _up_to_face(st, face, d, end, angle, pts, rim)
    if t != "upToNext":
        raise FeatureError("Unknown end type: %s" % t)
    if not solids:
        raise FeatureError("Up to next needs another part to stop at")
    length = _reach(solids, rim)
    long = _tapered(face, d, length, angle)
    ahead = [p + d * EPS for p in pts]
    ins = [_inside(solids, p) for p in ahead]
    if any(ins) and (all(ins) or f.get("op") in ("remove", "intersect")):
        # starts in material: stop where that material ends
        cand = long.common(Part.makeCompound(solids))
        keep = _holding(cand.Solids, [p for p, i in zip(ahead, ins) if i])
    elif any(ins):
        raise FeatureError("Up to next: the profile starts partly inside a part")
    else:
        keep = _holding(long.cut(solids).Solids, ahead)
    far = Part.Face(face.OuterWire).copy()
    far.translate(d * length)
    if not keep or any(_far_end(s, face, d, length) for s in keep):
        raise FeatureError("Up to next: no face covers the whole profile in this direction. Flip the direction, or use another end type")
    return _one(keep)


def _far_end(solid, face, d, length):
    """Does the solid still reach the far end of an extrude of the given length (nothing stopped it)?"""
    z0 = face_center(face).dot(d)
    return max((v.Point.dot(d) - z0 for v in solid.Vertexes), default=length) > length - 1e-3


def _up_to_face(st, face, d, end, angle, pts, rim):
    ref, off = end["ref"], end["offset"]
    flat = ref.get("kind") in ("plane", "datum") or is_planar(st.resolve_face(ref))
    if flat:
        o, _, _, n = st.resolve_frame(ref)
        k = d.dot(n)
        if abs(k) < 1e-6:
            raise FeatureError("The end face runs along the extrude direction, so it never stops it: pick another face")
        o = o - n * (off * (1.0 if k > 0 else -1.0))
        dist = [(o - p).dot(n) / k for p in rim]
        if max(dist) <= 1e-7:
            raise FeatureError("The end face is on the other side: flip the direction")
        if min(dist) < -1e-7:
            raise FeatureError("The end face cuts through the profile: move the sketch or pick another face")
        if max(dist) - min(dist) < 1e-7:
            return _tapered(face, d, max(dist), angle)
        long = _tapered(face, d, max(dist) * 1.05 + 1.0, angle)
        size = max(dist) * 4 + face.BoundBox.DiagonalLength * 4 + 10
        mid = face_center(face)
        c = mid + n * (o - mid).dot(n)
        res = long.cut(_big_box(c, n if k > 0 else n * -1.0, size))
        return _one(res.Solids)
    target = st.resolve_face(ref)
    length = _reach([target], rim)
    long = _tapered(face, d, length, angle)
    ahead = [p + d * EPS for p in pts]
    for stop in _whole_surfaces(target, length):
        if off:
            q = target.valueAt(*[(a + b) / 2 for a, b in (target.ParameterRange[:2], target.ParameterRange[2:])])
            nq = stop.normalAt(*stop.Surface.parameter(q))
            try:
                stop = stop.makeOffsetShape(off if nq.dot(d) < 0 else -off, 1e-6)
            except Exception:
                raise FeatureError("The end face can't be offset by that much")
        try:
            pieces = long.generalFuse([stop], 1e-7)[1][0]
        except Exception:
            continue
        keep = _holding([s for p in pieces for s in p.Solids], ahead)
        if keep and not any(_far_end(s, face, d, length) for s in keep):
            return _one(keep)
    raise FeatureError("The end face does not cover the whole profile in this direction: flip it, or pick a larger face")


def _whole_surfaces(target, size):
    """The end face itself, and for round faces the whole cylinder, cone or sphere it lies on."""
    out = []
    srf = target.Surface
    try:
        if srf.TypeId == "Part::GeomCylinder":
            v = srf.parameter(face_center(target))[1]
            out.append(srf.toShape(0, 2 * math.pi, v - size, v + size))
        elif srf.TypeId == "Part::GeomCone":
            out.append(srf.toShape(0, 2 * math.pi, target.ParameterRange[2], target.ParameterRange[3]))
        elif srf.TypeId == "Part::GeomSphere":
            out.append(srf.toShape())
    except Exception:
        pass
    return [target] + out


# ---------------------------------------------------------------- hole
def _hole_spots(st, refs):
    """[(point, normal)] for the picked positions: sketch points, sketch circles and arcs, round edges."""
    out = []
    for r in refs:
        k = r.get("kind")
        if k in ("skpoint", "skcurve", "skline"):
            sk = st.sketches.get(r.get("sketch"))
            if sk is None:
                raise FeatureError("Missing reference: sketch")
            n = V(sk["frame"][3])
            if k == "skpoint":
                p = st.point_of(r)
            else:
                e = sk["curves"].get(r.get("entity"))
                if e is None:
                    raise FeatureError("Missing reference: sketch curve")
                if not hasattr(e, "Curve") or e.Curve.TypeId not in ("Part::GeomCircle", "Part::GeomEllipse"):
                    raise FeatureError("Pick sketch points or circles for the hole positions")
                p = V(e.Curve.Center)
        elif k == "edge":
            e = st.edge_of(r)
            if e.Curve.TypeId != "Part::GeomCircle":
                raise FeatureError("Pick a round edge, a sketch point or a sketch circle for the hole position")
            p, n = V(e.Curve.Center), V(e.Curve.Axis)
        else:
            raise FeatureError("Pick sketch points, sketch circles or round edges for the hole positions")
        if not any((p - q).Length < 1e-6 for q, _ in out):
            out.append((p, n))
    return out


def _material_along(solids, p, d, reach):
    """[(from, to)] distances along the ray from p where it runs inside material, nearest first."""
    out = []
    line = Part.LineSegment(p, p + d * reach).toShape()
    for sh in solids:
        if not line.BoundBox.intersect(sh.BoundBox):
            continue
        for e in line.common(sh).Edges:
            t = sorted((v.Point - p).dot(d) for v in e.Vertexes)
            if t[-1] - t[0] > 1e-6:
                out.append((t[0], t[-1]))
    return sorted(out)


def _drill(f, dim, p, d, clear, depth, tip):
    """One hole as a solid of revolution: p is where it enters, d points in, clear is how far to cut back out."""
    r = dim["d"] / 2.0
    style = f.get("style") or "simple"
    top = r
    prof = []
    if style == "counterbore":
        top = dim["cb"] / 2.0
        prof = [(top, dim["cbDepth"]), (r, dim["cbDepth"])]
        head = dim["cbDepth"]
    elif style == "countersink":
        top = dim["cs"] / 2.0
        head = (top - r) / math.tan(math.radians(dim["csAngle"] / 2.0))
        prof = [(top, 0.0), (r, head)]
    else:
        head = 0.0
    if depth <= head + 1e-6 and style != "simple":
        raise FeatureError("The hole is not deeper than its %s" % style)
    pts = [(0.0, -clear), (top, -clear)] + prof + [(r, depth), (0.0, depth + tip)]
    ref = V(1, 0, 0) if abs(d.x) < 0.9 else V(0, 1, 0)
    x = ref - d * ref.dot(d)
    x.normalize()
    w = []
    for (a, z) in pts + pts[:1]:
        q = p + x * a + d * z
        if not w or (q - w[-1]).Length > 1e-9:
            w.append(q)
    return Part.Face(Part.makePolygon(w)).revolve(p, d, 360)


def hole_tool(st, f):
    refs = f.get("locations") or []
    if not refs:
        raise FeatureError("Select sketch points, circles or round edges for the holes")
    dim = hole_dims(f)
    end = f.get("endType") or "blind"
    depth = float(f.get("depth", 10) or 0)
    if end not in ("blind", "throughAll", "upToNext"):
        raise FeatureError("Unknown end type: %s" % end)
    if end == "blind" and depth <= 0:
        raise FeatureError("Depth must be greater than zero")
    if f.get("mergeAll", True) or not f.get("targets"):
        solids = _solids(st)
    else:
        ids = [t if isinstance(t, str) else t.get("part") for t in f["targets"]]
        solids = [st.parts[i] for i in ids if i in st.parts and st.parts[i].Solids]
    if not solids:
        raise FeatureError("There is no part to make a hole in")
    tip = 0.0
    if end == "blind" and not f.get("flatBottom"):
        a = float(f.get("tipAngle", 118) or 118)
        if not 60 <= a <= 180:
            raise FeatureError("The drill tip angle must be from 60 to 180 degrees")
        tip = dim["d"] / 2.0 / math.tan(math.radians(a / 2.0)) if a < 180 else 0.0
    spots = _hole_spots(st, refs)
    reach = _reach(solids, [p for p, _ in spots])
    # into the material: against the sketch normal, or along it when the part is only on that side. One choice
    # for all the holes, so a hole that misses does not turn round on its own.
    side = -1.0
    if not any(_material_along(solids, p, n * -1.0, reach) for p, n in spots) and \
            any(_material_along(solids, p, n, reach) for p, n in spots):
        side = 1.0
    if f.get("flip"):
        side = -side
    tools, missed = [], 0
    for p, n in progress.each(spots, "hole"):
        d = n * side
        d.normalize()
        runs = _material_along(solids, p, d, reach)
        if not runs:
            missed += 1
            continue
        entry = runs[0][0] if not f.get("startAtSketch") and runs[0][0] > 1e-6 else 0.0
        q = p + d * entry
        if end == "blind":
            tools.append(_drill(f, dim, q, d, entry, depth, tip))
            continue
        tool = _drill(f, dim, q, d, entry, reach, 0.0)
        if end == "upToNext":      # stop where the material it starts in ends
            stop = next((b for a, b in runs if b > entry + 1e-6), None)
            keep = _holding(tool.common(Part.makeCompound(solids)).Solids, [p + d * ((max(entry, runs[0][0]) + stop) / 2)])
            if keep:
                tool = _one(keep)
        tools.append(tool)
    if missed:
        text = "%d of %d holes miss the part" % (missed, len(spots))
        if not tools:
            raise FeatureError(("The hole misses the part" if len(spots) == 1 else text) + ": check the positions, or flip the direction")
        st.notes[f["id"]] = text
    apart = all(not a.BoundBox.intersect(b.BoundBox) for i, a in enumerate(tools) for b in tools[:i])
    return tools[0] if len(tools) == 1 else Part.makeCompound(tools) if apart else _one(tools)


# ---------------------------------------------------------------- rib
def _line_strip(a, b, n, t):
    u = (b - a).cross(n)
    u.normalize()
    u = u * (t / 2.0)
    return Part.Face(Part.makePolygon([a + u, b + u, b - u, a - u, a + u]))


def _extended(wire, reach, skip=None):
    """An open wire with its ends run on straight by reach (not along the direction skip). -> (edges, end points)"""
    edges = list(wire.OrderedEdges)
    if wire.isClosed():
        return edges, []
    ends = []
    vs = wire.OrderedVertexes
    for first, v in ((True, vs[0]), (False, vs[-1])):
        e = edges[0] if first else edges[-1]
        p = v.Point
        at0 = (e.valueAt(e.FirstParameter) - p).Length < (e.valueAt(e.LastParameter) - p).Length
        tan = e.tangentAt(e.FirstParameter if at0 else e.LastParameter)
        tan.normalize()
        out = tan * (-1.0 if at0 else 1.0)
        if skip is None or abs(out.dot(skip)) < 0.999:
            q = p + out * reach
            ends.append((q, Part.LineSegment(p, q).toShape(), first))
        else:
            ends.append((p, None, first))
    seq = ([ends[0][1]] if ends[0][1] else []) + edges + ([ends[1][1]] if ends[1][1] else [])
    return seq, [ends[0][0], ends[1][0]]


def _rib_slabs(wire, n, d, reach, t, along):
    """The rib far too long. along: it grows in the sketch plane; otherwise square to it."""
    edges, ends = _extended(wire, reach, d if along else None)
    if along:
        a, b = ends
        s = max(a.dot(d), b.dot(d)) + reach
        a2, b2 = a + d * (s - a.dot(d)), b + d * (s - b.dot(d))
        rim = [Part.LineSegment(b, b2).toShape(), Part.LineSegment(b2, a2).toShape(), Part.LineSegment(a2, a).toShape()]
        face = Part.Face(Part.Wire(Part.sortEdges(edges + rim)[0]))
        if not face.isValid():
            raise FeatureError("The rib profile folds back on itself in the rib's direction")
        face.translate(n * (-t / 2.0))
        return face.extrude(n * t), s
    if len(edges) == 1 or all(e.Curve.TypeId in STRAIGHT and abs(e.tangentAt(e.FirstParameter).cross(
            edges[0].tangentAt(edges[0].FirstParameter)).Length) < 1e-7 for e in edges):
        if edges[0].Curve.TypeId in STRAIGHT:
            pts = [v.Point for e in edges for v in e.Vertexes]
            a = pts[0]
            b = max(pts, key=lambda q: (q - a).Length)
            a = max(pts, key=lambda q: (q - b).Length)
            return _line_strip(a, b, n, t).extrude(d * reach), None
    w = Part.Wire(Part.sortEdges(edges)[0])
    try:
        if w.isClosed():
            fc = Part.Face(w)
            face = Part.Face(fc.makeOffset2D(t / 2.0, 2).OuterWire).cut(Part.Face(fc.makeOffset2D(-t / 2.0, 2).OuterWire))
        else:
            res = w.makeOffset2D(t / 2.0, 0, False, True)
            face = Part.Face(res if res.ShapeType == "Wire" else res.Wires[0])
        slab = face.extrude(d * reach)
        if slab.Volume < 0:
            slab.reverse()
    except Exception as e:
        raise FeatureError("The rib is too thick for the bends in its profile (%s)" % e)
    return slab, None


def rib_tool(st, f):
    refs = f.get("profile") or []
    if not refs:
        raise FeatureError("Select sketch lines or curves for the rib")
    t = float(f.get("thickness", 3) or 0)
    if t <= 0:
        raise FeatureError("Thickness must be greater than zero")
    solids = _solids(st)
    if not solids:
        raise FeatureError("A rib needs a part to join")
    along = (f.get("direction") or "sketch") == "sketch"
    tools = []
    for wire, n in st.curve_inputs(refs):
        if n is None:
            raise FeatureError("The rib profile must be in one plane")
        n = V(n)
        n.normalize()
        pts = [p for e in wire.Edges for p in e.discretize(9)[1:-1]]
        reach = _reach(solids, pts)
        if along:
            if wire.isClosed():
                raise FeatureError("A closed profile has no open side: set the rib direction to square to the sketch")
            vs = wire.OrderedVertexes
            d0 = (vs[-1].Point - vs[0].Point).cross(n)
            d0.normalize()
        else:
            d0 = n * -1.0
        if f.get("flip"):
            d0 = d0 * -1.0
        err = None
        for d in (d0, d0 * -1.0):       # the other side when only that one closes against the part
            try:
                tools.append(_rib_piece(wire, n, d, reach, t, along, pts, solids))
                err = None
                break
            except FeatureError as e:
                err = err or e
        if err:
            raise err
    return _one(tools)


def _rib_piece(wire, n, d, reach, t, along, pts, solids):
    slab, far = _rib_slabs(wire, n, d, reach, t, along)
    probes = [p + d * 1e-3 for p in pts]
    free = [p for p in probes if not _inside(solids, p)]
    if not free:
        raise FeatureError("The rib profile is inside the part: draw it in the open space the rib should fill")
    keep = _holding(slab.cut(solids).Solids, free)
    if not keep:
        raise FeatureError("The rib could not be built from this profile")
    size = reach - max(1.0, reach * 0.02)
    mid = wire.CenterOfMass
    for s in keep:       # a piece that runs out to the far ends was never closed off by the part
        bb = max((v.Point - mid).Length for v in s.Vertexes)
        if bb > size:
            raise FeatureError("The part does not close off this rib: its ends and its open side must run into the part. Try the other direction")
    return _one(keep)


# ---------------------------------------------------------------- variable-radius fillet
def fillet_start(edge):
    """Is the edge's start (FirstParameter) the Start radius end? The start is the end with the lower coordinate
    along the axis the edge mostly follows (ui/js/partTools.js filletEnds is the same rule)."""
    a, b = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
    v = b - a
    k = max(range(3), key=lambda i: abs(v[i]) + (1e-9 if i == 0 else 0))
    return v[k] > 0


def variable_fillet(st, f):
    r1, r2 = float(f.get("radius", 2) or 0), float(f.get("radius2", 2) or 0)
    if f.get("flip"):
        r1, r2 = r2, r1
    if min(r1, r2) <= 0:
        raise FeatureError("Both radii must be greater than zero")
    for pid, edges in st.resolve_edges(f.get("edges") or []).items():
        shape = st.parts[pid]
        for e in edges:
            if e.isClosed():
                raise FeatureError("A closed edge has no start and end: use a constant radius for it")
        for i, e in enumerate(edges):
            for g in edges[:i]:
                if _run_on(e, g):
                    raise FeatureError("Two of these edges run smoothly into each other. Pick one of them: the fillet carries on "
                                       "along the others with the radius it ends with")
        res, todo = shape, [(e, fillet_start(e)) for e in edges]
        for want in (True, False):
            group = [e for e, s in todo if s is want]
            if not group:
                continue
            a, b = (r1, r2) if want else (r2, r1)
            try:
                now = [min(res.Edges, key=lambda x: (edge_mid(x) - edge_mid(e)).Length + abs(x.Length - e.Length)) for e in group]
                ok = []
                for x, e in zip(now, group):       # an earlier group may have turned the edge round
                    same = (x.valueAt(x.FirstParameter) - e.valueAt(e.FirstParameter)).Length <= \
                           (x.valueAt(x.FirstParameter) - e.valueAt(e.LastParameter)).Length
                    ok.append(same)
                if all(ok):
                    cand = res.makeFillet(a, b, now)
                else:
                    cand = res
                    for x, same in zip(now, ok):
                        cand = cand.makeFillet(a if same else b, b if same else a, [x])
            except Exception:
                cand = None
            if cand is None or not cand.isValid() or not cand.Solids or not _sound(cand):
                raise FeatureError("Fillet failed: a radius may be too large for the selected edges")
            res = drop_names(cand)
        st.set_part_result(pid, res)


def _sound(shape):
    """The kernel's thorough check: a radius larger than the face gives a shape isValid() lets through."""
    try:
        shape.check(True)
        return True
    except Exception:
        return False


def _run_on(a, b):
    for ta, pa in ((a.tangentAt(u), a.valueAt(u)) for u in (a.FirstParameter, a.LastParameter)):
        for tb, pb in ((b.tangentAt(u), b.valueAt(u)) for u in (b.FirstParameter, b.LastParameter)):
            if (pa - pb).Length < 1e-6 and ta.cross(tb).Length < 1e-3:
                return True
    return False


# ---------------------------------------------------------------- the features
def f_hole(self, f):
    self.apply_boolean(dict(f, op="remove"), hole_tool(self, f))


def f_rib(self, f):
    self.apply_boolean(dict(f, op="add", mergeAll=True), rib_tool(self, f))


def f_draft(self, f):
    refs = f.get("faces") or []
    if not refs:
        raise FeatureError("Select faces to draft")
    if not f.get("neutral"):
        raise FeatureError("Select a neutral plane: a flat face or plane the faces turn about")
    a = float(f.get("angle", 3) or 0)
    if not 0 < a < 60:
        raise FeatureError("The draft angle must be between 0 and 60 degrees")
    o, _, _, n = self.resolve_frame(f["neutral"])
    if f.get("flip"):
        n = n * -1.0
    by = {}
    for r in refs:
        fc = self.resolve_face(r)
        lst = by.setdefault(r.get("part"), [])
        if not any(fc.isSame(x) for x in lst):
            lst.append(fc)
    done = {}
    for pid, faces in by.items():
        solids = self.parts[pid].Solids
        if len(solids) != 1:
            raise FeatureError("Draft works on solid parts")
        mine = [next(g for g in solids[0].Faces if g.isSame(fc)) for fc in faces]
        done[pid] = draft_faces(solids[0], mine, o, n, a)
    for pid, res in done.items():
        self.set_part_result(pid, res)


def install(studio):
    studio.f_hole, studio.f_rib, studio.f_draft = f_hole, f_rib, f_draft
