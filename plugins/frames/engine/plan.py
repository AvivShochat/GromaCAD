"""Where the beams of a frame go and how their ends are cut. Plain geometry on tuples, no FreeCAD here.

A beam is a line (or a bent line) with a profile that turns with it. Beams that share an end point meet in a corner;
a beam that ends somewhere along another one ends on it. Every end becomes either a plain square cut, a set of planes to
cut with, or "shaped": the other beam's outside is taken away from it. The planes are worked out from the profiles' real
outlines, so a beam ends exactly on the face of the next one whatever the profile, its position and the angle.

build.py makes the solids from this."""
import math

TOL = 0.05            # mm: points closer than this are the same point


class FrameError(ValueError):
    pass


def add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def mul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def norm(a): return math.sqrt(dot(a, a))


def unit(a):
    n = norm(a)
    return mul(a, 1.0 / n) if n > 1e-12 else None


def across(v, axis):
    """the direction of v square to axis, None when they are parallel"""
    w = sub(v, mul(axis, dot(v, axis)))
    return unit(w) if norm(w) > 1e-3 else None


def turned(v, t1, t2):
    """v carried along when the direction t1 turns into t2"""
    b = cross(t1, t2)
    s, c = norm(b), dot(t1, t2)
    if s < 1e-9:
        return v
    b = mul(b, 1.0 / s)
    return add(add(mul(v, c), mul(cross(b, v), s)), mul(b, dot(b, v) * (1 - c)))


class End:
    """One end of a beam. t points into the beam; x, y are the profile's axes in space there."""
    def __init__(self, beam, which):
        self.beam, self.which = beam, which
        self.planes = []          # (point, normal): what lies behind is cut off
        self.shaped = []          # beams whose outside is taken away from this end
        self.joint = "free"       # free | square | mitre | butt | through | tee
        self.x = self.y = None

    @property
    def p(self): return self.beam.p[self.which]

    @property
    def t(self): return self.beam.t[self.which]

    def far(self, n):
        """how far the profile reaches from the beam's line in direction n"""
        a, b = dot(self.x, n), dot(self.y, n)
        return max(q[0] * a + q[1] * b for q in self.beam.section)


class Beam:
    """p: both end points, t: the direction into the beam at each, up: the sketch normal when it comes from a sketch,
    curve: None for a straight beam, else the normal of the plane it is bent in."""
    def __init__(self, n, p, t, length, up=None, curve=None, key=0):
        self.n, self.p, self.t, self.length, self.up, self.curve, self.key = n, list(p), list(t), length, up, curve, key
        self.section = ()
        self.ends = (End(self, 0), End(self, 1))
        self.start = 0            # the end the profile is set up from: the beams of a corner follow each other

    @property
    def straight(self): return self.curve is None

    def along(self, which):
        """direction of travel at an end"""
        return self.t[which] if which == self.start else mul(self.t[which], -1.0)

    def place(self, which, up):
        """Give the profile its direction at one end, and carry it along to the other."""
        for w in (which, 1 - which):
            if w != which and not self.straight:
                n, t0, t1 = self.curve, self.along(which), self.along(w)
                up = add(mul(n, dot(up, n)), mul(cross(n, t1), dot(up, cross(n, t0))))
            e, t = self.ends[w], self.along(w)
            e.y = across(up, t) or across((0, 0, 1), t) or across((1, 0, 0), t)
            e.x = cross(e.y, t)


def _groups(ends):
    """ends that share a point: [[End, ...]]"""
    cells, out = {}, []
    for e in ends:
        k = tuple(int(math.floor(c / 1.0)) for c in e.p)
        found = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for g in cells.get((k[0] + dx, k[1] + dy, k[2] + dz), ()):
                        if norm(sub(g[0].p, e.p)) < TOL:
                            found = g
        if found is None:
            found = [e]
            out.append(found)
            cells.setdefault(k, []).append(found)
        else:
            found.append(e)
    return out


