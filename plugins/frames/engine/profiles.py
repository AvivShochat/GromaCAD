"""Beam profiles: the standard sizes and their outlines. No FreeCAD here.

An outline is a list of loops, the first one the outside. A loop is a list of corners (x, y, radius) going round, or
("circle", radius) around the origin. x goes right and y up, the origin is the middle of the box around the profile.
The rounded corners are real ones: with them the weight per metre comes out as in the published tables (tests/frames_test.py
compares them). Sizes are in mm.

Sources (checked 2027-01-01): square and round tube EN 10219-2, with the standard's corner radii for cold formed tube;
angles EN 10056-1; I-beams and channels EN 10365 (UPN also DIN 1026-1), mill tables; lumber PS 20 surfaced dry sizes.
Aluminium slot profiles have no standard: the outline is a typical one, and every supplier's differs a little."""
import math

# material ids are those of the simulator (engine/sim.py MATERIALS); g/cm3
DENSITY = {"STEEL": 7.85, "SS304": 8.00, "AL6061": 2.70, "WOOD": 0.60}
MATERIALS = [("STEEL", "Steel"), ("SS304", "Stainless steel"), ("AL6061", "Aluminium"), ("WOOD", "Wood")]


class ProfileError(ValueError):
    pass


def _tubes(text):
    """'20: 2 2.5; 25: 2' -> [(20, 2), (20, 2.5), (25, 2)]; '40x20: 2' -> [(40, 20, 2)]"""
    out = []
    for part in text.split(";"):
        size, walls = part.split(":")
        size = tuple(float(x) for x in size.strip().split("x"))
        out += [size + (float(t),) for t in walls.split()]
    return out


SHS = _tubes("20: 2 2.5; 25: 2 2.5 3; 30: 2 2.5 3; 40: 2 2.5 3 4; 50: 2 2.5 3 4 5; 60: 2 2.5 3 4 5 6; 70: 2.5 3 4 5 6; "
             "80: 3 4 5 6 8; 90: 3 4 5 6 8; 100: 3 4 5 6 8 10; 120: 3 4 5 6 8 10 12; 140: 4 5 6 8 10 12; 150: 4 5 6 8 10 12")
RHS = _tubes("40x20: 2 2.5 3; 50x30: 2 2.5 3 4; 60x40: 2 2.5 3 4 5 6; 80x40: 2 2.5 3 4 5 6; 90x50: 2 2.5 3 4 5 6; "
             "100x40: 2.5 3 4 5 6; 100x50: 2.5 3 4 5 6; 100x60: 2.5 3 4 5 6; 120x60: 2.5 3 4 5 6 8; 120x80: 3 4 5 6 8; "
             "140x80: 4 5 6 8; 150x100: 4 5 6 8 10; 160x80: 4 5 6 8 10; 200x100: 4 5 6 8 10")
CHS = _tubes("21.3: 2 2.5 3; 26.9: 2 2.5 3; 33.7: 2 2.5 3 4; 42.4: 2 2.5 3 4; 48.3: 2 2.5 3 4 5; 60.3: 2 2.5 3 4 5; "
             "76.1: 2 2.5 3 4 5 6; 88.9: 2 2.5 3 4 5 6; 101.6: 2 2.5 3 4 5 6; 114.3: 2.5 3 4 5 6 8; 139.7: 3 4 5 6 8 10")
# leg: root radius, toe radius, thicknesses
ANGLE = {20: (3.5, 1.75, (3,)), 25: (3.5, 1.75, (3, 4)), 30: (5, 2.5, (3, 4)), 35: (5, 2.5, (4,)), 40: (6, 3, (4, 5)),
         45: (7, 3.5, (4.5,)), 50: (7, 3.5, (4, 5, 6)), 60: (8, 4, (5, 6, 8)), 65: (9, 4.5, (7,)), 70: (9, 4.5, (6, 7)),
         75: (9, 4.5, (6, 8)), 80: (10, 5, (8, 10)), 90: (11, 5.5, (7, 8, 9, 10)), 100: (12, 6, (8, 10, 12)),
         120: (13, 6.5, (10, 12)), 150: (16, 8, (10, 12, 15))}
