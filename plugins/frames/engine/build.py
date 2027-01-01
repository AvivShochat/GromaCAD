"""The Frame feature in the real engine: sketch lines and edges -> beams (plan.py) -> solids. Each beam is a part of its
own, with what the cut list needs noted on it (ctx.set_part_info(part, {"beam": {...}}))."""
import math
import zlib

import FreeCAD as App
import Part
from groma_sdk import FeatureError, V, part_volume, report_progress

from . import plan, profiles

MAX_BEAMS = 1000
LINES = ("Part::GeomLine", "Part::GeomLineSegment")


def tup(v):
    return (v.x, v.y, v.z)


def f_beamFrame(ctx, f):
    refs = f.get("path") or []
    if not refs:
        raise FeatureError("Select sketch lines or edges for the beams")
    try:
        pr = profiles.resolve(f)
        if pr["kind"] == "sketch":
            own_profile(ctx, f, pr)
        sec = Section(f, pr)
        beams = pieces(ctx, refs, bool(f.get("joinStraight")))
        round_ = pr["kind"] in ("chs", "round")
        notes = plan.lay_out(beams, sec.points, f.get("corner") or "miter", f.get("many") or "level", f.get("cornerEdits") or (),
                             float(f.get("gap") or 0), f.get("fit") or "auto", round_, lambda b, p: on_curve(b, p))
    except (profiles.ProfileError, plan.FrameError) as e:
        raise FeatureError(str(e))
    against = [p for p in ctx.resolve_parts(f.get("trimTo"))]
    shapes = [(p, ctx.parts[p], ctx.get_part_info(p).get("beam")) for p in against]
    material = f.get("material") or profiles.KINDS[pr["kind"]][2]
    rho = profiles.DENSITY.get(material, 0.0)
    kg_m = sec.area * rho / 1000.0
    outsides = {}
    for i, b in enumerate(beams):
        report_progress(i, len(beams), "beam")
        solid = make(b, sec, outsides)
        for _, other, beam in shapes:
            solid = trim(solid, b, sec, other, beam, f.get("fit") or "auto")
        pid = "%s.%d" % (f["id"], b.key)
        ctx.add_part(pid, solid)
        ctx.part_default_names[pid] = "%s (%d)" % (pr["name"], b.n + 1)
        ends = [b.ends[b.start], b.ends[1 - b.start]]
        vol = part_volume(solid)
        ctx.set_part_info(pid, {"beam": {
            "profile": pr["name"], "kind": pr["kind"], "size": pr["size"], "standard": pr["standard"], "material": material,
            "length": round(b.cut, 3), "angles": [None if e.shaped else round(e.angle, 2) for e in ends], "bent": not b.straight,
            "kgPerM": round(kg_m, 4), "mass": round(vol * rho / 1e6, 4), "volume": round(vol, 2), "stock": profiles.KINDS[pr["kind"]][5],
            "shape": plan.cut_signature(b, profiles.SYMMETRY[pr["kind"]], sec.turn), "number": b.n + 1,
            "ends": [{"p": [round(c, 4) for c in e.p], "d": [round(c, 5) for c in e.t], "joint": e.joint} for e in ends]}})
    if notes:
        ctx.notes[f["id"]] = " ".join(notes)


# ------------------------------------------------------------------ the profile on the line

