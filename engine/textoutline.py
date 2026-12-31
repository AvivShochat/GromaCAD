"""Outlines of sketch text, read straight from TrueType fonts (no FreeCAD and no font library needed).

    fonts()                 -> [{"id", "family", "style", "bundled"}]   fonts that sketch text can use
    outline(text, font_id)  -> {"w", "h", "c": [contour, ...], "font", "missing"?}

A contour is a closed loop of nodes in integer font units, y up, baseline at 0: [x, y] is a straight line to that
point, [cx, cy, x, y] a quadratic curve to (x, y) with control point (cx, cy). The first node is the start point and
the loop closes back to it. w is the width of the text, h the height of its capital letters: a sketch text's box is
w x h, so its height dimension is the height of a capital letter.

The outline is stored in the sketch, so a document looks the same on a computer that does not have the font.
Fonts: the ones in engine/fonts come with GromaCAD (one sans serif with Latin and Hebrew, regular and bold, and one
stencil), the rest are the computer's own TrueType fonts. Fonts with PostScript (CFF) outlines are left out.
"""
import os
import struct
import sys
import threading
import unicodedata

from usererror import UserError

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLED = os.path.join(HERE, "fonts")
DEFAULT = "Heebo|Regular"
MAX_CHARS = 200


def system_dirs():
    home = os.path.expanduser("~")
    if os.name == "nt":
        return [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    if sys.platform == "darwin":
        return ["/System/Library/Fonts", "/Library/Fonts", os.path.join(home, "Library", "Fonts")]
    return ["/usr/share/fonts", "/usr/local/share/fonts", os.path.join(home, ".fonts"), os.path.join(home, ".local", "share", "fonts")]


class Font:
    """The few tables of a TrueType file that outlines need."""

    def __init__(self, data, offset=0):
        self.d = data
        n = self.u16(offset + 4)
        self.tables = {}
        for i in range(n):
            o = offset + 12 + 16 * i
            self.tables[data[o:o + 4].decode("latin-1")] = struct.unpack_from(">II", data, o + 8)
        if not {"glyf", "loca", "cmap", "head", "hhea", "hmtx", "maxp"} <= set(self.tables):
            raise ValueError("no TrueType outlines")
        head = self.t("head")
        self.upm = self.u16(head + 18)
        self.long_loca = self.i16(head + 50) != 0
        self.n_glyphs = self.u16(self.t("maxp") + 4)
        self.n_hm = self.u16(self.t("hhea") + 34)
        self.cmap = None
        self._pairs = None

    def u16(self, o):
        return struct.unpack_from(">H", self.d, o)[0]

    def i16(self, o):
        return struct.unpack_from(">h", self.d, o)[0]

    def u32(self, o):
        return struct.unpack_from(">I", self.d, o)[0]

    def t(self, name):
        return self.tables[name][0]

    # -- names
    def names(self):
        """(family, style), preferring the typographic names over the four-style ones."""
        if "name" not in self.tables:
            return None
        o = self.t("name")
        n, so = self.u16(o + 2), o + self.u16(o + 4)
        got = {}
        for i in range(n):
            pid, eid, lang, nid, ln, off = struct.unpack_from(">6H", self.d, o + 6 + 12 * i)
            if nid not in (1, 2, 16, 17):
                continue
            raw = self.d[so + off:so + off + ln]
            s = raw.decode("utf-16-be" if pid in (0, 3) else "mac-roman", "replace").strip("\0 ")
            rank = 0 if pid == 3 and lang == 0x409 else 1 if pid in (0, 3) else 2
            if s and (nid not in got or rank < got[nid][0]):
                got[nid] = (rank, s)
        g = lambda k: got[k][1] if k in got else None
        fam = g(16) or g(1)
        return (fam, g(17) or g(2) or "Regular") if fam else None

    # -- characters
    def glyph(self, ch):
        if self.cmap is None:
            self.cmap = self._read_cmap()
        return self.cmap.get(ord(ch), 0)

    def _read_cmap(self):
        o = self.t("cmap")
        best = None
        for i in range(self.u16(o + 2)):
            pid, eid, off = struct.unpack_from(">HHI", self.d, o + 4 + 8 * i)
            fmt = self.u16(o + off)
            rank = {(3, 10): 5, (0, 4): 4, (0, 6): 4, (3, 1): 3, (0, 3): 3, (3, 0): 1}.get((pid, eid), 2 if pid == 0 else 0)
            if fmt in (4, 12) and rank and (best is None or rank > best[0]):
                best = (rank, fmt, o + off, (pid, eid) == (3, 0))
        out = {}
        if not best:
            return out
        _, fmt, s, symbol = best
        if fmt == 12:
            for i in range(self.u32(s + 12)):
                a, b, g = struct.unpack_from(">III", self.d, s + 16 + 12 * i)
                for c in range(a, min(b, a + 70000) + 1):
                    out[c] = g + c - a
            return out
        seg = self.u16(s + 6) // 2
        ends, starts = s + 14, s + 16 + 2 * seg
        deltas, ros = starts + 2 * seg, starts + 4 * seg
        for i in range(seg):
            e, a, dl, ro = self.u16(ends + 2 * i), self.u16(starts + 2 * i), self.u16(deltas + 2 * i), self.u16(ros + 2 * i)
            for c in range(a, e + 1):
                if c == 0xFFFF:
                    continue
                if ro:
                    p = ros + 2 * i + ro + 2 * (c - a)
                    g = self.u16(p) if p + 2 <= len(self.d) else 0
                    g = (g + dl) & 0xFFFF if g else 0
                else:
                    g = (c + dl) & 0xFFFF
                if g:
                    out[c] = g
                    if symbol and 0xF000 <= c <= 0xF0FF:
                        out.setdefault(c - 0xF000, g)
        return out

    def advance(self, g):
        return self.u16(self.t("hmtx") + 4 * min(g, self.n_hm - 1))

    # -- kerning (GPOS pair adjustment, else the old kern table)
    def kern(self, a, b):
        if self._pairs is None:
            try:
                self._pairs = self._gpos_pairs() or self._kern_table()
            except (struct.error, IndexError):
                self._pairs = []
        for sub in self._pairs:
            v = sub(a, b)
            if v is not None:
                return v
        return 0

    def _kern_table(self):
        if "kern" not in self.tables:
            return []
        o = self.t("kern")
        if self.u16(o) != 0:
            return []
        out, p = [], o + 4
        for _ in range(self.u16(o + 2)):
            ln, cov = self.u16(p + 2), self.u16(p + 4)
            if cov >> 8 == 0 and cov & 1:
                tab = {}
                for i in range(self.u16(p + 6)):
                    l, r, v = struct.unpack_from(">HHh", self.d, p + 14 + 6 * i)
                    tab[(l, r)] = v
                out.append(lambda a, b, tab=tab: tab.get((a, b)))
            p += ln
        return out

    def _coverage(self, o):
        if self.u16(o) == 1:
            return {self.u16(o + 4 + 2 * i): i for i in range(self.u16(o + 2))}
        out = {}
        for i in range(self.u16(o + 2)):
            a, b, k = struct.unpack_from(">HHH", self.d, o + 4 + 6 * i)
            for g in range(a, b + 1):
                out[g] = k + g - a
        return out

    def _classes(self, o):
        out = {}
        if self.u16(o) == 1:
            first = self.u16(o + 2)
            for i in range(self.u16(o + 4)):
                out[first + i] = self.u16(o + 6 + 2 * i)
        else:
            for i in range(self.u16(o + 2)):
                a, b, k = struct.unpack_from(">HHH", self.d, o + 4 + 6 * i)
                for g in range(a, b + 1):
                    out[g] = k
        return out

    def _gpos_pairs(self):
        if "GPOS" not in self.tables:
            return []
        G = self.t("GPOS")
        feats, looks = G + self.u16(G + 6), G + self.u16(G + 8)
        wanted = []
        for i in range(self.u16(feats)):
            o = feats + 2 + 6 * i
            if self.d[o:o + 4] == b"kern":
                f = feats + self.u16(o + 4)
                wanted += [self.u16(f + 4 + 2 * k) for k in range(self.u16(f + 2))]
        out = []
        for li in dict.fromkeys(wanted):
            lk = looks + self.u16(looks + 2 + 2 * li)
            kind = self.u16(lk)
            for i in range(self.u16(lk + 4)):
                st = lk + self.u16(lk + 6 + 2 * i)
                k = kind
                if k == 9:
                    k, st = self.u16(st + 2), st + self.u32(st + 4)
                if k == 2:
                    fn = self._pair_table(st)
                    if fn:
                        out.append(fn)
        return out

    def _pair_table(self, o):
        """One PairPos subtable as f(left, right) -> kerning, or None when the pair is not in it."""
        fmt, cov = self.u16(o), self._coverage(o + self.u16(o + 2))
        v1, v2 = self.u16(o + 4), self.u16(o + 6)
        size = 2 * (bin(v1).count("1") + bin(v2).count("1"))
        if not v1 & 4:                       # no change of the first glyph's advance: not kerning we use
            return None
        xadv = 2 * bin(v1 & 3).count("1")    # XPlacement and YPlacement come before XAdvance
        if fmt == 1:
            def pairs(a, b):
                i = cov.get(a)
                if i is None:
                    return None
                s = o + self.u16(o + 10 + 2 * i)
                for k in range(self.u16(s)):
                    r = s + 2 + k * (2 + size)
                    if self.u16(r) == b:
                        return self.i16(r + 2 + xadv)
                return None
            return pairs
        if fmt == 2:
            c1, c2 = self._classes(o + self.u16(o + 8)), self._classes(o + self.u16(o + 10))
            n2 = self.u16(o + 14)
            return lambda a, b: self.i16(o + 16 + (c1.get(a, 0) * n2 + c2.get(b, 0)) * size + xadv) if a in cov else None
        return None

    # -- outlines
    def contours(self, g, depth=0):
        """Closed contours of glyph g as lists of (x, y, on the curve?)."""
        if g >= self.n_glyphs or depth > 6:
            return []
        lo, gl = self.t("loca"), self.t("glyf")
        a, b = (self.u32(lo + 4 * g), self.u32(lo + 4 * g + 4)) if self.long_loca else (2 * self.u16(lo + 2 * g), 2 * self.u16(lo + 2 * g + 2))
        if a == b:
            return []
        o = gl + a
        n = self.i16(o)
        p = o + 10
        if n < 0:
            return self._compound(p, depth)
        ends = [self.u16(p + 2 * i) for i in range(n)]
        p += 2 * n
        p += 2 + self.u16(p)
        count = ends[-1] + 1 if ends else 0
        flags = []
        while len(flags) < count:
            f = self.d[p]
            p += 1
            flags.append(f)
            if f & 8:
                flags += [f] * self.d[p]
                p += 1

        def axis(short, same, p):
            out, v = [], 0
            for f in flags[:count]:
                if f & short:
                    v += self.d[p] if f & same else -self.d[p]
                    p += 1
                elif not f & same:
                    v += self.i16(p)
                    p += 2
                out.append(v)
            return out, p
        xs, p = axis(2, 16, p)
        ys, p = axis(4, 32, p)
        out, s = [], 0
        for e in ends:
            out.append([(xs[i], ys[i], bool(flags[i] & 1)) for i in range(s, e + 1)])
            s = e + 1
        return out

    def _compound(self, p, depth):
        out = []
        while True:
            fl, g = self.u16(p), self.u16(p + 2)
            p += 4
            if fl & 1:
                dx, dy = struct.unpack_from(">hh", self.d, p)
                p += 4
            else:
                dx, dy = struct.unpack_from(">bb", self.d, p)
                p += 2
            m = [1.0, 0.0, 0.0, 1.0]
            f2 = lambda q: self.i16(q) / 16384.0
            if fl & 8:
                m[0] = m[3] = f2(p)
                p += 2
            elif fl & 0x40:
                m[0], m[3] = f2(p), f2(p + 2)
                p += 4
            elif fl & 0x80:
                m = [f2(p), f2(p + 2), f2(p + 4), f2(p + 6)]
                p += 8
            sub = self.contours(g, depth + 1)
            if not fl & 2:                   # placed by matching two points instead of an offset
                a, b = [q for c in out for q in c], [q for c in sub for q in c]
                i, j = dx & 0xFF if not fl & 1 else dx & 0xFFFF, dy & 0xFF if not fl & 1 else dy & 0xFFFF
                dx, dy = (a[i][0] - b[j][0], a[i][1] - b[j][1]) if i < len(a) and j < len(b) else (0, 0)
            for c in sub:
                out.append([(x * m[0] + y * m[2] + dx, x * m[1] + y * m[3] + dy, on) for x, y, on in c])
            if not fl & 0x20:
                return out

    def cap_height(self):
        """Height of a flat capital letter (of a Hebrew letter or a digit when the font has no Latin)."""
        for ch in "HEIמ0":
            g = self.glyph(ch)
            ys = [y for c in self.contours(g) for _, y, _ in c] if g else []
            if ys and max(ys) > 0:
                return max(ys)
        return self.upm * 0.7


def nodes(contour, dx):
    """TrueType points (quadratic, with implied on-curve points between controls) -> contour nodes."""
    pts = [(x + dx, y, on) for x, y, on in contour]
    n = len(pts)
    if n < 3:
        return None
    k = next((i for i, q in enumerate(pts) if q[2]), None)
    if k is None:                            # only controls: start midway between two of them
        a, b = pts[-1], pts[0]
        pts, n = [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0, True)] + pts, n + 1
        k = 0
    pts = pts[k:] + pts[:k] + [pts[k]]
    R = lambda v: int(round(v))
    out = [[R(pts[0][0]), R(pts[0][1])]]
    ctl = None
    for x, y, on in pts[1:]:
        if on:
            end = [R(x), R(y)]
            if ctl:
                out.append([R(ctl[0]), R(ctl[1])] + end)
            elif end != out[-1][-2:]:
                out.append(end)
            ctl = None
        else:
            if ctl:
                m = [R((ctl[0] + x) / 2.0), R((ctl[1] + y) / 2.0)]
                out.append([R(ctl[0]), R(ctl[1])] + m)
            ctl = (x, y)
    if len(out) > 1 and len(out[-1]) == 2 and out[-1] == out[0]:
        out.pop()                            # the closing line is implied
    return out if len(out) > 2 or any(len(q) == 4 for q in out) else None


