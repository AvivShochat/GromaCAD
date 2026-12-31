"""Sheet metal and foam board parts.

A sheet part is kept as a model next to its shape: flat pieces ("flanges", each a face in its own local XY
plane, the sheet filling local z = 0..t) joined by bends. A bend hangs off a straight line of its parent
flange: the child flange's local frame is the parent's frame turned about the bend axis, and the child's
outline is written in those (turned) parent coordinates, starting at the bend line. So:

  3D:   child place = parent place x (turn about the axis)
  flat: child flat  = parent flat  x (shift by the bend allowance across the bend line)

and both the folded part and the flat pattern are built from the same model. Holes cut into the part are
cut into the model (each flange's face, each bend's flat band), so they stay right when bends change.

Foam board (paper-faced foam, typically 5 mm) uses the same model with fold styles instead of a radius:
the paper on the outside of the fold is the hinge and keeps its length, so the flat strip of a fold is the
outside path round the corner (2 t tan(angle/2) for a square corner). The flat pattern then marks where the
foam is cut, grooved or scored. All lengths are millimetres. Pure geometry; regen.py owns references.
"""
import math

import FreeCAD as App
import Part

V = App.Vector
Z = V(0, 0, 1)
EPS = 1e-6

METAL = "bend"
FOAM_STYLES = ("afold", "bfold", "cfold", "vgroove", "round")
STYLE_NAMES = {"bend": "Bend", "afold": "A-fold (single cut)", "bfold": "B-fold (strip one thickness wide)",
               "cfold": "C-fold (strip two thicknesses wide, 180°)", "vgroove": "V-groove (bevel cuts)",
               "round": "Round fold (score lines)"}


class SheetError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def xf(shape, pl):
    """a copy of shape moved by placement pl"""
    c = shape.copy()
    c.transformShape(pl.toMatrix())
    return c


def frame_placement(o, x, y, n):
    m = App.Matrix(x.x, y.x, n.x, o.x,
                   x.y, y.y, n.y, o.y,
                   x.z, y.z, n.z, o.z,
                   0, 0, 0, 1)
    return App.Placement(m)


def rect_face(p, d, o, u0, u1, s0, s1):
    """face in local XY: points p + d*u + o*s for u in [u0, u1], s in [s0, s1]"""
    pts = [p + d * u0 + o * s0, p + d * u1 + o * s0, p + d * u1 + o * s1, p + d * u0 + o * s1]
    pts = [V(q.x, q.y, 0) for q in pts]
    return Part.Face(Part.makePolygon(pts + [pts[0]]))


def faces_of(shape):
    return list(shape.Faces) if shape is not None else []


def as_region(shape):
    """faces of a 2D boolean result as one shape (a face, or a compound of faces), None when empty"""
    fs = [f for f in faces_of(shape) if f.Area > 1e-6]
    if not fs:
        return None
    res = fs[0] if len(fs) == 1 else Part.makeCompound(fs)
    try:
        res.ElementMap = {}      # FreeCAD's element names: unused here, and they double with every further cut
    except Exception:
        pass
    return res


def cut2d(region, tool):
    if region is None or tool is None:
        return None if region is None else region
    return as_region(region.cut(tool))


def common2d(region, tool):
    if region is None:
        return None
    return as_region(region.common(tool))


def v2(p):
    return V(p[0], p[1], 0)


def bend_allowance(style, angle, r, k, t):
    """flat length of the bend strip"""
    th = math.radians(angle)
    if style == METAL:
        return th * (r + k * t)
    if style == "round":          # paper on the outside keeps its length: the neutral line is the outside face
        return th * (r + t)
    if style == "cfold":          # two thicknesses of foam come out for a fold that closes flat
        return 2.0 * t * th / math.pi
    if angle > 150:
        raise SheetError("%s folds work up to 150°; use a C-fold or a round fold for more" % STYLE_NAMES[style].split(" (")[0])
    return 2.0 * t * math.tan(th / 2.0)


def outside_setback(style, angle, r, t):
    """from the bend line to the outside virtual sharp (where the outside faces would meet)"""
    if angle >= 179.0:
        return 0.0
    rr = r if style in (METAL, "round") else 0.0
    return (rr + t) * math.tan(math.radians(angle) / 2.0)


def default_style(m):
    return m.get("style") or (FOAM_STYLES[1] if m.get("foam") else METAL)