class Section:
    """The profile as it sits on the beam's line: turned, mirrored and moved so the chosen point is on the line."""
    def __init__(self, f, pr):
        a = math.radians(float(f.get("angle") or 0))
        c, s = math.cos(a), math.sin(a)
        flip = bool(f.get("mirror"))
        self.turn = (c, s, flip)
        self.face2d = pr.get("face")           # a sketch's own region
        self.loops = pr.get("loops")
        if self.face2d is not None:
            self.area = self.face2d.Area
            flat = self.face2d.OuterWire.discretize(Deflection=0.01)
            pts = [(p.x, p.y) for p in flat]
        else:
            self.area = profiles.area(self.loops)
            pts = profiles.points(self.loops[0], 1.0)

        def put(x, y):
            if flip:
                x = -x
            return c * x - s * y, s * x + c * y
        pts = [put(*p) for p in pts]
        lo = (min(p[0] for p in pts), min(p[1] for p in pts))
        hi = (max(p[0] for p in pts), max(p[1] for p in pts))
        anchor = f.get("anchor") or "mc"
        ax = {"l": lo[0], "c": (lo[0] + hi[0]) / 2, "r": hi[0]}.get(anchor[1:], (lo[0] + hi[0]) / 2)
        ay = {"b": lo[1], "m": (lo[1] + hi[1]) / 2, "t": hi[1]}.get(anchor[:1], (lo[1] + hi[1]) / 2)
        self.points = [(x - ax, y - ay) for x, y in pts]
        self.reach = max(math.hypot(*p) for p in self.points)
        # profile coordinates -> coordinates on the line, as a matrix in the plane z = 0
        k = -1.0 if flip else 1.0
        self.matrix = App.Matrix(c * k, -s, 0, -ax, s * k, c, 0, -ay, 0, 0, k, 0, 0, 0, 0, 1)
        self.face = self._face(False)
        self._full = None

    @property
    def full(self):
        """the same without its holes: the space the beam takes up"""
        if self._full is None:
            self._full = self._face(True)
        return self._full

    def _face(self, filled):
        if self.face2d is not None:
            face = Part.Face(self.face2d.OuterWire) if filled else self.face2d.copy()
        else:
            wires = [wire(x) for x in (self.loops[:1] if filled else self.loops)]
            face = Part.Face(wires[0]) if len(wires) == 1 else Part.Face(wires, "Part::FaceMakerBullseye")
        return face.transformGeometry(self.matrix) if self.matrix.determinant() < 0 else moved(face, self.matrix)


def moved(shape, m):
    s = shape.copy()
    s.transformShape(m)
    return s


def wire(loop):
    c = profiles.circle_of(loop)
    if c:
        return Part.Wire([Part.makeCircle(c[0], V(c[1][0], c[1][1], 0))])
    edges = []
    for s in profiles.segments(loop):
        if s[0] == "line":
            edges.append(Part.LineSegment(V(s[1][0], s[1][1], 0), V(s[2][0], s[2][1], 0)).toShape())
        else:
            edges.append(Part.Arc(*[V(p[0], p[1], 0) for p in s[1:4]]).toShape())
    return Part.Wire(edges)


def own_profile(ctx, f, pr):
    ref = f.get("profile")
    if not ref:
        raise FeatureError("Select the closed region that is the profile")
    face, _ = ctx.resolve_region(ref)
    o, x, y, n = ctx.sketches[ref["sketch"]]["frame"]
    m = App.Matrix(x.x, y.x, n.x, o.x, x.y, y.y, n.y, o.y, x.z, y.z, n.z, o.z, 0, 0, 0, 1)
    flat = moved(face, m.inverse())
    pr["face"] = flat


# ------------------------------------------------------------------ lines and edges -> beams

def pieces(ctx, refs, join_straight):
    """One beam for each picked line; lines and arcs that run smoothly into each other are one bent beam."""
    got, used = [], set()
    for i, r in enumerate(refs):
        up = None
        if r.get("kind") in ("skline", "skcurve"):
            sk = ctx.sketches.get(r.get("sketch"))
            e = sk and sk["curves"].get(r.get("entity"))
            if e is None:
                raise FeatureError("Missing reference: sketch line")
            edges = list(e.Edges)
            if not sk.get("helix") and not sk.get("curve3d"):
                up = tup(sk["frame"][3])
            # a part id that stays the same when other lines are added or taken away
            key = 1000 + zlib.crc32(("%s|%s" % (r.get("sketch"), r.get("entity"))).encode()) % 900000
        else:
            edges = [e for es in ctx.resolve_edges([r]).values() for e in es]
            key = i
        for j, e in enumerate(edges):
            k = key + j
            while k in used:
                k += 1
            used.add(k)
            if e.isClosed():
                raise FeatureError("A beam can't be a closed ring: use open lines and arcs")
            if e.Length > plan.TOL:
                got.append(Piece(e, up, k))
    seen, unique = set(), []
    for p in got:                              # the same edge of two parts, or a line drawn twice
        k = (frozenset(tuple(round(c, 2) for c in q) for q in (p.a, p.b)), round(p.edge.Length, 2))
        if k not in seen:
            seen.add(k)
            unique.append(p)
    if len(unique) > MAX_BEAMS:
        raise FeatureError("That makes %d beams: the limit for one Frame is %d" % (len(unique), MAX_BEAMS))
    chains = chain(unique, join_straight)
    out = []
    for c in chains:
        out.append(beam_of(c, len(out)))
    return out