def _on_line(beam, p):
    """does p lie on a straight beam, not at its ends?"""
    d = sub(p, beam.p[0])
    s = dot(d, beam.t[0])
    return TOL < s < beam.length - TOL and norm(sub(d, mul(beam.t[0], s))) < TOL


def _level_pair(g):
    """of three or more beams in a corner, the two that are joined to each other: a straight run if there is one, else
    the two that lie flattest"""
    for i, a in enumerate(g):
        for b in g[i + 1:]:
            if dot(a.t, b.t) < -1 + 1e-6:
                return a, b
    best = sorted(g, key=lambda e: (round(abs(e.t[2]), 3), e.beam.n))[:2]
    return tuple(sorted(best, key=lambda e: e.beam.n))


def lay_out(beams, section, corner="miter", many="level", edits=(), gap=0.0, fit="auto", round_profile=False, on_curve=None):
    """Work out every end. section: points round the profile's outside, as it sits on the beams' line.
    edits: [{"p": point, "type": "miter" | "run" | "none", "d": direction of the beam that runs through}].
    on_curve(beam, p): does p lie on this bent beam, away from its ends? Returns notes for the user."""
    notes = []
    for b in beams:
        b.section = section
        for e in b.ends:
            e.planes, e.shaped, e.joint = [], [], "free"
    nodes = _groups([e for b in beams for e in b.ends])
    runs = []                     # (node, through beams, the pair joined with each other, the rest, mode)
    links = {}                    # beam -> [(own end, other end)]: the profile follows from one to the other
    for g in nodes:
        p = g[0].p
        own = {id(e.beam) for e in g}
        over = [b for b in beams if id(b) not in own and (_on_line(b, p) if b.straight else on_curve and on_curve(b, p))]
        edit = next((x for x in edits or () if norm(sub(tuple(x["p"]), p)) < 1.0), None)
        if over:
            runs.append((g, over, None, g, "tee"))
            continue
        if len(g) == 1:
            continue
        mode = (edit or {}).get("type") or corner
        runner = None
        if mode == "run":
            d = unit(tuple((edit or {}).get("d") or (0, 0, 1)))
            runner = max(g, key=lambda e: dot(e.t, d))
        elif not edit and len(g) > 2 and many == "upright":
            steep = sorted(g, key=lambda e: -round(abs(e.t[2]), 3))
            if abs(steep[0].t[2]) > abs(steep[1].t[2]) + 1e-3:
                runner = steep[0]
        if mode == "none":
            runs.append((g, [], None, g, "none"))
        elif runner is not None:
            runs.append((g, [], (runner,), [e for e in g if e is not runner], "run"))
        else:
            pair = tuple(g) if len(g) == 2 else _level_pair(g)
            runs.append((g, [], pair, [e for e in g if e not in pair], mode))
        joined = runs[-1][2] if runs[-1][2] and len(runs[-1][2]) == 2 else g if len(g) == 2 else None
        if joined:
            a, b = joined
            if a.beam is not b.beam:
                links.setdefault(a.beam, []).append((a, b))
                links.setdefault(b.beam, []).append((b, a))
    _orient(beams, nodes, links)
    for g, over, pair, rest, mode in runs:
        if mode == "none":
            for e in g:
                e.joint = "square"
            continue
        if mode == "tee":
            for e in rest:
                _end_on(e, [(b, None) for b in over], gap, fit, round_profile, notes)
            continue
        if len(pair) == 2:
            _corner(pair[0], pair[1], mode, gap)
        for e in rest:
            _end_on(e, [(x.beam, x) for x in pair], gap, fit, round_profile, notes)
        if len(pair) == 1:        # it runs on to the far side of the others
            r = pair[0]
            r.joint = "through"
            for e in rest:
                n = across(r.t, e.t)
                if n is not None:
                    r.planes.append((e.p, n, -e.far(mul(n, -1.0))))
            r.planes = _outermost(r)
    for b in beams:
        for e in b.ends:
            e.planes = [(add(p, mul(n, off)), n) for p, n, off in e.planes]
        _measure(b)
    _crossings(beams, notes)
    return notes