def new_model(t, r, k, foam, style, root, face):
    if t <= 0:
        raise SheetError("Thickness must be greater than zero")
    if r < 0:
        raise SheetError("Bend radius can't be negative")
    if not 0 <= k <= 1:
        raise SheetError("K-factor must be between 0 and 1")
    return {"t": float(t), "r": float(r), "k": float(k), "foam": bool(foam), "style": style,
            "root": root, "flanges": [face], "bends": [], "flat": False, "shape": None}


def copy_model(m):
    return dict(m, flanges=list(m["flanges"]), bends=[dict(b) for b in m["bends"]])


# ---------------------------------------------------------------- layout

def bend_turn(m, b):
    """the turn (in parent local coordinates) that takes the parent frame to the child frame"""
    t = m["t"]
    p, d, o = v2(b["p"]), v2(b["d"]), v2(b["o"])
    rr = b["r"] if b["style"] in (METAL, "round") else 0.0
    axis_pt = p + Z * (t + rr) if b["up"] else p - Z * rr
    s = 1.0 if (d.x * o.y - d.y * o.x) > 0 else -1.0
    alpha = s * b["angle"] if b["up"] else -s * b["angle"]
    return App.Placement(V(0, 0, 0), App.Rotation(d, alpha), axis_pt), axis_pt, d, alpha


def layout(m):
    """3D placement and flat placement of every flange"""
    n = len(m["flanges"])
    places, flats = [None] * n, [None] * n
    places[0], flats[0] = m["root"], App.Placement()
    pending = list(m["bends"])
    while pending:
        rest = []
        for b in pending:
            i = b["parent"]
            if places[i] is None:
                rest.append(b)
                continue
            turn = bend_turn(m, b)[0]
            places[b["child"]] = places[i].multiply(turn)
            o = v2(b["o"])
            flats[b["child"]] = flats[i].multiply(App.Placement(o * b["ba"], App.Rotation()))
        if len(rest) == len(pending):
            raise SheetError("Sheet model is broken (a bend has no parent)")
        pending = rest
    return places, flats


# ---------------------------------------------------------------- 3D

def bend_point(m, b, u, s, z):
    """where the flat band point (u along the bend line, s across it, height z) lands once bent, parent local"""
    turn, axis_pt, d, alpha = bend_turn(m, b)
    q = v2(b["p"]) + d * u + Z * z
    phi = alpha * max(0.0, min(1.0, s / b["ba"])) if b["ba"] > EPS else alpha
    return App.Placement(V(0, 0, 0), App.Rotation(d, phi), axis_pt).multVec(q)


def bend_solid(m, b):
    """the bent strip, in parent local coordinates"""
    t = m["t"]
    p, d, o = v2(b["p"]), v2(b["d"]), v2(b["o"])
    u0, u1 = b["u0"], b["u1"]
    if u1 - u0 < EPS:
        return None
    turn, axis_pt, _, alpha = bend_turn(m, b)
    style = b["style"]
    if style in ("afold", "bfold", "vgroove"):
        # square foam corner: the inside corner, the outside faces and the outside virtual sharp
        zin, zout = (t, 0.0) if b["up"] else (0.0, t)
        sharp = t * math.tan(math.radians(b["angle"]) / 2.0)

        def sec(u):
            a = p + d * u
            inner = a + Z * zin
            po = a + Z * zout
            co = turn.multVec(po)
            sh = po + o * sharp
            return [inner, po, sh, co, inner]
        w0 = Part.makePolygon(sec(u0))
        sol = Part.Face(w0).extrude(d * (u1 - u0))
    else:
        sec = Part.Face(Part.makePolygon([p + d * u0, p + d * u1, p + d * u1 + Z * t, p + d * u0 + Z * t, p + d * u0]))
        sol = sec.revolve(axis_pt, d if alpha > 0 else d * -1.0, abs(alpha))
    # what cuts took out of the bent strip (solids in parent local coordinates, kept by cut())
    for c in b.get("cuts", ()):
        try:
            sol = sol.cut(c)
        except Exception:
            pass
    return sol


def build3d(m):
    places, _ = layout(m)
    t = m["t"]
    solids = []
    for i, face in enumerate(m["flanges"]):
        if face is None:
            continue
        solids.extend(xf(face.extrude(Z * t), places[i]).Solids)
    for b in m["bends"]:
        s = bend_solid(m, b)
        if s is not None:
            solids.extend(xf(s, places[b["parent"]]).Solids)
    if not solids:
        raise SheetError("The sheet has no material left")
    if len(solids) == 1:
        return solids[0]
    try:
        res = solids[0].multiFuse(solids[1:]).removeSplitter()
    except Exception:
        res = Part.makeCompound(solids)
    return res