class Piece:
    """An edge with its ends and the directions into it"""
    def __init__(self, e, up, key):
        self.edge, self.up, self.key = e, up, key
        self.straight = e.Curve.TypeId in LINES
        u0, u1 = e.FirstParameter, e.LastParameter
        self.a, self.b = tup(e.valueAt(u0)), tup(e.valueAt(u1))
        self.ta, self.tb = plan.unit(tup(e.tangentAt(u0))), plan.mul(plan.unit(tup(e.tangentAt(u1))), -1.0)

    def ends(self):
        return ((self.a, self.ta), (self.b, self.tb))


def chain(parts, join_straight):
    """[([(piece, reversed), ...], the first one picked)]: pieces that run on smoothly, in order"""
    nodes = {}
    for p in parts:
        for w, (q, t) in enumerate(p.ends()):
            k = tuple(int(round(c / 0.1)) for c in q)
            hit = next((kk for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                        for kk in [(k[0] + dx, k[1] + dy, k[2] + dz)] if kk in nodes), k)
            nodes.setdefault(hit, []).append((p, w, t))
    nxt = {}
    for g in nodes.values():
        for i, (p, w, t) in enumerate(g):
            for q, w2, t2 in g[i + 1:]:
                if p is q or plan.dot(t, t2) > -1 + 1e-5:
                    continue
                if p.straight and q.straight:
                    if not join_straight:
                        continue
                elif len(g) > 2:
                    continue
                if (id(p), w) in nxt or (id(q), w2) in nxt:
                    continue
                nxt[(id(p), w)], nxt[(id(q), w2)] = (q, w2), (p, w)
    out, done = [], set()
    for p in parts:
        if id(p) in done:
            continue
        # walk back to the start of its run
        cur, w, ring = p, 0, False
        while (id(cur), w) in nxt:
            q, w2 = nxt[(id(cur), w)]
            cur, w = q, 1 - w2
            if cur is p:
                ring = True
                break
        if ring:
            raise FeatureError("These lines make a closed smooth ring: leave a corner or a gap where the beam starts")
        run = []
        while True:
            run.append((cur, w == 1))
            done.add(id(cur))
            if (id(cur), 1 - w) not in nxt:
                break
            cur, w = nxt[(id(cur), 1 - w)]
        out.append(run)
    order = {id(p): i for i, p in enumerate(parts)}
    out = [(min(order[id(p)] for p, _ in run), run) for run in out]
    return [(run, parts[i]) for i, run in sorted(out, key=lambda x: x[0])]


def beam_of(c, n):
    run, first = c
    (p, rev), (q, rev2) = run[0], run[-1]
    (a, ta), (b, tb) = p.ends()[1 if rev else 0], q.ends()[0 if rev2 else 1]
    length = sum(x.edge.Length for x, _ in run)
    if all(x.straight for x, _ in run):
        m = plan.Beam(n, (a, b), (ta, tb), plan.norm(plan.sub(b, a)), first.up, None, first.key)
        return m
    w = Part.Wire([x.edge for x, _ in run])
    nrm = first.up
    if nrm is None or any(x.up != first.up for x, _ in run):
        try:
            pl = w.findPlane(0.01)
            nrm = tup(pl.Axis) if pl is not None else None
        except Exception:
            nrm = None
        if nrm is None:
            raise FeatureError("A bent beam must lie in one plane")
    m = plan.Beam(n, (a, b), (ta, tb), length, nrm, nrm, first.key)
    m.wire = w
    return m


def on_curve(b, p):
    d, pts, _ = b.wire.distToShape(Part.Vertex(V(*p)))
    return d < plan.TOL and min(plan.norm(plan.sub(p, b.p[0])), plan.norm(plan.sub(p, b.p[1]))) > plan.TOL


# ------------------------------------------------------------------ solids

