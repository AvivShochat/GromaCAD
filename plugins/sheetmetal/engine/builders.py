"""Sheet metal plugin: the feature builders (Base flange, Edge flange, Fold, Flat pattern). ctx is the rebuild
(regen.Studio); its `sheets` dict holds each sheet part's model (sheetmetal.py). Imported only by the FreeCAD engine."""
import math

from groma_sdk import FeatureError, V, is_planar, plane_frame_from_face, vec

from . import sheetmetal


def set_sheet(ctx, pid, m):
    try:
        shape = sheetmetal.flat_shape(m) if m.get("flat") else sheetmetal.build3d(m)
    except sheetmetal.SheetError as e:
        raise FeatureError(str(e))
    m = dict(m, shape=shape)
    if pid in ctx.parts:
        ctx.parts[pid] = shape
    else:
        ctx.add_part(pid, shape)
    ctx.sheets[pid] = m

def sheet_of(ctx, pid):
    m = ctx.sheets.get(pid)
    if m is None or pid not in ctx.parts:
        raise FeatureError("Pick a sheet metal part (one made with Base flange)")
    if m.get("flat"):
        raise FeatureError("This part is shown flat by a Flat pattern feature: put this feature above it")
    if m.get("shape") is not ctx.parts[pid]:
        raise FeatureError("A feature that isn't a sheet metal feature changed this part. Put sheet metal "
                           "features before it (holes made with Extrude remove are fine)")
    return m

def sheet_params(ctx, f):
    foam = bool(f.get("foam")) or f.get("material") == "foam"
    t = float(f.get("thickness", 5.0 if foam else 1.0))
    r = float(f.get("radius", 0.0 if foam else t))
    k = float(f.get("kFactor", 1.0 if foam else 0.44))
    style = f.get("foldStyle") or ("bfold" if foam else sheetmetal.METAL)
    if style != sheetmetal.METAL and style not in sheetmetal.FOAM_STYLES:
        raise FeatureError("Unknown fold style %s" % style)
    if foam and style == sheetmetal.METAL:
        style = "bfold"
    return t, r, k, foam, style

def f_sheetBase(ctx, f):
    t, r, k, foam, style = sheet_params(ctx, f)
    refs = f.get("regions") or []
    curves = [x for x in refs if x.get("kind") in ("skline", "skcurve", "edge")]
    closed = [x for x in refs if x.get("kind") in ("region", "face")]
    if not refs:
        raise FeatureError("Select a sketch region (a flat sheet) or sketch lines (a bent profile)")
    try:
        if closed and not curves:
            m = sheet_from_regions(ctx, f, closed, t, r, k, foam, style)
        elif curves and not closed:
            m = sheet_from_lines(ctx, f, curves, t, r, k, foam, style)
        else:
            raise FeatureError("Select either sketch regions or sketch lines, not both")
    except sheetmetal.SheetError as e:
        raise FeatureError(str(e))
    set_sheet(ctx, "%s.0" % f["id"], m)

def sheet_from_regions(ctx, f, refs, t, r, k, foam, style):
    faces, frame = [], None
    for ref in refs:
        if ref.get("kind") == "region":
            face, _ = ctx.resolve_region(ref)
            fr = ctx.sketches[ref["sketch"]]["frame"]
        else:
            face = ctx.resolve_face(ref)
            if not is_planar(face):
                raise FeatureError("Only planar faces can be a base flange")
            fr = plane_frame_from_face(face)
        if frame is None:
            frame = fr
        faces.append(face)
    o, x, y, n = frame
    base = sheetmetal.frame_placement(o, x, y, n)
    loc = [sheetmetal.xf(fc, base.inverse()) for fc in faces]
    if any(abs(v.Point.z) > 1e-4 for fc in loc for v in fc.Vertexes):
        raise FeatureError("The base flange's regions must lie in one plane")
    face = loc[0] if len(loc) == 1 else sheetmetal.as_region(loc[0].fuse(loc[1:]).removeSplitter())
    root = sheetmetal.frame_placement(o - n * t, x, y, n) if f.get("flip") else base
    return sheetmetal.new_model(t, r, k, foam, style, root, face)