# ---------------------------------------------------------------- editing the model

def flange_edges(m, places):
    """every straight outline edge of every flange: (flange, a, b, world points on both faces)"""
    t = m["t"]
    out = []
    for i, face in enumerate(m["flanges"]):
        if face is None:
            continue
        for e in face.Edges:
            if e.Curve.TypeId not in ("Part::GeomLine", "Part::GeomLineSegment"):
                continue
            a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
            out.append((i, a, b, e))
    return out


def outward(face, a, b):
    d = b - a
    d.normalize()
    perp = V(-d.y, d.x, 0)
    mid = (a + b) * 0.5
    step = max(1e-3, min(0.05, (b - a).Length * 1e-3))
    inside = face.isInside(mid + perp * step, 1e-7, True)
    return d, (perp * -1.0 if inside else perp)


def find_edge(m, c, n=None):
    """the flange outline edge nearest to a picked edge midpoint c (world), and which face (0 or t) it was on"""
    places, _ = layout(m)
    t = m["t"]
    best, bd = None, 1e18
    for (i, a, b, e) in flange_edges(m, places):
        mid = (a + b) * 0.5
        for z, side in ((0.0, "bottom"), (t, "top"), (t / 2.0, "side")):
            w = places[i].multVec(mid + Z * z)
            dd = (w - c).Length
            if dd < bd:
                best, bd = (i, a, b, side), dd
    if best is None or bd > max(1.0, 2 * t):
        raise SheetError("Pick a straight outside edge of a flat part of the sheet")
    return best


def add_bend(m, parent, p, d, o, u0, u1, angle, up, r, k, style, child_face):
    t = m["t"]
    ba = bend_allowance(style, angle, r, k, t)
    p = V(p.x, p.y, 0)
    band = rect_face(p, d, o, u0, u1, 0.0, ba) if ba > EPS else None
    m["flanges"].append(child_face)
    m["bends"].append({"parent": parent, "child": len(m["flanges"]) - 1, "p": (p.x, p.y), "d": (d.x, d.y),
                       "o": (o.x, o.y), "u0": u0, "u1": u1, "angle": float(angle), "up": bool(up), "r": float(r),
                       "k": float(k), "style": style, "ba": ba, "band": band})
    return m["bends"][-1]


def edge_flange(m, pick_c, length=20.0, angle=90.0, length_type="outside", position="edge", r=None, k=None,
                style=None, flip=False, start_offset=0.0, end_offset=0.0, relief="rect", relief_width=None,
                relief_depth=None):
    m = copy_model(m)
    t = m["t"]
    style = style or default_style(m)
    if m.get("foam") and style == METAL:
        style = "bfold"
    r = m["r"] if r is None else float(r)
    k = m["k"] if k is None else float(k)
    angle = float(angle)
    if not 0 < angle <= 180:
        raise SheetError("Flange angle must be between 0 and 180°")
    i, a, b, side = find_edge(m, pick_c)
    face = m["flanges"][i]
    d, o = outward(face, a, b)
    up = side != "bottom"
    if flip:
        up = not up
    L = (b - a).Length
    ossb = outside_setback(style, angle, r, t)
    p = V(a.x, a.y, 0)
    if position == "flush" and ossb > EPS:
        strip = rect_face(p, d, o, -1e-3, L + 1e-3, -ossb, 1e-3)
        face = cut2d(face, strip)
        if face is None:
            raise SheetError("The flange's bend would remove the whole face it stands on")
        m["flanges"][i] = face
        p = p - o * ossb
    elif position not in ("edge", "flush"):
        raise SheetError("Unknown flange position %s" % position)
    u0, u1 = float(start_offset or 0), L - float(end_offset or 0)
    if u1 - u0 < 0.1:
        raise SheetError("The flange is narrower than nothing: reduce the offsets")
    lc = float(length) - (ossb if length_type == "outside" else 0.0)
    if lc <= 1e-3:
        raise SheetError("Flange length must be longer than the bend (at least %.2f mm here)" % ossb)
    # bend relief: slots into the parent beside a flange that doesn't run the whole edge
    if relief != "none":
        w = float(relief_width) if relief_width else t
        dep = float(relief_depth) if relief_depth else t
        cuts = []
        if u0 > 1e-3:
            cuts.append((u0 - w, u0))
        if u1 < L - 1e-3:
            cuts.append((u1, u1 + w))
        for (c0, c1) in cuts:
            if relief == "round":
                tool = rect_face(p, d, o, c0, c1, -dep + w / 2.0, 1e-3)
                cen = p + d * ((c0 + c1) / 2.0) - o * (dep - w / 2.0)
                tool = tool.fuse(Part.Face(Part.Wire(Part.makeCircle(w / 2.0, V(cen.x, cen.y, 0), Z))))
            else:
                tool = rect_face(p, d, o, c0, c1, -dep, 1e-3)
            face = cut2d(face, tool)
        m["flanges"][i] = face
    child = rect_face(p, d, o, u0, u1, 0.0, lc)
    add_bend(m, i, p, d, o, u0, u1, angle, up, r, k, style, child)
    return m