def placed(face, e, at, t):
    """the profile's face in space: its middle line through `at`, looking along t"""
    x, y, z = e.x, e.y, t
    return moved(face, App.Matrix(x[0], y[0], z[0], at[0], x[1], y[1], z[1], at[1], x[2], y[2], z[2], at[2], 0, 0, 0, 1))


def make(b, sec, outsides):
    """One beam, cut at both ends."""
    a, c = b.ends[b.start], b.ends[1 - b.start]
    over = [e.tip if e.square else min(e.tip, 0.0 if e.shaped else e.tip) - (0.0 if e.shaped else 1.0) for e in (a, c)]
    solid = raw(b, sec, sec.face, a, c, over)
    for e, s0 in ((a, over[0]), (c, over[1])):
        if not e.square:
            for p, n in e.planes:
                solid = solid.cut(behind(e, p, n, s0, sec))
    shaped = [o for e in (a, c) for o in e.shaped]
    for e in (a, c):
        for o in e.shaped:
            if id(o) not in outsides:
                x, y = o.ends[o.start], o.ends[1 - o.start]
                outsides[id(o)] = raw(o, sec, sec.full, x, y, [min(x.tip, 0.0), min(y.tip, 0.0)])
            solid = solid.cut(outsides[id(o)])
    solids = solid.Solids
    if not solids:
        raise FeatureError("Nothing is left of beam %d after trimming it" % (b.n + 1))
    solid = max(solids, key=lambda s: s.Volume)
    if shaped:
        b.cut = reach(solid, b)
    solid.ElementMap = {}
    return solid


def raw(b, sec, face, a, c, over):
    """the beam before its ends are cut; over: where it starts at each end, along its line (less than 0: before it)"""
    if b.straight:
        t = a.t
        p0, p1 = plan.add(a.p, plan.mul(t, over[0])), plan.add(c.p, plan.mul(c.t, over[1]))
        return placed(face, a, p0, t).extrude(V(*plan.sub(p1, p0)))
    edges = list(b.wire.Edges)
    for e, s in ((a, over[0]), (c, over[1])):
        if s < -1e-6:
            edges.append(Part.LineSegment(V(*plan.add(e.p, plan.mul(e.t, s))), V(*e.p)).toShape())
    w = Part.Wire(Part.sortEdges(edges)[0])
    first = w.OrderedVertexes[0].Point
    start = plan.add(a.p, plan.mul(a.t, min(over[0], 0.0)))
    from_a = (first - V(*start)).Length < 0.01
    e, s = (a, over[0]) if from_a else (c, over[1])
    wires = []
    prof = placed(face, e, plan.add(e.p, plan.mul(e.t, min(s, 0.0))), e.beam.along(e.which))
    for k in prof.Wires:
        ps = Part.BRepOffsetAPI.MakePipeShell(w)
        ps.setBiNormalMode(V(*b.curve))
        ps.setTransitionMode(1)
        ps.add(k, False, False)
        ps.build()
        ps.makeSolid()
        wires.append(ps.shape())
    wires.sort(key=lambda x: -abs(x.Volume))
    solid = wires[0]
    for h in wires[1:]:
        solid = solid.cut(h)
    for e, s in ((a, over[0]), (c, over[1])):
        if s > 1e-6:                           # a square cut that shortens a bent beam
            solid = solid.cut(behind(e, plan.add(e.p, plan.mul(e.t, s)), e.t, -1.0, sec))
    return solid


