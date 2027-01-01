"""Standard parts for Library tabs: screws, nuts, washers, inserts, standoffs, bearings, pins and simple
electronics, built from ISO tables. A part is made by a 'standard' feature: {"type": "standard",
"kind": "socket_screw", "size": "M3", "length": 10, ...}. Threads are not modelled (nominal diameter).

Conventions: Z is the axis. Screws and bolts: the underside of the head sits on z = 0, the head is above,
the shank goes down to z = -length (countersunk: the top of the head is at z = 0, length is overall).
Nuts, washers, inserts, standoffs and bearings stand on z = 0."""
import math

try:
    import FreeCAD as App
    import Part
    V = App.Vector
except ImportError:      # the mock engine only needs the catalogue
    App = Part = V = None
STEEL, BLACK, BRASS, NYLON, GREEN, GOLD, WHITE = 0x9aa0a6, 0x2a2a2a, 0xc9a640, 0xe8e4d8, 0x1f6f3a, 0xd3af38, 0xf2f2f2

M = ["M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12"]
D = {"M2": 2, "M2.5": 2.5, "M3": 3, "M4": 4, "M5": 5, "M6": 6, "M8": 8, "M10": 10, "M12": 12}
row = lambda *vals: dict(zip(M, vals))
SOCKET = {"dk": row(3.8, 4.5, 5.5, 7, 8.5, 10, 13, 16, 18), "s": row(1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)}          # ISO 4762
BUTTON = {"dk": row(3.5, 4.7, 5.7, 7.6, 9.5, 10.5, 14, 17.5, 21), "k": row(1.3, 1.5, 1.65, 2.2, 2.75, 3.3, 4.4, 5.5, 6.6),
          "s": row(1.3, 1.5, 2, 2.5, 3, 4, 5, 6, 8)}                                                                # ISO 7380
CSK = {"dk": row(4.4, 5.5, 6.72, 8.96, 11.2, 13.44, 17.92, 22.4, 26.88), "s": row(1.3, 1.5, 2, 2.5, 3, 4, 5, 6, 8)}  # ISO 10642
HEX = {"s": row(4, 5, 5.5, 7, 8, 10, 13, 16, 18), "k": row(1.4, 1.7, 2, 2.8, 3.5, 4, 5.3, 6.4, 7.5),
       "m": row(1.6, 2, 2.4, 3.2, 4.7, 5.2, 6.8, 8.4, 10.8), "h_nylock": row(3, 3.5, 4, 5, 5, 6, 8, 10, 12)}        # ISO 4017 / 4032 / 10511
WASHER = {"d1": row(2.2, 2.7, 3.2, 4.3, 5.3, 6.4, 8.4, 10.5, 13), "d2": row(5, 6, 7, 9, 10, 12, 16, 20, 24),
          "h": row(0.3, 0.5, 0.5, 0.8, 1, 1.6, 1.6, 2, 2.5)}                                                        # ISO 7089
INSERT_SIZES = ["M2", "M2.5", "M3", "M4", "M5", "M6"]
INSERT = {"od": dict(zip(INSERT_SIZES, (3.6, 4, 4.6, 6.3, 7, 8))), "l": dict(zip(INSERT_SIZES, (4, 4, 5.7, 8.1, 9.5, 12.7)))}
STANDOFF_SIZES = ["M2", "M2.5", "M3", "M4", "M5", "M6"]
BEARINGS = {"MR105 (5×10×4)": (5, 10, 4), "623 (3×10×4)": (3, 10, 4), "625 (5×16×5)": (5, 16, 5), "608 (8×22×7)": (8, 22, 7),
            "688 (8×16×5)": (8, 16, 5), "6800 (10×19×5)": (10, 19, 5), "6900 (10×22×6)": (10, 22, 6), "6000 (10×26×8)": (10, 26, 8),
            "6001 (12×28×8)": (12, 28, 8), "6200 (10×30×9)": (10, 30, 9), "6201 (12×32×10)": (12, 32, 10),
            "6202 (15×35×11)": (15, 35, 11), "6203 (17×40×12)": (17, 40, 12)}