def fold_line(m, a3, b3, angle=90.0, r=None, k=None, style=None, flip=False, other_side=False):
    """bend the sheet along a line (world points a3, b3 on a flange face): the line is the middle of the bend"""
    m = copy_model(m)
    t = m["t"]
    style = style or default_style(m)
    if m.get("foam") and style == METAL:
        style = "bfold"
    r = m["r"] if r is None else float(r)
    k = m["k"] if k is None else float(k)
    angle = float(angle)
    if not 0 < angle <= 180:
        raise SheetError("Fold angle must be between 0 and 180°")
    places, _ = layout(m)
    hit = None
    for i, face in enumerate(m["flanges"]):
        if face is None:
            continue
        inv = places[i].inverse()
        la, lb = inv.multVec(a3), inv.multVec(b3)
        if abs(la.z - lb.z) > 1e-3 or min(abs(la.z), abs(la.z - t)) > 1e-3:
            continue
        la.z = lb.z = 0
        if (lb - la).Length < 1e-6:
            continue
        d = lb - la
        d.normalize()
        o = V(-d.y, d.x, 0)
        big = face.BoundBox.DiagonalLength + (la - face.BoundBox.Center).Length + 10
        strip = rect_face(la, d, o, -big, big, -1e-3, 1e-3)
        if common2d(face, strip) is None:
            continue
        hit = (i, la, d, o, big, abs(la.z) if False else (la.z))
        break
    if hit is None:
        raise SheetError("The fold line must lie on a flat face of the sheet and cross it")
    i, la, d, o, big, _ = hit
    face = m["flanges"][i]
    # the side holding the flange to its parent stays put; for the first flange, the + side moves unless flipped
    att = [b for b in m["bends"] if b["child"] == i]
    if att:
        b0 = att[0]
        q = v2(b0["p"]) + v2(b0["d"]) * ((b0["u0"] + b0["u1"]) / 2.0)
        if (q - la).dot(o) > 0:
            o = o * -1.0
    elif other_side:
        o = o * -1.0
    ba = bend_allowance(style, angle, r, k, t)
    p = la - o * (ba / 2.0)
    keep = common2d(face, rect_face(la, d, o, -big, big, -big, -ba / 2.0))
    band = common2d(face, rect_face(la, d, o, -big, big, -ba / 2.0, ba / 2.0))
    moving = common2d(face, rect_face(la, d, o, -big, big, ba / 2.0, big))
    if band is None or moving is None or keep is None:
        raise SheetError("The fold line is too close to the edge of the face")
    moving = xf(moving, App.Placement(o * -ba, App.Rotation()))
    us = [(vx.Point - p).dot(d) for vx in band.Vertexes]
    u0, u1 = min(us), max(us)
    m["flanges"][i] = keep
    newb = add_bend(m, i, p, d, o, u0, u1, angle, not flip, r, k, style, moving)
    newb["band"] = band
    child = newb["child"]
    for b in m["bends"]:
        if b is newb or b["parent"] != i:
            continue
        q = v2(b["p"]) + v2(b["d"]) * ((b["u0"] + b["u1"]) / 2.0)
        if (q - la).dot(o) > 0:
            b["parent"] = child
            np_ = v2(b["p"]) - o * ba
            b["p"] = (np_.x, np_.y)
            if b.get("band") is not None:
                b["band"] = xf(b["band"], App.Placement(o * -ba, App.Rotation()))
    return m