def sheet_from_lines(ctx, f, refs, t, r, k, foam, style):
    wire = ctx.resolve_path_edges(refs)
    if wire.isClosed():
        raise FeatureError("A bent profile must be open: for a closed outline select its region instead")
    for e in wire.Edges:
        if e.Curve.TypeId not in ("Part::GeomLine", "Part::GeomLineSegment"):
            raise FeatureError("A bent profile is made of straight lines; the bends are added at the corners")
    sk = None
    for ref in refs:
        sk = ctx.sketches.get(ref.get("sketch"))
        if sk:
            break
    if sk is None:
        raise FeatureError("Select lines of a sketch")
    n = V(sk["frame"][3])
    pts = [v.Point for v in wire.OrderedVertexes]
    segs = []
    for a, b in zip(pts, pts[1:]):
        d = b - a
        L = d.Length
        d.normalize()
        if segs and segs[-1][1].getAngle(d) < 1e-6:
            segs[-1] = (segs[-1][0], d, segs[-1][2] + L)
        else:
            segs.append((a, d, L))
    depth = float(f.get("depth", 20))
    if depth <= 0:
        raise FeatureError("Depth must be greater than zero")
    side = -1.0 if f.get("flip") else 1.0
    corners = []
    for (a0, e0, _), (a1, e1, _) in zip(segs, segs[1:]):
        th = math.degrees(e0.getAngle(e1))
        if th > 179.5:
            raise FeatureError("The profile turns back on itself")
        up = (e0.cross(e1).dot(n) * side) > 0
        rr = r if style in (sheetmetal.METAL, "round") else 0.0
        sb = sheetmetal.outside_setback(style, th, r, t) if up else rr * math.tan(math.radians(th) / 2.0)
        corners.append((th, up, sb))
    lens = []
    for i, (_, _, L) in enumerate(segs):
        lc = L - (corners[i - 1][2] if i > 0 else 0) - (corners[i][2] if i < len(corners) else 0)
        if lc <= 1e-3:
            raise FeatureError("Line %d is too short for its bends (radius and thickness)" % (i + 1))
        lens.append(lc)
    x = V(segs[0][1])
    z = n.cross(x) * side
    y = z.cross(x)
    root = sheetmetal.frame_placement(V(segs[0][0]), x, y, z)
    y0, y1 = (0.0, depth) if y.dot(n) > 0 else (-depth, 0.0)
    X, Y = V(1, 0, 0), V(0, 1, 0)
    m = sheetmetal.new_model(t, r, k, foam, style, root, sheetmetal.rect_face(V(0, 0, 0), Y, X, y0, y1, 0.0, lens[0]))
    cur, xe = 0, lens[0]
    for i, (th, up, _) in enumerate(corners):
        p = V(xe, 0, 0)
        child = sheetmetal.rect_face(p, Y, X, y0, y1, 0.0, lens[i + 1])
        b = sheetmetal.add_bend(m, cur, p, Y, X, y0, y1, th, up, r, k, style, child)
        cur, xe = b["child"], xe + lens[i + 1]
    return m

def f_sheetFlange(ctx, f):
    refs = f.get("edges") or []
    if not refs:
        raise FeatureError("Select edges of a sheet metal part")
    done = {}
    try:
        for ref in refs:
            pid = ref.get("part")
            m = done.get(pid) or sheet_of(ctx, pid)
            done[pid] = sheetmetal.edge_flange(
                m, vec(ref["c"]), length=float(f.get("length", 20)), angle=float(f.get("angle", 90)),
                length_type=f.get("lengthType", "outside"), position=f.get("position", "edge"),
                r=f.get("radius"), k=f.get("kFactor"), style=f.get("foldStyle"), flip=bool(f.get("flip")),
                start_offset=float(f.get("startOffset", 0) or 0), end_offset=float(f.get("endOffset", 0) or 0),
                relief=f.get("relief", "rect"), relief_width=f.get("reliefWidth"), relief_depth=f.get("reliefDepth"))
    except sheetmetal.SheetError as e:
        raise FeatureError(str(e))
    for pid, m in done.items():
        set_sheet(ctx, pid, m)

def f_sheetBend(ctx, f):
    line = f.get("line")
    if not line:
        raise FeatureError("Select a sketch line on the sheet to fold along")
    sk = ctx.sketches.get(line.get("sketch"))
    e = sk and sk["curves"].get(line.get("entity"))
    if e is None:
        raise FeatureError("Missing reference: fold line")
    if e.Curve.TypeId not in ("Part::GeomLine", "Part::GeomLineSegment"):
        raise FeatureError("The fold line must be a straight sketch line")
    a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
    pids = [f["part"]] if f.get("part") else [p for p in ctx.part_order if p in ctx.sheets]
    last = None
    for pid in pids:
        m = ctx.sheets.get(pid)
        if m is None or m.get("flat") or m.get("shape") is not ctx.parts.get(pid):
            continue
        try:
            m2 = sheetmetal.fold_line(m, a, b, angle=float(f.get("angle", 90)), r=f.get("radius"), k=f.get("kFactor"),
                                      style=f.get("foldStyle"), flip=bool(f.get("flip")), other_side=bool(f.get("otherSide")))
        except sheetmetal.SheetError as ex:
            last = str(ex)
            continue
        set_sheet(ctx, pid, m2)
        return
    raise FeatureError(last or "No sheet metal part under the fold line")

def f_flatPattern(ctx, f):
    refs = f.get("parts") or []
    pids = ctx.resolve_parts(refs) if refs else [p for p in ctx.part_order if p in ctx.sheets]
    sizes = []
    for pid in pids:
        m = sheet_of(ctx, pid)
        set_sheet(ctx, pid, dict(m, flat=True))
        try:
            d = sheetmetal.flat_data(m)
            sizes.append("%.1f x %.1f mm" % tuple(d["size"]))
        except sheetmetal.SheetError:
            pass
    if not pids:
        raise FeatureError("There is no sheet metal part to flatten")
    if sizes:
        ctx.notes[f["id"]] = "Flat size: " + ", ".join(sizes)