# name: h, b, web, flange, root radius
IBEAM = {"IPE 80": (80, 46, 3.8, 5.2, 5), "IPE 100": (100, 55, 4.1, 5.7, 7), "IPE 120": (120, 64, 4.4, 6.3, 7),
         "IPE 140": (140, 73, 4.7, 6.9, 7), "IPE 160": (160, 82, 5.0, 7.4, 9), "IPE 180": (180, 91, 5.3, 8.0, 9),
         "IPE 200": (200, 100, 5.6, 8.5, 12), "IPE 220": (220, 110, 5.9, 9.2, 12), "IPE 240": (240, 120, 6.2, 9.8, 15),
         "IPE 270": (270, 135, 6.6, 10.2, 15), "IPE 300": (300, 150, 7.1, 10.7, 15),
         "HEA 100": (96, 100, 5, 8, 12), "HEA 120": (114, 120, 5, 8, 12), "HEA 140": (133, 140, 5.5, 8.5, 12),
         "HEA 160": (152, 160, 6, 9, 15), "HEA 180": (171, 180, 6, 9.5, 15), "HEA 200": (190, 200, 6.5, 10, 18),
         "HEA 220": (210, 220, 7, 11, 18), "HEA 240": (230, 240, 7.5, 12, 21),
         "HEB 100": (100, 100, 6, 10, 12), "HEB 120": (120, 120, 6.5, 11, 12), "HEB 140": (140, 140, 7, 12, 12),
         "HEB 160": (160, 160, 8, 13, 15), "HEB 180": (180, 180, 8.5, 14, 15), "HEB 200": (200, 200, 9, 15, 18),
         "HEB 220": (220, 220, 9.5, 16, 18), "HEB 240": (240, 240, 10, 17, 21)}
CHANNEL = {"UPE 80": (80, 50, 4, 7, 10), "UPE 100": (100, 55, 4.5, 7.5, 10), "UPE 120": (120, 60, 5, 8, 12),
           "UPE 140": (140, 65, 5, 9, 12), "UPE 160": (160, 70, 5.5, 9.5, 12), "UPE 180": (180, 75, 5.5, 10.5, 12),
           "UPE 200": (200, 80, 6, 11, 13), "UPE 220": (220, 85, 6.5, 12, 13), "UPE 240": (240, 90, 7, 12.5, 15)}
# flanges get thinner outwards by 8 %; flange thickness at half the width; root radius = flange, toe radius
UPN = {"UPN 80": (80, 45, 6, 8, 8, 4), "UPN 100": (100, 50, 6, 8.5, 8.5, 4.5), "UPN 120": (120, 55, 7, 9, 9, 4.5),
       "UPN 140": (140, 60, 7, 10, 10, 5), "UPN 160": (160, 65, 7.5, 10.5, 10.5, 5.5), "UPN 180": (180, 70, 8, 11, 11, 5.5),
       "UPN 200": (200, 75, 8.5, 11.5, 11.5, 6), "UPN 220": (220, 80, 9, 12.5, 12.5, 6.5), "UPN 240": (240, 85, 9.5, 13, 13, 6.5)}
FLAT = _tubes("20: 3 5; 25: 3 5; 30: 3 5 8; 40: 5 8 10; 50: 5 6 8 10; 60: 5 6 8 10; 80: 5 8 10 12; 100: 5 8 10 12 15")
ROUND = [6, 8, 10, 12, 16, 20, 25, 30, 40, 50]
SQUARE = [8, 10, 12, 16, 20, 25, 30, 40, 50]
# module: slot opening, lip, inner width, straight part under the lip, slot depth, core hole, outside corner radius
SLOT = {20: (6.2, 1.5, 11.0, 1.9, 6.1, 5.0, 1.5), 30: (8.2, 2.0, 16.5, 3.6, 9.0, 6.8, 2.0), 40: (8.2, 3.0, 20.0, 5.2, 12.25, 6.8, 3.0)}
TSLOT = [(1, 1, 20), (2, 1, 20), (2, 2, 20), (3, 1, 20), (4, 1, 20), (1, 1, 30), (2, 1, 30), (2, 2, 30), (1, 1, 40), (2, 1, 40), (2, 2, 40)]
LUMBER = {"2x2": (38, 38), "2x4": (38, 89), "2x6": (38, 140), "2x8": (38, 184), "2x10": (38, 235), "4x4": (89, 89)}
TIMBER = [(28, 48), (38, 58), (45, 45), (45, 70), (45, 95), (45, 145), (60, 80), (70, 70), (80, 80), (95, 95), (100, 100)]