def cut(m, tool):
    """cut a solid tool (world) through the sheet: holes go into the flat faces and bent strips"""
    m = copy_model(m)
    places, _ = layout(m)
    t = m["t"]
    tb = tool.BoundBox
    for i, face in enumerate(m["flanges"]):
        if face is None:
            continue
        slab = xf(face.extrude(Z * t), places[i])
        if not slab.BoundBox.intersect(tb):
            continue
        loc = xf(tool, places[i].inverse())
        bb = face.BoundBox
        size = bb.DiagonalLength + 10
        plane = Part.makePlane(2 * size, 2 * size, V(bb.Center.x - size, bb.Center.y - size, t / 2.0))
        sec = loc.common(plane)
        if not sec.Faces:
            continue
        sec = xf(sec, App.Placement(V(0, 0, -t / 2.0), App.Rotation()))
        m["flanges"][i] = cut2d(face, sec)
    for b in m["bends"]:
        if b.get("band") is None:
            continue
        sol = bend_solid(m, b)
        if sol is None:
            continue
        sol = xf(sol, places[b["parent"]])
        if not sol.BoundBox.intersect(tb):
            continue
        hitp = sol.common(tool)
        if hitp.Volume < 1e-6:
            continue
        loc = xf(hitp, places[b["parent"]].inverse())
        b["band"] = cut2d(b["band"], _band_cut(m, b, loc))
        b["cuts"] = list(b.get("cuts", ())) + [loc]
    return m


def _band_cut(m, b, loc):
    """the flat (band) region of a bend that the solid loc (parent local coordinates) takes away. The bent strip is
    split into thin slices; each is nearly flat, so the tool's section with the slice's middle plane maps straight
    back to the band (u along the bend line, s across it)."""
    t = m["t"]
    turn, axis_pt, d, alpha = bend_turn(m, b)
    p, o = v2(b["p"]), v2(b["o"])
    ba = b["ba"]
    n = max(4, int(math.ceil(abs(alpha) / 4.0)))
    u0, u1 = b["u0"] - 2.0, b["u1"] + 2.0
    pieces = []
    for k in range(n):
        s0, s1 = ba * k / n, ba * (k + 1) / n
        a0 = bend_point(m, b, 0.0, s0, t / 2.0)
        a1 = bend_point(m, b, 0.0, s1, t / 2.0)
        ch = a1 - a0
        L = ch.Length
        if L < 1e-9:
            continue
        ch.normalize()
        # the slice's middle plane, a little wider than the slice so neighbouring slices overlap
        e = 0.02 * L
        q0, q1 = a0 - ch * e, a1 + ch * e
        poly = [q0 + d * u0, q0 + d * u1, q1 + d * u1, q1 + d * u0]
        try:
            sec = loc.common(Part.Face(Part.makePolygon(poly + [poly[0]])))
        except Exception:
            continue
        for fc in sec.Faces:
            pts = []
            w = fc.OuterWire
            if all(e.Curve.TypeId == "Part::GeomLine" for e in w.Edges):
                qs = [v.Point for v in w.OrderedVertexes]   # straight-sided section: its corners are enough
            else:
                qs = w.discretize(Deflection=0.02)
            for q in qs:
                u = (q - p).dot(d)
                s = s0 + (q - a0).dot(ch) / L * (s1 - s0)
                pts.append(p + d * u + o * s)
            if len(pts) >= 3:
                try:
                    pieces.append(Part.Face(Part.makePolygon(pts + [pts[0]])))
                except Exception:
                    pass
    if not pieces:
        return None
    return pieces[0] if len(pieces) == 1 else pieces[0].fuse(pieces[1:])


# ---------------------------------------------------------------- flat pattern

MARKS = {
    "bend": "Bend line",
    "foamcut": "Cut through the foam, not the bottom paper",
    "bevel": "Bevel cut (V-groove side)",
    "score": "Score: cut the top paper only",
    "fold": "Fold line",
}


def _clip(region, a, b):
    """the parts of the line a-b that lie in region"""
    if region is None:
        return []
    try:
        e = Part.LineSegment(a, b).toShape()
        res = e.common(region)
        return [(ed.Vertexes[0].Point, ed.Vertexes[-1].Point) for ed in res.Edges if ed.Length > 1e-4]
    except Exception:
        return []


def flat_faces(m):
    _, flats = layout(m)
    faces = []
    for i, face in enumerate(m["flanges"]):
        if face is not None:
            faces.extend(xf(face, flats[i]).Faces)
    for b in m["bends"]:
        if b.get("band") is not None:
            faces.extend(xf(b["band"], flats[b["parent"]]).Faces)
    if not faces:
        raise SheetError("The sheet has no material left")
    if len(faces) == 1:
        return faces[0], flats
    # fuse as thin solids (faces sharing edges don't merge reliably as faces), then keep the bottom: one outline, no seams
    sols = [fc.extrude(Z) for fc in faces]
    fused = sols[0].multiFuse(sols[1:]).removeSplitter()
    bottom = [fc for fc in fused.Faces if abs(fc.BoundBox.ZMax) < 1e-6 and abs(fc.BoundBox.ZMin) < 1e-6]
    if not bottom:
        raise SheetError("Could not unfold this sheet")
    return (bottom[0] if len(bottom) == 1 else Part.makeCompound(bottom)), flats


