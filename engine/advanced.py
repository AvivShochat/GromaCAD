"""Advanced Part Design features: 3D curves, guided lofts, twisting sweeps, patterns of parts and features,
moving faces, modeled threads and wrapped (raised or engraved) shapes.

A mixin of regen.Studio, kept apart from it because regen.py is long. The surface maths is in skin.py.
"""
import math
import re

import Part

import progress
import regen as R          # its helpers are defined before it imports this module
import skin
from elementnames import drop_names

V = R.V
FeatureError = R.FeatureError
np = skin.np

MAX_INSTANCES = 1500

# ISO metric coarse threads: size -> (major diameter, pitch). ui/js/advanced.js lists the same sizes.
THREADS = {"M1.6": (1.6, 0.35), "M2": (2, 0.4), "M2.5": (2.5, 0.45), "M3": (3, 0.5), "M4": (4, 0.7), "M5": (5, 0.8),
           "M6": (6, 1.0), "M8": (8, 1.25), "M10": (10, 1.5), "M12": (12, 1.75), "M14": (14, 2.0), "M16": (16, 2.0),
           "M18": (18, 2.5), "M20": (20, 2.5), "M22": (22, 2.5), "M24": (24, 3.0), "M27": (27, 3.0), "M30": (30, 3.5),
           "M36": (36, 4.0), "M42": (42, 4.5), "M48": (48, 5.0), "M56": (56, 5.5), "M64": (64, 6.0)}
EXT_DEPTH, INT_DEPTH = 0.6134, 0.5413     # thread depth over pitch (ISO 68-1, flat roots)


def edge_wire(shape):
    return shape if shape.ShapeType == "Wire" else Part.Wire([shape])


def polyline(shape, defl):
    """Points along an edge or wire, in order, for drawing."""
    out = []
    ch = skin.Chain(edge_wire(shape))
    for e, _, rev in ch.edges:
        q = e.discretize(Deflection=defl)
        q = q[::-1] if rev else q
        out.extend(q if not out else q[1:])
    return out


def chains(edges):
    """Edges joined end to end: single edges stay edges (they keep their exact curve type), chains become wires."""
    out = []
    for grp in Part.sortEdges(list(edges)):
        out.append(grp[0] if len(grp) == 1 else Part.Wire(grp))
    return sorted(out, key=lambda s: -s.Length)


def inner_point(face):
    """A point well inside a trimmed face."""
    p = face.CenterOfMass
    try:
        u, v = face.Surface.parameter(p)
        if face.isPartOfDomain(u, v):
            q = face.valueAt(u, v)
            if min(e.distToShape(Part.Vertex(q))[0] for e in face.Edges) > 1e-6:
                return q
    except Exception:
        pass
    u0, u1, v0, v1 = face.ParameterRange
    best, bd = None, -1.0
    for n in (5, 13):
        for i in range(1, n):
            for j in range(1, n):
                u, v = u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n
                if not face.isPartOfDomain(u, v):
                    continue
                q = face.valueAt(u, v)
                d = min(e.distToShape(Part.Vertex(q))[0] for e in face.Edges) if n == 5 else 1.0
                if d > bd:
                    best, bd = q, d
        if best is not None:
            return best
    return p


def normal_at(face, p):
    u, v = face.Surface.parameter(p)
    return face.normalAt(u, v)


def rigid(R3, p, q):
    """Placement matrix: turn by R3 about p, then bring p to q."""
    t = np.asarray(q) - R3 @ np.asarray(p)
    return R.App.Matrix(*[float(x) for x in (*R3[0], t[0], *R3[1], t[1], *R3[2], t[2], 0, 0, 0, 1)])


def shift(v):
    m = R.App.Matrix()
    m.move(v)
    return m


def spin(c, axis, deg):
    m = R.App.Placement(V(0, 0, 0), R.App.Rotation(axis, deg), c).toMatrix()
    return m


def moved(shape, m):
    s = shape.copy()
    s.Placement = R.App.Placement(m).multiply(s.Placement)
    return s


def parse_skip(v):
    """"3, 5-7" or a list of numbers -> the set of instance numbers to leave out (the original is 1)."""
    if isinstance(v, (list, tuple)):
        return {int(x) for x in v}
    out = set()
    for part in re.split(r"[,;\s]+", str(v or "").strip()):
        if not part:
            continue
        m = re.match(r"^(\d+)(?:-(\d+))?$", part)
        if not m:
            raise FeatureError("Skip: type instance numbers like 3, 5-7")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        out.update(range(min(a, b), min(max(a, b), min(a, b) + 5000) + 1))
    return out


def flat_or_own(face):
    """The face's surface, or a true plane when it is a flat B-spline (the sides of a loft)."""
    srf = face.Surface
    if srf.TypeId != "Part::GeomPlane":
        try:
            pl = face.findPlane(1e-5)
            if pl is not None:
                return Part.Plane(pl.Position, pl.Axis)
        except Exception:
            pass
    return srf


def surface_whole(srf, size, at):
    """The surface of a face, carried on past the face's borders (as far as `size` from the point `at`)."""
    t = srf.TypeId
    if t == "Part::GeomPlane":
        n = srf.Axis
        x = V(1, 0, 0) if abs(n.x) < 0.9 else V(0, 1, 0)
        x = x - n * x.dot(n)
        x.normalize()
        y = n.cross(x)
        c = at - n * (at - srf.Position).dot(n)
        return Part.makePlane(2 * size, 2 * size, c - x * size - y * size, n, x)
    if t == "Part::GeomCylinder":
        z = (at - srf.Center).dot(srf.Axis)
        return srf.toShape(0, 2 * math.pi, z - size, z + size)
    if t == "Part::GeomCone":
        # v runs along the slanted side; stop at the tip
        z = (at - srf.Center).dot(srf.Axis)
        a = srf.SemiAngle
        tip = -srf.Radius / math.sin(a)
        v0, v1 = z / math.cos(a) - size, z / math.cos(a) + size
        if v0 < tip < v1:
            v0, v1 = (tip + 1e-4, v1) if v1 - tip > tip - v0 else (v0, tip - 1e-4)
        return srf.toShape(0, 2 * math.pi, v0, v1)
    try:
        return srf.toShape()
    except Exception:
        return None