def g(x):
    return ("%.3f" % float(x)).rstrip("0").rstrip(".")


def _sizes():
    """kind -> [(size id, label, dims)]"""
    s = {}
    s["shs"] = [("%sx%sx%s" % (g(b), g(b), g(t)), dict(b=b, t=t)) for b, t in SHS]
    s["rhs"] = [("%sx%sx%s" % (g(h), g(b), g(t)), dict(h=h, b=b, t=t)) for h, b, t in RHS]
    s["chs"] = [("%sx%s" % (g(d), g(t)), dict(d=d, t=t)) for d, t in CHS]
    s["angle"] = [("%dx%dx%s" % (a, a, g(t)), dict(h=a, b=a, t=t, r=r1, r2=r2)) for a, (r1, r2, ts) in ANGLE.items() for t in ts]
    s["channel"] = [(k, dict(zip(("h", "b", "tw", "tf", "r"), v))) for k, v in CHANNEL.items()] \
        + [(k, dict(zip(("h", "b", "tw", "tf", "r", "r2"), v), slope=0.08)) for k, v in UPN.items()]
    s["ibeam"] = [(k, dict(zip(("h", "b", "tw", "tf", "r"), v))) for k, v in IBEAM.items()]
    s["tslot"] = [("%dx%d slot %d" % (m * min(nx, ny), m * max(nx, ny), 6 if m == 20 else 8), dict(m=m, nx=nx, ny=ny)) for nx, ny, m in TSLOT]
    s["flat"] = [("%sx%s" % (g(b), g(t)), dict(b=b, t=t)) for b, t in FLAT]
    s["round"] = [(g(d), dict(d=d)) for d in ROUND]
    s["square"] = [("%sx%s" % (g(b), g(b)), dict(b=b)) for b in SQUARE]
    s["timber"] = [("%sx%s" % (g(b), g(h)), dict(b=b, h=h)) for b, h in TIMBER] + [(k, dict(b=b, h=h)) for k, (b, h) in LUMBER.items()]
    return s


SIZES = _sizes()
W, H, T, D = ("b", "Width"), ("h", "Height"), ("t", "Wall thickness"), ("d", "Outside diameter")
# kind: name, standard, material, default size, fields of a size of one's own, stock bar length
KINDS = {
    "shs": ("Square tube", "EN 10219", "STEEL", "40x40x3", [W, T], 6000),
    "rhs": ("Rectangular tube", "EN 10219", "STEEL", "60x40x3", [H, W, T], 6000),
    "chs": ("Round tube", "EN 10219", "STEEL", "42.4x3", [D, T], 6000),
    "angle": ("Angle", "EN 10056", "STEEL", "40x40x4", [H, W, ("t", "Thickness"), ("r", "Inside radius")], 6000),
    "channel": ("Channel", "EN 10365", "STEEL", "UPE 100", [H, W, ("tw", "Web thickness"), ("tf", "Flange thickness"), ("r", "Inside radius")], 6000),
    "ibeam": ("I-beam", "EN 10365", "STEEL", "IPE 100", [H, W, ("tw", "Web thickness"), ("tf", "Flange thickness"), ("r", "Inside radius")], 6000),
    "tslot": ("Aluminium slot profile", "", "AL6061", "40x40 slot 8", [], 6000),
    "flat": ("Flat bar", "EN 10058", "STEEL", "40x5", [W, ("t", "Thickness")], 6000),
    "round": ("Round bar", "EN 10060", "STEEL", "20", [("d", "Diameter")], 6000),
    "square": ("Square bar", "EN 10059", "STEEL", "20x20", [W], 6000),
    "timber": ("Timber", "", "WOOD", "45x95", [W, H], 4800),
    "sketch": ("My own profile (a sketch)", "", "STEEL", "", [], 6000),
}
# what turns a profile into itself: quarter turns, half turn, and which mirror lines it has ("x": x -> -x, "y", "d": x <-> y)
SYMMETRY = {"shs": (4, "x"), "square": (4, "x"), "rhs": (2, "x"), "timber": (2, "x"), "flat": (2, "x"), "ibeam": (2, "x"), "channel": (1, "y"),
            "angle": (1, "d"), "chs": (0, "x"), "round": (0, "x"), "tslot": (2, "x"), "sketch": (1, "")}