def flat_shape(m):
    """the unfolded sheet as a solid, lying where its largest flange is"""
    region, flats = flat_faces(m)
    sol = region.extrude(Z * m["t"])
    # lie flat where the largest flange is (it stays put; the rest unfolds around it)
    places, _ = layout(m)
    big = max((i for i, f in enumerate(m["flanges"]) if f is not None), key=lambda i: m["flanges"][i].Area)
    return xf(sol, places[big].multiply(flats[big].inverse()))


def _curves(edge):
    """2D drawing items for one flat edge"""
    c = edge.Curve
    a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    tid = c.TypeId
    if tid in ("Part::GeomLine", "Part::GeomLineSegment"):
        return [{"type": "line", "a": [round(a.x, 4), round(a.y, 4)], "b": [round(b.x, 4), round(b.y, 4)]}]
    if tid == "Part::GeomCircle" and abs(abs(c.Axis.z) - 1) < 1e-6:
        cen = c.Center
        if edge.isClosed():
            return [{"type": "circle", "c": [round(cen.x, 4), round(cen.y, 4)], "r": round(c.Radius, 4)}]
        p0, p1 = edge.FirstParameter, edge.LastParameter
        # angles measured anticlockwise from +x, seen from +z
        mid = edge.valueAt((p0 + p1) / 2.0)
        ang = lambda q: math.degrees(math.atan2(q.y - cen.y, q.x - cen.x))
        a0, a1, am = ang(a), ang(b), ang(mid)
        if not ((a1 - a0) % 360 > (am - a0) % 360):   # the arc runs clockwise from a to b
            a0, a1 = a1, a0
        return [{"type": "arc", "c": [round(cen.x, 4), round(cen.y, 4)], "r": round(c.Radius, 4),
                 "a0": round(a0 % 360, 4), "a1": round(a1 % 360, 4)}]
    pts = edge.discretize(Deflection=0.02)
    return [{"type": "poly", "pts": [[round(q.x, 4), round(q.y, 4)] for q in pts]}]


def flat_data(m):
    """the flat pattern as 2D drawing items: cut outline, holes, and the marks on each fold"""
    region, flats = flat_faces(m)
    t = m["t"]
    out = {"thickness": t, "foam": m.get("foam", False), "cut": [], "marks": [], "grooves": [], "bends": []}
    for e in region.Edges:
        out["cut"].extend(_curves(e))
    for bi, b in enumerate(m["bends"]):
        band = b.get("band")
        if band is None:
            continue
        fl = flats[b["parent"]]
        p, d, o = v2(b["p"]), v2(b["d"]), v2(b["o"])
        # long enough to cross the whole band from p, wherever along the fold line what is left of it lies
        big = band.BoundBox.DiagonalLength + (band.BoundBox.Center - p).Length + 10
        side = "front" if b["up"] else "back"
        ba = b["ba"]
        style = b["style"]

        def line_at(s, kind):
            for (a2, b2) in _clip(band, p + o * s - d * big, p + o * s + d * big):
                a2, b2 = fl.multVec(a2), fl.multVec(b2)
                out["marks"].append({"kind": kind, "side": side, "bend": bi,
                                     "a": [round(a2.x, 4), round(a2.y, 4)], "b": [round(b2.x, 4), round(b2.y, 4)]})

        def groove(s0, s1):
            g = common2d(band, rect_face(p, d, o, -big, big, s0, s1))
            if g is None:
                return
            for f in xf(g, fl).Faces:
                pts = [[round(q.x, 4), round(q.y, 4)] for q in f.OuterWire.discretize(Deflection=0.02)]
                out["grooves"].append({"side": side, "bend": bi, "pts": pts})
        if style == METAL:
            line_at(ba / 2.0, "bend")
        elif style == "afold":
            line_at(ba / 2.0, "foamcut")
        elif style == "bfold":
            s0 = max(0.0, ba - t)
            line_at(s0, "foamcut")
            line_at(ba, "foamcut")
            groove(s0, ba)
        elif style == "cfold":
            line_at(0.0, "foamcut")
            line_at(ba, "foamcut")
            groove(0.0, ba)
        elif style == "vgroove":
            line_at(0.0, "bevel")
            line_at(ba, "bevel")
            line_at(ba / 2.0, "fold")
            groove(0.0, ba)
        elif style == "round":
            n = max(2, int(math.ceil(ba / max(t, 1.0))))
            for j in range(n):
                line_at(ba * (j + 0.5) / n, "score")
        out["bends"].append({"angle": b["angle"], "up": b["up"], "radius": b["r"] if style in (METAL, "round") else 0,
                             "style": style, "allowance": round(ba, 4), "side": side})
    bb = region.BoundBox
    out["bbox"] = [round(bb.XMin, 4), round(bb.YMin, 4), round(bb.XMax, 4), round(bb.YMax, 4)]
    out["size"] = [round(bb.XLength, 3), round(bb.YLength, 3)]
    out["area"] = round(region.Area, 3)
    return out