# ---------------------------------------------------------------- order of the letters (Hebrew runs right to left)
MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "<": ">", ">": "<", "«": "»", "»": "«"}


def visual_order(text):
    """Letters left to right as they are drawn. Covers one line of Hebrew, Latin and numbers mixed
    (the Unicode bidirectional rules without explicit marks)."""
    kinds = []
    for ch in text:
        b = unicodedata.bidirectional(ch)
        kinds.append(b if b in "RL" and b else "N" if b == "EN" else "")
    if "R" not in kinds:
        return text
    base = next(k for k in kinds if k in ("R", "L"))
    last = base
    for i, k in enumerate(kinds):            # a number after Latin letters belongs to them
        if k in ("R", "L"):
            last = k
        elif k == "N" and last == "L":
            kinds[i] = "L"
    n = len(kinds)
    for i in range(1, n - 1):                # 12.5 and 3/4 stay together
        if not kinds[i] and kinds[i - 1] == kinds[i + 1] == "N" and text[i] in ".,:/-":
            kinds[i] = "N"
    i = 0
    while i < n:                             # spaces and signs: like both neighbours, else like the line
        j = i
        while j < n and not kinds[j]:
            j += 1
        if j > i:
            a = kinds[i - 1] if i else base
            b = kinds[j] if j < n else base
            a, b = ("R" if q == "N" else q for q in (a, b))
            kinds[i:j] = [a if a == b else base] * (j - i)
        i = j + 1
    lev = [1 if k == "R" else 2 if k == "N" or base == "R" else 0 for k in kinds]
    chars = [MIRROR.get(c, c) if l == 1 else c for c, l in zip(text, lev)]
    for l in (2, 1):
        i = 0
        while i < n:
            j = i
            while j < n and lev[j] >= l:
                j += 1
            chars[i:j], lev[i:j] = chars[i:j][::-1], lev[i:j][::-1]
            i = j + 1
    return "".join(chars)