def resolve(f):
    """The profile a feature (or a request) asks for: {kind, size, dims, name, standard}"""
    kind = f.get("kind") or "shs"
    if kind not in KINDS:
        raise ProfileError("Unknown beam profile %r" % kind)
    label, std, _, first, fields, _ = KINDS[kind]
    if kind == "sketch":
        return {"kind": kind, "size": "", "dims": {}, "name": f.get("profileName") or "Own profile", "standard": ""}
    size = f.get("size") or first
    if size == "custom":
        dims = {}
        for k, name in fields:
            try:
                dims[k] = float(f.get(k))
            except (TypeError, ValueError):
                raise ProfileError("Enter the %s" % name.lower())
            if dims[k] < 0 or (dims[k] == 0 and k != "r"):
                raise ProfileError("%s must be greater than zero" % name)
        if not dims:
            raise ProfileError("%s has no sizes of your own: draw the profile in a sketch" % label)
        order = [k for k, _ in fields if k != "r"]
        text = " x ".join(g(dims[k]) for k in order)
        if kind in ("shs", "square"):
            text = "%s x %s" % (g(dims["b"]), text)
        std = ""
    else:
        got = next((d for n, d in SIZES[kind] if n == size), None)
        if got is None:
            raise ProfileError("%s has no size %s" % (label, size))
        dims, text = dict(got), size.replace("x", " x ")
        if size in LUMBER:
            text, std = "%s (%s x %s)" % (size, g(dims["b"]), g(dims["h"])), "PS 20"
    name = text if text[:3] in ("IPE", "HEA", "HEB", "UPE", "UPN") else "%s %s" % (label, text)
    loops = outline(kind, dims)            # says what is wrong with the dimensions
    return {"kind": kind, "size": size, "dims": dims, "name": name, "standard": std, "loops": loops}


def _rect(w, h, r=0.0):
    return [(-w / 2, -h / 2, r), (w / 2, -h / 2, r), (w / 2, h / 2, r), (-w / 2, h / 2, r)]


def outline(kind, d):
    def need(ok, msg):
        if not ok:
            raise ProfileError(msg)
    if kind in ("shs", "rhs"):
        b, h, t = d["b"], d.get("h", d["b"]), d["t"]
        ko, ki = (2.0, 1.0) if t <= 6 else (2.5, 1.5) if t <= 10 else (3.0, 2.0)
        need(2 * t < min(b, h), "The wall is too thick for this tube")
        ro = min(ko * t, min(b, h) / 2 - 1e-3)
        ri = min(ki * t, min(b, h) / 2 - t - 1e-3)
        return [_rect(b, h, ro), _rect(b - 2 * t, h - 2 * t, max(ri, 0.0))]
    if kind == "chs":
        need(2 * d["t"] < d["d"], "The wall is too thick for this tube")
        return [("circle", d["d"] / 2), ("circle", d["d"] / 2 - d["t"])]
    if kind == "round":
        return [("circle", d["d"] / 2)]
    if kind == "square":
        return [_rect(d["b"], d["b"])]
    if kind == "flat":
        return [_rect(d["b"], d["t"])]
    if kind == "timber":
        return [_rect(d["b"], d["h"])]
    if kind == "angle":
        h, b, t, r = d["h"], d["b"], d["t"], d["r"]
        r2 = d.get("r2", min(r / 2, t * 0.9))
        need(t + r + r2 < min(h, b), "The thickness or radius is too large for this angle")
        need(r2 < t, "The thickness is too small for the radius")
        pts = [(0, 0, 0), (b, 0, 0), (b, t, r2), (t, t, r), (t, h, r2), (0, h, 0)]
        return [[(x - b / 2, y - h / 2, q) for x, y, q in pts]]
    if kind in ("channel", "ibeam"):
        h, b, tw, tf, r = d["h"], d["b"], d["tw"], d["tf"], d["r"]
        need(2 * tf + 2 * r < h and tw + (1 if kind == "channel" else 2) * r < b, "The thickness or radius is too large for this beam")
        if kind == "channel":
            s, r2 = d.get("slope", 0.0), d.get("r2", 0.0)
            root, toe = tf + s * (b / 2 - tw), tf - s * b / 2
            pts = [(0, 0, 0), (b, 0, 0), (b, toe, r2), (tw, root, r), (tw, h - root, r), (b, h - toe, r2), (b, h, 0), (0, h, 0)]
            return [[(x - b / 2, y - h / 2, q) for x, y, q in pts]]
        x, w, y, i = b / 2, tw / 2, h / 2, h / 2 - tf
        return [[(-x, -y, 0), (x, -y, 0), (x, -i, 0), (w, -i, r), (w, i, r), (x, i, 0), (x, y, 0), (-x, y, 0), (-x, i, 0), (-w, i, r),
                 (-w, -i, r), (-x, -i, 0)]]
    if kind == "tslot":
        return _slots(d["m"], d["nx"], d["ny"])
    raise ProfileError("Unknown beam profile %r" % kind)