def P(key, label, kind="number", default=None, options=None, unit="mm", min=None):
    d = {"key": key, "label": label, "type": kind, "default": default}
    if options:
        d["options"] = options
    if kind == "number":
        d["unit"] = unit
        if min is not None:
            d["min"] = min
    return d


# material: what it is usually made of (an id of the simulator or of the parts list), for the mass in a parts list
CATALOG = [
    {"kind": "socket_screw", "label": "Socket head cap screw", "category": "Screws", "standard": "ISO 4762", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M), P("length", "Length", default=10, min=1)]},
    {"kind": "button_screw", "label": "Button head screw", "category": "Screws", "standard": "ISO 7380", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M), P("length", "Length", default=10, min=1)]},
    {"kind": "countersunk_screw", "label": "Countersunk screw", "category": "Screws", "standard": "ISO 10642", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M), P("length", "Length (overall)", default=10, min=2)]},
    {"kind": "hex_bolt", "label": "Hex bolt", "category": "Screws", "standard": "ISO 4017", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M5", M), P("length", "Length", default=20, min=2)]},
    {"kind": "hex_nut", "label": "Hex nut", "category": "Nuts", "standard": "ISO 4032", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M)]},
    {"kind": "nylock_nut", "label": "Nylon lock nut", "category": "Nuts", "standard": "ISO 10511", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M)]},
    {"kind": "washer", "label": "Flat washer", "category": "Washers", "standard": "ISO 7089", "material": "STEEL",
     "params": [P("size", "Size", "choice", "M3", M)]},
    {"kind": "heat_insert", "label": "Heat-set insert", "category": "Inserts", "standard": "", "material": "BRASS",
     "params": [P("size", "Size", "choice", "M3", INSERT_SIZES), P("length", "Length", default=5.7, min=1)]},
    {"kind": "standoff", "label": "Hex standoff", "category": "Standoffs", "standard": "", "material": "BRASS",
     "params": [P("size", "Size", "choice", "M3", STANDOFF_SIZES), P("length", "Length", default=10, min=1),
                P("style", "Ends", "choice", "Female-Female", ["Female-Female", "Male-Female", "Male-Male"])]},
    {"kind": "bearing", "label": "Ball bearing", "category": "Bearings", "standard": "ISO 15", "material": "STEEL",
     "params": [P("size", "Type", "choice", "608 (8×22×7)", list(BEARINGS))]},
    {"kind": "dowel_pin", "label": "Dowel pin", "category": "Pins", "standard": "ISO 8734", "material": "STEEL",
     "params": [P("diameter", "Diameter", "choice", "3", ["2", "3", "4", "5", "6", "8", "10"]), P("length", "Length", default=12, min=2)]},
    {"kind": "pin_header", "label": "Pin header (2.54 mm)", "category": "Electronics", "standard": "",
     "params": [P("pins", "Pins per row", default=8, unit="", min=1), P("rows", "Rows", "choice", "1", ["1", "2"]),
                P("gender", "Type", "choice", "Male", ["Male", "Female"])]},
    {"kind": "pcb", "label": "Circuit board", "category": "Electronics", "standard": "", "material": "FR4",
     "params": [P("width", "Width", default=50, min=2), P("depth", "Depth", default=30, min=2), P("thickness", "Thickness", default=1.6, min=0.2),
                P("hole", "Corner holes", "choice", "M3", ["None", "M2", "M2.5", "M3"]), P("inset", "Hole inset", default=3.5, min=0.5)]},
    {"kind": "led", "label": "LED (through-hole)", "category": "Electronics", "standard": "",
     "params": [P("diameter", "Diameter", "choice", "5", ["3", "5"]), P("color", "Colour", "choice", "Red", ["Red", "Green", "Blue", "Yellow", "White"])]},
    {"kind": "box_component", "label": "Box component", "category": "Electronics", "standard": "",
     "params": [P("width", "Width", default=20, min=0.1), P("depth", "Depth", default=10, min=0.1), P("height", "Height", default=5, min=0.1)]},
]
BY_KIND = {c["kind"]: c for c in CATALOG}