# ---------------------------------------------------------------- the list of fonts
_lock = threading.Lock()
_list = None       # id -> (path, offset in the file)
_open = {}


def _faces(path):
    """(offset, family, style) of every TrueType face in a file, reading only what is needed."""
    with open(path, "rb") as fh:
        data = fh.read()
    offs = [0]
    if data[:4] == b"ttcf":
        offs = struct.unpack_from(">%dI" % struct.unpack_from(">I", data, 8)[0], data, 12)
    elif data[:4] not in (b"\0\1\0\0", b"true"):
        return
    for o in offs:
        f = Font(data, o)
        nm = f.names()
        if nm and not nm[0].startswith("."):     # macOS hides its interface fonts this way
            yield o, nm[0], nm[1]


def _scan():
    global _list
    with _lock:
        if _list is not None:
            return _list
        found, bundled = {}, set()
        for top in [BUNDLED] + system_dirs():
            for r, _, fs in os.walk(top) if top and os.path.isdir(top) else []:
                for n in sorted(fs):
                    if not n.lower().endswith((".ttf", ".ttc", ".otf")):
                        continue
                    p = os.path.join(r, n)
                    try:
                        for o, fam, sty in _faces(p):
                            fid = "%s|%s" % (fam, sty)
                            found.setdefault(fid, (p, o))
                            if top == BUNDLED:
                                bundled.add(fid)
                    except (OSError, ValueError, struct.error, IndexError):
                        continue             # damaged, or not a font we can read
        _list = (found, bundled)
        return _list