# ---------------------------------------------------------------- export

def _arc_pts(c, r, a0, a1, n=None):
    sweep = (a1 - a0) % 360 or 360
    n = n or max(8, int(sweep / 5))
    return [(c[0] + r * math.cos(math.radians(a0 + sweep * i / n)), c[1] + r * math.sin(math.radians(a0 + sweep * i / n)))
            for i in range(n + 1)]


SVG_STYLE = {
    "cut": ("#000000", "", 0.25),
    "bend": ("#1f5fd1", "6 3", 0.25),
    "foamcut": ("#d1281f", "", 0.25),
    "bevel": ("#c2185b", "4 2", 0.25),
    "score": ("#2e7d32", "2 2", 0.25),
    "fold": ("#1f5fd1", "6 3", 0.2),
}


def to_svg(data, name="Flat pattern"):
    """an SVG at 1:1 scale (mm), with the cut outline, the fold marks and a legend"""
    x0, y0, x1, y1 = data["bbox"]
    pad = 10.0
    legend_h = 8.0 * (2 + len({mk["kind"] for mk in data["marks"]}) + (1 if data["grooves"] else 0)
                      + (1 if any(mk["side"] == "back" for mk in data["marks"]) else 0))
    w, h = (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad + legend_h
    fy = lambda y: round(y1 + pad - y + 0.0, 4)          # SVG y runs down
    fx = lambda x: round(x - x0 + pad, 4)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<svg xmlns="http://www.w3.org/2000/svg" width="%.3fmm" height="%.3fmm" viewBox="0 0 %.3f %.3f">' % (w, h, w, h),
           '<title>%s</title>' % _xml(name)]

    def path_of(items):
        ds = []
        for it in items:
            if it["type"] == "line":
                ds.append("M%s %s L%s %s" % (fx(it["a"][0]), fy(it["a"][1]), fx(it["b"][0]), fy(it["b"][1])))
            elif it["type"] == "circle":
                c, r = it["c"], it["r"]
                ds.append("M%s %s A%s %s 0 1 0 %s %s A%s %s 0 1 0 %s %s" % (
                    fx(c[0] + r), fy(c[1]), r, r, fx(c[0] - r), fy(c[1]), r, r, fx(c[0] + r), fy(c[1])))
            elif it["type"] == "arc":
                pts = _arc_pts(it["c"], it["r"], it["a0"], it["a1"])
                ds.append("M" + " L".join("%s %s" % (fx(x), fy(y)) for x, y in pts))
            else:
                ds.append("M" + " L".join("%s %s" % (fx(x), fy(y)) for x, y in it["pts"]))
        return " ".join(ds)

    for g in data["grooves"]:
        out.append('<path d="%s Z" fill="%s" fill-opacity="0.25" stroke="none"/>' % (
            "M" + " L".join("%s %s" % (fx(x), fy(y)) for x, y in g["pts"]), "#d1281f" if g["side"] == "front" else "#7b1fa2"))
    col, dash, sw = SVG_STYLE["cut"]
    out.append('<path id="cut" d="%s" fill="none" stroke="%s" stroke-width="%s"/>' % (path_of(data["cut"]), col, sw))
    for mk in data["marks"]:
        col, dash, sw = SVG_STYLE.get(mk["kind"], ("#555", "", 0.25))
        if mk["side"] == "back":
            col = "#7b1fa2"
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s"%s/>' % (
            fx(mk["a"][0]), fy(mk["a"][1]), fx(mk["b"][0]), fy(mk["b"][1]), col, sw,
            (' stroke-dasharray="%s"' % dash) if dash else ""))
    # legend
    ly = (y1 - y0) + 2 * pad + 4
    rows = [("cut", "Cut through (outline and holes)")]
    for kind in ("bend", "foamcut", "bevel", "fold", "score"):
        if any(mk["kind"] == kind for mk in data["marks"]):
            rows.append((kind, MARKS[kind]))
    lines = []
    for kind, label in rows:
        col, dash, sw = SVG_STYLE[kind]
        lines.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="0.4"%s/>' % (
            pad, ly, pad + 12, ly, col, (' stroke-dasharray="%s"' % dash) if dash else ""))
        lines.append('<text x="%s" y="%s" font-family="sans-serif" font-size="3.5">%s</text>' % (pad + 15, ly + 1.2, _xml(label)))
        ly += 8
    if data["grooves"]:
        lines.append('<rect x="%s" y="%s" width="12" height="4" fill="#d1281f" fill-opacity="0.25"/>' % (pad, ly - 2))
        lines.append('<text x="%s" y="%s" font-family="sans-serif" font-size="3.5">Remove the foam, keep the bottom paper</text>' % (pad + 15, ly + 1.2))
        ly += 8
    if any(mk["side"] == "back" for mk in data["marks"]):
        lines.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#7b1fa2" stroke-width="0.4"/>' % (pad, ly, pad + 12, ly))
        lines.append('<text x="%s" y="%s" font-family="sans-serif" font-size="3.5">Purple: mark on the back face (fold the other way)</text>' % (pad + 15, ly + 1.2))
        ly += 8
    info = "%s, %.1f mm thick, flat size %.1f x %.1f mm, scale 1:1" % (
        "Foam board" if data.get("foam") else "Sheet", data["thickness"], data["size"][0], data["size"][1])
    lines.append('<text x="%s" y="%s" font-family="sans-serif" font-size="3.5" fill="#555">%s</text>' % (pad, ly + 1.2, _xml(info)))
    out.append('<g id="legend">%s</g>' % "".join(lines))
    out.append("</svg>")
    return "\n".join(out)