def _slots(m, nx, ny):
    op, lip, inner, drop, depth, hole, rad = SLOT[m]
    floor = inner - 2 * (depth - lip - drop)          # the slot's sides run in at 45 degrees
    half = [(op / 2, 0), (op / 2, lip), (inner / 2, lip), (inner / 2, lip + drop), (floor / 2, depth)]
    notch = [(-u, v) for u, v in half] + half[::-1]
    bw, bh = m * nx, m * ny
    loop = []
    for (ox, oy), (ux, uy), n in (((-bw / 2, -bh / 2), (1, 0), nx), ((bw / 2, -bh / 2), (0, 1), ny),
                                  ((bw / 2, bh / 2), (-1, 0), nx), ((-bw / 2, bh / 2), (0, -1), ny)):
        loop.append((ox, oy, rad))
        for k in range(n):
            c = (k + 0.5) * m
            loop += [(ox + ux * (c + u) - uy * v, oy + uy * (c + u) + ux * v, 0.0) for u, v in notch]
    loops = [loop]
    for i in range(nx):
        for j in range(ny):
            loops.append(("circle", hole / 2, ((i + 0.5) * m - bw / 2, (j + 0.5) * m - bh / 2)))
    if m == 40:             # the large module is hollow in its corners
        loops += [("circle", 3.2, (sx * (bw / 2 - 5), sy * (bh / 2 - 5))) for sx in (-1, 1) for sy in (-1, 1)]
    # the chambers between the modules, as far from the slots as the slots are from each other
    e = (m - inner) / 2 - min(lip, 2.5)
    y0, y1, y2 = floor / 2, floor / 2 + depth - e, m / 2 - lip

    def void(low, high):       # low, high: does it reach the outside wall there, or the middle of four modules
        right = ([(e, -y2)] if low else []) + [(e, -y1), (depth, -y0), (depth, y0), (e, y1)] + ([(e, y2)] if high else [])
        return right + [(-x, y) for x, y in right[::-1]]
    for i in range(1, nx):
        for j in range(ny):
            loops.append([(x + i * m - bw / 2, y + (j + 0.5) * m - bh / 2, 0.0) for x, y in void(j == 0, j == ny - 1)])
    for i in range(nx):
        for j in range(1, ny):
            loops.append([(-y + (i + 0.5) * m - bw / 2, x + j * m - bh / 2, 0.0) for x, y in void(i == nx - 1, i == 0)])
    return loops


# ------------------------------------------------------------------ outlines as lines and arcs