def fonts():
    found, bundled = _scan()
    order = {"regular": 0, "book": 0, "normal": 0, "bold": 2}
    out = []
    for fid in found:
        fam, sty = fid.split("|", 1)
        out.append({"id": fid, "family": fam, "style": sty, "bundled": fid in bundled})
    return sorted(out, key=lambda f: (not f["bundled"], f["family"] != "Heebo", f["family"].lower(), order.get(f["style"].lower(), 3), f["style"].lower()))


def load(font_id):
    """(Font, id used, whether the asked font is missing here)"""
    found, _ = _scan()
    use = font_id if font_id in found else DEFAULT
    if use not in found:
        raise UserError("GromaCAD's own fonts are missing from this installation (engine/fonts)")
    if use not in _open:
        path, off = found[use]
        with open(path, "rb") as fh:
            _open[use] = Font(fh.read(), off)
        while len(_open) > 8:
            _open.pop(next(iter(_open)))
    return _open[use], use, bool(font_id) and use != font_id


def outline(text, font_id=None):
    text = unicodedata.normalize("NFC", " ".join(str(text or "").split("\n"))).replace("\t", " ").strip("\r")
    if not text.strip():
        raise UserError("Type some text")
    if len(text) > MAX_CHARS:
        raise UserError("Sketch text can be up to %d characters long" % MAX_CHARS)
    if any(unicodedata.bidirectional(c) == "AL" for c in text):
        raise UserError("Arabic letters join up in a way sketch text can't draw yet")
    f, used, missing = load(font_id)
    lost = sorted({c for c in text if not c.isspace() and not f.glyph(c)})
    if lost:
        raise UserError("The font %s has no %s. Pick another font" % (used.replace("|", " "), " ".join(lost[:8])))
    x, prev, out = 0, None, []
    for ch in visual_order(text):
        g = f.glyph(ch)
        if prev is not None:
            x += f.kern(prev, g)
        for c in f.contours(g):
            nd = nodes(c, x)
            if nd:
                out.append(nd)
        x += f.advance(g)
        prev = g
    if not out:
        raise UserError("That text has nothing to draw")
    # the box starts and ends at the ink, so text lines up with what it is constrained to
    xs = [v for c in out for q in c for v in q[0::2]]
    x0, x1 = min(xs), max(xs)
    for c in out:
        for q in c:
            for i in range(0, len(q), 2):
                q[i] -= x0
    res = {"w": max(x1 - x0, 1), "h": int(round(f.cap_height())), "c": out, "font": used}
    if missing:
        res["missing"] = True
    return res