class AdvancedShapes:
    """Mixed into regen.Studio."""

    # ------------------------------------------------------------ references
    def _curve_edges(self, refs):
        """[(edge, normal of its sketch or None)] for sketch curves, 3D curves and part edges."""
        out = []
        for r in refs or []:
            if r.get("kind") in ("skline", "skcurve"):
                sk = self.sketches.get(r.get("sketch"))
                e = sk and sk["curves"].get(r.get("entity"))
                if e is None:
                    raise FeatureError("Missing reference: sketch curve")
                n = None if sk.get("helix") or sk.get("curve3d") else V(sk["frame"][3])
                out.extend((x, n) for x in e.Edges)
            else:
                for es in self.resolve_edges([r]).values():
                    out.extend((x, None) for x in es)
        return out

    def _direction_of(self, ref):
        """Unit direction from a sketch line, straight edge, circle axis, flat face or plane."""
        if ref.get("kind") in ("skline", "skcurve"):
            e = self.edge_of(ref)
            if e.ShapeType == "Edge" and e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment"):
                a, b = (R.to_world(self.sketches[ref["sketch"]]["frame"], ref[k]) for k in ("a", "b")) \
                    if ref.get("a") and ref.get("b") else (e.Vertexes[0].Point, e.Vertexes[-1].Point)
                # the picked line's own direction, on its current position
                p, q = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
                d = q - p if (q - p).dot(b - a) >= 0 else p - q
            elif e.ShapeType == "Edge" and e.Curve.TypeId == "Part::GeomCircle":
                d = V(e.Curve.Axis)
            else:
                raise FeatureError("Pick a straight line for the direction")
        else:
            d = V(self._transform_dir(ref))
        d.normalize()
        return d

    def _add_curves(self, f, shapes):
        shapes = [s for s in shapes if s.Length > 1e-6]
        if not shapes:
            raise FeatureError("No curve was made")
        c = shapes[0].BoundBox.Center
        self.sketches[f["id"]] = {"frame": (V(c), V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)), "regions": [], "curve3d": True,
                                  "curves": {"c%d" % i: s for i, s in enumerate(shapes)}}

    # ------------------------------------------------------------ 3D curves
    def f_curvePoints(self, f):
        """A curve through points: picked (vertices, sketch points, circle centres...) or typed as {p: [x, y, z]}."""
        pts = []
        for r in f.get("points") or []:
            p = R.vec(r["p"]) if r.get("kind") == "xyz" else self.point_of(r)
            if not pts or (p - pts[-1]).Length > 1e-6:
                pts.append(p)
        closed = bool(f.get("closed"))
        if closed and len(pts) > 2 and (pts[0] - pts[-1]).Length < 1e-6:
            pts.pop()
        if len(pts) < (3 if closed else 2):
            raise FeatureError("Select at least %s points" % ("three" if closed else "two"))
        if f.get("curveKind") == "straight" or (len(pts) == 2 and not f.get("startDir") and not f.get("endDir")):
            self._add_curves(f, chains(Part.makePolygon(pts + pts[:1] if closed else pts).Edges))
            return
        bs = Part.BSplineCurve()
        ends = {}
        if not closed:
            for key, a, b in (("startDir", pts[0], pts[1]), ("endDir", pts[-2], pts[-1])):
                if f.get(key):
                    d = self._direction_of(f[key])
                    ends[key] = -d if f.get(key + "Flip") else d
        try:
            if ends:
                # parameters = distance between the points, so a unit slope at an end leaves it at an even speed
                t = [0.0]
                for p, q in zip(pts, pts[1:]):
                    t.append(t[-1] + (q - p).Length)
                unit = lambda d: None if d is None else tuple(d.normalize())
                M = skin.spline_slopes(np.array(t), np.array([tuple(p) for p in pts]), start=unit(ends.get("startDir")), end=unit(ends.get("endDir")))
                bs.interpolate(Points=pts, Parameters=t, Scale=False, InitialTangent=V(*M[0]), FinalTangent=V(*M[-1]))
            else:
                bs.interpolate(Points=pts, PeriodicFlag=closed)
        except Exception as e:
            raise FeatureError("No smooth curve goes through these points (%s)" % e)
        self._add_curves(f, [bs.toShape()])

    def f_projectCurve(self, f):
        """Curves projected onto faces, or the curve whose two views are two sketches."""
        if f.get("mode") == "sketches":
            sets = []
            for key in ("curves", "curves2"):
                es = self._curve_edges(f.get(key))
                if not es:
                    raise FeatureError("Select curves of two sketches")
                n = next((n for _, n in es if n is not None), None)
                if n is None:
                    raise FeatureError("Both sets must be sketch curves")
                sets.append(([e for e, _ in es], n))
            if abs(sets[0][1].dot(sets[1][1])) > 0.999:
                raise FeatureError("The two sketches are parallel: draw them on planes that cross")
            both = Part.makeCompound(sets[0][0] + sets[1][0])
            L = both.BoundBox.DiagonalLength * 2 + 10
            walls = []
            for es, n in sets:
                w = Part.makeCompound(es).copy()
                w.translate(n * -L)
                walls.append(w.extrude(n * (2 * L)))
            res = walls[0].section(walls[1])
            if not res.Edges:
                raise FeatureError("The two sketches do not overlap when seen together, so they share no curve")
            self._add_curves(f, chains(res.Edges))
            return
        src = self._curve_edges(f.get("curves"))
        if not src:
            raise FeatureError("Select curves to project")
        faces = [self.resolve_face(r) for r in f.get("faces") or []]
        if not faces:
            raise FeatureError("Select faces to project onto")
        target = Part.makeCompound(faces)
        over = self._direction_of(f["direction"]) if f.get("direction") else None
        got = []
        L = target.BoundBox.united(Part.makeCompound([e for e, _ in src]).BoundBox).DiagonalLength * 2 + 10
        for e, n in src:
            d = over or n
            if d is None:
                raise FeatureError("Select a direction to project part edges or 3D curves")
            if f.get("flip"):
                d = d * -1.0
            for piece in target.makeParallelProjection(e, d).Edges:
                if f.get("bothSides") or self._sees(piece, e, target, d, L):
                    got.append(piece)
        if not got:
            raise FeatureError("The curves miss the faces in this direction")
        self._add_curves(f, chains(got))

    @staticmethod
    def _sees(piece, src, target, d, L):
        """Is this projected piece on the side of the target that the source curve meets first?"""
        m = R.edge_mid(piece)
        ray = Part.makeLine(m - d * L, m + d * L)
        t0 = (src.distToShape(ray)[1][0][0] - m).dot(d)
        hits = [(v.Point - m).dot(d) for v in target.section(ray).Vertexes] or [0.0]
        first = min(hits, key=lambda t: (round(abs(t - t0), 6), -(t - t0)))      # a tie: the side ahead
        return abs(first) < 1e-4 * max(1.0, L)

    def f_intersectCurve(self, f):
        """The curves where two faces, surfaces, parts or planes cross."""
        refs = [f.get("a"), f.get("b")]
        if not all(refs):
            raise FeatureError("Select two faces, surfaces, parts or planes")
        size, at = 10.0, V(0, 0, 0)
        shapes = [None, None]
        for i, r in enumerate(refs):
            if r.get("kind") == "part":
                shapes[i] = self.parts.get(r.get("part"))
                if shapes[i] is None:
                    raise FeatureError("Missing reference: part was deleted")
            elif r.get("kind") == "face":
                shapes[i] = self.resolve_face(r)
        for s in shapes:
            if s is not None:
                size, at = s.BoundBox.DiagonalLength + 10, V(s.BoundBox.Center)
        for i, r in enumerate(refs):
            if shapes[i] is None:
                o, x, y, n = self.resolve_frame(r)
                if shapes[1 - i] is None:
                    raise FeatureError("Two planes cross in an endless line: pick a face or part for one of them")
                c = at - n * (at - o).dot(n)
                shapes[i] = Part.makePlane(2 * size, 2 * size, c - x * size - y * size, n, x)
        res = shapes[0].section(shapes[1])
        if not res.Edges:
            raise FeatureError("They do not cross")
        self._add_curves(f, chains(res.Edges))

    # ------------------------------------------------------------ guided loft, twisted sweep
    def _guides(self, refs):
        es = [e for e, _ in self._curve_edges(refs)]
        return [Part.Wire(g) for g in Part.sortEdges(es)] if es else []

    def guided_loft(self, f, refs):
        """Loft with guide curves and / or a set direction at the ends."""
        if f.get("closed"):
            raise FeatureError("A loft that closes back to its first profile can't have guides or end conditions")
        faces = [self.resolve_profile(r) for r in refs]
        spec = {}
        for w in ("start", "end"):
            c = f.get(w + "Condition") or "free"
            if c != "free":
                k = float(f.get(w + "Weight") or 1)
                if k <= 0:
                    raise FeatureError("The end condition's strength must be greater than zero")
                spec[w] = (c, k)
                if c == "tangent" and refs[0 if w == "start" else -1].get("kind") != "face":
                    raise FeatureError("Tangent needs a face of a part as the %s profile: pick the face, or use Normal"
                                       % ("first" if w == "start" else "last"))

        def tangents(j, loop, ss, _ends, out):
            return self._leaving(refs[j], faces[j], loop, ss, out)
        try:
            return skin.skin_solid(skin.loft_grids([fc.OuterWire for fc in faces], self._guides(f.get("guides")),
                                                   spec.get("start"), spec.get("end"), tangents))
        except skin.SkinError as e:
            raise FeatureError("Loft failed: %s" % e)
        except (np.linalg.LinAlgError, Part.OCCError) as e:
            raise FeatureError("Loft failed: profiles or guides may cross each other (%s)" % e)

    def _leaving(self, ref, face, loop, ss, out):
        """Directions that carry on from the faces around a picked end face, at positions ss of its outline.
        out: the way the loft leaves (unit). Each direction moves one unit along it."""
        body = self.ref_shape(ref["part"])
        side = []
        for e, _, _ in loop.edges:
            nb = [g for g in body.ancestorsOfType(e, Part.Face) if not g.isSame(face)]
            side.append(nb[0] if nb else None)

        def lateral(k, p):
            n = skin.xyz(normal_at(side[k], R.V(*p))) if side[k] is not None else None
            return n

        def lean(d):
            h = d @ out
            return d / h if h > 0.2 else skin.unit(d - out * h) + out if h > 1e-6 else out
        P, T = loop.at(ss), loop.tangents(ss)
        n_e = len(loop.edges)
        corner = {}
        for k in range(n_e):
            c = float(loop.cum[k])
            p = loop.at([c])[0]
            a, b = lateral(k - 1, p), lateral(k, p)
            if a is not None and b is not None and np.linalg.norm(np.cross(a, b)) > 1e-3 and n_e > 1:
                d = skin.unit(np.cross(a, b))
                corner[k] = lean(d if d @ out > 0 else -d)
        res = []
        for s, p, t in zip(ss, P, T):
            s = s % 1.0
            k = min(max(int(np.searchsorted(loop.cum, s + 1e-9, side="right")) - 1, 0), n_e - 1)
            x = (s - loop.cum[k]) / (loop.cum[k + 1] - loop.cum[k])
            m = lateral(k, p)
            if m is None:
                res.append(out)
                continue
            d = np.cross(m, t)
            d = lean(skin.unit(d if d @ out > 0 else -d))
            c0, c1 = corner.get(k, d), corner.get((k + 1) % n_e, d)
            if n_e > 1:      # agree with the neighbouring side at each corner, stay on this face in between
                g = (1 - x) * c0 + x * c1
                w = min(x, 1 - x) * 2
                g = (1 - w) * g + w * d
                g = g - m * (g @ m)
                d = lean(skin.unit(g)) if np.linalg.norm(g) > 1e-9 else d
                d = c0 if x < 1e-7 else c1 if x > 1 - 1e-7 else d
            res.append(d)
        return np.array(res)

    def twisted_sweep(self, f, face, path, axis):
        twist = float(f.get("twist") or 0)
        if f.get("twistFlip"):
            twist = -twist
        scale = float(f.get("scale") if f.get("scale") not in (None, "") else 1)
        if scale <= 0:
            raise FeatureError("The end scale must be greater than zero")
        if abs(twist) > 36000:
            raise FeatureError("Twist is limited to 100 turns")
        make = lambda w: skin.skin_solid(skin.sweep_grids(w, skin.Chain(path), twist, scale, axis,
                                                          f.get("profileControl") == "fixed"))
        try:
            solid = make(face.OuterWire)
            holes = [make(w) for w in face.Wires if not w.isSame(face.OuterWire)]
        except skin.SkinError as e:
            raise FeatureError("Sweep failed: %s" % e)
        except (np.linalg.LinAlgError, Part.OCCError) as e:
            raise FeatureError("Sweep could not be built for this profile and path (%s)" % e)
        return solid.cut(holes) if holes else solid

    # ------------------------------------------------------------ patterns
    def note_tool(self, f, op, shapes):
        """Remember what a feature added or removed, so patterns and mirrors can repeat it."""
        self.tools[f["id"]] = (op, tuple(drop_names(s) for s in shapes), f.get("mergeAll", True),
                               tuple(t if isinstance(t, str) else t.get("part") for t in f.get("targets") or []))

    def _seeds(self, f):
        """("part", ids) or ("feature", [recorded tools]) with the shapes they are made of."""
        if f.get("what") == "feature":
            refs = f.get("features") or []
            if not refs:
                raise FeatureError("Select features to repeat")
            got = []
            for r in refs:
                fid = r if isinstance(r, str) else r.get("id")
                t = self.tools.get(fid)
                if t is None:
                    g = next((x for x in self.features if x.get("id") == fid), None)
                    name = (g or {}).get("name") or "A feature"
                    if g is None or g.get("suppressed") or fid in self.errors:
                        raise FeatureError("Missing reference: %s" % name)
                    raise FeatureError("%s can't be repeated by itself: repeat features that add or remove material, "
                                       "or repeat the whole part" % name)
                got.append(t)
            return "feature", got, [s for t in got for s in t[1]]
        pids = self.resolve_parts(f.get("parts"))
        if not pids:
            raise FeatureError("Select parts to pattern")
        return "part", pids, [self.parts[p] for p in pids]

    def _middle(self, seeds):
        """The middle of what is repeated. A cut counts only as far as the parts reach: a through-all tool is metres long."""
        kind, src, shapes = seeds
        cut = kind == "feature" and all(t[0] in ("remove", "intersect") for t in src)
        b = None
        for s in shapes:
            b = s.BoundBox if b is None else b.united(s.BoundBox)
        if cut:
            solid = None
            for p in self.part_order:
                q = self.parts[p].BoundBox
                if q.intersect(b):
                    solid = q if solid is None else solid.united(q)
            if solid is not None:
                b = b.intersected(solid)
        return V(b.Center)

    def repeat(self, f, mats, seeds=None, mirror=None):
        """Copies of the seeds at every matrix in mats ([(instance number, matrix)]), leaving out skipped ones.
        mirror: (origin, normal) instead of matrices."""
        seeds = seeds or self._seeds(f)
        kind, src, shapes = seeds
        c = self._middle(seeds)
        skip = parse_skip(f.get("skip")) if mirror is None else set()
        if mirror is None:
            self.tools["#" + f["id"]] = tuple([(1, (c.x, c.y, c.z))] + [(i, tuple(m.multVec(c))) for i, m in mats])
            use = [(i, m) for i, m in mats if i not in skip]
            if not use:
                raise FeatureError("Every instance is skipped")
            place = [lambda s, m=m: moved(s, m) for _, m in use]
            nth = [i - 2 for i, _ in use]
        else:
            place, nth = [lambda s: s.mirror(*mirror)], [0]
        if len(place) * max(len(src), 1) > MAX_INSTANCES:
            raise FeatureError("That makes %d copies: the limit is %d" % (len(place) * len(src), MAX_INSTANCES))
        if kind == "part":
            per = (max(i for i, _ in mats) - 1) if mirror is None else 1
            copies, ks, of = [], [], []
            for a, p in enumerate(src):
                for g, k in progress.each(zip(place, nth), "copy"):
                    copies.append(g(self.parts[p]))
                    ks.append(a * per + k)
                    of.append(p)
            self.apply_copies(f, src, copies, ks, of)
            return
        done = []
        for op, tools, merge, targets in src:
            copies = [g(t) for g in place for t in tools]
            self._apply_tools(f, op, copies, merge, targets)
            done.append((op, copies))
        if len({op for op, _ in done}) == 1:      # a pattern of one kind of tool can itself be patterned
            self.note_tool({"id": f["id"]}, done[0][0], [s for _, cs in done for s in cs])

    def _apply_tools(self, f, op, tools, merge=True, targets=()):
        """What apply_boolean does, for many tools at once in one kernel operation per part."""
        def loose(shapes):
            k = 0
            for s in shapes:
                for so in s.Solids:
                    while "%s.%d" % (f["id"], k) in self.parts:
                        k += 1
                    self.add_part("%s.%d" % (f["id"], k), so)
        if op == "new":
            return loose(tools)
        whole = Part.makeCompound(tools)
        hit = self.touching(whole) if merge or not targets else [p for p in dict.fromkeys(targets) if p in self.parts]
        if op == "add":
            if not hit:
                return loose(tools)
            res = self.parts[hit[0]].fuse([self.parts[p] for p in hit[1:]] + tools).removeSplitter()
            for p in hit[1:]:
                self.remove_part(p)
            return self.set_part_result(hit[0], res)
        if not hit:
            raise FeatureError("The copies do not touch any part")
        for p in progress.each(hit, "part"):
            part = self.parts[p]
            near = [t for t in tools if R.touches(t, part)]
            if op == "intersect":
                for t in progress.each(near, "copy"):
                    part = part.common(t)
                self.set_part_result(p, part.removeSplitter())
                continue
            m = self.sheets.get(p)
            sm = R.plugins.service("sheetmetal")
            if sm and m is not None and m.get("shape") is part and not m.get("flat"):
                for t in progress.each(near, "hole"):                        # holes go into the sheet model, so they unfold
                    sm.cut(self, p, self.sheets.get(p), t)
                continue
            if near:
                self.set_part_result(p, part.cut(near).removeSplitter())

    def f_linearPattern(self, f):
        seeds = self._seeds(f)
        if not f.get("direction"):
            raise FeatureError("Select a direction (edge, sketch line, face or plane)")
        steps = []
        for sfx in ("", "2"):
            if sfx and not f.get("second"):
                steps.append((V(0, 0, 0), 1))
                continue
            if not f.get("direction" + sfx):
                raise FeatureError("Select the second direction")
            d = self._direction_of(f["direction" + sfx])
            n = int(round(float(f.get("count" + sfx) or 2)))
            if n < 1 or (n < 2 and not f.get("second")):
                raise FeatureError("Instance count must be at least 2")
            steps.append((d * (float(f.get("distance" + sfx) or 0) * (-1.0 if f.get("flip" + sfx) else 1.0)), n))
        (a, n1), (b, n2) = steps
        if n1 * n2 > MAX_INSTANCES:
            raise FeatureError("That makes %d instances: the limit is %d" % (n1 * n2, MAX_INSTANCES))
        self.repeat(f, [(j * n1 + i + 1, shift(a * i + b * j)) for j in range(n2) for i in range(n1) if i or j], seeds)

    def f_circularPattern(self, f):
        seeds = self._seeds(f)
        if not f.get("axis"):
            raise FeatureError("Select an axis (circular or straight edge, cylindrical face)")
        ref = f["axis"]
        if ref.get("kind") in ("skline", "skcurve"):
            e = self.edge_of(ref)
            c0 = V(e.Curve.Center) if e.ShapeType == "Edge" and e.Curve.TypeId == "Part::GeomCircle" else V(e.Vertexes[0].Point)
            axis = self._direction_of(ref)
        else:
            c0, axis = self._transform_axis(ref) if ref.get("kind") == "face" else self.resolve_direction(ref)
        n = int(round(float(f.get("count", 4))))
        ang = float(f.get("angle", 360))
        if n < 2:
            raise FeatureError("Instance count must be at least 2")
        if n > MAX_INSTANCES:
            raise FeatureError("The limit is %d instances" % MAX_INSTANCES)
        step = 360.0 / n if abs(abs(ang) - 360) < 1e-9 else ang / (n - 1)
        if f.get("flip"):
            step = -step
        self.repeat(f, [(k + 1, spin(c0, axis, step * k)) for k in range(1, n)], seeds)

    def f_mirror(self, f):
        if f.get("mirrorType") == "feature":
            f = dict(f, what="feature")
        if f.get("what") != "feature" and not self.resolve_parts(f.get("parts")):
            raise FeatureError("Select parts to mirror")
        seeds = self._seeds(f)
        if not f.get("plane"):
            raise FeatureError("Select a mirror plane")
        o, _, _, n = self.resolve_frame(f["plane"])
        self.repeat(f, [], seeds, mirror=(o, n))

    def f_curvePattern(self, f):
        """Instances along a curve, evenly spread or a set distance apart, turning with it or not."""
        seeds = self._seeds(f)
        if not f.get("path"):
            raise FeatureError("Select a curve to follow")
        path = skin.Chain(self.resolve_path_edges(f["path"]))
        c = self._middle(seeds)
        if not path.closed:       # start from the end nearest the original
            a, b = path.at([0.0, 1.0])
            if np.linalg.norm(b - skin.xyz(c)) < np.linalg.norm(a - skin.xyz(c)) - 1e-6:
                path.reverse()
        if f.get("flip"):
            path.reverse()
        n = int(round(float(f.get("count", 5))))
        if n < 2:
            raise FeatureError("Instance count must be at least 2")
        if n > MAX_INSTANCES:
            raise FeatureError("The limit is %d instances" % MAX_INSTANCES)
        s0 = 0.0
        if path.closed:           # a loop starts at the point nearest the original
            s0 = path.locate(c)[0]
        if f.get("spacing") == "distance":
            step = float(f.get("distance") or 0) / path.length
            if step <= 0:
                raise FeatureError("The distance must be greater than zero")
            if step * (n - 1) > 1 + 1e-6:
                raise FeatureError("%d instances %.4g mm apart need %.4g mm of curve; it is %.4g mm long"
                                   % (n, step * path.length, step * path.length * (n - 1), path.length))
        else:
            step = 1.0 / n if path.closed else 1.0 / (n - 1)
        ss = s0 + step * np.arange(n)
        fine = np.unique(np.concatenate((ss, s0 + np.linspace(0, step * (n - 1), 400))))
        if not path.closed:
            fine = np.clip(fine, 0, 1)
        P, F = skin.path_frames(path, fine, fixed=f.get("orient") == "keep")
        at = np.searchsorted(fine, np.clip(ss, fine[0], fine[-1]))
        self.repeat(f, [(k + 1, rigid(F[at[k]] @ F[0].T, P[0], P[at[k]])) for k in range(1, n)], seeds)

    def f_sketchPattern(self, f):
        """An instance on every point of a sketch (its circle centres when it has no points)."""
        seeds = self._seeds(f)
        ref = f.get("sketch")
        if not ref:
            raise FeatureError("Select a sketch with points")
        sid = ref if isinstance(ref, str) else ref.get("sketch") or ref.get("id")
        sk = self.sketches.get(sid)
        if sk is None:
            raise FeatureError("Missing reference: sketch")
        pts = [V(p) for p in (sk.get("points") or {}).values()]
        if not pts:
            pts = [V(e.Curve.Center) for e in sk["curves"].values() if e.ShapeType == "Edge" and e.Curve.TypeId == "Part::GeomCircle"]
        if not pts:
            raise FeatureError("That sketch has no points (or circles) to put instances on")
        n = sk["frame"][3]
        c = self._middle(seeds)
        if f.get("from"):
            base = self.point_of(f["from"])
        else:      # the point the original sits on, seen square to the sketch
            flat = lambda p: (p - c) - n * (p - c).dot(n)
            base = min(pts, key=lambda p: flat(p).Length)
            if flat(base).Length > 1e-3 * max(1.0, self._size(seeds[2])):
                base = c - n * (c - pts[0]).dot(n)       # not on a point: its middle goes to every point
        mats = [(i + 2, shift(p - base)) for i, p in enumerate(q for q in pts if (q - base).Length > 1e-6)]
        if not mats:
            raise FeatureError("The sketch's only point is where the original already is")
        self.repeat(f, mats, seeds)

    @staticmethod
    def _size(shapes):
        return max(s.BoundBox.DiagonalLength for s in shapes)

    def f_fillPattern(self, f):
        """Instances in a grid that fills a sketch region or flat face."""
        seeds = self._seeds(f)
        ref = f.get("area")
        if not ref:
            raise FeatureError("Select a sketch region or flat face to fill")
        if ref.get("kind") == "region":
            face, n = self.resolve_region(ref)
            fr = self.sketches[ref["sketch"]]["frame"]
            o, x, y = fr[0], fr[1], fr[2]
        else:
            face = self.resolve_face(ref)
            if not R.is_planar(face):
                raise FeatureError("Pick a sketch region or a flat face")
            o, x, y, n = R.plane_frame_from_face(face)
        sp = float(f.get("distance") or 0)
        if sp <= 0:
            raise FeatureError("Spacing must be greater than zero")
        a = math.radians(float(f.get("angle") or 0))
        x, y = x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a)
        flat = lambda p: ((p - o).dot(x), (p - o).dot(y))
        c = np.array(flat(self._middle(seeds)))
        reach = 0.0
        for s in seeds[2]:
            for e in s.Edges:
                q = np.array([flat(p) for p in e.discretize(24)])
                reach = max(reach, float(np.linalg.norm(q - c, axis=1).max()))
        keep = reach + float(f.get("margin") or 0)
        segs = []
        for w in face.Wires:
            q = np.array([flat(p) for p in polyline(w, max(face.BoundBox.DiagonalLength * 2e-4, 1e-3))])
            # the original's own outline (its hole is already in the face) is not a border
            if len(face.Wires) > 1 and np.linalg.norm(q - c, axis=1).max() <= reach * 1.001 + 1e-6 and not w.isSame(face.OuterWire):
                continue
            segs.append(np.concatenate((q, np.roll(q, -1, 0)), axis=1))
        segs = np.concatenate(segs)
        A, B = segs[:, :2], segs[:, 2:]
        lo, hi = A.min(0), A.max(0)
        hexa = f.get("layout", "hex") == "hex"
        dy = sp * math.sqrt(3) / 2 if hexa else sp
        i0, i1 = math.floor((lo[1] - c[1]) / dy), math.ceil((hi[1] - c[1]) / dy)
        j0, j1 = math.floor((lo[0] - c[0]) / sp) - 1, math.ceil((hi[0] - c[0]) / sp) + 1
        if (i1 - i0 + 1) * (j1 - j0 + 1) > 40 * MAX_INSTANCES:
            raise FeatureError("The spacing is too small for this area: the limit is %d instances" % MAX_INSTANCES)
        G = np.array([(c[0] + sp * (j + (0.5 if hexa and i % 2 else 0)), c[1] + dy * i) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)])
        ok = np.zeros(len(G), bool)
        AB = B - A
        ll = np.maximum((AB ** 2).sum(1), 1e-18)
        for k in range(0, len(G), 512):
            g = G[k:k + 512]
            t = np.clip(((g[:, None] - A[None]) * AB[None]).sum(2) / ll, 0, 1)
            d = np.linalg.norm(A[None] + t[..., None] * AB[None] - g[:, None], axis=2).min(1)
            up = (A[None, :, 1] > g[:, None, 1]) != (B[None, :, 1] > g[:, None, 1])
            with np.errstate(divide="ignore", invalid="ignore"):
                xx = A[:, 0] + (g[:, None, 1] - A[None, :, 1]) * AB[None, :, 0] / AB[None, :, 1]
            inside = (up & (g[:, None, 0] < xx)).sum(1) % 2 == 1
            ok[k:k + 512] = inside & (d >= keep - 1e-6)
        ok &= np.linalg.norm(G - c, axis=1) > 1e-6
        G = G[ok]
        if not len(G):
            raise FeatureError("No other instance fits in that area: make the spacing or margin smaller")
        if len(G) > MAX_INSTANCES:
            raise FeatureError("That makes %d instances: the limit is %d" % (len(G), MAX_INSTANCES))
        self.repeat(f, [(k + 2, shift(x * float(g[0] - c[0]) + y * float(g[1] - c[1]))) for k, g in enumerate(G)], seeds)

    # ------------------------------------------------------------ moving faces
    def f_moveFace(self, f):
        """Push, pull, move or turn faces of a part; the faces around them follow. Works on imported models too."""
        refs = f.get("faces") or []
        if not refs:
            raise FeatureError("Select faces to move")
        t = f.get("moveType", "offset")
        by_part = {}
        for r in refs:
            fc = self.resolve_face(r)
            lst = by_part.setdefault(r.get("part"), [])
            if not any(fc.isSame(x) for x in lst):
                lst.append(fc)
        sign = -1.0 if f.get("flip") else 1.0
        if t == "rotate":
            if not f.get("axis"):
                raise FeatureError("Select an axis (straight or circular edge, or cylindrical face)")
            c0, ax = self._transform_axis(f["axis"])
            m = spin(c0, ax, float(f.get("angle") or 0) * sign)
        elif t == "translate":
            if not f.get("direction"):
                raise FeatureError("Select a direction (edge, planar face or plane)")
            m = shift(self._direction_of(f["direction"]) * (float(f.get("distance") or 0) * sign))
        for pid, faces in by_part.items():
            shape = self.parts[pid]
            if not shape.Solids:
                raise FeatureError("Move face works on solid parts")
            if t == "offset":
                d = float(f.get("distance") or 0) * sign
                res = self._offset_faces(shape, [(fc, d) for fc in faces])
            else:
                v = m.multVec(V(0, 0, 0))
                flat = t == "translate" and all(R.is_planar(fc) for fc in faces)
                if flat and any(abs(R.face_normal(fc).dot(v)) > 1e-9 for fc in faces):
                    res = self._offset_faces(shape, [(fc, R.face_normal(fc).dot(v)) for fc in faces])
                else:
                    res = self._move_group(shape, faces, m)
            if len(res.Solids) != len(shape.Solids) or not res.isValid():
                raise FeatureError("The faces can't move that far: they run into another part of the shape")
            self.set_part_result(pid, res)

    def _offset_faces(self, shape, todo):
        todo = [(fc, d, inner_point(fc)) for fc, d in todo if abs(d) > 1e-9]
        done = shape
        for fc, d, p in progress.each(todo, "face"):
            # the same face on the shape as it is now: same surface, nearest to a point inside the old one
            n = normal_at(fc, p)
            v = Part.Vertex(p)
            cur = min((g for g in done.Faces if g.Surface.TypeId == fc.Surface.TypeId),
                      key=lambda g: (round(g.distToShape(v)[0], 6), -abs(normal_at(g, p).dot(n)) if g.distToShape(v)[0] < 1e-5 else 0),
                      default=None)
            if cur is None or cur.distToShape(v)[0] > 1e-4:
                raise FeatureError("One of the faces disappeared while another moved")
            done = drop_names(self._offset_face(done, cur, d))
        return done

    @staticmethod
    def _offset_face(shape, face, d):
        """Move one face by d along its outward normal, carrying its neighbours on past their borders."""
        size = shape.BoundBox.DiagonalLength * 2 + abs(d) * 2 + 10
        srf = face.Surface
        c = inner_point(face)
        nb = []
        for e in face.Edges:
            p = R.edge_mid(e)
            for g in shape.ancestorsOfType(e, Part.Face):
                if g.isSame(face) or any(g.isSame(x) for x in nb):
                    continue
                if normal_at(g, p).getAngle(normal_at(face, p)) < math.radians(1):
                    raise FeatureError("The face blends smoothly into the one next to it (a fillet?). Delete that face first, "
                                       "move this one, then add the fillet again")
                nb.append(g)
        if R.is_planar(face):
            n = R.face_normal(face)
            slab = surface_whole(Part.Plane(c, n), size, c).extrude(n * d)
        elif srf.TypeId == "Part::GeomCylinder":
            ax = srf.Axis
            z = (c - srf.Center).dot(ax)
            foot = srf.Center + ax * z
            s = 1.0 if normal_at(face, c).dot(c - foot) > 0 else -1.0
            r0, r1 = srf.Radius, srf.Radius + s * d
            if r1 <= 1e-6:
                raise FeatureError("The radius would shrink to nothing. Use Delete face to remove it")
            at = foot - ax * size
            slab = Part.makeCylinder(max(r0, r1), 2 * size, at, ax).cut(Part.makeCylinder(min(r0, r1), 2 * size, at, ax))
        else:
            try:
                slab = face.makeOffsetShape(d, 1e-6, False, False, 0, 0, True)
            except Exception as e:
                raise FeatureError("This face can't be offset that far (%s)" % e)
            nb = []
        big = [w for w in (surface_whole(flat_or_own(g), size, c) for g in nb) if w is not None]
        pieces = [slab]
        if big:
            pieces = slab.generalFuse(big, 1e-6)[0].Solids
        keep = []
        for s in pieces:
            for g in s.Faces:
                if g.Surface.TypeId != srf.TypeId and not R.is_planar(g):
                    continue
                q = inner_point(g)
                if face.distToShape(Part.Vertex(q))[0] < 1e-5:
                    keep.append(s)
                    break
        if not keep:
            raise FeatureError("This face can't be moved: the faces around it don't reach that far")
        res = (shape.fuse(keep) if d > 0 else shape.cut(keep)).removeSplitter()
        if not res.Solids:
            raise FeatureError("Nothing would be left of the part")
        return res

    @staticmethod
    def _move_group(shape, faces, m):
        """Move a whole hole, pocket or boss: take it off (healing the part under it) and put it back moved."""
        faces = list(faces)
        grew = True
        while grew:      # faces bordered only by picked ones come along (the bottom of a blind hole)
            grew = False
            own = [e for g in faces for e in g.Edges]
            for g in shape.Faces:
                if not any(g.isSame(x) for x in faces) and all(any(e.isSame(x) for x in own) for e in g.Edges):
                    faces.append(g)
                    grew = True
        try:
            healed = shape.defeaturing(faces)
            ok = bool(healed.Solids) and healed.isValid() and not healed.isSame(shape) and len(healed.Faces) < len(shape.Faces)
        except Exception:
            ok = False
        if not ok:
            raise FeatureError("These faces can't move on their own: pick all the faces of a hole, pocket or boss, or use "
                               "Offset for a single face")
        hole, boss = healed.cut(shape), shape.cut(healed)
        res = healed
        if boss.Solids:
            res = res.fuse([moved(s, m) for s in boss.Solids])
        if hole.Solids:
            res = res.cut([moved(s, m) for s in hole.Solids])
        return res.removeSplitter()

    # ------------------------------------------------------------ reverse fillet
    def f_reverseFillet(self, f):
        """Take fillets off: the faces beside them run on until they meet in a sharp corner again."""
        import unfillet
        refs = f.get("faces") or []
        if not refs:
            raise FeatureError("Select the rounded edges to make sharp again")
        by_part = {}
        for r in refs:
            by_part.setdefault(r.get("part"), []).append(self.resolve_face(r))
        everything = bool(f.get("connected"))
        total, failed, why, lost, flat = 0, 0, "", 0, 0
        for pid, faces in by_part.items():
            shape = self.parts[pid]
            if not shape.Solids:
                raise FeatureError("Reverse fillet works on solid parts")
            fl = unfillet.look(shape)
            todo = []
            for fc in faces:
                no = unfillet.why_not(fl, fc)
                total += 1
                if no:
                    failed, why = failed + 1, why or no
                else:
                    todo.append((fl.radius(fc), fc.Surface.TypeId, inner_point(fc)))
            if not todo:
                continue
            todo.sort(key=lambda x: x[0])        # small ones first: they often run around the big ones
            show = R.ON_FACES and (lambda file, pid=pid: R.ON_FACES.instead(pid, file))
            res, answers = unfillet.remove(shape, [x[1:] for x in todo], everything, show)
            for (r, _, _), a in zip(todo, answers):
                lost += a["lost"]
                flat += bool(a.get("flat"))
                if not a["ok"]:
                    failed += 1
                    why = why or ("The fillet with radius %s can't be taken off: the faces beside it don't meet in a clean corner"
                                  % self._short(r) if a["why"] != "slow" else
                                  "The fillet with radius %s is too complicated to take off: it was stopped after %d seconds"
                                  % (self._short(r), unfillet.PATIENCE))
            if any(a["ok"] and a["faces"] for a in answers):
                self.set_part_result(pid, res)
        if failed == total:
            raise FeatureError(why)
        if failed:
            self.errors[f["id"]] = "%d of %d fillets stayed. %s" % (failed, total, why)
        said = []
        if lost:
            said.append("A smaller fillet next to it came off too and could not be put back along the new edge")
        if flat:
            said.append("Where other fillets meet this one, the new corner ends flat. Take those off too for a clean corner")
        if any(self._from_mesh(pid) for pid in by_part):
            said.append("This part comes from a triangle mesh, so the result is approximate. Reverse fillet is mainly meant for STEP files")
        if said:
            self.notes[f["id"]] = ". ".join(said)

    @staticmethod
    def _short(x):
        return ("%.2f" % x).rstrip("0").rstrip(".") + " mm"

    def _from_mesh(self, pid):
        g = next((g for g in self.features if g.get("id") == str(pid).split(".")[0]), None)
        return bool(g and R.mesh_import(g))

    # ------------------------------------------------------------ modeled threads
    def f_thread(self, f):
        """Real thread geometry cut into a rod or a hole (ISO metric 60 degree profile)."""
        ref = f.get("face")
        if not ref:
            raise FeatureError("Select the cylindrical face of a rod or hole")
        pid = ref.get("part")
        face = self.resolve_face(ref)
        srf = face.Surface
        if srf.TypeId != "Part::GeomCylinder":
            raise FeatureError("Pick a cylindrical face: the outside of a rod or the inside of a hole")
        shape = self.parts[pid]
        u0, u1, v0, v1 = face.ParameterRange
        ax, cen, r = V(srf.Axis), V(srf.Center), srf.Radius
        zs = [(v.Point - cen).dot(ax) for v in face.Vertexes]
        z0, z1 = min(zs), max(zs)
        p = R.face_mid(face)
        p = face.valueAt(*p)
        foot = cen + ax * (p - cen).dot(ax)
        inside = normal_at(face, p).dot(p - foot) < 0            # a hole
        size = f.get("size") or "auto"
        k = INT_DEPTH if inside else EXT_DEPTH
        if size == "auto":
            near = lambda s: abs((THREADS[s][0] - (2 * INT_DEPTH * THREADS[s][1] if inside else 0)) - 2 * r)
            size = min(THREADS, key=near)
            pitch, rt = THREADS[size][1], r
            if near(size) > 0.12 * r + 0.1:
                raise FeatureError("No standard thread is near a %.4g mm %s: choose Custom and type the pitch" % (2 * r, "hole" if inside else "rod"))
        elif size == "custom":
            pitch, rt = float(f.get("pitch") or 1), r
        elif size in THREADS:
            D, pitch = THREADS[size]
            rt = D / 2.0 - (INT_DEPTH * pitch if inside else 0)
            if (rt < r - 0.02) if inside else (rt > r + 0.02):
                raise FeatureError("%s needs a %s of %.4g mm; this one is %.4g mm" % (size, "hole" if inside else "rod", 2 * rt, 2 * r))
            if abs(rt - r) < 0.02:
                rt = r
        else:
            raise FeatureError("Unknown thread size %s" % size)
        if pitch <= 0:
            raise FeatureError("Pitch must be greater than zero")
        depth = k * pitch
        if not inside and depth > 0.8 * rt:
            raise FeatureError("The pitch is too coarse for a %.4g mm rod" % (2 * r))
        # is there material just past each end (a bolt's head, the bottom of a blind hole)?
        side = p - foot
        side.normalize()
        off = r - 0.05 if inside else r * 1.001 + 0.05
        solid_at = lambda z: any(shape.isInside(cen + d * off + ax * z, 1e-6, True) for d in (side, side * -1.0))
        stop0, stop1 = solid_at(z0 - 0.05), solid_at(z1 + 0.05)
        top = stop0 and not stop1                                # start from the open end
        if f.get("flip"):
            top = not top
        L = z1 - z0
        if f.get("extent") == "length":
            L = float(f.get("length") or 0)
            if L <= 0:
                raise FeatureError("The thread length must be greater than zero")
            L = min(L, z1 - z0)
        # work in a frame that starts at the chosen end and runs along the face
        org, axis = (cen + ax * z1, ax * -1.0) if top else (cen + ax * z0, V(ax))
        s_stop = stop1 if top else stop0
        e_stop = (stop0 if top else stop1) or L < z1 - z0 - 1e-6
        turns = (L + 3 * pitch) / pitch
        if turns > 120:
            raise FeatureError("Too many turns to model (%d, the limit is 120)" % turns)
        # with a clearance the groove grows sideways and deeper, so printed threads turn freely
        cl = max(float(f.get("clearance") or 0), 0.0)
        xd = V(1, 0, 0) if abs(axis.x) < 0.9 else V(0, 1, 0)
        xd = xd - axis * xd.dot(axis)
        xd.normalize()
        frame = [skin.xyz(v) for v in (xd, axis.cross(xd), axis)]
        tool = self._groove(rt, pitch, depth + cl, (0.75 if inside else 0.875) * pitch + 2 * cl / math.cos(math.pi / 6), inside,
                            L, s_stop, e_stop, bool(f.get("leftHanded")), skin.xyz(org), frame)
        body = shape
        if abs(rt - r) > 1e-9:       # bring the rod or hole to the thread's own size first
            lo, hi = sorted((r, rt))
            a = 0.0 if s_stop else -0.01
            tube = Part.makeCylinder(hi + (0 if inside else 0.01), L - a, org + axis * a, axis).cut(
                Part.makeCylinder(lo - (0.01 if inside else 0), L - a, org + axis * a, axis))
            body = drop_names(shape.cut(tube))
        before = body.Volume
        res = body.cut(tool)
        gone = before - res.Volume
        if not res.isValid() or not res.Solids or not 0.02 * tool.Volume < gone < 1.02 * tool.Volume:
            raise FeatureError("The thread could not be cut here: try a slightly different pitch or length")
        self.set_part_result(pid, res)
        self.notes[f["id"]] = "%s thread, pitch %.4g mm" % ("Custom" if size == "custom" else size, pitch)

    @staticmethod
    def _groove(r, pitch, depth, width, inside, L, s_stop, e_stop, left, org, frame):
        """The solid between two turns of the thread: a trapezoid wound along a helix. Each turn has its own faces,
        because the kernel cuts wrongly with faces that go round more than once."""
        t30 = math.tan(math.pi / 6)
        out = 0.04 * pitch                                       # reach past the surface for a clean cut
        w0 = min(width + 2 * out * t30, 0.985 * pitch)
        w1 = max(width - 2 * depth * t30, 0.02 * pitch)
        s = 1.0 if inside else -1.0
        q = np.array([(r - s * out, -w0 / 2), (r + s * depth, -w1 / 2), (r + s * depth, w1 / 2), (r - s * out, w0 / 2)])
        a = w0 / 2 if s_stop else -1.5 * pitch
        b = L - w0 / 2 if e_stop else L + 1.5 * pitch
        if b - a < 0.5 * pitch:
            raise FeatureError("The face is too short for this pitch")
        turn = 2 * math.pi
        th = np.linspace(a, b, max(int(math.ceil((b - a) / pitch * 24)), 8) + 1) / pitch * turn
        u = np.linspace(0, 1, 4)
        X, Y, Z = frame
        faces, e0, e1 = [], [], []
        cuts = [th[0]] + [x for x in np.arange(math.ceil(th[0] / turn + 0.25) * turn, th[-1] - 0.25 * turn, turn)] + [th[-1]]
        h = -1.0 if left else 1.0
        for i in range(4):
            pr = q[i] * (1 - u[:, None]) + q[(i + 1) % 4] * u[:, None]
            rad, zz = pr[:, :1], pr[:, 1:] + pitch * th[None] / turn
            G = (rad * np.cos(th))[..., None] * X + (h * rad * np.sin(th))[..., None] * Y + zz[..., None] * Z + org
            srf = skin.fit_surface(G, u, th)
            for lo, hi in zip(cuts, cuts[1:]):
                c = srf.copy()
                c.segment(0, 1, lo, hi)
                faces.append(c.toShape())
            e0.append(srf.vIso(th[0]).toShape())
            e1.append(srf.vIso(th[-1]).toShape())
        try:
            return skin.close_solid(faces, [skin.cap(e0), skin.cap(e1)])
        except skin.SkinError as e:
            raise FeatureError("The thread could not be made: %s" % e)

    # ------------------------------------------------------------ wrap: raise or engrave a sketch on a curved face
    def f_wrap(self, f):
        refs = f.get("regions") or []
        if not refs:
            raise FeatureError("Select sketch regions to wrap")
        if not f.get("face"):
            raise FeatureError("Select the face to put them on")
        pid = f["face"].get("part")
        face = self.resolve_face(f["face"])
        h = float(f.get("depth") or 0)
        if h <= 0:
            raise FeatureError("Height must be greater than zero")
        cut = f.get("op", "add") == "remove"
        srf = face.Surface
        wrap = f.get("style", "wrap") == "wrap" and srf.TypeId in ("Part::GeomCylinder", "Part::GeomCone")
        tools = []
        for r in refs:
            region, n = self.resolve_region(r)
            tools += self._wrapped(region, n, srf, face, h, cut) if wrap else self._projected(region, n, face, h, cut)
        if not tools:
            raise FeatureError("The sketch misses the face")
        part = self.parts[pid]
        if not part.Solids:
            raise FeatureError("Wrap works on solid parts")
        res = (part.cut(tools) if cut else part.fuse(tools)).removeSplitter()
        if not res.isValid() or not res.Solids or abs(res.Volume - part.Volume) < 1e-9:
            raise FeatureError("The shape could not be %s this face" % ("cut into" if cut else "raised on"))
        self.set_part_result(pid, res)
        self.note_tool(dict(f, targets=[pid], mergeAll=False), "remove" if cut else "add", tools)

    def wrap_region(self, region, n, face, h, cut):
        """A flat region (normal n) rolled onto a cylinder or cone without stretching, or put straight onto any other face,
        as solids h thick. Part of the plugin API (ctx.wrap_region)."""
        srf = face.Surface
        if srf.TypeId in ("Part::GeomCylinder", "Part::GeomCone"):
            return self._wrapped(region, n, srf, face, h, cut)
        return self._projected(region, n, face, h, cut)

    @staticmethod
    def _wrapped(region, n, srf, face, h, cut):
        """The region rolled onto a cylinder or cone without stretching, as a solid h thick."""
        ax = V(srf.Axis)
        c = srf.Center if srf.TypeId == "Part::GeomCylinder" else srf.Apex
        rp = R.face_center(region)
        cone = srf.TypeId == "Part::GeomCone"
        side = n - ax * n.dot(ax)
        if side.Length < 0.2:
            raise FeatureError("The sketch must face the curved side: draw it on a plane along the axis, or use Project")
        side.normalize()
        toward = (rp - c).dot(side)
        if toward < -1e-6:         # the sketch is on the other side of the axis from where its normal points
            side = side * -1.0
        if not cone and abs(n.dot(ax)) > 1e-3:
            raise FeatureError("The sketch plane must be parallel to the cylinder's axis")
        across = ax.cross(side)
        if cone:
            half = abs(srf.SemiAngle)
            up = 1.0 if (R.face_center(face) - c).dot(ax) > 0 else -1.0
            gen = ax * (up * math.cos(half)) + side * math.sin(half)       # the cone's line under the sketch
        p = inner_point(face)
        foot = c + ax * (p - c).dot(ax)
        out = 1.0 if normal_at(face, p).dot(p - foot) > 0 else -1.0       # +1 outside of a rod, -1 inside of a hole
        grow = -out if cut else out                                        # which way the solid grows, in radius
        sink = max(0.02, 0.05 * h)                                         # start a little on the other side of the face
        A, B, C, D = (skin.xyz(v) for v in (c, ax, side, across))

        def flat(P):
            """Sketch points -> (angle, height) on the surface."""
            Q = P - A
            if not cone:
                return np.stack((Q @ D / srf.Radius, Q @ B), axis=1)
            a, b = Q @ skin.xyz(gen), Q @ D
            rho, phi = np.hypot(a, b), np.arctan2(b, a)
            return np.stack((phi / math.sin(half), rho), axis=1)
        shift_r = -grow * sink
        if cone:
            # the parallel cone at that distance: slide the tip along the axis
            tip = c - ax * (up * shift_r / math.sin(half))
            base = Part.Cone()
            base.SemiAngle = half
            base.Axis = ax * up
            base.Radius = 1.0
            base.Center = tip + ax * (up * 1.0 / math.tan(half))
        else:
            base = Part.Cylinder()
            base.Radius = srf.Radius + shift_r
            base.Axis = ax
            base.Center = c
            if base.Radius <= 0 or base.Radius + grow * (h + sink) <= 0.01:
                raise FeatureError("The depth is larger than the radius")
        # where the surface's own angle starts, measured from the sketch side
        u_axis = base.value(0, 0 if not cone else 1.0)
        u_axis = u_axis - (base.Center if not cone else base.Apex)
        ax2 = V(base.Axis)
        u_axis = u_axis - ax2 * u_axis.dot(ax2)
        u_axis.normalize()
        ang0 = math.atan2(ax2.cross(u_axis).dot(side), u_axis.dot(side))
        turn = 1.0 if ax2.dot(ax) > 0 else -1.0                    # cones can be turned round
        v_tip = -1.0 / math.sin(half) if cone else 0.0
        faces = []
        for w in [region.OuterWire] + [w for w in region.Wires if not w.isSame(region.OuterWire)]:
            es = []
            for e, L, rev in skin.Chain(w).edges:
                ch = skin.Chain(Part.Wire([e]))
                bend = [] if e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment") and not cone else [ch.turning(200)]
                t = skin.stations(0, 1, bend, least=4 if not bend else 13)
                q = flat(ch.at(t))
                if np.ptp(q[:, 0]) > 2 * math.pi or abs(q[:, 0]).max() > math.pi * 0.999:
                    raise FeatureError("The sketch reaches all the way round the face: make it narrower")
                # stay away from the surface's seam: angles run from ang0 - pi to ang0 + pi
                uv = np.stack((ang0 + turn * q[:, 0], q[:, 1] + v_tip), axis=1)
                es.append(skin_curve2d(uv, t * L).toShape(base))
            fc = Part.Face(base, Part.Wire(Part.sortEdges(es)[0]))
            faces.append(fc)
        fc = faces[0].cut(faces[1:]) if len(faces) > 1 else faces[0]
        out_tools = []
        for g in fc.Faces:
            q = inner_point(g)
            rad = q - (c + ax * (q - c).dot(ax))
            d = grow * (h + sink) * (1.0 if normal_at(g, q).dot(rad) > 0 else -1.0)
            out_tools += g.makeOffsetShape(d, 1e-6, False, False, 0, 0, True).Solids
        for s in out_tools:
            if s.Volume < 0:
                s.reverse()
        return out_tools

    @staticmethod
    def _projected(region, n, face, h, cut):
        """The part of the face under the region (seen along the sketch's normal), as a solid h thick."""
        sink = max(0.02, 0.05 * h)
        try:
            if cut:
                shell = face.makeOffsetShape(-h, 1e-6, False, False, 0, 0, True)
                extra = face.makeOffsetShape(sink, 1e-6, False, False, 0, 0, True)
            else:
                shell = face.makeOffsetShape(h, 1e-6, False, False, 0, 0, True)
                extra = face.makeOffsetShape(-sink, 1e-6, False, False, 0, 0, True)
        except Exception as e:
            raise FeatureError("This face can't be offset by %.4g mm (%s)" % (h, e))
        L = face.BoundBox.united(region.BoundBox).DiagonalLength * 2 + 4 * h
        got = []
        c = R.face_center(region)
        for thick in (shell, extra):
            for s in (-1.0, 1.0):
                for so in region.extrude(n * (s * L)).common(thick).Solids:
                    got.append((s, so))
        # keep the side of the face that looks back at the sketch (all of it when the sketch is behind the face)
        keep = []
        for s, so in got:
            q = face.distToShape(Part.Vertex(so.CenterOfMass))[1][0][0]
            try:
                facing = normal_at(face, q).dot(n * s) < 0 or abs((q - c).dot(n)) < 1e-6
            except Exception:
                facing = True
            if facing:
                keep.append(so)
        return keep or [so for _, so in got]


def skin_curve2d(P, t):
    """A cubic B-spline through (u, v) points."""
    k = skin._knots(t)
    C = np.linalg.solve(skin._collocation(t, k), P)
    c = Part.Geom2d.BSplineCurve2d()
    c.buildFromPolesMultsKnots([R.App.Base.Vector2d(*map(float, p)) for p in C], [4] + [1] * (len(t) - 4) + [4], k[3:-3].tolist(), False, 3)
    return c