def _outermost(r):
    """a beam that runs through several others ends at the one that reaches furthest"""
    best = None
    for p, n, off in r.planes:
        s = off / dot(r.t, n)
        if best is None or s < best[0]:
            best = (s, (p, n, off))
    return [best[1]] if best else []


def _orient(beams, nodes, links):
    at = {id(e): g for g in nodes for e in g}
    seen = {}

    def first_up(b):
        if b.up is not None:
            return b.up
        if b.curve is not None:
            return b.curve
        if abs(b.t[0][2]) < 1 - 1e-4:
            return (0.0, 0.0, 1.0)
        for e in b.ends:                       # an upright beam turns with what it stands on
            for o in at[id(e)]:
                w = across(o.t, b.t[0]) if o.beam is not b else None
                if w is not None:
                    return w
        return (1.0, 0.0, 0.0)
    for b in beams:
        if b in seen:
            continue
        seen[b] = 0
        b.start = 0
        b.place(0, first_up(b))
        todo = [b]
        while todo:
            m = todo.pop(0)
            for mine, other in links.get(m, ()):
                o = other.beam
                if o in seen:
                    continue
                seen[o] = seen[m] + 1
                leaving = mine.which != m.start      # the next beam carries on, or comes from behind
                o.start = other.which if leaving else 1 - other.which
                o.place(other.which, turned(mine.y, m.along(mine.which), o.along(other.which)))
                todo.append(o)
    for b in beams:
        b.parity = seen[b] % 2


def _corner(a, b, mode, gap):
    c = dot(a.t, b.t)
    if c < -1 + 1e-6:                          # one carries straight on from the other
        for e in (a, b):
            e.joint = "straight"
            e.planes.append((e.p, e.t, gap / 2))
        return
    if c > 1 - 1e-6:
        raise FrameError("Two beams lie on top of each other at %s" % where(a.p))
    if mode == "miter":
        n = unit(sub(a.t, b.t))
        a.planes.append((a.p, n, gap / 2))
        b.planes.append((b.p, mul(n, -1.0), gap / 2))
        a.joint = b.joint = "mitre"
        return
    first, second = (a, b) if a.beam.parity <= b.beam.parity else (b, a)
    if a.beam.parity == b.beam.parity and a.beam.n > b.beam.n:
        first, second = b, a
    if mode == "buttAlt":
        first, second = second, first
    n = across(first.t, second.t)
    first.planes.append((first.p, n, -second.far(mul(n, -1.0))))
    first.joint = "through"
    n = across(second.t, first.t)
    second.planes.append((second.p, n, first.far(n) + gap))
    second.joint = "butt"


def _end_on(e, others, gap, fit, round_profile, notes):
    """e ends on other beams, each given with its own end there (None: somewhere along it)."""
    e.joint = "tee"
    for b, end in others:
        bent = not b.straight and end is None
        if bent or fit == "shaped" or (fit == "auto" and round_profile):
            if end is not None and across(e.t, end.t) is None:
                continue
            e.shaped.append(b)
            continue
        at = end or b.ends[0]                  # a straight beam's profile is the same all along
        n = across(e.t, at.t)
        if n is None:
            continue                           # it carries on from this one: nothing to end on
        e.planes.append((e.p, n, at.far(n) + gap))
    if not e.planes and not e.shaped:
        e.joint = "square"


def where(p):
    return "(%s)" % ", ".join("%g" % round(c, 2) for c in p)