# ---------------------------------------------------------------- text in a sketch (used by regen.py and mock_engine.py)
def entity(curve, P):
    """Engine entity of a sketch's text curve; twin of ui/js/solver.js toEngineEntities. P(point id) -> [x, y]."""
    o = curve.get("outline") or {}
    if not o.get("c"):
        return None
    A, B, _, D = (P(i) for i in curve["pts"])
    w, h = float(o["w"]), float(o["h"])
    return {"type": "text", "o": A, "u": [(B[0] - A[0]) / w, (B[1] - A[1]) / w], "v": [(D[0] - A[0]) / h, (D[1] - A[1]) / h],
            "outline": o}


def placed(e):
    """The contours of a text entity in sketch coordinates."""
    (ox, oy), (ux, uy), (vx, vy) = e["o"], e["u"], e["v"]
    f = lambda x, y: [ox + x * ux + y * vx, oy + x * uy + y * vy]
    return [[f(*q[:2]) + (f(*q[2:]) if len(q) == 4 else []) for q in c] for c in e["outline"]["c"]]


def flat(contour, steps=6):
    """A contour's curves as short straight pieces."""
    out = [tuple(contour[0][-2:])]
    for q in contour[1:]:
        if len(q) == 2:
            out.append(tuple(q))
            continue
        (x0, y0), (cx, cy, x1, y1) = out[-1], q
        for i in range(1, steps + 1):
            t = i / float(steps)
            out.append(((1 - t) ** 2 * x0 + 2 * t * (1 - t) * cx + t * t * x1, (1 - t) ** 2 * y0 + 2 * t * (1 - t) * cy + t * t * y1))
    return out[:-1] if len(out) > 1 and out[0] == out[-1] else out


