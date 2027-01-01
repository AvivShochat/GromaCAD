"""The edges of a STEP or IGES file, read from its text in a fraction of the time the kernel needs for the real model.

Shown while the import is being read (regen.f_import), so there is something true to look at from the first moment:
every line is an edge of the file, in its place. Straight edges and arcs are exact, splines are sampled.
Nothing is built on it, so whatever this can't read is just not drawn."""
import math
import re

import numpy as np

MOST = 120000        # segments that are drawn
NUM = re.compile(r"[-+]?\d*\.?\d+(?:[eEdD][-+]?\d+)?")
REF = re.compile(r"#(\d+)")
ENTITY = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]*)\s*([^;']*(?:'[^']*'[^;']*)*);")


def _frame(o, z, x):
    """axis placement -> 4 x 4 matrix"""
    def unit(v):
        n = math.sqrt(sum(c * c for c in v))
        return tuple(c / n for c in v) if n > 1e-9 else None
    z = unit(z) or (0.0, 0.0, 1.0)
    for v in (x, (1, 0, 0), (0, 1, 0)):
        d = sum(a * b for a, b in zip(v, z))
        x = unit([a - d * b for a, b in zip(v, z)])
        if x:
            break
    y = (z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0])
    return np.array([[x[0], y[0], z[0], o[0]], [x[1], y[1], z[1], o[1]], [x[2], y[2], z[2], o[2]], [0, 0, 0, 1.0]])


def _arc(m, rx, ry, a, b, same=True, step=0.35):
    """points on a circle or ellipse in frame m from point a to point b"""
    (xx, yx, _, ox), (xy, yy, _, oy), (xz, yz, _, oz) = m[:3].tolist()
    t = []
    for p in (a, b):
        x, y, z = p[0] - ox, p[1] - oy, p[2] - oz
        t.append(math.atan2((x * yx + y * yy + z * yz) / ry, (x * xx + y * xy + z * xz) / rx))
    turn = (t[1] - t[0]) % (2 * math.pi) if same else -((t[0] - t[1]) % (2 * math.pi))
    if abs(turn) < 1e-7:
        turn = 2 * math.pi
    n = max(2, int(abs(turn) / step) + 1)
    out = []
    for k in range(n + 1):
        u, v = rx * math.cos(t[0] + turn * k / n), ry * math.sin(t[0] + turn * k / n)
        out.append((ox + u * xx + v * yx, oy + u * xy + v * yy, oz + u * xz + v * yz))
    return out


def _spline(deg, knots, pts, weights, n):
    """n + 1 points on a B-spline curve (de Boor, all of them at once)"""
    knots, pts = np.array(knots, float), np.array(pts, float)
    w = np.array(weights if weights else [1.0] * len(pts), float)[:, None]
    u = np.linspace(knots[deg], knots[len(pts)], n + 1)
    k = np.clip(np.searchsorted(knots, u, "right") - 1, deg, len(pts) - 1)
    d = np.hstack([pts * w, w])[k[:, None] + np.arange(-deg, 1)]
    for r in range(1, deg + 1):
        for j in range(deg, r - 1, -1):
            lo, hi = knots[j + k - deg], knots[j + 1 + k - r]
            a = ((u - lo) / np.where(hi > lo, hi - lo, 1))[:, None]
            d[:, j] = (1 - a) * d[:, j - 1] + a * d[:, j]
    return d[:, deg, :3] / d[:, deg, 3:]


class Step:
    def __init__(self, text, tell=None):
        self.ents, self.kinds, self.memo, self.at = {}, {}, {}, {}
        at = max(0, text.find("DATA;"))
        for k, m in enumerate(ENTITY.finditer(text, at)):
            i = int(m.group(1))
            self.kinds[i], self.ents[i] = m.group(2), m.group(3)
            if tell and not k % 20000:
                tell(m.end(), len(text))
        self.scale = 1.0
        for a in self.ents.values():
            if "LENGTH_UNIT" in a and ("SI_UNIT" in a or "CONVERSION_BASED" in a):
                u = a.replace(" ", "").upper()
                self.scale = (1.0 if ".MILLI." in u else 10.0 if ".CENTI." in u else 25.4 if "INCH" in u
                              else 304.8 if "FOOT" in u else 1000.0 if ".METRE." in u else 1.0)
                break

        self.step = 0.35 if sum(k == "EDGE_CURVE" for k in self.kinds.values()) < 4000 else 0.8      # of an arc, in radians

    def kind(self, i):
        return self.kinds.get(i, "")

    def refs(self, i):
        return [int(x) for x in REF.findall(self.ents.get(i, ""))]

    def nums(self, i):
        """the numbers of an entity like CARTESIAN_POINT('',(1.,2.,3.))"""
        a = self.ents.get(i, "")
        try:
            return [float(x) for x in a[a.rindex("(") + 1:a.index(")")].split(",")]
        except ValueError:
            return [float(x) for x in NUM.findall(re.sub(r"'[^']*'|#\d+", "", a))]

    def point(self, i):
        p = self.at.get(i)
        if p is None:
            q = self.refs(i)[0] if self.kind(i) == "VERTEX_POINT" else i
            p = self.at[i] = tuple(v * self.scale for v in (self.nums(q) + [0, 0, 0])[:3])
        return p

    def axes(self, i):
        if i not in self.memo:
            r = self.refs(i)
            d = [self.nums(x)[:3] for x in r[1:3]]
            self.memo[i] = _frame(self.point(r[0]), d[0] if d else (0, 0, 1), d[1] if len(d) > 1 else (1, 0, 0))
        return self.memo[i]

    def edge(self, i):
        a, b, c = self.refs(i)[:3]
        same = ".F." not in self.ents[i]
        a, b = self.point(a), self.point(b)
        for _ in range(3):
            if self.kind(c) in ("SURFACE_CURVE", "SEAM_CURVE", "INTERSECTION_CURVE", "TRIMMED_CURVE"):
                c = self.refs(c)[0]
        k = self.kind(c)
        if k in ("CIRCLE", "ELLIPSE"):
            r = [v * self.scale for v in self.nums(c)]
            return _arc(self.axes(self.refs(c)[0]), r[0], r[-1], a, b, same, self.step)
        if "B_SPLINE" in k + self.ents.get(c, "") or "BEZIER" in k + self.ents.get(c, "") or k == "POLYLINE":
            mid = [self.point(x) for x in self.refs(c) if self.kind(x) == "CARTESIAN_POINT"]
            if k != "POLYLINE":
                mid = self.sampled(c, mid)
            d = lambda p: [math.dist(p, q) for q in mid]
            i, j = (d(a).index(min(d(a))), d(b).index(min(d(b)))) if a != b else (0, len(mid) - 1)
            if a != b and i > j:
                mid, i, j = mid[::-1], len(mid) - 1 - i, len(mid) - 1 - j
            return [a] + mid[i + 1:j] + [b]
        return [a, b]

    def sampled(self, c, pts):
        """points on a spline; its control points when the knots can't be read"""
        text = self.kind(c) + self.ents[c]
        try:
            deg = int(re.search(r"B_SPLINE_CURVE(?:_WITH_KNOTS)?\s*\(\s*(?:'[^']*'\s*,)?\s*(\d+)\s*,", text).group(1))
            lists = [[float(x) for x in t.split(",")] for t in re.findall(r"\(([-+.\dEe,\s]+)\)", text)]
            mult, knots = next((m, q) for m, q in zip(lists, lists[1:]) if sum(m) == len(pts) + deg + 1 and len(m) == len(q))
            weights = next((w for w in lists if len(w) == len(pts) and w is not mult and w is not knots), None) if "RATIONAL" in text else None
            return [tuple(p) for p in _spline(deg, np.repeat(knots, [int(m) for m in mult]), pts, weights, 8 if len(pts) < 6 else 16).tolist()]
        except (StopIteration, AttributeError, ValueError, IndexError):
            return pts

    def edges_of(self, i):
        """every edge under a solid, shell or face"""
        seen, out, todo = set(), [], [i]
        while todo:
            e = todo.pop()
            if e in seen:
                continue
            seen.add(e)
            k = self.kind(e)
            if k == "EDGE_CURVE":
                out.append(e)
            elif k in ("ADVANCED_FACE", "FACE_SURFACE"):
                todo += self.refs(e)[:-1]
            elif k in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "FACETED_BREP", "CLOSED_SHELL", "OPEN_SHELL", "ORIENTED_CLOSED_SHELL",
                       "FACE_BOUND", "FACE_OUTER_BOUND", "EDGE_LOOP", "ORIENTED_EDGE", "SHELL_BASED_SURFACE_MODEL"):
                todo += self.refs(e)
        return out

    def placed(self):
        """[(a solid or shell, its matrix)], through the assembly structure"""
        items, kids, same, kid = {}, {}, {}, set()
        for i, a in self.ents.items():
            k = self.kind(i)
            if k.endswith("REPRESENTATION") and "," in a:
                items[i] = self.refs(i)
            elif k == "SHAPE_REPRESENTATION_RELATIONSHIP":
                r = self.refs(i)[-2:]
                same.setdefault(r[0], []).append(r[1])
                same.setdefault(r[1], []).append(r[0])
            elif "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION" in a:
                r = self.refs(i)[:3]
                if self.kind(r[2]) == "ITEM_DEFINED_TRANSFORMATION":
                    x, y = self.refs(r[2])[-2:]
                    # OpenCASCADE and most others: r[0] is the part, r[1] the assembly it sits in
                    kids.setdefault(r[1], []).append((r[0], self.axes(y) @ np.linalg.inv(self.axes(x))))
                    kid.add(r[0])
        out = []

        def walk(rep, m, depth, path):
            group, todo = set(), [rep]
            while todo:
                x = todo.pop()
                if x not in group:
                    group.add(x)
                    todo += same.get(x, [])
            done.update(group)
            if depth > 30 or group & path or len(out) > 20000:
                return
            for x in group:
                for it in items.get(x, []):
                    k = self.kind(it)
                    if k == "MAPPED_ITEM":
                        mp, to = self.refs(it)[:2]
                        o, src = self.refs(mp)[:2]
                        walk(src, m @ self.axes(to) @ np.linalg.inv(self.axes(o)), depth + 1, path | group)
                    elif k.endswith("BREP") or k.endswith("SURFACE_MODEL") or k == "BREP_WITH_VOIDS":
                        out.append((it, m))
                for c, t in kids.get(x, []):
                    walk(c, m @ t, depth + 1, path | group)
        done = set()
        below = set(kid)
        for k in kid:
            below |= set(same.get(k, []))
        for rep in items:
            if rep not in below and rep not in done:
                walk(rep, np.eye(4), 0, set())
        return out

    def parts(self):
        """points of segments (2 n, 3), one array per solid"""
        known, left = {}, MOST
        for it, m in self.placed():
            if it not in known:
                seg = []
                for e in self.edges_of(it):
                    try:
                        p = self.edge(e)
                    except (ValueError, IndexError, ZeroDivisionError, np.linalg.LinAlgError):
                        continue
                    for a, b in zip(p, p[1:]):
                        seg += [a, b]
                    if len(seg) > 2 * MOST:
                        break
                known[it] = np.array(seg, float).reshape(-1, 3)
            p = known[it]
            left -= len(p) // 2
            if left < 0 and len(p):            # enough lines: the others as boxes
                c = np.array([[(p.min(0), p.max(0))[(k >> j) & 1][j] for j in range(3)] for k in range(8)])
                p = known[it] = c[[0, 1, 2, 3, 4, 5, 6, 7, 0, 2, 1, 3, 4, 6, 5, 7, 0, 4, 1, 5, 2, 6, 3, 7]]
            if len(p):
                yield p @ m[:3, :3].T + m[:3, 3]


def iges(text):
    """lines, arcs and splines in space of an IGES file, as one array of segments"""
    dirs, params = [], {}
    head = ""
    for line in text.splitlines():
        s = line[72:73]
        if s == "G":
            head += line[:72]
        elif s == "D":
            dirs.append(line)
        elif s == "P":
            params.setdefault(int(line[64:72]), []).append(line[:64])
    unit = re.search(r",\s*(\d+)\s*,\s*\d*H?(MM|CM|M|INCH|IN|FT)\s*,", head)
    scale = {"2": 1.0, "1": 25.4, "4": 304.8, "6": 1000.0, "10": 10.0}.get(unit.group(1) if unit else "2", 1.0)
    num = lambda i: [float(x.upper().replace("D", "E") or 0) for x in "".join(params[i]).split(";")[0].split(",")]
    seg, mats = [], {}
    for k in range(0, len(dirs) - 1, 2):
        d, no = dirs[k], k + 1
        kind, mat, status = int(d[:8]), int(d[48:56].strip() or 0), d[64:72].rjust(8).replace(" ", "0")
        if kind not in (100, 110, 124, 126) or status[4:6] == "05" or len(seg) > 2 * MOST:       # 05: a curve on a surface, in its u and v
            continue
        try:
            v = num(no)
            if kind == 124:
                mats[no] = np.array(v[1:13]).reshape(3, 4)
                continue
            if kind == 110:
                p = [v[1:4], v[4:7]]
            elif kind == 100:
                z, cx, cy, x1, y1, x2, y2 = v[1:8]
                r = math.hypot(x1 - cx, y1 - cy)
                m = np.eye(4)
                m[:3, 3] = cx, cy, z
                p = _arc(m, r, r, (x1, y1, z), (x2, y2, z))
            else:
                n, deg = int(v[1]), int(v[2])
                at = 7 + n + deg + 2 + n + 1          # after the knots and the weights
                p = _spline(deg, v[7:7 + n + deg + 2], np.array(v[at:at + 3 * (n + 1)]).reshape(-1, 3), v[at - n - 1:at], 8 if n < 5 else 16)
            p = np.array(p, float)
        except (ValueError, IndexError, KeyError):
            continue
        seg.append((mat, np.repeat(p, 2, axis=0)[1:-1]))
    out = []
    for mat, p in seg:
        if mat in mats:
            p = p @ mats[mat][:, :3].T + mats[mat][:, 3]
        out.append(p * scale)
    return np.concatenate(out) if out else np.zeros((0, 3))


def read(path, tell=None):
    """yields arrays of segment ends (2 n, 3) in millimetres; tell(done, total) says how far the text is"""
    with open(path, encoding="utf-8", errors="ignore") as fh:
        text = fh.read()
    if path.lower().endswith((".step", ".stp")):
        yield from Step(text, tell).parts()
    elif path.lower().endswith((".iges", ".igs")):
        p = iges(text)
        if len(p):
            yield p


def _turn(axis, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    i, j = [(1, 2), (2, 0), (0, 1)][axis]
    m = np.eye(3)
    m[i, i] = m[j, j] = c
    m[i, j], m[j, i] = -s, s
    return m


def main(path, scale=1.0, placement="file", rotation=None, position=None):
    """In a process of its own (builder.py), next to the kernel: one line of JSON per piece, placed as regen.f_import does"""
    import json
    import sys
    turn = np.eye(3)
    for k, a in enumerate(rotation or []):
        turn = _turn(k, float(a or 0)) @ turn
    move = np.array([float(v or 0) for v in position or (0, 0, 0)])
    parts = read(path)
    off = np.zeros(3)
    if placement in ("center", "floor"):
        parts = list(parts)
        if not parts:
            return
        lo, hi = np.min([p.min(0) for p in parts], 0) * scale, np.max([p.max(0) for p in parts], 0) * scale
        off = -(lo + hi) / 2
        if placement == "floor":
            off[2] = -lo[2]
    n = 0
    for p in parts:
        p = (p * scale + off) @ turn.T + move
        for k in range(0, len(p), 40000):
            n += 1
            sys.stdout.write(json.dumps([{"id": "edges/%d" % n, "lines": p[k:k + 40000].round(3).ravel().tolist()}], separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    import json
    import sys
    main(sys.argv[1], *json.loads(sys.argv[2] if len(sys.argv) > 2 else "[]"))