def _measure(b):
    """tip and heel of each end: where the longest and the shortest line of the profile end, along the beam"""
    for e in b.ends:
        tip, heel = 0.0, 0.0
        if e.planes:
            lo, hi = 1e18, -1e18
            for p, n in e.planes:
                if dot(e.t, n) < 0.08:
                    raise FrameError("The corner at %s is too sharp for this profile: change how the beams meet there" % where(e.p))
            for qx, qy in b.section:
                q = add(e.p, add(mul(e.x, qx), mul(e.y, qy)))
                s = max(dot(sub(p, q), n) / dot(e.t, n) for p, n in e.planes)
                lo, hi = min(lo, s), max(hi, s)
            tip, heel = lo, hi
        e.tip, e.heel = tip, heel
        e.square = heel - tip < 1e-6 and not e.shaped
        e.angle = max([math.degrees(math.acos(min(1.0, dot(e.t, n)))) for _, n in e.planes] or [0.0])
    b.cut = b.length - b.ends[0].tip - b.ends[1].tip
    if b.cut < 0.01:
        raise FrameError("Beam %d at %s is too short: the beams it meets take all of it away" % (b.n + 1, where(b.p[0])))


def _crossings(beams, notes):
    """straight beams that cross without an end there overlap: say so"""
    lines = [b for b in beams if b.straight]
    if len(lines) > 400:
        return
    n = 0
    for i, a in enumerate(lines):
        for b in lines[i + 1:]:
            c = cross(a.t[0], b.t[0])
            cc = dot(c, c)
            if cc < 1e-9:
                continue
            w = sub(b.p[0], a.p[0])
            if abs(dot(w, c)) / math.sqrt(cc) > TOL:
                continue
            s, u = dot(cross(w, b.t[0]), c) / cc, dot(cross(w, a.t[0]), c) / cc
            n += TOL < s < a.length - TOL and TOL < u < b.length - TOL
    if n:
        notes.append("Beams cross in %d place%s without ending there, so they overlap. Split one of the lines where they cross." % (n, "" if n == 1 else "s"))


# ------------------------------------------------------------------ which beams are the same piece

def cut_signature(b, symmetry, turn):
    """The end cuts as the profile sees them, written the same way for every beam that is the same piece. turn: how the
    profile sits on the line, (cos, sin, mirrored). symmetry: profiles.SYMMETRY."""
    def local(e):
        out = []
        for _, n in e.planes:
            k = dot(e.t, n)
            x, y = dot(e.x, n) / k, dot(e.y, n) / k
            c, s, flip = turn
            x, y = c * x + s * y, -s * x + c * y
            out.append((-x if flip else x, y))
        return out
    a, c = local(b.ends[b.start]), local(b.ends[1 - b.start])
    quarter, mirror = symmetry
    if quarter == 0:                           # round: turn the first slanted end to the front
        v = next((q for q in a + c if math.hypot(*q) > 1e-6), (1.0, 0.0))
        k = math.hypot(*v)
        v2 = next((q for q in c + a if math.hypot(*q) > 1e-6), (1.0, 0.0))
        k2 = math.hypot(*v2)
        turns = [((v[0] / k, v[1] / k), False), ((-v2[0] / k2, -v2[1] / k2), True)]
    else:
        turns = [((math.cos(2 * math.pi * i / quarter), math.sin(2 * math.pi * i / quarter)), sw) for i in range(quarter) for sw in (False, True)]
    forms = []
    for (co, si), swap in turns:
        if swap and not mirror:
            continue
        one, two = (c, a) if swap else (a, c)
        rows = []
        for cuts in (one, two):
            row = []
            for x, y in cuts:
                x, y = co * x + si * y, -si * x + co * y
                if swap:                       # the beam turned end for end
                    x, y = (-x, y) if mirror == "x" else (x, -y) if mirror == "y" else (y, x)
                row.append("%.3f,%.3f" % (round(x, 3) + 0.0, round(y, 3) + 0.0))
            rows.append(" ".join(sorted(row)) or "-")
        forms.append("|".join(rows))
    return min(forms)