def catalog():
    return CATALOG


# ---------------------------------------------------------------- helpers
def cyl(r, h, z=0.0):
    return Part.makeCylinder(r, h, V(0, 0, z))


def hexagon(s, h, z=0.0):
    """hexagonal prism, s across flats, flats parallel to X"""
    r = s / math.sqrt(3)
    pts = [V(r * math.cos(math.radians(60 * i)), r * math.sin(math.radians(60 * i)), z) for i in range(6)]
    return Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(V(0, 0, h))


def tube(ro, ri, h, z=0.0):
    return cyl(ro, h, z).cut(cyl(ri, h + 2, z - 1))


def coloured(pieces):
    """[(shape, colour)] -> (shape, colour per face). One piece keeps its own shape."""
    if len(pieces) == 1:
        sh, c = pieces[0]
        return sh, [c] * len(sh.Faces)
    comp = Part.makeCompound([s for s, _ in pieces])
    cols = []
    for s, c in pieces:
        cols += [c] * len(s.Faces)
    return comp, cols


def num(f, key, default):
    try:
        return float(f.get(key, default))
    except (TypeError, ValueError):
        raise ValueError("%s must be a number" % key)


def choice(f, key, default, options):
    v = str(f.get(key, default))
    if v not in options:
        raise ValueError("%s %r is not one of %s" % (key, v, ", ".join(options)))
    return v


# ---------------------------------------------------------------- builders
def build(f):
    """-> (shape, face colours, part name)"""
    kind = f.get("kind")
    spec = BY_KIND.get(kind)
    if not spec:
        raise ValueError("Unknown standard part %r" % kind)
    g = globals()["_" + kind]
    shape, cols = g(f)
    name = part_name(f, spec)
    return shape, cols, name


def part_name(f, spec):
    k = spec["kind"]
    sz = f.get("size", "")
    L = f.get("length")
    fmt = lambda x: ("%g" % float(x))
    if k in ("socket_screw", "button_screw", "countersunk_screw", "hex_bolt"):
        return "%s×%s %s" % (sz, fmt(L), spec["label"].lower())
    if k in ("hex_nut", "nylock_nut", "washer"):
        return "%s %s" % (sz, spec["label"].lower())
    if k == "heat_insert":
        return "%s×%s heat-set insert" % (sz, fmt(L))
    if k == "standoff":
        return "%s×%s standoff %s" % (sz, fmt(L), f.get("style", "Female-Female"))
    if k == "bearing":
        return "Bearing " + str(sz).split(" ")[0]
    if k == "dowel_pin":
        return "Dowel pin %s×%s" % (f.get("diameter"), fmt(L))
    if k == "pin_header":
        return "%s header %dx%s" % (f.get("gender", "Male"), int(num(f, "pins", 8)), f.get("rows", "1"))
    if k == "pcb":
        return "PCB %s×%s" % (fmt(f.get("width", 50)), fmt(f.get("depth", 30)))
    if k == "led":
        return "LED %s mm %s" % (f.get("diameter", "5"), str(f.get("color", "Red")).lower())
    return spec["label"]


def socket(top, s, depth):
    return hexagon(s, depth + 1, top - depth)


def _socket_screw(f):
    sz = choice(f, "size", "M3", M)
    d, L = D[sz], num(f, "length", 10)
    dk, s = SOCKET["dk"][sz], SOCKET["s"][sz]
    head = cyl(dk / 2, d).cut(socket(d, s, 0.6 * d))
    body = head.fuse(cyl(d / 2, L, -L)).removeSplitter()
    return coloured([(body, BLACK)])