def segments(loop):
    """[("line", p, q) or ("arc", p, middle, q, centre, radius, +1 | -1)] round a loop of corners"""
    n, out, cut = len(loop), [], []
    for i, (x, y, r) in enumerate(loop):
        (ax, ay, _), (bx, by, _) = loop[i - 1], loop[(i + 1) % n]
        u, v = (ax - x, ay - y), (bx - x, by - y)
        lu, lv = math.hypot(*u), math.hypot(*v)
        u, v = (u[0] / lu, u[1] / lu), (v[0] / lv, v[1] / lv)
        if r <= 1e-9:
            cut.append(((x, y), (x, y), None))
            continue
        ang = math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))
        d = r / math.tan(ang / 2)
        if d > min(lu, lv) + 1e-6:
            raise ProfileError("The corner radius is too large for this profile")
        k = math.hypot(u[0] + v[0], u[1] + v[1])
        w = ((u[0] + v[0]) / k, (u[1] + v[1]) / k)
        far = r / math.sin(ang / 2)
        c = (x + w[0] * far, y + w[1] * far)
        p, q = (x + u[0] * d, y + u[1] * d), (x + v[0] * d, y + v[1] * d)
        turn = 1 if u[0] * v[1] - u[1] * v[0] < 0 else -1
        cut.append((p, q, ("arc", p, (c[0] - w[0] * r, c[1] - w[1] * r), q, c, r, turn)))
    for i, (p, q, arc) in enumerate(cut):
        if arc:
            out.append(arc)
        nxt = cut[(i + 1) % n][0]
        if math.hypot(nxt[0] - q[0], nxt[1] - q[1]) > 1e-7:
            out.append(("line", q, nxt))
    return out


def circle_of(loop):
    """(radius, (x, y)) of a round loop, else None"""
    return (loop[1], loop[2] if len(loop) > 2 else (0.0, 0.0)) if loop and loop[0] == "circle" else None


def points(loop, step=3.0):
    """Points round a loop, arcs every `step` degrees"""
    c = circle_of(loop)
    if c:
        n = int(round(360 / step))
        return [(c[1][0] + c[0] * math.cos(2 * math.pi * i / n), c[1][1] + c[0] * math.sin(2 * math.pi * i / n)) for i in range(n)]
    out = []
    for s in segments(loop):
        out.append(s[1])
        if s[0] == "arc":
            (cx, cy), r, turn = s[4], s[5], s[6]
            a0, a1 = math.atan2(s[1][1] - cy, s[1][0] - cx), math.atan2(s[3][1] - cy, s[3][0] - cx)
            da = (a1 - a0) % (2 * math.pi) if turn > 0 else -((a0 - a1) % (2 * math.pi))
            n = max(1, int(math.ceil(abs(math.degrees(da)) / step)))
            out += [(cx + r * math.cos(a0 + da * i / n), cy + r * math.sin(a0 + da * i / n)) for i in range(1, n)]
    return out


def _loop_area(loop):
    c = circle_of(loop)
    if c:
        return math.pi * c[0] ** 2
    a = 0.0
    for s in segments(loop):
        p, q = s[1], s[2] if s[0] == "line" else s[3]
        a += (p[0] * q[1] - q[0] * p[1]) / 2
        if s[0] == "arc":
            chord = math.hypot(q[0] - p[0], q[1] - p[1])
            th = 2 * math.asin(min(1.0, chord / 2 / s[5]))
            a += s[6] * s[5] ** 2 * (th - math.sin(th)) / 2
    return abs(a)


def area(loops):
    """mm2"""
    return _loop_area(loops[0]) - sum(_loop_area(x) for x in loops[1:])


def box(loops):
    pts = points(loops[0], 1.0)
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def svg_path(loops):
    """the outline as an SVG path, y down"""
    out = []
    for loop in loops:
        c = circle_of(loop)
        if c:
            r, (x, y) = c
            out.append("M%s %sa%s %s 0 1 0 %s 0a%s %s 0 1 0 %s 0z" % (g(x - r), g(-y), g(r), g(r), g(2 * r), g(r), g(r), g(-2 * r)))
            continue
        segs = segments(loop)
        d = "M%s %s" % (g(segs[0][1][0]), g(-segs[0][1][1]))
        for s in segs:
            d += "L%s %s" % (g(s[2][0]), g(-s[2][1])) if s[0] == "line" else \
                "A%s %s 0 0 %d %s %s" % (g(s[5]), g(s[5]), 0 if s[6] > 0 else 1, g(s[3][0]), g(-s[3][1]))
        out.append(d + "z")
    return "".join(out)


def catalog():
    return [{"kind": k, "label": v[0], "standard": v[1], "material": v[2], "first": v[3], "fields": [list(x) for x in v[4]], "stock": v[5],
             "sizes": [{"id": n, "label": ("%s (%s x %s)" % (n, g(d["b"]), g(d["h"])) if n in LUMBER else n.replace("x", " x ")),
                        "dims": {a: d[a] for a, _ in v[4] if a in d}} for n, d in SIZES.get(k, [])]} for k, v in KINDS.items()]