def polylines(e):
    return [flat(c) for c in placed(e)]


def _area(p):
    return sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p))) / 2.0


def _inside(q, p):
    hit = False
    for i in range(len(p)):
        (x1, y1), (x2, y2) = p[i], p[i - 1]
        if (y1 > q[1]) != (y2 > q[1]) and q[0] < (x2 - x1) * (q[1] - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _crossing(polys):
    """Does any of these closed outlines cross itself or another one (or run along it)?"""
    seg = []
    for k, p in enumerate(polys):
        n = len(p)
        seg += [(k, i, n, p[i], p[(i + 1) % n]) for i in range(n)]
    seg.sort(key=lambda s: min(s[3][0], s[4][0]))
    side = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    for x, (k, i, n, a, b) in enumerate(seg):
        right, lo, hi = max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
        for y in range(x + 1, len(seg)):
            m, j, _, c, d = seg[y]
            if min(c[0], d[0]) > right:
                break
            if max(c[1], d[1]) < lo or min(c[1], d[1]) > hi:
                continue
            if k == m and (i - j) % n in (1, n - 1):
                continue
            if side(a, b, c) * side(a, b, d) <= 0 and side(c, d, a) * side(c, d, b) <= 0:
                return True
    return False


def winding(q, polys):
    """How many times the outlines go round point q (0: it is outside the ink)."""
    n = 0
    for p in polys:
        for i in range(len(p)):
            (x1, y1), (x2, y2) = p[i - 1], p[i]
            if (y1 <= q[1]) != (y2 <= q[1]):
                left = (x2 - x1) * (q[1] - y1) - (q[0] - x1) * (y2 - y1)
                if y2 > y1 and left > 0:
                    n += 1
                elif y2 <= y1 and left < 0:
                    n -= 1
    return n


def groups(e):
    """The contours of a text entity, those that may touch together:
    [{"clean": True, "letters": [(outer contour, [its holes])]} or {"clean": False, "contours", "polys"}]."""
    cs = placed(e)
    polys = [flat(c) for c in cs]
    keep = [i for i, p in enumerate(polys) if len(p) > 2 and abs(_area(p)) > 1e-12]
    if not keep:
        return []
    areas = {i: _area(polys[i]) for i in keep}
    # outlines run one way round and holes the other; the biggest contour of the text is always an outline
    sign = 1 if areas[max(keep, key=lambda i: abs(areas[i]))] > 0 else -1
    box = {i: (min(x for x, _ in polys[i]), min(y for _, y in polys[i]), max(x for x, _ in polys[i]), max(y for _, y in polys[i])) for i in keep}
    out, left = [], list(keep)
    while left:
        grp = [left.pop(0)]
        for i in grp:                        # grows while it is walked: everything whose box meets one of the group
            a = box[i]
            near = [j for j in left if box[j][0] <= a[2] and box[j][2] >= a[0] and box[j][1] <= a[3] and box[j][3] >= a[1]]
            grp += near
            left = [j for j in left if j not in near]
        if _crossing([polys[i] for i in grp]):
            out.append({"clean": False, "contours": [cs[i] for i in grp], "polys": [polys[i] for i in grp]})
            continue
        holes = {i: [] for i in grp if areas[i] * sign > 0}
        for i in grp:
            if i in holes:
                continue
            around = [o for o in holes if abs(areas[o]) > abs(areas[i]) and _inside(polys[i][0], polys[o])]
            if around:
                holes[min(around, key=lambda o: abs(areas[o]))].append(cs[i])
        out.append({"clean": True, "letters": [(cs[i], h) for i, h in holes.items()]})
    return out