def _button_screw(f):
    sz = choice(f, "size", "M3", M)
    d, L = D[sz], num(f, "length", 10)
    a, k, s = BUTTON["dk"][sz] / 2, BUTTON["k"][sz], BUTTON["s"][sz]
    R = (a * a + k * k) / (2 * k)
    dome = Part.makeSphere(R, V(0, 0, k - R)).common(cyl(a, k))
    head = dome.cut(socket(k, s, 0.55 * k))
    body = head.fuse(cyl(d / 2, L, -L)).removeSplitter()
    return coloured([(body, BLACK)])


def _countersunk_screw(f):
    sz = choice(f, "size", "M3", M)
    d, L = D[sz], num(f, "length", 10)
    dk, s = CSK["dk"][sz], CSK["s"][sz]
    hc = (dk - d) / 2          # 90° head
    if L <= hc:
        raise ValueError("Length must be more than the head height (%.2f mm)" % hc)
    head = Part.makeCone(d / 2, dk / 2, hc, V(0, 0, -hc)).cut(socket(0, s, 0.5 * hc + 0.3 * d))
    body = head.fuse(cyl(d / 2, L - hc, -L)).removeSplitter()
    return coloured([(body, BLACK)])


def _hex_bolt(f):
    sz = choice(f, "size", "M5", M)
    d, L = D[sz], num(f, "length", 20)
    body = hexagon(HEX["s"][sz], HEX["k"][sz]).fuse(cyl(d / 2, L, -L)).removeSplitter()
    return coloured([(body, STEEL)])


def _hex_nut(f):
    sz = choice(f, "size", "M3", M)
    nut = hexagon(HEX["s"][sz], HEX["m"][sz]).cut(cyl(D[sz] / 2, 50, -25))
    return coloured([(nut, STEEL)])


def _nylock_nut(f):
    sz = choice(f, "size", "M3", M)
    d, s, h = D[sz], HEX["s"][sz], HEX["h_nylock"][sz]
    hx = 0.75 * h
    nut = hexagon(s, hx).fuse(cyl(0.45 * s, h - hx, hx)).removeSplitter().cut(cyl(d / 2, 50, -25))
    return coloured([(nut, STEEL)])


def _washer(f):
    sz = choice(f, "size", "M3", M)
    return coloured([(tube(WASHER["d2"][sz] / 2, WASHER["d1"][sz] / 2, WASHER["h"][sz]), STEEL)])


def _heat_insert(f):
    sz = choice(f, "size", "M3", INSERT_SIZES)
    L = num(f, "length", INSERT["l"][sz])
    od = INSERT["od"][sz]
    body = tube(od / 2, D[sz] / 2, L)
    # two knurl bands drawn as shallow grooves
    for z in (0.3 * L, 0.65 * L):
        body = body.cut(tube(od / 2 + 1, od / 2 - 0.15, 0.08 * L + 0.2, z))
    return coloured([(body, BRASS)])


def _standoff(f):
    sz = choice(f, "size", "M3", STANDOFF_SIZES)
    L = num(f, "length", 10)
    style = choice(f, "style", "Female-Female", ["Female-Female", "Male-Female", "Male-Male"])
    d = D[sz]
    body = hexagon(HEX["s"][sz], L)
    if style == "Male-Male":
        body = body.fuse(cyl(d / 2, 1.5 * d + 2, L)).fuse(cyl(d / 2, 1.5 * d + 2, -(1.5 * d + 2))).removeSplitter()
    elif style == "Male-Female":
        body = body.cut(cyl(d / 2, min(L, 2 * d + 2) + 1, L - min(L, 2 * d + 2)))
        body = body.fuse(cyl(d / 2, 1.5 * d + 2, -(1.5 * d + 2))).removeSplitter()
    else:
        body = body.cut(cyl(d / 2, L + 2, -1))
    return coloured([(body, BRASS)])


def _bearing(f):
    sz = choice(f, "size", "608 (8×22×7)", list(BEARINGS))
    di, do, w = BEARINGS[sz]
    t = (do - di) / 2
    body = tube(do / 2, di / 2, w)
    seal = tube(do / 2 - 0.25 * t, di / 2 + 0.25 * t, w + 2, -1)
    rec = 0.25
    body = body.cut(seal.common(cyl(do, rec, w - rec))).cut(seal.common(cyl(do, rec, 0)))
    return coloured([(body, STEEL)])