def behind(e, p, n, start, sec):
    """a block on the far side of a cutting plane, just large enough for the end of the beam, so it can't reach another
    part of a bent beam"""
    k = plan.dot(e.t, n)
    c = plan.add(e.p, plan.mul(e.t, plan.dot(plan.sub(p, e.p), n) / k))
    size, deep = 0.0, 0.0
    for qx, qy in sec.points:
        q = plan.add(e.p, plan.add(plan.mul(e.x, qx), plan.mul(e.y, qy)))
        on = plan.add(q, plan.mul(e.t, plan.dot(plan.sub(p, q), n) / k))
        far = plan.add(q, plan.mul(e.t, start))
        deep = max(deep, plan.dot(plan.sub(c, far), n))
        for r in (on, far):
            r = plan.sub(r, plan.mul(n, plan.dot(plan.sub(r, c), n)))
            size = max(size, plan.norm(plan.sub(r, c)))
    size, deep = size * 1.02 + 1, deep + 1
    y = plan.across(e.y, n) or plan.across(e.x, n)
    x = plan.cross(y, n)
    pts = [V(*plan.add(c, plan.add(plan.mul(x, i * size), plan.mul(y, j * size)))) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return Part.Face(Part.makePolygon(pts + pts[:1])).extrude(V(*plan.mul(n, -deep)))


def reach(solid, b):
    """length of a beam along its line, measured on the finished piece"""
    if not b.straight:
        return b.cut
    a = b.ends[b.start]
    x, y, z = a.x, a.y, a.t
    m = App.Matrix(x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, 0, 0, 0, 1)
    bb = moved(solid, m.inverse()).optimalBoundingBox(False, False)
    return bb.ZLength


# ------------------------------------------------------------------ against parts that were there before

def trim(solid, b, sec, other, beam, fit):
    """Cut the beam where it runs into another part, and keep the piece on the far side."""
    if not solid.BoundBox.intersect(other.BoundBox):
        return solid
    for e in (b.ends[b.start], b.ends[1 - b.start]):
        if norm_to(other, e.p) > sec.reach + 1e-3 or solid.common(other).Volume < 1e-3:
            continue
        tool = None
        if fit != "shaped" and b.straight:
            tool = flat_end(b, e, other, beam, sec)
        rest = solid.cut(tool if tool is not None else other)
        if not rest.Solids:
            raise FeatureError("Nothing is left of beam %d after trimming it" % (b.n + 1))
        best = max(rest.Solids, key=lambda s: s.Volume)
        if best.Volume < solid.Volume - 1e-6:
            solid = best
            b.cut = reach(solid, b)
            e.joint = "trimmed"
            if tool is None:
                e.shaped = e.shaped or [None]
    solid.ElementMap = {}
    return solid


def norm_to(shape, p):
    return shape.distToShape(Part.Vertex(V(*p)))[0]


def flat_end(b, e, other, beam, sec):
    """The flat face the beam runs into, as a block behind it. None when it runs into something round, or misses it."""
    best = None
    # along the middle, and along lines around it: where two beams meet in a mitre, the middle runs in the cut between them
    for qx, qy in [(0.0, 0.0)] + [(0.7 * x, 0.7 * y) for x, y in sec.points[::max(1, len(sec.points) // 8)]]:
        side = plan.add(plan.mul(e.x, qx), plan.mul(e.y, qy))
        start = V(*plan.add(b.ends[1 - e.which].p, side))
        hit = other.common(Part.makeLine(start, V(*plan.add(plan.add(e.p, side), plan.mul(e.t, min(e.tip, 0.0) - sec.reach)))))
        for v in hit.Vertexes:
            d = (v.Point - start).Length
            if best is None or d < best[0]:
                best = (d, v.Point)
        if best and not (qx or qy):
            break
    if best is None or best[0] < 1e-3:
        return None
    p = best[1]
    dist = [(fc.distToShape(Part.Vertex(p))[0], fc) for fc in other.Faces]
    near = min(d for d, _ in dist)
    # on an edge, several faces are equally near: the one that faces the beam is the one it runs into
    found = [tup(fc.normalAt(0, 0)) for d, fc in dist if d < near + 1e-4 and fc.Surface.TypeId == "Part::GeomPlane"]
    if not found:
        return None
    n = max(found, key=lambda m: abs(plan.dot(m, e.t)))
    if plan.dot(n, e.t) < 0:
        n = plan.mul(n, -1.0)
    if plan.dot(n, e.t) < 0.08:
        return None
    at = tup(p)
    if beam:                                   # a beam with slots or flanges: its outermost side, not the bottom of a slot
        top = max(plan.dot(tup(v.Point), n) for v in other.Vertexes)
        at = plan.add(at, plan.mul(n, top - plan.dot(at, n)))
    e.planes = [(at, n)]
    plan._measure(b)
    return behind(e, at, n, min(e.tip, 0.0) - 2 * sec.reach - 10.0, sec)