def _xml(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


DXF_LAYERS = {"cut": 7, "bend": 5, "foamcut": 1, "bevel": 6, "score": 3, "fold": 5, "groove": 1}


def to_dxf(data):
    """an ASCII DXF (R12 entities, mm): one layer per kind of line, back-face marks on *_BACK layers"""
    ents = []

    def add(layer, *pairs):
        ents.append((layer, pairs))

    def line(layer, a, b):
        add(layer, (0, "LINE"), (8, layer), (10, a[0]), (20, a[1]), (30, 0.0), (11, b[0]), (21, b[1]), (31, 0.0))

    for it in data["cut"]:
        if it["type"] == "line":
            line("CUT", it["a"], it["b"])
        elif it["type"] == "circle":
            add("CUT", (0, "CIRCLE"), (8, "CUT"), (10, it["c"][0]), (20, it["c"][1]), (30, 0.0), (40, it["r"]))
        elif it["type"] == "arc":
            add("CUT", (0, "ARC"), (8, "CUT"), (10, it["c"][0]), (20, it["c"][1]), (30, 0.0), (40, it["r"]),
                (50, it["a0"]), (51, it["a1"]))
        else:
            pts = it["pts"]
            for a, b in zip(pts, pts[1:]):
                line("CUT", a, b)
    for mk in data["marks"]:
        layer = mk["kind"].upper() + ("_BACK" if mk["side"] == "back" else "")
        line(layer, mk["a"], mk["b"])
    for g in data["grooves"]:
        layer = "GROOVE" + ("_BACK" if g["side"] == "back" else "")
        pts = g["pts"]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            line(layer, a, b)
    layers = sorted({e[0] for e in ents})
    out = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", str(len(layers))]
    for ly in layers:
        col = DXF_LAYERS.get(ly.replace("_BACK", "").lower(), 7)
        out += ["0", "LAYER", "2", ly, "70", "0", "62", str(col), "6", "CONTINUOUS"]
    out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for _, pairs in ents:
        for code, val in pairs:
            out += [str(code), ("%.4f" % val) if isinstance(val, float) else str(val)]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def summary(m):
    return {"thickness": m["t"], "radius": m["r"], "kFactor": m["k"], "foam": m.get("foam", False),
            "style": default_style(m), "flanges": len([f for f in m["flanges"] if f is not None]),
            "bends": len(m["bends"]), "flat": m.get("flat", False)}