def _dowel_pin(f):
    d = float(choice(f, "diameter", "3", ["2", "3", "4", "5", "6", "8", "10"]))
    L = num(f, "length", 12)
    c = min(0.15 * d, L / 4)
    body = Part.makeCone(d / 2 - c, d / 2, c, V(0, 0, 0)).fuse(cyl(d / 2, L - 2 * c, c)).fuse(
        Part.makeCone(d / 2, d / 2 - c, c, V(0, 0, L - c))).removeSplitter()
    return coloured([(body, STEEL)])


def _pin_header(f):
    n = int(round(num(f, "pins", 8)))
    rows = int(choice(f, "rows", "1", ["1", "2"]))
    gender = choice(f, "gender", "Male", ["Male", "Female"])
    if n < 1 or n > 80:
        raise ValueError("Pins per row must be 1 to 80")
    p = 2.54
    W, Dp = n * p, rows * p
    x0, y0 = -W / 2, -Dp / 2
    pins = []
    if gender == "Male":
        base = Part.makeBox(W, Dp, 2.5, V(x0, y0, 0))
        for i in range(n):
            for j in range(rows):
                cx, cy = x0 + (i + 0.5) * p, y0 + (j + 0.5) * p
                pins.append(Part.makeBox(0.64, 0.64, 11.5, V(cx - 0.32, cy - 0.32, -3)))
    else:
        base = Part.makeBox(W, Dp, 8.5, V(x0, y0, 0))
        for i in range(n):
            for j in range(rows):
                cx, cy = x0 + (i + 0.5) * p, y0 + (j + 0.5) * p
                base = base.cut(Part.makeBox(1, 1, 8, V(cx - 0.5, cy - 0.5, 1)))
                pins.append(Part.makeBox(0.64, 0.64, 3.5, V(cx - 0.32, cy - 0.32, -3)))
    return coloured([(base, BLACK)] + [(x, GOLD) for x in pins])


def _pcb(f):
    w, dp, t = num(f, "width", 50), num(f, "depth", 30), num(f, "thickness", 1.6)
    hole = choice(f, "hole", "M3", ["None", "M2", "M2.5", "M3"])
    inset = num(f, "inset", 3.5)
    board = Part.makeBox(w, dp, t, V(-w / 2, -dp / 2, 0))
    if hole != "None":
        r = {"M2": 1.1, "M2.5": 1.35, "M3": 1.6}[hole]
        if 2 * inset >= min(w, dp):
            raise ValueError("Hole inset is too big for this board")
        for sx in (-1, 1):
            for sy in (-1, 1):
                board = board.cut(cyl(r, t + 2, -1).translated(V(sx * (w / 2 - inset), sy * (dp / 2 - inset), 0)))
    return coloured([(board, GREEN)])


def _led(f):
    d = float(choice(f, "diameter", "5", ["3", "5"]))
    col = {"Red": 0xd8312b, "Green": 0x2fbf4a, "Blue": 0x2f6fd8, "Yellow": 0xf2c230, "White": WHITE}[
        choice(f, "color", "Red", ["Red", "Green", "Blue", "Yellow", "White"])]
    r = d / 2
    h = 8.6 if d == 5 else 5.3
    rim = cyl(r + 0.4, 1)
    body = cyl(r, h - r, 1).fuse(Part.makeSphere(r, V(0, 0, h - r + 1)).common(cyl(r, r, h - r + 1))).removeSplitter()
    legs = [Part.makeBox(0.5, 0.5, 25, V(x - 0.25, -0.25, -25)) for x in (-1.27, 1.27)]
    return coloured([(rim, col), (body, col)] + [(x, STEEL) for x in legs])


def _box_component(f):
    w, dp, h = num(f, "width", 20), num(f, "depth", 10), num(f, "height", 5)
    return coloured([(Part.makeBox(w, dp, h, V(-w / 2, -dp / 2, 0)), BLACK)])
