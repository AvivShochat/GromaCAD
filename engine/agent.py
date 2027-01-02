"""Groma agent API: high-level CAD operations for AI agents (MCP or plain HTTP).

Everything written here uses exactly the same document format as the Groma UI, so the
result is indistinguishable from hand-made work: sketches are constraint models with
real dimensions (editable by double-click), features have the same fields, references
carry the same labels, and each operation is one undoable change in the open window.

Coordinates are millimetres. World is Z-up. Sketch planes:
  Top   = XY plane, sketch x -> world X, sketch y -> world Y, normal +Z
  Front = XZ plane, sketch x -> world X, sketch y -> world Z, normal -Y
  Right = YZ plane, sketch x -> world Y, sketch y -> world Z, normal +X
"""
import copy
import json
import math
import re
import uuid

import areas
import connectors
import guide
import incontext
import live
import matesolver
import mathx
import sketchsolve
from live import Live, num, same, whole


class AgentError(Exception):
    pass


def uid(p):
    return p + uuid.uuid4().hex[:7]


# ======================================================================== documents
def new_document(name):
    ps = {"id": uid("T"), "type": "partStudio", "name": "Part Design 1", "features": [], "rollback": None,
          "partNames": {}, "partColors": {}, "hidden": {}}
    asm = {"id": uid("T"), "type": "assembly", "name": "Assembly 1", "instances": [], "mates": []}
    return {"format": "groma/1", "name": name, "tabs": [ps, asm], "activeTab": ps["id"], "versions": []}


def next_name(studio, base):
    names = {f.get("name") for f in studio["features"]}
    n = 1
    while "%s %d" % (base, n) in names:
        n += 1
    return "%s %d" % (base, n)


# ======================================================================== sketch builder
class SketchBuilder:
    """Turns simple shape descriptions into a Groma constraint sketch (points/curves/cons)
    with the constraints and dimensions a careful human would add."""

    def __init__(self, existing=None, env=None):
        self.env = env if isinstance(env, live.Env) else dict(env or {})     # document variables (+ the call's own 'vars') for "=expr" values
        self.entities, self.picks, self.kept = [], {}, []      # what add() was given; the corners cut; what stays a plain number
        self.points = {"O": {"x": 0.0, "y": 0.0, "fixed": True}}
        self.curves = []
        self.cons = []
        self.located = {}   # point id -> True when its position is already dimensioned
        if existing:        # extend a stored sketch (keeps everything already there)
            import copy
            ex = copy.deepcopy(existing)
            self.points.update(ex.get("points", {}))
            self.curves, self.cons = ex.get("curves", []), ex.get("cons", [])
            self.located = {k: True for k in self.points}
        self.more = {"pictures": ex["pictures"]} if existing and ex.get("pictures") else {}      # pictures behind it, to trace

    # -- primitives
    def pt(self, x, y):
        x, y = num(x), num(y)
        if same(x, 0) and same(y, 0):
            return "O"
        for pid, p in self.points.items():   # reuse coincident points so chains connect
            if same(p["x"], x, 1e-7) and same(p["y"], y, 1e-7):
                return pid
        pid = uid("p")
        self.points[pid] = {"x": x, "y": y}
        return pid

    def con(self, **k):
        k["id"] = uid("k")
        self.cons.append(k)
        return k

    def dim(self, pos, **k):
        k["pos"] = [float(pos[0]), float(pos[1])]
        return self.con(**k)

    def curve(self, **c):
        c["id"] = uid("c")
        if not c.get("construction"):
            c.pop("construction", None)
        self.curves.append(c)
        return c

    def locate(self, pid, label_off=6.0):
        """Dimension a point's position from the origin (or constrain it onto an axis)."""
        if pid == "O" or self.located.get(pid):
            return
        p = self.points[pid]
        x, y = p["x"], p["y"]
        if same(x, 0):
            self.con(type="vertical", p="O", q=pid)
        else:
            self.dim((x / 2, y + (label_off if y >= 0 else -label_off)), type="hDistance", p="O", q=pid, value=abs(x))
        if same(y, 0):
            self.con(type="horizontal", p="O", q=pid)
        else:
            self.dim((x + (label_off if x >= 0 else -label_off), y / 2), type="vDistance", p="O", q=pid, value=abs(y))
        self.located[pid] = True

    # -- shapes
    EXPR_KEYS = {"type", "naca", "fx", "fy", "f", "name", "as", "text", "font", "align"}

    def numbers(self, v, key=None):
        """Entity values may be numbers or expressions ("=2*r", "r/2", "sind(30)*L") over variables."""
        if isinstance(v, str) and key not in self.EXPR_KEYS:
            try:
                return self.env.live(v) if isinstance(self.env, live.Env) else mathx.evaluate(v, self.env)
            except mathx.MathError as e:
                raise AgentError("Expression %r: %s" % (v, e))
        if isinstance(v, list):
            return [self.numbers(x) for x in v]
        if isinstance(v, dict):
            return {k: self.numbers(x, k) for k, x in v.items()}
        return v

    def add(self, e):
        self.put(self.numbers(e))

    def put(self, e):
        t = e.get("type")
        self.entities.append(e)
        cons = bool(e.get("construction"))
        fn = getattr(self, "s_" + str(t), None)
        if fn is None:
            raise AgentError("Unknown sketch entity type %r. Use rect, circle, line, polyline, arc, polygon, slot, ellipse, spline, point, "
                             "text, fillet, chamfer, airfoil, parametric or function." % t)
        fn(e, cons)

    def s_rect(self, e, cons):
        if "cx" in e or "cy" in e:
            w, h = num(e["w"]), num(e["h"])
            cx, cy = num(e.get("cx", 0)), num(e.get("cy", 0))
            x0, y0 = cx - w / 2, cy - h / 2
            centered = True
        else:
            x0, y0, w, h = num(e.get("x", 0)), num(e.get("y", 0)), num(e["w"]), num(e["h"])
            centered = False
        if w <= 0 or h <= 0:
            raise AgentError("rect needs positive w and h")
        a, b = self.pt(x0, y0), self.pt(x0 + w, y0)
        c, d = self.pt(x0 + w, y0 + h), self.pt(x0, y0 + h)
        ids = [a, b, c, d]
        lines = [self.curve(type="line", p1=ids[i], p2=ids[(i + 1) % 4], construction=cons) for i in range(4)]
        self.con(type="horizontal", l=lines[0]["id"]); self.con(type="vertical", l=lines[1]["id"])
        self.con(type="horizontal", l=lines[2]["id"]); self.con(type="vertical", l=lines[3]["id"])
        off = max(min(w, h) * 0.15, 4)
        self.dim((x0 + w / 2, y0 - off), type="length", l=lines[0]["id"], value=w)
        self.dim((x0 - off, y0 + h / 2), type="length", l=lines[3]["id"], value=h)
        if centered:
            diag = self.curve(type="line", p1=a, p2=c, construction=True)
            self.curve(type="line", p1=b, p2=d, construction=True)
            ctr = self.pt(cx, cy)
            self.con(type="midpoint", pt=ctr, l=diag["id"])
            self.locate(ctr)
        else:
            self.locate(a)
        for p in ids:
            self.located[p] = True

    def s_circle(self, e, cons):
        r = num(e["r"]) if "r" in e else num(e["d"]) / 2
        d = 2 * r if "r" in e else num(e["d"])
        if r <= 0:
            raise AgentError("circle needs a positive r (or d)")
        cx, cy = num(e.get("cx", 0)), num(e.get("cy", 0))
        c = self.pt(cx, cy)
        cv = self.curve(type="circle", c=c, r=r, construction=cons)
        self.dim((cx + r * 0.75, cy + r * 0.75), type="diameter", c=cv["id"], value=d)
        self.locate(c)

    def s_line(self, e, cons):
        self.s_polyline({"points": [[e["x1"], e["y1"]], [e["x2"], e["y2"]]]}, cons)

    def s_polyline(self, e, cons):
        pts = [self.pt(p[0], p[1]) for p in e["points"]]
        if len(pts) < 2:
            raise AgentError("polyline needs at least two points")
        if e.get("closed") and pts[0] != pts[-1]:
            pts.append(pts[0])
        # H/V where segments are axis-aligned; then one position dimension per shared x / shared y group
        parent = {}

        def find(k):
            while parent.get(k, k) != k:
                k = parent[k]
            return k

        def union(a, b):
            parent[find(a)] = find(b)

        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            if a == b:
                continue
            line = self.curve(type="line", p1=a, p2=b, construction=cons)
            pa, pb = self.points[a], self.points[b]
            if same(pa["y"], pb["y"]):
                self.con(type="horizontal", l=line["id"])
                union(("y", a), ("y", b))
            elif same(pa["x"], pb["x"]):
                self.con(type="vertical", l=line["id"])
                union(("x", a), ("x", b))
        done = set()
        for p in dict.fromkeys(pts):
            if p == "O" or self.located.get(p):
                continue
            P = self.points[p]
            gx, gy = find(("x", p)), find(("y", p))
            if gx not in done:
                done.add(gx)
                if same(P["x"], 0):
                    self.con(type="vertical", p="O", q=p)
                else:
                    self.dim((P["x"] / 2, P["y"] + 5), type="hDistance", p="O", q=p, value=abs(P["x"]))
            if gy not in done:
                done.add(gy)
                if same(P["y"], 0):
                    self.con(type="horizontal", p="O", q=p)
                else:
                    self.dim((P["x"] + 5, P["y"] / 2), type="vDistance", p="O", q=p, value=abs(P["y"]))
        for p in pts:
            self.located[p] = True

    def s_arc(self, e, cons):
        cx, cy, r = num(e.get("cx", 0)), num(e.get("cy", 0)), num(e["r"])
        a0, a1 = math.radians(num(e["start"])), math.radians(num(e["end"]))
        while a1 <= a0:
            a1 += 2 * math.pi
        c = self.pt(cx, cy)
        s = self.pt(cx + r * math.cos(a0), cy + r * math.sin(a0))
        t = self.pt(cx + r * math.cos(a1), cy + r * math.sin(a1))
        cv = self.curve(type="arc", c=c, s=s, e=t, construction=cons)
        m = (a0 + a1) / 2
        self.dim((cx + r * 1.2 * math.cos(m), cy + r * 1.2 * math.sin(m)), type="radius", c=cv["id"], value=r)
        self.locate(c)
        for pid, ang in ((s, a0), (t, a1)):      # fix the sweep: endpoints by H/V alignment or one offset
            if self.located.get(pid):
                continue
            co, si = math.cos(ang), math.sin(ang)
            P = self.points[pid]
            if abs(si) < 1e-9:
                self.con(type="horizontal", p=c, q=pid)
            elif abs(co) < 1e-9:
                self.con(type="vertical", p=c, q=pid)
            elif abs(co) >= abs(si):
                self.dim((P["x"] + 4 * (1 if co > 0 else -1), (cy + P["y"]) / 2), type="vDistance", p=c, q=pid, value=r * abs(si))
            else:
                self.dim(((cx + P["x"]) / 2, P["y"] + 4 * (1 if si > 0 else -1)), type="hDistance", p=c, q=pid, value=r * abs(co))
            self.located[pid] = True

    def s_polygon(self, e, cons):
        n = int(e.get("sides", 6))
        if n < 3:
            raise AgentError("polygon needs at least 3 sides")
        cx, cy, r = num(e.get("cx", 0)), num(e.get("cy", 0)), num(e["r"])
        rot = math.radians(num(e.get("rotation", 0)))
        c = self.pt(cx, cy)
        circ = self.curve(type="circle", c=c, r=r, construction=True)
        ids = [self.pt(cx + r * math.cos(rot + 2 * math.pi * i / n), cy + r * math.sin(rot + 2 * math.pi * i / n)) for i in range(n)]
        lines = [self.curve(type="line", p1=ids[i], p2=ids[(i + 1) % n], construction=cons) for i in range(n)]
        for p in ids:
            self.con(type="onCircle", pt=p, c=circ["id"], quiet=True)
        for ln in lines[1:]:
            self.con(type="equal", c1=lines[0]["id"], c2=ln["id"])
        self.dim((cx + r * 0.8, cy + r * 0.8), type="diameter", c=circ["id"], value=2 * r)
        # fix the rotation the way a person would: a horizontal/vertical edge or vertex, else one offset
        P = lambda i: self.points[i]
        flat = next((ln for ln in lines if same(P(ln["p1"])["y"], P(ln["p2"])["y"], 1e-7)), None)
        if flat:
            self.con(type="horizontal", l=flat["id"])
        else:
            hv = next((q for q in ids if same(P(q)["y"], cy, 1e-7) or same(P(q)["x"], cx, 1e-7)), None)
            if hv:
                self.con(type="horizontal" if same(P(hv)["y"], cy, 1e-7) else "vertical", p=c, q=hv)
            else:
                q = ids[0]
                self.dim(((cx + P(q)["x"]) / 2, P(q)["y"] + 4), type="hDistance", p=c, q=q, value=r * abs(math.cos(rot)))
        self.locate(c)
        for p in ids:
            self.located[p] = True

    def s_slot(self, e, cons):
        x1, y1, x2, y2 = (num(e[k]) for k in ("x1", "y1", "x2", "y2"))
        r = num(e["width"]) / 2
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-9 or r <= 0:
            raise AgentError("slot needs two different centre points and a positive width")
        d = (float(x2 - x1) / L, float(y2 - y1) / L)
        level, upright = same(y1, y2), same(x1, x2)
        n = (-d[1], d[0])
        A, B = self.pt(x1, y1), self.pt(x2, y2)
        a1, a2 = self.pt(x1 + n[0] * r, y1 + n[1] * r), self.pt(x1 - n[0] * r, y1 - n[1] * r)
        b1, b2 = self.pt(x2 + n[0] * r, y2 + n[1] * r), self.pt(x2 - n[0] * r, y2 - n[1] * r)
        arcB = self.curve(type="arc", c=B, s=b2, e=b1, construction=cons)
        arcA = self.curve(type="arc", c=A, s=a1, e=a2, construction=cons)
        l1 = self.curve(type="line", p1=a1, p2=b1, construction=cons)
        l2 = self.curve(type="line", p1=b2, p2=a2, construction=cons)
        axis = self.curve(type="line", p1=A, p2=B, construction=True)
        for ln in (l1, l2):
            for ac in (arcA, arcB):
                self.con(type="tangent", l=ln["id"], c=ac["id"])
        self.con(type="equal", c1=arcA["id"], c2=arcB["id"])
        self.dim((x2 + d[0] * r * 1.4, y2 + d[1] * r * 1.4), type="radius", c=arcB["id"], value=r)
        self.dim(((x1 + x2) / 2 + n[0] * (r + 4), (y1 + y2) / 2 + n[1] * (r + 4)), **({"type": "length", "l": axis["id"], "value": abs(x2 - x1) if level else abs(y2 - y1) if upright else L} if level or upright or not any(
            isinstance(v, Live) for v in (x1, y1, x2, y2)) else {"type": "hDistance", "p": A, "q": B, "value": abs(x2 - x1)}))
        if level:
            self.con(type="horizontal", l=axis["id"])
        elif upright:
            self.con(type="vertical", l=axis["id"])
        else:
            self.dim((x2 + 5, (y1 + y2) / 2), type="vDistance", p=A, q=B, value=abs(y2 - y1))
        self.locate(A)
        for p in (B, a1, a2, b1, b2):
            self.located[p] = True

    def s_point(self, e, cons):
        x, y = num(e.get("x", 0)), num(e.get("y", 0))
        pid = self.pt(x, y)
        if pid == "O":      # a point of its own, held on the origin
            pid = uid("p")
            self.points[pid] = {"x": 0.0, "y": 0.0}
            self.con(type="coincident", p="O", q=pid)
            self.located[pid] = True
        self.points[pid]["standalone"] = True
        self.locate(pid)

    def s_ellipse(self, e, cons):
        cx, cy = num(e.get("cx", 0)), num(e.get("cy", 0))
        rx, ry = num(e["rx"]), num(e["ry"])
        ang = math.radians(num(e.get("angle", 0)))
        if rx <= 0 or ry <= 0:
            raise AgentError("ellipse needs positive rx and ry")
        c = self.pt(cx, cy)
        a = self.pt(cx + rx * math.cos(ang), cy + rx * math.sin(ang))
        cv = self.curve(type="ellipse", c=c, a=a, r=ry, construction=cons)
        self.locate(c)
        co, si = math.cos(ang), math.sin(ang)
        self.dim((cx + rx * co / 2 - 5 * si, cy + rx * si / 2 + 5 * co), type="distance", p=c, q=a, value=rx)
        if abs(si) < 1e-9:
            self.con(type="horizontal", p=c, q=a)
        elif abs(co) < 1e-9:
            self.con(type="vertical", p=c, q=a)
        elif abs(co) >= abs(si):
            self.dim((self.points[a]["x"] + 5, cy + rx * si / 2), type="vDistance", p=c, q=a, value=rx * abs(si))
        else:
            self.dim((cx + rx * co / 2, self.points[a]["y"] + 5), type="hDistance", p=c, q=a, value=rx * abs(co))
        self.located[a] = True
        self.dim((cx - ry * 1.3 * si, cy + ry * 1.3 * co), type="radius", c=cv["id"], value=ry)

    def s_spline(self, e, cons):
        ids = [self.pt(p[0], p[1]) for p in e["points"]]
        if len(ids) < 2:
            raise AgentError("spline needs at least two points")
        self.curve(type="spline", pts=ids, closed=bool(e.get("closed")) and len(ids) >= 3, construction=cons)
        for p in ids:
            self.locate(p)

    def s_text(self, e, cons):
        """{type:'text', text, x, y, height, font, angle, align:'left'|'center'}: x, y on the baseline"""
        import textoutline
        from usererror import UserError
        try:
            o = textoutline.outline(e.get("text"), e.get("font"))
        except UserError as err:
            raise AgentError(str(err))
        if o.get("missing"):
            raise AgentError("No font %r on this computer. Use one of: %s" % (e.get("font"), ", ".join(f["id"] for f in textoutline.fonts()[:40])))
        x, y, h, ang = num(e.get("x", 0)), num(e.get("y", 0)), num(e.get("height", 10)), math.radians(num(e.get("angle", 0)))
        if h <= 0:
            raise AgentError("text needs a positive height")
        w, co, si = h * o["w"] / o["h"], math.cos(ang), math.sin(ang)
        ctr = None
        if e.get("align") == "center":
            ctr = self.pt(x, y)
            x, y = x - w / 2 * co, y - w / 2 * si
        ids = [self.pt(x, y), self.pt(x + w * co, y + w * si), self.pt(x + w * co - h * si, y + w * si + h * co), self.pt(x - h * si, y + h * co)]
        cv = self.curve(type="text", pts=ids, text=" ".join(str(e["text"]).split("\n")), font=o["font"], outline=o, construction=cons)
        box = [self.curve(type="line", p1=ids[i], p2=ids[(i + 1) % 4], construction=True, box=cv["id"]) for i in range(4)]
        if abs(si) < 1e-9:
            self.con(type="horizontal", l=box[0]["id"])
        elif abs(co) < 1e-9:
            self.con(type="vertical", l=box[0]["id"])
        else:
            axis = self.curve(type="line", p1=ids[0], p2=self.pt(x + max(w / 4, 1), y), construction=True)
            self.con(type="horizontal", l=axis["id"])
            self.dim((x + w / 4, y), type="length", l=axis["id"], value=max(w / 4, 1))
            self.located[axis["p2"]] = True
            a = math.degrees(math.atan2(abs(si), abs(co)))
            self.dim((x + w / 3 * co, y + w / 6 * si), type="angle", l1=axis["id"], l2=box[0]["id"], value=a)
        self.dim((x - h * 0.6 * co - h / 2 * si, y - h * 0.6 * si + h / 2 * co), type="length", l=box[3]["id"], value=h)
        if ctr:
            self.con(type="midpoint", pt=ctr, l=box[0]["id"])
            self.locate(ctr)
        else:
            self.locate(ids[0])
        for p in ids:
            self.located[p] = True

    # -- corners: the Python side of ui/js/sketchcorners.js, for two straight lines
    def corners(self, e, cut):
        at = e.get("at")
        if not at:
            raise AgentError("%s needs at: [x, y] of a corner, or a list of them" % e["type"])
        # at a solved copy of the sketch (result) the corners are the same ones, wherever they are now
        picked, no = self.picks.get(len(self.entities)), []
        ends_at = lambda i: [(c, k) for c in self.curves if c["type"] == "line" and not c.get("construction") for k in ("p1", "p2") if c[k] == i]
        for j, (x, y) in enumerate(at if isinstance(at[0], list) else [at]):
            far = lambda i: math.hypot(self.points[i]["x"] - x, self.points[i]["y"] - y)
            if picked:
                pid = list(self.points)[picked[j]]
                x, y = self.points[pid]["x"], self.points[pid]["y"]
            else:
                pid = min(self.points, key=far)
                pid = next((i for i in self.points if far(i) < 1e-3 and len(ends_at(i)) == 2), pid)
            no.append(list(self.points).index(pid))
            X = (self.points[pid]["x"], self.points[pid]["y"])
            ends = ends_at(pid)
            if math.hypot(X[0] - x, X[1] - y) > 1e-3 or len(ends) != 2:
                raise AgentError("There is no corner of two straight lines at [%g, %g] (add %s after the shape it changes)" % (x, y, e["type"]))
            far = [self.points[c["p2" if k == "p1" else "p1"]] for c, k in ends]
            L = [math.hypot(f["x"] - X[0], f["y"] - X[1]) for f in far]
            u = [((f["x"] - X[0]) / l, (f["y"] - X[1]) / l) for f, l in zip(far, L)]
            turn = abs(u[0][0] * u[1][1] - u[0][1] * u[1][0])
            if turn < 1e-4:
                raise AgentError("The two lines at [%g, %g] run straight into each other" % (x, y))
            half = math.atan2(turn, u[0][0] * u[1][0] + u[0][1] * u[1][1]) / 2
            d = cut(half)
            if min(d) <= 0 or d[0] >= L[0] - 1e-9 or d[1] >= L[1] - 1e-9:
                raise AgentError("That %s is too big for the corner at [%g, %g]" % (e["type"], x, y))
            # sizes written on the lines stay sizes between their corner points
            for c, _ in ends:
                for k in self.cons:
                    if k["type"] == "length" and k.get("l") == c["id"]:
                        del k["l"]
                        k.update(type="distance", p=c["p1"], q=c["p2"])
                    elif k["type"] == "midpoint" and k.get("l") == c["id"]:
                        del k["l"]
                        k.update(p1=c["p1"], p2=c["p2"])
                    elif k["type"] == "equal" and c["id"] in (k["c1"], k["c2"]):
                        a, b = (next(q for q in self.curves if q["id"] == i) for i in (k.pop("c1"), k.pop("c2")))
                        k.update(type="equalDistance", p=a["p1"], q=a["p2"], p1=b["p1"], p2=b["p2"])
            T = []
            for (c, k), uu, dd in zip(ends, u, d):
                T.append(uid("p"))
                self.points[T[-1]] = {"x": X[0] + uu[0] * dd, "y": X[1] + uu[1] * dd}
                self.located[T[-1]] = True
                c[k] = T[-1]
            if pid != "O":
                self.points[pid]["sharp"] = True
            for c, _ in ends:
                self.con(type="onLine", pt=pid, l=c["id"], quiet=True)
            yield pid, X, ends, u, half, T
        self.picks.setdefault(len(self.entities), no)

    def s_fillet(self, e, cons):
        r, first = num(e["r"]), None
        for pid, X, ends, u, half, T in self.corners(e, lambda h: (r / math.tan(h),) * 2):
            m = (u[0][0] + u[1][0], u[0][1] + u[1][1])
            k = r / math.sin(half) / math.hypot(*m)
            C = (X[0] + m[0] * k, X[1] + m[1] * k)
            c = uid("p")
            self.points[c] = {"x": C[0], "y": C[1]}
            self.located[c] = True
            a, b = self.points[T[0]], self.points[T[1]]
            ccw = (a["x"] - C[0]) * (b["y"] - C[1]) - (a["y"] - C[1]) * (b["x"] - C[0]) > 0
            arc = self.curve(type="arc", c=c, s=T[0] if ccw else T[1], e=T[1] if ccw else T[0])
            for ln, _ in ends:
                self.con(type="tangent", l=ln["id"], c=arc["id"])
            if first:
                self.con(type="equal", c1=first, c2=arc["id"])
            else:
                first = arc["id"]
                self.dim((X[0] - m[0] * k * 0.35, X[1] - m[1] * k * 0.35), type="radius", c=arc["id"], value=r)

    def s_chamfer(self, e, cons):
        d1 = num(e.get("d1", e.get("d", 0)))
        d2 = num(e.get("d2", d1))
        first = None
        for pid, X, ends, u, half, T in self.corners(e, lambda h: (d1, d2)):
            ln = self.curve(type="line", p1=T[0], p2=T[1], corner=pid)
            for i, d in enumerate((d1, d2)):
                if first:
                    self.con(type="equalDistance", p=first[0], q=first[1][i], p1=pid, p2=T[i])
                elif i and same(d1, d2):
                    self.con(type="equalDistance", p=pid, q=T[0], p1=pid, p2=T[1])
                else:
                    self.dim((X[0] + u[i][0] * d / 2 - u[1 - i][0] * 4, X[1] + u[i][1] * d / 2 - u[1 - i][1] * 4), type="distance", p=pid, q=T[i], value=d)
            first = first or (pid, T)

    # -- generated curves (math): a spline through computed points, held by a Fix constraint (delete it to edit freely)
    def fitted(self, pts, cons, closed, source, as_polyline=False):
        pts = [(num(x), num(y)) for x, y in pts]
        if any(not (math.isfinite(x) and math.isfinite(y)) for x, y in pts):
            raise AgentError("The curve has non-finite points (check the formula and its range)")
        ded = [pts[0]]
        for q in pts[1:]:
            if math.hypot(q[0] - ded[-1][0], q[1] - ded[-1][1]) > 1e-6:
                ded.append(q)
        if closed and len(ded) > 2 and math.hypot(ded[0][0] - ded[-1][0], ded[0][1] - ded[-1][1]) < 1e-6:
            ded.pop()
        if len(ded) < 2:
            raise AgentError("The curve collapsed to a point")
        ids = [self.pt(x, y) for x, y in ded]
        if as_polyline:
            chain = ids + ([ids[0]] if closed else [])
            for i in range(len(chain) - 1):
                if chain[i] != chain[i + 1]:
                    self.curve(type="line", p1=chain[i], p2=chain[i + 1], construction=cons)
            cv = None
        else:
            cv = self.curve(type="spline", pts=ids, closed=bool(closed) and len(ids) >= 3, construction=cons)
            cv["source"] = source
        fix = [i for i in dict.fromkeys(ids) if i != "O"]
        for i in fix:
            self.points[i]["fixed"] = True
            self.located[i] = True
        if fix:
            self.con(type="fixMarker", pts=fix)
        return ids, cv

    def s_airfoil(self, e, cons):
        """{type:'airfoil', naca:'2412' | coords:[[x,y],...], chord, x, y, angle, pivot, mirror, points}"""
        chord = num(e.get("chord", 50))
        if chord <= 0:
            raise AgentError("airfoil chord must be > 0")
        try:
            base = mathx.airfoil_points(e, n=int(e.get("points", 36)))
        except mathx.MathError as err:
            raise AgentError(str(err))
        pts = mathx.place_airfoil(base, chord, num(e.get("x", 0)), num(e.get("y", 0)), num(e.get("angle", 0)),
                                  num(e.get("pivot", 0.25)), bool(e.get("mirror")))
        src = {k: v for k, v in e.items() if k != "coords"}
        ids, _ = self.fitted(pts, cons, False, dict(src, generator="airfoil"))
        if ids[0] != ids[-1]:                  # finite trailing edge: close it with a line
            self.curve(type="line", p1=ids[-1], p2=ids[0], construction=cons)

    def s_parametric(self, e, cons):
        """{type:'parametric', fx:'expr in t', fy:'expr in t', t0, t1, samples, closed, as:'spline'|'polyline'}"""
        n = max(3, min(int(e.get("samples", 48)), 2000))
        t0, t1 = num(e.get("t0", 0)), num(e.get("t1", 1))
        pts = []
        try:
            for i in range(n):
                t = t0 + (t1 - t0) * i / (n - 1)
                env = dict(self.env, t=t)
                pts.append((mathx.evaluate(e["fx"], env), mathx.evaluate(e["fy"], env)))
        except mathx.MathError as err:
            raise AgentError("parametric curve: %s" % err)
        self.fitted(pts, cons, bool(e.get("closed")), dict(e, generator="parametric"), e.get("as") == "polyline")

    def s_function(self, e, cons):
        """{type:'function', f:'expr in x', x0, x1, samples} -> y = f(x)"""
        n = max(3, min(int(e.get("samples", 48)), 2000))
        x0, x1 = num(e.get("x0", 0)), num(e.get("x1", 1))
        pts = []
        try:
            for i in range(n):
                x = x0 + (x1 - x0) * i / (n - 1)
                pts.append((x, mathx.evaluate(e["f"], dict(self.env, x=x))))
        except mathx.MathError as err:
            raise AgentError("function curve: %s" % err)
        self.fitted(pts, cons, False, dict(e, generator="function"), e.get("as") == "polyline")

    def result(self):
        """The sketch. A size given with a document variable becomes a dimension with that formula, so the sketch follows the
        variable. Whether it really does is tried out with slightly other values; a shape that doesn't keeps plain numbers and
        is named in self.kept."""
        kept = {}
        if isinstance(self.env, live.Env):
            for i, e in enumerate(self.entities):
                fx = [str(e[k]) for k in ("fx", "fy", "f") if e.get(k) and self.env.uses(e[k], "x" if k == "f" else "t")]
                if _lives(e) and (e["type"] in ("airfoil", "parametric", "function") or isinstance(e.get("sides"), Live)) or fx:
                    kept[i] = _lives(e) + fx
        b = self
        while any(_lives(e) for i, e in enumerate(self.entities)):
            b = self.again(lambda i, v: float(v) if i in kept else v, {})
            if all(i in kept for i, e in enumerate(self.entities) if _lives(e)):
                break
            bad = b.strays() - set(kept)
            if not bad:
                break
            kept.update({i: _lives(self.entities[i]) for i in bad})
        self.kept = ["%s %d (%s)" % (self.entities[i]["type"], i + 1, ", ".join(dict.fromkeys(t))) for i, t in sorted(kept.items())]
        if b is not self:
            self.points, self.curves, self.cons, self.located = b.points, b.curves, b.cons, b.located
        for p in self.points.values():
            p["x"], p["y"] = float(p["x"]), float(p["y"])
        for c in self.curves:
            if "r" in c:
                c["r"] = float(c["r"])
        for k in self.cons:
            if isinstance(k.get("value"), Live):
                k.update(expr="=" + k["value"].text, value=float(k["value"]))
        return {"points": self.points, "curves": self.curves, "cons": self.cons, **self.more}

    def again(self, fn, picks):
        """The same shapes drawn once more, with fn(number of the shape, value) for every value that has a formula"""
        b = SketchBuilder(env=self.env)
        b.picks, b.owner = picks, {}
        for i, e in enumerate(self.entities):
            b.put(_each_live(e, lambda v: fn(i, v)))
            for x in list(b.points) + [c["id"] for c in b.curves + b.cons]:
                b.owner.setdefault(x, i)
        return b

    def strays(self):
        """Numbers of the shapes that don't land where the same shapes, drawn with slightly other values, have them"""
        import sketchsolve
        live_ones = {i for i, e in enumerate(self.entities) if _lives(e)}
        try:
            t = self.again(lambda i, v: Live(v.alt, v.alt, v.text), self.picks)
        except (AgentError, ValueError, ZeroDivisionError, OverflowError):
            return live_ones
        if [len(t.points), [c["type"] for c in t.curves], [c["type"] for c in t.cons]] != [
                len(self.points), [c["type"] for c in self.curves], [c["type"] for c in self.cons]]:
            return live_ones
        sk = {"points": {k: dict(p, x=float(p["x"]), y=float(p["y"])) for k, p in self.points.items()},
              "curves": [dict(c, r=float(c["r"])) if "r" in c else c for c in self.curves],
              "cons": [dict(c, value=c["value"].alt if isinstance(c["value"], Live) else c["value"]) if "value" in c else c for c in self.cons]}
        if not sketchsolve.solve(sk):
            return live_ones
        tol = 1e-5 * max([1.0] + [abs(float(p[k])) for p in t.points.values() for k in ("x", "y")])
        off = {self.owner[k] for (k, p), q in zip(sk["points"].items(), t.points.values())
               if math.hypot(p["x"] - float(q["x"]), p["y"] - float(q["y"])) > tol}
        off |= {self.owner[c["id"]] for c, q in zip(sk["curves"], t.curves) if "r" in c and abs(c["r"] - float(q["r"])) > tol}
        return (off & live_ones) or (live_ones if off else set())


def _lives(v):
    """the formulas in an entity's values"""
    if isinstance(v, Live):
        return [v.text]
    return [t for x in (v.values() if isinstance(v, dict) else v if isinstance(v, list) else ()) for t in _lives(x)]


def _each_live(v, fn):
    if isinstance(v, Live):
        return fn(v)
    return {k: _each_live(x, fn) for k, x in v.items()} if isinstance(v, dict) else [_each_live(x, fn) for x in v] if isinstance(v, list) else v


# ======================================================================== agent context
AXES = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1]}
FACE_DIRS = {"top": [0, 0, 1], "bottom": [0, 0, -1], "front": [0, -1, 0], "back": [0, 1, 0], "left": [-1, 0, 0], "right": [1, 0, 0],
             "+z": [0, 0, 1], "-z": [0, 0, -1], "+y": [0, 1, 0], "-y": [0, -1, 0], "+x": [1, 0, 0], "-x": [-1, 0, 0]}
PLANE_ALIASES = {"top": "Top", "xy": "Top", "front": "Front", "xz": "Front", "right": "Right", "yz": "Right"}

dot = lambda a, b: sum(x * y for x, y in zip(a, b))
sub = lambda a, b: [x - y for x, y in zip(a, b)]
norm = lambda a: math.sqrt(dot(a, a))
r3 = lambda v: [round(float(x), 3) for x in v]


def active_tab(s):
    """id of the tab a call is about when it names none: this agent's own, whatever tab the user goes to meanwhile"""
    own = getattr(s.host, "active_tab", None)
    return own(s.doc_name, s.doc) if own else s.doc.get("activeTab")


class Session:
    """One tool call against one document."""

    def __init__(self, host, args):
        self.host = host          # provides load/save/list/active/regen/export/screenshot
        self.args = args
        name = args.get("document") or host.active_document()
        if not name:
            name = "Untitled document"
            if name not in host.list_documents():
                host.save_document(name, new_document(name))
        self.doc_name = name
        self.doc = host.load_document(name)
        if self.doc is None:
            raise AgentError("Document %r not found. Call list_documents or create_document." % name)
        incontext.use_doc(self.doc)
        self.studio = self.pick_studio(args.get("part_studio"))
        self._res = None
        self._was = None            # the project as it was before this call, once it is needed

    def pick_studio(self, want):
        studios = [t for t in self.doc["tabs"] if t["type"] == "partStudio"]
        if not studios:
            raise AgentError("This document has no Part Design")
        if not want:
            act = next((t for t in studios if t["id"] == active_tab(self)), None)
            return act or studios[0]
        for t in studios:
            if want in (t["id"], t["name"]):
                return t
        lib = studio_by_id(self.doc, want) or library_item(self.doc, want)
        if lib is not None:
            return lib
        raise AgentError("Part Design %r not found. Available: %s" % (want, ", ".join(t["name"] for t in studios)))

    # -- variables
    def env(self, a=None):
        own = (a or {}).get("vars") or {}
        for k in own:
            if not mathx.valid_name(k):
                raise AgentError("Bad variable name %r" % k)
        try:
            return live.Env(self.studio["features"], own)
        except mathx.MathError as e:
            raise AgentError("vars: %s" % e)

    # -- regeneration
    def result(self, refresh=False):
        if self._res is None or refresh:
            self.waiting = []
            sketchsolve.settle(self.studio["features"])
            self.keep_areas()
            fitted = any(incontext.used_ids(f) for f in self.studio["features"])
            if fitted:
                follow_fits(self, self.studio)
            self._res = self.host.regen(self.studio["features"], self.studio.get("rollback"))
            if fitted and follow_fits(self, self.studio, self._res):
                self._res = self.host.regen(self.studio["features"], self.studio.get("rollback"))
        return self._res

    def keep_areas(self):
        """Projects from before 0.39: a feature learns which curves are round its sketch area, from the model as it was, at the
        moment the sketch first changes (areas.py)"""
        new = [r for r in areas.refs_in(self.studio["features"]) if not r.get("b")]
        if not new:
            return
        if self._was is None:
            self._was = self.host.load_document(self.doc_name) or {"tabs": []}
        old = studio_by_id(self._was, self.studio["id"]) or library_item(self._was, self.studio["id"])
        if not old:
            return
        sketchsolve.settle(old["features"])
        sketchsolve.settle(self.studio["features"])
        shape = lambda st: {f["id"]: json.dumps(f.get("sketch") or f.get("entities"), sort_keys=True) for f in st["features"] if f["type"] == "sketch"}
        a, b = shape(old), shape(self.studio)
        new = [r for r in new if r["sketch"] in a and a[r["sketch"]] != b.get(r["sketch"])]
        if new:
            was = self.host.regen(old["features"], old.get("rollback")).get("sketches")
            for r in new:
                area = areas.find(r, was)
                if area:
                    areas.point_at(r, area)

    def save(self):
        self.keep_areas()
        self.host.save_document(self.doc_name, self.doc)

    def add_feature(self, f, keep_on_error=False):
        for k, v in f.items():      # a number given with a variable keeps its formula
            if isinstance(v, Live):
                f[k] = live.stored(v)
        rb = self.studio.get("rollback")
        if rb is not None and rb < len(self.studio["features"]):
            self.studio["features"].insert(rb, f)
            self.studio["rollback"] = rb + 1
        else:
            self.studio["features"].append(f)
        res = self.result(refresh=True)
        err = res.get("errors", {}).get(f["id"])
        if err and not keep_on_error:
            self.studio["features"].remove(f)
            if rb is not None:
                self.studio["rollback"] = rb
            self._res = None
            raise AgentError("%s failed: %s" % (f["name"], err))
        self.save()
        return self.summary(feature=f, warning=err)

    # -- lookups
    def part_name(self, pid):
        if incontext.is_around(pid):
            return (incontext.source(self.doc, pid) or {}).get("name") or "a part of the assembly"
        if pid in self.studio.get("partNames", {}):
            return self.studio["partNames"][pid]
        p = next((p for p in self.result()["parts"] if p["id"] == pid), None)
        return p["defaultName"] if p else pid

    def find_part(self, sel):
        if isinstance(sel, str) and (sel.lower().startswith("around:") or incontext.is_around(sel)):
            return around_part(self, sel)
        parts = self.result()["parts"]
        if not parts:
            raise AgentError("There are no parts yet")
        if sel in (None, "last"):
            return parts[-1]
        if isinstance(sel, int):
            return parts[sel]
        for p in parts:
            if sel in (p["id"], self.part_name(p["id"])):
                return p
        raise AgentError("Part %r not found. Parts: %s" % (sel, ", ".join("%s (%s)" % (self.part_name(p["id"]), p["id"]) for p in parts)))

    def find_feature(self, sel):
        for f in self.studio["features"]:
            if sel in (f["id"], f.get("name")):
                return f
        raise AgentError("Feature %r not found" % sel)

    def part_ref(self, sel):
        p = self.find_part(sel)
        if incontext.is_around(p["id"]):
            raise AgentError("%s is another part of the assembly: use its faces and edges, it can't be changed or merged from here" % self.part_name(p["id"]))
        return {"kind": "part", "part": p["id"], "key": "P|" + p["id"], "label": self.part_name(p["id"])}

    def parts_refs(self, sels):
        if sels in (None, "all"):
            return [self.part_ref(p["id"]) for p in self.result()["parts"]]
        if not isinstance(sels, list):
            sels = [sels]
        return [self.part_ref(s) for s in sels]

    # -- planes
    def plane_ref(self, spec):
        if isinstance(spec, str):
            if spec.lower() in PLANE_ALIASES:
                n = PLANE_ALIASES[spec.lower()]
                return n, {"kind": "plane", "name": n, "key": "p|" + n, "label": n + " plane"}
            f = self.find_feature(spec)
            if f["type"] != "plane":
                raise AgentError("%r is not a plane" % spec)
            return {"kind": "datum", "id": f["id"]}, {"kind": "plane", "datum": f["id"], "key": "p|" + f["id"], "label": f["name"]}
        if isinstance(spec, dict) and "plane" in spec:
            return self.plane_ref(spec["plane"])
        if isinstance(spec, dict) and "face" in spec:
            fr = self.face_refs(spec.get("part"), spec["face"])
            if len(fr) != 1:
                raise AgentError("The face selector must match exactly one face")
            f = fr[0]
            if not f.get("planar"):
                raise AgentError("Sketch planes must be planar faces")
            return {"kind": "face", "part": f["part"], "c": f["c"], "n": f["n"]}, f
        raise AgentError("Plane must be 'Top', 'Front', 'Right', a plane feature name, or {'part':..., 'face':...}")

    # -- geometry selectors
    def face_refs(self, part_sel, sel):
        p = self.find_part(part_sel)
        faces = p["faces"]
        out = []
        sels = sel if isinstance(sel, list) and (not sel or not isinstance(sel[0], (int, float))) else [sel]
        for s in sels:
            idx = []
            if isinstance(s, str) and s.lower() in FACE_DIRS:
                D = FACE_DIRS[s.lower()]
                cand = [i for i, f in enumerate(faces) if f.get("planar") and dot(f["n"], D) > 0.99]
                if not cand:
                    raise AgentError("No planar face facing %s" % s)
                best = max(dot(faces[i]["c"], D) for i in cand)
                idx = [i for i in cand if abs(dot(faces[i]["c"], D) - best) < 1e-6]
            elif s == "largest":
                idx = [max(range(len(faces)), key=lambda i: faces[i].get("area", 0))]
            elif s == "all":
                idx = list(range(len(faces)))
            elif isinstance(s, dict) and "index" in s:
                idx = [int(s["index"])]
            elif isinstance(s, (list, tuple)) and len(s) == 3:
                idx = [min(range(len(faces)), key=lambda i: norm(sub(faces[i]["c"], s)))]
            else:
                raise AgentError("Unknown face selector %r" % (s,))
            for i in idx:
                f = faces[i]
                out.append({"kind": "face", "part": p["id"], "c": f["c"], "n": f["n"], "planar": f.get("planar", False),
                            "key": "f|%s|%d" % (p["id"], i), "label": "Face of " + self.part_name(p["id"])})
        return out

    def edge_refs(self, part_sel, sel):
        p = self.find_part(part_sel)
        edges = p["edges"]
        bb = p.get("bbox") or [0, 0, 0, 1, 1, 1]
        tol = max(1e-4, 1e-4 * norm(sub(bb[3:], bb[:3])))

        def pts(e):
            v = e["p"]
            return [v[i:i + 3] for i in range(0, len(v), 3)]

        def direction(e):
            ps = pts(e)
            d = sub(ps[-1], ps[0])
            L = norm(d)
            return [x / L for x in d] if L > 1e-9 else None

        sels = sel if isinstance(sel, list) and (not sel or not isinstance(sel[0], (int, float))) else [sel]
        idx = []
        for s in sels:
            if s == "all":
                idx += list(range(len(edges)))
            elif s in ("vertical", "horizontal"):
                for i, e in enumerate(edges):
                    if e.get("kind") == "circle":
                        if s == "horizontal" and abs(abs(e.get("axis", [0, 0, 0])[2]) - 1) < 1e-6:
                            idx.append(i)
                        continue
                    d = direction(e)
                    if d is None:
                        continue
                    if s == "vertical" and abs(abs(d[2]) - 1) < 1e-6:
                        idx.append(i)
                    if s == "horizontal" and abs(d[2]) < 1e-6:
                        idx.append(i)
            elif s == "circular":
                idx += [i for i, e in enumerate(edges) if e.get("kind") == "circle"]
            elif isinstance(s, str) and s.lower() in FACE_DIRS:
                for f in self.face_refs(p["id"], s):
                    for i, e in enumerate(edges):
                        if all(abs(dot(sub(q, f["c"]), f["n"])) < tol * 10 for q in pts(e)):
                            idx.append(i)
            elif isinstance(s, dict) and "index" in s:
                idx.append(int(s["index"]))
            elif isinstance(s, (list, tuple)) and len(s) == 3:
                idx.append(min(range(len(edges)), key=lambda i: norm(sub(edges[i]["c"], s))))
            else:
                raise AgentError("Unknown edge selector %r" % (s,))
        if not idx:
            raise AgentError("The edge selector matched no edges")
        out = []
        for i in dict.fromkeys(idx):
            out.append({"kind": "edge", "part": p["id"], "c": edges[i]["c"], "key": "e|%s|%d" % (p["id"], i),
                        "label": "Edge of " + self.part_name(p["id"])})
        return out

    def direction_ref(self, spec):
        if isinstance(spec, str) and spec.lower() in AXES:
            return {"kind": "axis", "o": [0, 0, 0], "d": AXES[spec.lower()], "key": "axis|" + spec, "label": spec.upper() + " axis"}
        if isinstance(spec, dict) and "direction" in spec:
            return {"kind": "axis", "o": spec.get("origin", [0, 0, 0]), "d": spec["direction"], "key": "axis|custom", "label": "Axis"}
        if isinstance(spec, dict) and "edge" in spec:
            e = self.edge_refs(spec.get("part"), spec["edge"])
            return e[0]
        if isinstance(spec, dict) and "face" in spec:
            return self.face_refs(spec.get("part"), spec["face"])[0]
        raise AgentError("Direction must be 'x'|'y'|'z' (or '-x'...), {'origin':[..],'direction':[..]}, or {'part':..,'edge':..}")

    # -- sketch regions
    def sketch_regions(self, sketch_id):
        sk = next((s for s in self.result()["sketches"] if s["id"] == sketch_id), None)
        if sk is None:
            raise AgentError("Sketch has no regions (is it rolled back or empty?)")
        fr = sk["frame"]
        out = []
        for i, r in enumerate(sk["regions"]):
            c2 = [dot(sub(r["c"], fr["o"]), fr["x"]), dot(sub(r["c"], fr["o"]), fr["y"])]
            out.append({"index": i, "center": [round(c2[0], 3), round(c2[1], 3)], "area": round(r["a"], 3), "_r": r})
        return sk, out

    def region_refs(self, sketch_f, sel):
        sk, regs = self.sketch_regions(sketch_f["id"])
        fr = sk["frame"]

        def inside(r, q):
            v = r["_r"]["verts"]
            P = [[dot(sub(v[i:i + 3], fr["o"]), fr["x"]), dot(sub(v[i:i + 3], fr["o"]), fr["y"])] for i in range(0, len(v), 3)]
            ix = r["_r"]["idx"]
            for t in range(0, len(ix), 3):
                a, b, c = P[ix[t]], P[ix[t + 1]], P[ix[t + 2]]
                d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
                if abs(d) < 1e-12:
                    continue
                l1 = ((b[1] - c[1]) * (q[0] - c[0]) + (c[0] - b[0]) * (q[1] - c[1])) / d
                l2 = ((c[1] - a[1]) * (q[0] - c[0]) + (a[0] - c[0]) * (q[1] - c[1])) / d
                if l1 >= -1e-9 and l2 >= -1e-9 and l1 + l2 <= 1 + 1e-9:
                    return True
            return False

        if sel in (None, "all"):
            chosen = regs
        elif sel == "largest":
            chosen = [max(regs, key=lambda r: r["area"])]
        else:
            chosen = []
            for s in (sel if isinstance(sel, list) else [sel]):
                if isinstance(s, int):
                    chosen.append(regs[s])
                elif isinstance(s, (list, tuple)) and len(s) == 2:
                    hit = [r for r in regs if inside(r, s)]
                    if not hit:
                        raise AgentError("No sketch region contains the point %r. Regions: %s" % (s, [{k: v for k, v in r.items() if k != "_r"} for r in regs]))
                    chosen.append(min(hit, key=lambda r: r["area"]))
                else:
                    raise AgentError("Region selector must be 'all', 'largest', an index, or a sketch point [x, y]")
        if not chosen:
            raise AgentError("The sketch has no closed regions")
        return [{"kind": "region", "sketch": sketch_f["id"], "c": r["_r"]["c"], "a": r["_r"]["a"], **({"b": r["_r"]["b"]} if r["_r"].get("b") else {}),
                 "key": "r|%s|%d" % (sketch_f["id"], r["index"]), "label": sketch_f["name"] + " region"} for r in chosen]

    # -- summaries
    def summary(self, feature=None, warning=None):
        res = self.result()
        out = {"document": self.doc_name, "part_studio": self.studio["name"]}
        if feature:
            out["feature"] = {"id": feature["id"], "name": feature["name"], "type": feature["type"]}
            if warning:
                out["feature"]["warning"] = warning
        out["parts"] = [{"id": p["id"], "name": self.part_name(p["id"]), "volume_mm3": round(p.get("volume", 0), 3),
                         "bbox_min": r3(p["bbox"][:3]) if p.get("bbox") else None, "bbox_max": r3(p["bbox"][3:]) if p.get("bbox") else None}
                        for p in res["parts"]]
        if getattr(self, "waiting", None):
            out["waiting_for_window"] = "%s: an edge they were projected from moved, and they have dimensions or constraints on it. They catch up when the document is open in a Groma window." % ", ".join(self.waiting)
        errs = res.get("errors", {})
        bad = [{"feature": f["name"], "error": errs[f["id"]]} for f in self.studio["features"] if f["id"] in errs]
        if bad:
            out["feature_errors"] = bad
        # after an edit: flag bad geometry right away, so no screenshot or extra call is needed. Never overlaps: that
        # test can take long, so it only runs when it is asked for (check_design with overlaps, or the window's button)
        if feature and 1 < len(res["parts"]) <= 25 and hasattr(self.host, "check_studio"):
            try:
                pn = {p["id"]: self.part_name(p["id"]) for p in res["parts"]}
                fl = [f for f in self.host.check_studio(self.studio["features"], self.studio.get("rollback"), pn, None, False)
                      if f["code"] in ("not_solid", "invalid")]
                if fl:
                    out["flags"] = [f["message"] for f in fl]
            except Exception:
                pass
        return out


# ---------------------------------------------------------------- Library tabs
# A Library tab holds models ("items"), each a small Part Design of its own with parameters. An assembly
# instance of a configured item uses the studio id "<item id>@size=M3;length=12".
def library_items(doc):
    for t in doc.get("tabs", []):
        if t.get("type") == "library":
            for it in t.get("items", []):
                yield t, it


def library_item(doc, sel):
    for t, it in library_items(doc):
        if sel in (it["id"], it.get("name")):
            return it
    return None


def parse_config(cfg):
    out = {}
    for part in (cfg or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def library_values(item, sid):
    """every parameter of a Library instance (the item's own values, then the instance's), numbers as numbers"""
    feats = item.get("features", [])
    std = next((f for f in feats if f.get("type") == "standard"), None)
    var = {f.get("varName"): f.get("expr") for f in feats if f.get("type") == "variable"}
    vals = {}
    for q in item.get("params", []):
        k = q["key"]
        vals[k] = std[k] if std and k in std else var.get(k, q.get("default"))
    vals.update(parse_config(sid.partition("@")[2]))

    def num(v):
        try:
            x = float(v)
            return int(x) if x == int(x) else x
        except (TypeError, ValueError):
            return v
    return {k: num(v) for k, v in vals.items()}


def cfg_str(v):
    """one configuration value as it is written in a configured id (same as the UI's)"""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


def config_id(values):
    return ";".join("%s=%s" % (k, cfg_str(values[k])) for k in sorted(values))


# ---------------------------------------------------------------- configurations
# A Part Design's configuration lives in a "configuration" feature kept first in its feature list:
# {type: "configuration", inputs: [{key, label, type: list|number|bool, options, columns, rows, default, min, max, unit}],
#  values: {key: value}}. values is the configuration shown in its tab. mathx.resolve_features puts the inputs
# into the expression names, and features may carry "suppressedWhen" (an expression). An assembly keeps its own
# inputs in asm["config"] = {inputs, values}; instances may bind configuration values to expressions over them
# (inst["configExpr"]), and instances and mates may have "suppressedWhen"; mates may have "valueExpr".
def config_feature(st):
    return next((f for f in (st or {}).get("features", []) if f.get("type") == "configuration"), None)


def config_inputs(st):
    """inputs of a Part Design or Library item (its configuration, else its Library parameters)"""
    cf = config_feature(st)
    return list(cf.get("inputs") or []) if cf else list((st or {}).get("params") or [])


def typed_value(q, v):
    kind = q.get("type", "number")
    if kind == "bool":
        return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
    if kind == "number":
        try:
            x = float(v)
            return int(x) if x == int(x) else x
        except (TypeError, ValueError):
            return v
    return v


def config_values(st, sid=None):
    """every input's value: the studio's shown configuration (Library: the item's values), then the id's"""
    cf = config_feature(st)
    if cf:
        vals = {q["key"]: (cf.get("values") or {}).get(q["key"], q.get("default")) for q in cf.get("inputs") or []}
        if sid and "@" in str(sid):
            vals.update({k: v for k, v in parse_config(str(sid).partition("@")[2]).items() if k in vals})
        return {q["key"]: typed_value(q, vals[q["key"]]) for q in cf.get("inputs") or []}
    return library_values(st, sid or st.get("id", ""))


def base_studio(doc, sid):
    return studio_by_id(doc, str(sid).partition("@")[0])


def configured_id(doc, sid, values):
    """the studio id for these configuration values (all inputs written out; plain id when it has none)"""
    st = base_studio(doc, sid)
    ins = config_inputs(st)
    if not ins:
        return str(sid).partition("@")[0]
    vals = config_values(st, sid)
    known = {q["key"]: q for q in ins}
    bad = [k for k in values if k not in known]
    if bad:
        raise AgentError("Unknown configuration input(s) %s. Inputs: %s" % (", ".join(bad), ", ".join(known) or "none"))
    vals.update({k: typed_value(known[k], v) for k, v in values.items()})
    return st["id"] + "@" + config_id(vals)


def check_input(q):
    """a configuration input as stored, with its fields checked"""
    k = str(q.get("key") or q.get("name") or "").lstrip("#").strip()
    if not mathx.valid_name(k):
        raise AgentError("%r is not a valid input name (letters, digits, _; not a built-in function)" % k)
    kind = q.get("type") or ("list" if q.get("options") else "number")
    kind = {"checkbox": "bool", "boolean": "bool", "enum": "list"}.get(kind, kind)
    if kind not in ("list", "number", "bool"):
        raise AgentError("Input type must be list, number or bool")
    out = {"key": k, "label": q.get("label") or k.replace("_", " ").capitalize(), "type": kind}
    if kind == "list":
        opts = [str(o) for o in q.get("options") or []]
        if not opts:
            raise AgentError("List input %s needs options" % k)
        out["options"] = opts
        cols = [str(c) for c in q.get("columns") or []]
        rows = q.get("rows") or {}
        for c in cols:
            if not mathx.valid_name(c):
                raise AgentError("%r is not a valid column name" % c)
        if rows and not cols:
            cols = sorted({c for r in rows.values() for c in r})
        if cols:
            out["columns"] = cols
            out["rows"] = {o: {c: (rows.get(o) or {}).get(c, 0) for c in cols} for o in opts}
        out["default"] = str(q.get("default", opts[0]))
        if out["default"] not in opts:
            raise AgentError("Default %r is not one of %s" % (out["default"], opts))
    elif kind == "bool":
        out["default"] = typed_value(out, q.get("default", False))
    else:
        for f in ("min", "max"):       # numbers, or text with units / formulas ('2in', 'width/2')
            if q.get(f) not in (None, ""):
                out[f] = typed_value(out, q[f])
        out["default"] = typed_value(out, q.get("default", out.get("min", 0)))
        if q.get("unit"):
            out["unit"] = {"length": "mm", "angle": "deg"}.get(q["unit"], q["unit"])
    return out


def asm_env(asm):
    cfg = asm.get("config") or {}
    try:
        return mathx.config_env({"inputs": cfg.get("inputs") or [], "values": cfg.get("values") or {}})
    except mathx.MathError as e:
        raise AgentError("Assembly configuration: %s" % e)


def asm_values(asm):
    """an assembly's input values as plain numbers / text (lengths in mm, angles in deg)"""
    try:
        return {k: mathx.plain(v) for k, v in asm_env(asm).items()}
    except mathx.MathError as e:
        raise AgentError("Assembly configuration: %s" % e)


def apply_asm_config(doc, asm):
    """rewrite what the assembly's inputs drive: instance configurations, suppressed instances and mates, mate values"""
    if not (asm.get("config") or {}).get("inputs"):
        return []
    env = asm_env(asm)
    errs = []

    def ev(e, what):
        try:
            return mathx.evaluate(e, env)
        except mathx.MathError as x:
            errs.append("%s: %s" % (what, x))
            return None
    for i in asm.get("instances", []):
        if i.get("configExpr"):
            vals = {k: (ev(v, i["name"]) if isinstance(v, str) and v.startswith("=") else v) for k, v in i["configExpr"].items()}
            try:
                i["studio"] = configured_id(doc, i["studio"], {k: v for k, v in vals.items() if v is not None})
            except AgentError as x:
                errs.append("%s: %s" % (i["name"], x))
        if i.get("suppressedWhen"):
            v = ev(i["suppressedWhen"], i["name"])
            if v is not None:
                i["suppressed"] = bool(v)
    for m in asm.get("mates", []):
        if m.get("suppressedWhen"):
            v = ev(m["suppressedWhen"], m.get("name") or m["id"])
            if v is not None:
                m["suppressed"] = bool(v)
        if m.get("valueExpr"):
            v = ev(m["valueExpr"], m.get("name") or m["id"])
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                m["value"] = float(v)
    return errs


def configure(features, values):
    """the item's features with parameter values applied: a Variable named like a parameter takes its value,
    and so does any feature field with the parameter's name (standard parts)"""
    out = []
    for f in features:
        g = dict(f)
        if g.get("type") == "configuration":     # a Part Design's configuration inputs
            keys = {q.get("key") for q in g.get("inputs") or []}
            g["values"] = dict(g.get("values") or {}, **{k: v for k, v in values.items() if k in keys})
        elif g.get("type") == "variable" and g.get("varName") in values:
            g["expr"] = str(values[g["varName"]])
        elif g.get("type") == "standard":
            for k, v in values.items():
                if k in g and k not in ("id", "type", "name", "kind"):
                    try:
                        g[k] = float(v) if isinstance(g[k], (int, float)) else v
                    except ValueError:
                        g[k] = v
        out.append(g)
    return out


def studio_by_id(doc, sid):
    """a Part Design tab, a Library item, or a configured one ('<id>@k=v;...')"""
    incontext.use_doc(doc)        # whatever is built from it may be fitted to other parts of this document
    if sid is None:
        return None
    t = next((x for x in doc.get("tabs", []) if x["id"] == sid), None)
    if t is not None:
        return t
    base, _, cfg = str(sid).partition("@")
    it = next((x for x in doc.get("tabs", []) if x["id"] == base and x.get("type") == "partStudio"), None) \
        or next((i for _, i in library_items(doc) if i["id"] == base), None)
    if it is None:
        return None
    if not cfg:
        return it
    v = dict(it)
    v.update(id=sid, features=configure(it.get("features", []), parse_config(cfg)), virtual=True)
    return v


incontext.STUDIO = studio_by_id


# ======================================================================== tools
TOOLS = []


def strip_none(d):
    return {k: v for k, v in d.items() if v is not None}


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append({"name": name, "description": description,
                      "inputSchema": {"type": "object", "properties": dict(COMMON, **props), "required": list(required)}, "fn": fn})
        return fn
    return deco


COMMON = {
    "document": {"type": "string", "description": "Document name. Default: the one you worked in last, at first the one open in Groma. Name it: the user and other agents may work in others."},
    "part_studio": {"type": "string", "description": "Part Design name or id. Default: the one that was open when you began."},
}
OP = {"type": "string", "enum": ["new", "add", "remove", "intersect"],
      "description": "new = separate part, add = merge into touching parts, remove = cut, intersect = keep overlap. Default new (add when sketching on a part face)."}
PART = {"description": "Part id, part name, index, or 'last'. Default 'last'. For a reference only (sketch plane, up to face, axis, edges to project): "
                       "'around:<instance name>' is a neighbour in the assembly, see edit_in_place."}
NUM = {"type": ["number", "string"]}        # a number, or "=expression" that goes on following its variables (with_formulas; read it with num)
PARTS = {"description": "List of parts (ids/names), or 'all'."}
EDGES = {"description": "Edge selector: 'all' | 'vertical' | 'horizontal' | 'circular' | a face name ('top','bottom','front','back','left','right') meaning that face's edges | [x,y,z] nearest edge midpoint | {'index': n} | a list of these."}
FACES = {"description": "Face selector: 'top'|'bottom'|'front'|'back'|'left'|'right' (outermost planar face facing that way) | 'largest' | [x,y,z] nearest face centre | {'index': n} | a list of these."}
PLANE = {"description": "'Top' (XY) | 'Front' (XZ) | 'Right' (YZ) | a plane feature name | {'part': ..., 'face': face selector}."}


# with the first answer a new agent gets (server.agent_call)
NEW_AGENT = ("You are new here: before you go on, call get_guide without arguments. It is a short list of GromaCAD's tools by kind of work, and "
             "shows which topic to read for the job at hand.")
# and with the calls work begins with, as one connection can serve several chats
GUIDE_HINT = "get_guide lists the tools by kind of work. Read the topic before you start on it."


@tool("list_documents", "List saved Groma documents and which one is open in the app.", {})
def t_list(host, a):
    return {"documents": host.list_documents(), "open_in_app": host.open_in_app(), "default_for_calls": host.active_document()}


@tool("create_document", "Create a new empty document (one Part Design + one Assembly) and make it the default for later calls. "
      "Names can't start with _ (kept for the app's own files).",
      {"name": {"type": "string"}}, ["name"])
def t_create(host, a):
    name = a["name"].strip()
    if name.startswith("_"):
        raise AgentError("A document name can't start with _ (GromaCAD keeps those names for its own files)")
    if name in host.list_documents():
        raise AgentError("A document named %r already exists" % name)
    host.save_document(name, new_document(name))
    host.set_default_document(name)
    return {"document": name, "created": True, "guide": GUIDE_HINT}


# ---------------------------------------------------------------- project files (.groma) and results files
_PATH_RULE = ("path: only a full path the user gave you in the conversation. Leave it out and GromaCAD shows the "
              "user the system's file dialog to choose the file (the call waits for them; cancelled: {cancelled: true}). "
              "Never make up a path or pick one yourself.")


def _doc_name(host, a):
    name = a.get("document") or host.active_document()
    if not name or name not in host.list_documents():
        raise AgentError("No document %r" % name)
    return name


@tool("project_file_status", "Where a document is saved: its linked .groma project file (if any, with any write-back problem), "
      "which tabs have stored simulation results, and recently used project files.", {})
def t_project_status(host, a):
    return host.project_status(_doc_name(host, a))


@tool("stop_project_file", "Stop saving a document to its .groma project file. The file stays as it is and the document goes on inside GromaCAD.", {})
def t_stop_project(host, a):
    return dict(host.unlink_project(_doc_name(host, a)), document=_doc_name(host, a))


@tool("save_project_file", "Save a document as a .groma project file (one file with the document, its imported model files and the "
      "documents its Derived parts use) that can be kept anywhere and opened on another computer. link=true (default): the "
      "document stays tied to the file and every later change is written to it. link=false: write a copy to send to someone "
      "(the document is not tied to it). Simulation results are left out unless include_results=true (only when the user asks "
      "for them). " + _PATH_RULE + " An existing file is replaced only with overwrite=true, when the user said so.",
      {"path": {"type": "string"}, "link": {"type": "boolean"}, "include_results": {"type": "boolean"},
       "overwrite": {"type": "boolean"}})
def t_save_project(host, a):
    name = _doc_name(host, a)
    cur = (host.project_status(name).get("project_file") or {}).get("path")
    import os
    same = bool(a.get("path") and cur and os.path.normcase(os.path.abspath(os.path.expanduser(a["path"]))) == os.path.normcase(cur))
    p = host.project_path(a.get("path"), "save", name, overwrite=bool(a.get("overwrite")) or same)
    if not p:
        return {"cancelled": True}
    r = host.project_save(name, p, a.get("link", True) is not False, bool(a.get("include_results")))
    r["document"] = name
    return r


@tool("open_project_file", "Open a .groma project file. link=true (default): changes are written back to the file. link=false: "
      "import a copy into GromaCAD's documents and leave the file alone. A file from a newer GromaCAD is always opened as a "
      "copy. Becomes the default document for later calls. " + _PATH_RULE,
      {"path": {"type": "string"}, "link": {"type": "boolean"}})
def t_open_project(host, a):
    p = host.project_path(a.get("path"), "open")
    if not p:
        return {"cancelled": True}
    return host.project_open(p, a.get("link", True) is not False)


@tool("export_simulation_results", "Save a document's stored simulation / generative results as a standalone .gromaresults file, to "
      "send next to a project file (project files leave results out by default). tabs: simulation tab names or ids (default "
      "all with results). " + _PATH_RULE + " An existing file is replaced only with overwrite=true, when the user said so.",
      {"path": {"type": "string"}, "tabs": {"type": "array", "items": {"type": "string"}}, "overwrite": {"type": "boolean"}})
def t_export_results(host, a):
    name = _doc_name(host, a)
    have = host.project_status(name)["stored_results"]
    if not have:
        raise AgentError("%r has no stored simulation results. Run a simulation first." % name)
    tabs = None
    if a.get("tabs"):
        tabs = [r["tab"] for r in have if r["tab"] in a["tabs"] or r["name"] in a["tabs"]]
        if not tabs:
            raise AgentError("None of those tabs have results. With results: %s" % ", ".join(r["name"] for r in have))
    p = host.project_path(a.get("path"), "save", name, results=True, overwrite=bool(a.get("overwrite")))
    if not p:
        return {"cancelled": True}
    r = host.results_export(name, p, tabs)
    r["document"] = name
    return r


@tool("import_simulation_results", "Load a .gromaresults file into the document it was exported from (matched by document id; "
      "results go to the simulation tabs with the same id). force=true loads them into a different document whose tabs match "
      "(only when the user confirms). " + _PATH_RULE,
      {"path": {"type": "string"}, "force": {"type": "boolean"}})
def t_import_results(host, a):
    name = _doc_name(host, a)
    p = host.project_path(a.get("path"), "open", name, results=True)
    if not p:
        return {"cancelled": True}
    r = host.results_import(name, p, bool(a.get("force")))
    r["document"] = name
    return r


@tool("get_document", "Overview of a Part Design: features in order (with errors), parts with volume and bounding box, construction planes. Call this first to orient yourself, then get_guide for the kind of work you are about to do.", {})
def t_get(host, a):
    s = Session(host, a)
    out = s.summary()
    res_f = {f["id"]: f for f in mathx.resolve_features(s.studio["features"])}
    out["features"] = [dict({"id": f["id"], "name": f["name"], "type": f["type"], "suppressed": bool(res_f[f["id"]].get("suppressed"))},
                            **({"suppressed_when": f["suppressedWhen"]} if f.get("suppressedWhen") else {})) for f in s.studio["features"]]
    out["rollback_index"] = s.studio.get("rollback")
    if config_feature(s.studio):
        out["configuration"] = {"inputs": [q["key"] for q in config_inputs(s.studio)], "values": config_values(s.studio)}
    out["part_studios"] = [t["name"] for t in s.doc["tabs"] if t["type"] == "partStudio"]
    out["planes"] = [{"name": f["name"], "id": f["id"]} for f in s.studio["features"] if f["type"] == "plane"]
    res_f = {f["id"]: f for f in mathx.resolve_features(s.studio["features"])}
    out["variables"] = [{"name": f["varName"], "expression": f.get("expr"), "value": res_f[f["id"]].get("value"),
                         **({"unit": res_f[f["id"]]["unit"]} if res_f[f["id"]].get("unit") else {}), "feature": f["name"]} for f in s.studio["features"] if f["type"] == "variable"]
    fn = {f["id"]: f["name"] for f in s.doc.get("folders") or []}
    out["tabs"] = [dict({"name": t["name"], "id": t["id"], "type": {"partStudio": "part_studio"}.get(t["type"], t["type"])},
                        **({"folder": fn[t["folder"]]} if fn.get(t.get("folder")) else {})) for t in s.doc["tabs"]]
    if fn:
        out.update(folders_summary(s.doc))
    out["versions"] = [v["name"] for v in s.doc.get("versions", [])]
    out["guide"] = GUIDE_HINT
    return out


@tool("get_part_geometry", "Faces and edges of one part (centres, normals, kinds, lengths) so you can pick precise selectors.", {"part": PART})
def t_geom(host, a):
    s = Session(host, a)
    p = s.find_part(a.get("part"))
    faces = [{"index": i, "center": r3(f["c"]), "normal": r3(f["n"]), "planar": f.get("planar"), "area": round(f.get("area", 0), 3)} for i, f in enumerate(p["faces"])]
    edges = []
    for i, e in enumerate(p["edges"]):
        d = {"index": i, "midpoint": r3(e["c"]), "kind": e.get("kind", "other"), "length": round(e.get("len", 0), 3)}
        if e.get("kind") == "circle":
            d.update(center=r3(e["center"]), axis=r3(e["axis"]), radius=e.get("r"))
        if e.get("kind") == "line":
            d.update(start=r3(e["a"]), end=r3(e["b"]))
        edges.append(d)
    return {"part": p["id"], "name": s.part_name(p["id"]), "faces": faces, "edges": edges}


@tool("get_feature", "Raw JSON of one feature (same format the app stores). Useful before update_feature.", {"feature": {"type": "string"}}, ["feature"])
def t_getf(host, a):
    return Session(host, a).find_feature(a["feature"])


SKETCH_ENTITY_DOC = (
    "List of shapes in sketch coordinates (mm). Types: "
    "{type:'rect', x, y, w, h} (corner) or {type:'rect', cx, cy, w, h} (centred); "
    "{type:'circle', cx, cy, r} (or d); {type:'line', x1, y1, x2, y2}; "
    "{type:'polyline', points:[[x,y],...], closed:true}; {type:'arc', cx, cy, r, start, end} (degrees, counter-clockwise); "
    "{type:'polygon', cx, cy, r, sides, rotation}; {type:'slot', x1, y1, x2, y2, width}; "
    "{type:'ellipse', cx, cy, rx, ry, angle}; {type:'spline', points:[[x,y],...], closed}; {type:'point', x, y} (e.g. a hole position); "
    "{type:'text', text, x, y (start of the baseline), height (of a capital letter), font:'Heebo|Regular' (also 'Heebo|Bold', "
    "'Allerta Stencil|Regular' or any TrueType font of the computer as 'Family|Style'), angle, align:'left'|'center'}: the whole text is one region. "
    "Corner cuts, listed after the shape they change: {type:'fillet', at:[x,y] or [[x,y],...], r} rounds corners of straight lines, "
    "{type:'chamfer', at, d} (or d1, d2) cuts them off; other sizes stay corner to corner. "
    "Math curves: {type:'airfoil', naca:'2412' (4-digit) or coords:[[x,y],...] (any .dat order), chord, x, y (pivot position), "
    "angle (deg, CCW), pivot (fraction of chord, default 0.25), mirror (leading edge toward +x; default it points to -x)}; "
    "{type:'parametric', fx:'expr of t', fy:'expr of t', t0, t1, samples, closed}; {type:'function', f:'expr of x', x0, x1, samples}. "
    "Math curves become splines held by a Fix constraint. Any number may be an expression string over document variables "
    "and the call's 'vars', e.g. 'r/2' or 'cosd(30)*L': the size becomes a dimension with that formula, so the sketch follows when the variable changes. Angles, polygon sides and "
    "math curves can't follow: the answer then says so in does_not_follow. "
    "{type:'use', part, edges: edge selector} projects edges of a part into the sketch as fixed curves; with a part 'around:<instance>' "
    "(edit_in_place) they follow that part when it changes. "
    "Add construction:true for construction geometry. Nested closed shapes make holes (a circle inside a rect = plate with a hole).")
VARS = {"type": "object", "description": "Extra named numbers for expressions in this call only, e.g. {'r': 12}."}


def _say_kept(out, *builders):
    """Name in the answer what doesn't follow its variable"""
    kept = [t for b in builders for t in b.kept + list(getattr(b.env, "once", ()))]
    if kept:
        out["does_not_follow"] = ("Kept as plain numbers, so these will NOT follow when a variable changes (call update_sketch after a change): "
                                  + "; ".join(dict.fromkeys(kept)))


@tool("create_sketch", "Create a sketch from simple shapes. The sketch gets real constraints and editable dimensions, exactly like one drawn by hand. Returns the closed regions you can extrude. Shapes, selectors and examples: get_guide topic 'sketches'.",
      {"plane": PLANE, "entities": {"type": "array", "items": {"type": "object"}, "description": SKETCH_ENTITY_DOC},
       "vars": VARS, "name": {"type": "string"}}, ["plane", "entities"])
def t_sketch(host, a):
    s = Session(host, a)
    plane, ref = s.plane_ref(a["plane"])
    b = SketchBuilder(env=s.env(a))
    for e in a["entities"]:
        if e.get("type") != "use":
            b.add(e)
    f = {"id": uid("F"), "type": "sketch", "name": a.get("name") or next_name(s.studio, "Sketch"), "plane": plane,
         "sketch": b.result(), "visible": True}
    use_edges(s, f, a["entities"])
    out = s.add_feature(f)
    _say_kept(out, b)
    _, regs = s.sketch_regions(f["id"])
    out["regions"] = [{k: v for k, v in r.items() if k != "_r"} for r in regs]
    out["sketch_frame"] = next(x["frame"] for x in s.result()["sketches"] if x["id"] == f["id"])
    return out


@tool("update_sketch", "Replace a sketch's shapes (keeps its plane). Features built on it update automatically.",
      {"sketch": {"type": "string"}, "entities": {"type": "array", "items": {"type": "object"}, "description": SKETCH_ENTITY_DOC},
       "vars": VARS}, ["sketch", "entities"])
def t_upsketch(host, a):
    s = Session(host, a)
    f = s.find_feature(a["sketch"])
    if f["type"] != "sketch":
        raise AgentError("%r is not a sketch" % a["sketch"])
    b = SketchBuilder(env=s.env(a))
    for e in a["entities"]:
        if e.get("type") != "use":
            b.add(e)
    old = f["sketch"]
    new = b.result()
    if old.get("pictures"):
        new["pictures"] = old["pictures"]
    use_edges(s, dict(f, sketch=new), a["entities"])
    # keep construction lines other features use (e.g. a revolve axis), with their own constraints
    used = set()
    for g in s.studio["features"]:
        for v in g.values():
            for r in (v if isinstance(v, list) else [v]):
                if isinstance(r, dict) and r.get("sketch") == f["id"] and r.get("entity"):
                    used.add(r["entity"])
    keep = [c for c in old.get("curves", []) if c["id"] in used and c.get("construction")]
    if keep:
        ids = {c["id"] for c in keep}
        for c in keep:
            for k in ("p1", "p2", "c", "s", "e"):
                if k in c and c[k] != "O":
                    ids.add(c[k])
                    new["points"][c[k]] = old["points"][c[k]]
        new["curves"] += keep
        ids.add("O")
        refk = ("l", "c", "c1", "c2", "l1", "l2", "p", "q", "pt", "p1", "p2")
        new["cons"] += [k for k in old.get("cons", []) if all(k[x] in ids for x in refk if x in k)]
    f["sketch"] = new
    s.keep_areas()
    drawn = [r for r in areas.refs_in(s.studio["features"]) if r["sketch"] == f["id"] and r.get("b")]
    for r in drawn:             # all curves are new ones: the area most alike is meant, and its curves count from now on
        r["b"] = {"k": r["b"]["k"]}
    res = s.result(refresh=True)
    if f["id"] in res.get("errors", {}):
        f["sketch"] = old
        raise AgentError("Sketch failed: " + res["errors"][f["id"]])
    for r in drawn:
        area = areas.find(r, res.get("sketches"))
        if area:
            areas.point_at(r, area)
    s.save()
    out = s.summary(feature=f)
    _say_kept(out, b)
    _, regs = s.sketch_regions(f["id"])
    out["regions"] = [{k: v for k, v in r.items() if k != "_r"} for r in regs]
    return out


REGIONS = {"description": "'all' | 'largest' | region index | [x,y] point inside the region (sketch coordinates) | a list of these. A point inside a hole selects the hole."}
BODY = {"type": "string", "enum": ["solid", "surface"],
        "description": "surface: make an open surface body (no volume) instead of a solid; operation is ignored. Thicken or knit it later."}
CURVES = {"description": "Surface mode only: the sketch's curves to use instead of regions: 'all' or a list of curve ids (open curves are fine)."}


def space_curve_refs(s, f):
    """Refs to the curves a curve_through_points, project_curve or intersection_curve feature made."""
    made = next((k for k in s.result()["sketches"] if k["id"] == f["id"]), None)
    if not made or not made.get("curves"):
        raise AgentError("%s has no curves (is it rolled back or failing?)" % f["name"])
    return [{"kind": "skcurve", "sketch": f["id"], "entity": c["entity"], "key": "l|%s|%s" % (f["id"], c["entity"]), "label": f["name"]}
            for c in made["curves"]]


def path_refs(s, spec):
    """Curves to follow or project: a sketch / helix / 3D curve name, {'sketch', 'curves': [ids]}, {'part', 'edges'}, or a list."""
    out = []
    for it in spec if isinstance(spec, list) else [spec]:
        if isinstance(it, dict) and ("edges" in it or "edge" in it):
            out += s.edge_refs(it.get("part"), it.get("edges", it.get("edge")))
        else:
            f = s.find_feature(it["sketch"] if isinstance(it, dict) else it)
            out += space_curve_refs(s, f) if f["type"] in SPACE_CURVES else curve_refs(f, it.get("curves", "all") if isinstance(it, dict) else "all")
    return out


SPACE_CURVES = ("curvePoints", "projectCurve", "intersectCurve")
PATH = {"description": "Curves: a sketch, helix or 3D curve feature name (all its curves), {'sketch':..., 'curves': [curve ids]}, "
                       "{'part':..., 'edges': edge selector}, or a list of these."}


def curve_refs(sk, sel):
    """Sketch curve refs (as the app makes them) for a sketch feature, or a Helix feature's curve."""
    if "sketch" not in sk and sk.get("type") != "helix":
        raise AgentError("%s is not a sketch or helix" % sk.get("name"))
    if sk.get("type") == "helix":
        return [{"kind": "skcurve", "sketch": sk["id"], "entity": "helix", "key": "l|%s|helix" % sk["id"], "label": sk["name"]}]
    curves = [c for c in sk["sketch"]["curves"] if not c.get("construction")]
    if sel not in (None, "all"):
        ids = sel if isinstance(sel, list) else [sel]
        curves = [c for c in curves if c["id"] in ids]
        if len(curves) != len(ids):
            raise AgentError("Unknown curve id in %r (see get_feature on the sketch)" % (sel,))
    if not curves:
        raise AgentError("No curves selected")
    return [{"kind": "skline" if c["type"] == "line" else "skcurve", "sketch": sk["id"], "entity": c["id"],
             "key": "l|%s|%s" % (sk["id"], c["id"]), "label": "Curve of " + sk["name"]} for c in curves]


def _surface_inputs(s, sk, a):
    return curve_refs(sk, a["curves"]) if a.get("curves") is not None else s.region_refs(sk, a.get("regions", "all"))


ENDS = {"blind": "blind", "symmetric": "symmetric", "up_to_next": "upToNext", "up_to_face": "upToFace", "through_all": "throughAll"}
UP_TO = {"description": "With end 'up_to_face': 'Top' | 'Front' | 'Right' | a plane feature name | {'part': ..., 'face': face selector} (flat or round)."}


def signed(key, flip, v):
    """A field whose dialog takes no minus sign, and its flip. With a variable the sign stays in the number: it can change later."""
    v = num(v)
    return {key: v, flip: False} if isinstance(v, Live) else {key: abs(v), flip: v < 0}


def _end_ref(s, spec):
    if spec is None:
        raise AgentError("end 'up_to_face' needs up_to: a plane or {'part':..., 'face':...}")
    if isinstance(spec, dict) and "face" in spec:
        fr = s.face_refs(spec.get("part"), spec["face"])
        if len(fr) != 1:
            raise AgentError("up_to must match exactly one face")
        return fr[0]
    return s.plane_ref(spec)[1]


def _extrude_end(s, a, k, default="blind"):
    """The end-type fields of an extrude from {end, depth, up_to, end_offset}; k = '' or '2' (the second direction)."""
    end = a.get("end") or default
    if end not in ENDS or (k and end == "symmetric"):
        raise AgentError("end must be one of %s" % ", ".join(e for e in ENDS if not (k and e == "symmetric")))
    if end in ("blind", "symmetric") and not a.get("depth"):
        raise AgentError("depth is required when end is %r" % end)
    out = {"endType" + k: ENDS[end], "depth" + k: num(a.get("depth") or 25)}
    if end == "up_to_face":
        out.update({"endRef" + k: _end_ref(s, a.get("up_to")), "endOffset" + k: num(a.get("end_offset") or 0)})
    return out


@tool("extrude", "Extrude sketch regions into a solid (or add/cut/intersect). For screw holes and other drilled holes use hole.",
      {"sketch": {"type": "string", "description": "Sketch name or id"}, "regions": REGIONS,
       "depth": {"type": ["number", "string"], "description": "mm"}, "end": {"type": "string", "enum": list(ENDS)},
       "up_to": UP_TO, "end_offset": {"type": ["number", "string"], "description": "With end 'up_to_face': stop this many mm short of the face (negative: past it)."},
       "second": {"type": "object", "description": "Also extrude the other way: {end: 'blind'|'up_to_next'|'up_to_face'|'through_all', depth, up_to, end_offset}."},
       "start_offset": {"type": ["number", "string"], "description": "Start this far from the sketch, mm along the extrude direction."},
       "draft_angle": {"type": ["number", "string"], "description": "Lean the walls by this many degrees: positive narrows away from the sketch, negative widens."},
       "reverse": {"type": "boolean", "description": "Extrude against the sketch normal. Default false, except remove/intersect from a face sketch, which default to cutting into the part."}, "operation": OP,
       "body": BODY, "curves": CURVES, "name": {"type": "string"}},
      ["sketch"])
def t_extrude(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    surf = a.get("body") == "surface"
    regs = _surface_inputs(s, sk, a) if surf else s.region_refs(sk, a.get("regions", "all"))
    on_face = isinstance(sk.get("plane"), dict) and sk["plane"].get("kind") == "face"
    op = a.get("operation") or ("add" if on_face else "new")
    # on a face the normal points out of the part: cuts go into it unless told otherwise
    reverse = a["reverse"] if "reverse" in a else (on_face and op in ("remove", "intersect"))
    f = {"id": uid("F"), "type": "extrude", "name": a.get("name") or next_name(s.studio, "Extrude"), "op": op,
         "flip": bool(reverse), "regions": regs, "mergeAll": True, "targets": [], **_extrude_end(s, a, "")}
    if surf:
        if f["endType"] not in ("blind", "symmetric") or a.get("second") or a.get("draft_angle") or a.get("start_offset"):
            raise AgentError("A surface extrude takes a depth with end 'blind' or 'symmetric' only")
        f["body"] = "surface"
    if a.get("second"):
        if f["endType"] == "symmetric":
            raise AgentError("second does not go with end 'symmetric'")
        f.update(second=True, **_extrude_end(s, a["second"], "2"))
    if a.get("start_offset"):
        f.update(offsetStart=True, startOffset=num(a["start_offset"]))
    if a.get("draft_angle"):
        f.update(draft=True, **signed("draftAngle", "draftFlip", a["draft_angle"]))
    return s.add_feature(f)


@tool("revolve", "Revolve sketch regions around an axis line given in the same sketch's coordinates.",
      {"sketch": {"type": "string"}, "regions": REGIONS,
       "axis": {"type": "array", "items": {"type": "array"}, "description": "[[x1,y1],[x2,y2]] two points on the axis, sketch coordinates"},
       "angle": {"type": ["number", "string"], "description": "Degrees, default 360"}, "operation": OP, "body": BODY, "curves": CURVES, "name": {"type": "string"}},
      ["sketch", "axis"])
def t_revolve(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    (x1, y1), (x2, y2) = [[num(v) for v in p] for p in a["axis"]]
    ang = num(a.get("angle", 360))
    regions = None if a.get("body") == "surface" and a.get("curves") is not None else s.region_refs(sk, a.get("regions", "all"))
    # the axis is a real sketch line, as in the app: reuse a line on it, else add a construction line
    pts = sk["sketch"]["points"]
    P = lambda i: (pts[i]["x"], pts[i]["y"])
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy)
    if L < 1e-9:
        raise AgentError("axis needs two different points")
    on_axis = lambda q: abs((q[0] - x1) * dy - (q[1] - y1) * dx) / L < 1e-6
    line = next((c for c in sk["sketch"]["curves"] if c["type"] == "line" and on_axis(P(c["p1"])) and on_axis(P(c["p2"]))), None)
    if line is None:
        b = SketchBuilder(sk["sketch"])
        b.located = {}
        b.located.update({k: True for k in sk["sketch"]["points"]})
        before = {c["id"] for c in b.curves}
        b.s_polyline({"points": [[x1, y1], [x2, y2]]}, True)
        sk["sketch"] = b.result()
        line = next(c for c in b.curves if c["id"] not in before)
        s._res = None
    pa, pb = sk["sketch"]["points"][line["p1"]], sk["sketch"]["points"][line["p2"]]
    f = {"id": uid("F"), "type": "revolve", "name": a.get("name") or next_name(s.studio, "Revolve"), "op": a.get("operation", "new"),
         "revType": "full" if not isinstance(ang, Live) and abs(abs(ang) - 360) < 1e-9 else "one", **signed("angle", "flip", ang),
         "regions": regions if regions is not None else [r for r in curve_refs(sk, a["curves"]) if r["entity"] != line["id"]],
         "mergeAll": True, **({"body": "surface"} if a.get("body") == "surface" else {}),
         "axis": {"kind": "skline", "sketch": sk["id"], "entity": line["id"], "a": [pa["x"], pa["y"]], "b": [pb["x"], pb["y"]],
                  "key": "l|%s|%s" % (sk["id"], line["id"]), "label": "Line of " + sk["name"]}}
    return s.add_feature(f)


SIZE_OR_MAX = {"type": ["number", "string"], "description": "Size in mm, or 'max' for the largest size that still builds on these edges (found by bisection on the kernel)."}


def _edge_max(host, s, feats, index):
    if not hasattr(host, "max_edge_size"):
        raise AgentError("Finding the largest size needs the FreeCAD engine")
    r = host.max_edge_size(feats, index)
    if r.get("error"):
        raise AgentError(r["error"])
    return r


def _add_edge_feature(host, s, f, key, value):
    """Add a fillet/chamfer; value 'max' picks the largest size that builds."""
    if isinstance(value, str) and value.strip().lower() == "max":
        f.update({k: live.stored(v) for k, v in f.items()})
        f[key] = 1.0
        rb = s.studio.get("rollback")
        feats = list(s.studio["features"])
        idx = rb if rb is not None and rb < len(feats) else len(feats)
        feats.insert(idx, f)
        r = _edge_max(host, s, feats, idx)
        f[key] = r["max"]
        out = s.add_feature(f)
        out["max_size"] = {"value": r["max"], "fails_at": r.get("limit"), "complete": r.get("complete")}
        return out
    f[key] = num(value)
    return s.add_feature(f)


@tool("hole", "Drill holes into the parts: simple, counterbore or countersink, for a metric screw to pass through, tapped (drilled for the "
      "thread, which is not modelled) or a custom diameter. Positions are the points or circles of a sketch, usually on the part's face "
      "(create_sketch with {type:'point', x, y} entities). Holes go into the material from the sketch.",
      {"sketch": {"type": "string", "description": "Sketch with the positions"},
       "points": {"description": "'all' (default: every point of the sketch, or its circles when it has no points) or a list of point / circle ids"},
       "style": {"type": "string", "enum": ["simple", "counterbore", "countersink"]},
       "size": {"type": "string", "description": "M2, M2.5, M3, M4, M5, M6, M8, M10, M12, M16 or M20. Leave out for a custom diameter."},
       "tapped": {"type": "boolean", "description": "With size: the tapping drill instead of a clearance hole"},
       "fit": {"type": "string", "enum": ["close", "normal", "loose"]}, "diameter": {"type": ["number", "string"], "description": "Custom diameter, mm"},
       "end": {"type": "string", "enum": ["through_all", "blind", "up_to_next"], "description": "Default through_all, or blind when depth is given"},
       "depth": {"type": ["number", "string"]}, "flat_bottom": {"type": "boolean"}, "tip_angle": {"type": ["number", "string"], "description": "Drill tip, default 118"},
       "cb_diameter": {"type": ["number", "string"]}, "cb_depth": {"type": ["number", "string"]}, "cs_diameter": {"type": ["number", "string"]}, "cs_angle": {"type": ["number", "string"]},
       "parts": {"description": "Only these parts (default: every part the holes meet)"}, "reverse": {"type": "boolean"}, "name": {"type": "string"}}, ["sketch"])
def t_hole(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    if sk.get("type") != "sketch":
        raise AgentError("%s is not a sketch" % sk.get("name"))
    data = sk.get("sketch") or {}
    pts = {k: ("skpoint", p) for k, p in data.get("points", {}).items() if p.get("standalone")}
    rounds = {c["id"]: ("skcurve", c) for c in data.get("curves", []) if c["type"] in ("circle", "arc")}
    want = a.get("points", "all")
    if want in (None, "all"):
        ids = list(pts) or [k for k, (_, c) in rounds.items() if not c.get("construction")]
    else:
        ids = want if isinstance(want, list) else [want]
    known = {**pts, **rounds}
    if not ids or any(i not in known for i in ids):
        raise AgentError("The sketch needs points or circles for the holes (points: %s; circles: %s)" % (list(pts), list(rounds)))
    locs = [{"kind": known[i][0], "sketch": sk["id"], "entity": i, "key": "l|%s|%s" % (sk["id"], i),
             "label": ("Point" if known[i][0] == "skpoint" else "Circle") + " of " + sk["name"],
             **({"p": [known[i][1]["x"], known[i][1]["y"]]} if known[i][0] == "skpoint" else {})} for i in ids]
    if a.get("size") and a.get("diameter"):
        raise AgentError("Give size or diameter, not both")
    if not a.get("size") and not a.get("diameter"):
        raise AgentError("Give a size (M5) or a diameter")
    end = a.get("end") or ("blind" if a.get("depth") else "through_all")
    if end not in ("through_all", "blind", "up_to_next"):
        raise AgentError("end must be through_all, blind or up_to_next")
    if end == "blind" and not a.get("depth"):
        raise AgentError("A blind hole needs a depth")
    f = {"id": uid("F"), "type": "hole", "name": a.get("name") or next_name(s.studio, "Hole"), "style": a.get("style") or "simple",
         "sizing": "custom" if a.get("diameter") else "tapped" if a.get("tapped") else "clearance", "size": a.get("size") or "M5",
         "fit": a.get("fit") or "normal", "diameter": num(a.get("diameter") or 5), "locations": locs, "endType": ENDS[end],
         "depth": num(a.get("depth") or 10), "flatBottom": bool(a.get("flat_bottom")), "tipAngle": num(a.get("tip_angle") or 118),
         "flip": bool(a.get("reverse")), "startAtSketch": False, "mergeAll": True, "targets": []}
    head = {"counterbore": (("cb_diameter", "cbDiameter"), ("cb_depth", "cbDepth")), "countersink": (("cs_diameter", "csDiameter"), ("cs_angle", "csAngle"))}
    keys = head.get(f["style"], ())
    if any(a.get(k) for k, _ in keys):
        if f["sizing"] != "custom" and not all(a.get(k) for k, _ in keys if k != "cs_angle"):
            raise AgentError("Give %s together, or neither for the standard size" % " and ".join(k for k, _ in keys))
        f["customHead"] = True
        f.update({key: num(a[k]) for k, key in keys if a.get(k)})
    if a.get("parts") not in (None, "all"):
        f.update(mergeAll=False, targets=[r["part"] for r in s.parts_refs(a["parts"])])
    return s.add_feature(f)


@tool("draft", "Lean side faces of a part by an angle (so it comes out of a mould). The faces turn about the neutral plane, where the part keeps "
      "its size, and lean in along that plane's normal; reverse leans them the other way. Faces joined by round corners lean together. "
      "Draft before adding other fillets.",
      {"part": PART, "faces": FACES, "neutral": PLANE, "angle": {"type": ["number", "string"], "description": "Degrees"}, "reverse": {"type": "boolean"},
       "name": {"type": "string"}}, ["faces", "neutral", "angle"])
def t_draft(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "draft", "name": a.get("name") or next_name(s.studio, "Draft"), "neutral": s.plane_ref(a["neutral"])[1],
         "faces": s.face_refs(a.get("part"), a["faces"]), "angle": num(a["angle"]), "flip": bool(a.get("reverse"))}
    return s.add_feature(f)


@tool("rib", "A thin wall from an open sketch line or curve that runs on until it meets the part and fills the space up to the part's walls. "
      "direction 'sketch' (default): it grows in the sketch plane, e.g. a gusset in a corner, from a sketch on a plane through the corner. "
      "'normal': it grows square to the sketch, e.g. stiffeners across a tray, from a sketch above its floor.",
      {"sketch": {"type": "string"}, "curves": {"description": "'all' (default) or a list of curve ids"}, "thickness": {"type": ["number", "string"]},
       "direction": {"type": "string", "enum": ["sketch", "normal"]}, "reverse": {"type": "boolean"}, "name": {"type": "string"}}, ["sketch", "thickness"])
def t_rib(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "rib", "name": a.get("name") or next_name(s.studio, "Rib"), "profile": curve_refs(s.find_feature(a["sketch"]), a.get("curves", "all")),
         "thickness": num(a["thickness"]), "direction": a.get("direction") or "sketch", "flip": bool(a.get("reverse"))}
    return s.add_feature(f)


@tool("fillet", "Round edges of a part. end_radius makes the radius change evenly along each edge, from radius at its left, front or lower end "
      "(the end with the smaller X, Y or Z) to end_radius at the other; reverse swaps the ends.",
      {"part": PART, "edges": EDGES, "radius": SIZE_OR_MAX, "end_radius": {"type": ["number", "string"]}, "reverse": {"type": "boolean"}, "name": {"type": "string"}},
      ["edges", "radius"])
def t_fillet(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "fillet", "name": a.get("name") or next_name(s.studio, "Fillet"), "edges": s.edge_refs(a.get("part"), a["edges"]),
         "tangentPropagation": True}
    if a.get("end_radius"):
        if isinstance(a["radius"], str):
            raise AgentError("A variable fillet needs a number for radius")
        f.update(variable=True, radius2=num(a["end_radius"]), flip=bool(a.get("reverse")))
    return _add_edge_feature(host, s, f, "radius", a["radius"])


@tool("chamfer", "Bevel edges of a part. chamfer_type 'equal' (default), 'two_distance' (distance along one face, "
      "distance2 along the other) or 'distance_angle' (distance along one face, angle in degrees from it). The first "
      "distance runs along a selected face, or along one face of each picked edge; flip: true swaps sides. "
      "distance 'max' picks the largest first distance that builds.",
      {"part": PART, "edges": EDGES, "distance": SIZE_OR_MAX,
       "chamfer_type": {"type": "string", "enum": ["equal", "two_distance", "distance_angle"]},
       "distance2": {"type": ["number", "string"]}, "angle": {"type": ["number", "string"]}, "flip": {"type": "boolean"},
       "name": {"type": "string"}}, ["edges", "distance"])
def t_chamfer(host, a):
    s = Session(host, a)
    ct = {"equal": "equal", "two_distance": "twoDistance", "distance_angle": "distanceAngle"}.get(a.get("chamfer_type") or "equal")
    if ct is None:
        raise AgentError("chamfer_type must be equal, two_distance or distance_angle")
    f = {"id": uid("F"), "type": "chamfer", "name": a.get("name") or next_name(s.studio, "Chamfer"), "edges": s.edge_refs(a.get("part"), a["edges"]),
         "chamferType": ct, "flip": bool(a.get("flip"))}
    if ct == "twoDistance":
        f["distance2"] = num(a.get("distance2", a["distance"] if not isinstance(a["distance"], str) else 1.0))
    if ct == "distanceAngle":
        f["angle"] = num(a.get("angle", 45))
    return _add_edge_feature(host, s, f, "distance", a["distance"])


@tool("max_edge_size", "Largest radius (fillet) or distance (chamfer) that still builds for an existing fillet or chamfer feature. "
      "Read-only; set it with update_feature.", {"feature": {"type": "string", "description": "Fillet or chamfer feature id or name"}}, ["feature"])
def t_max_edge_size(host, a):
    s = Session(host, a)
    f = s.find_feature(a["feature"])
    if f.get("type") not in ("fillet", "chamfer"):
        raise AgentError("%s is not a fillet or chamfer" % f.get("name"))
    r = _edge_max(host, s, s.studio["features"], s.studio["features"].index(f))
    key = "radius" if f["type"] == "fillet" else "distance"
    return {"feature": f["name"], "current": f.get(key), "max": r["max"], "fails_at": r.get("limit"),
            "complete": r.get("complete"), "seconds": r.get("seconds")}


@tool("shell", "Hollow a part, removing the selected faces.", {"part": PART, "faces": FACES, "thickness": {"type": ["number", "string"]},
      "outward": {"type": "boolean"}, "name": {"type": "string"}}, ["faces", "thickness"])
def t_shell(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "shell", "name": a.get("name") or next_name(s.studio, "Shell"), "faces": s.face_refs(a.get("part"), a["faces"]),
         "thickness": num(a["thickness"]), "outward": bool(a.get("outward"))}
    return s.add_feature(f)


POINT = {"description": "A point: {'part':..., 'edge': selector} (edge midpoint, or the centre of a circular edge), {'part':..., 'face': selector} (face centre), or a plane name."}


@tool("create_plane", "Construction plane. type 'offset' (default): offset from a plane or planar face. 'through_point': parallel to 'from', "
      "through 'point'. 'mid': halfway between 'from' and 'to' (e.g. the middle of a wall). 'line_angle': through a straight edge "
      "('line'), rotated 'angle' degrees from 'from' (default horizontal). 'normal_to_edge': perpendicular to an edge ('line') at "
      "'position' percent along it (sweep profiles). 'three_points': through 'points' (three point selectors). Use its name as a sketch plane.",
      {"type": {"type": "string", "enum": ["offset", "through_point", "mid", "line_angle", "normal_to_edge", "three_points"]},
       "from": PLANE, "offset": {"type": ["number", "string"]}, "to": PLANE, "point": POINT, "points": {"type": "array", "items": {"type": "object"}},
       "line": {"description": "{'part':..., 'edge': selector} for a straight edge"}, "angle": {"type": ["number", "string"]},
       "position": {"type": ["number", "string"], "description": "0-100, default 50"}, "flip_normal": {"type": "boolean"}, "name": {"type": "string"}})
def t_plane(host, a):
    s = Session(host, a)
    typ = a.get("type", "offset")

    def pt(spec):
        if isinstance(spec, str):
            return s.plane_ref(spec)[1]
        if isinstance(spec, dict) and "edge" in spec:
            e = s.edge_refs(spec.get("part"), spec["edge"])[0]
            return e
        if isinstance(spec, dict) and "face" in spec:
            return s.face_refs(spec.get("part"), spec["face"])[0]
        raise AgentError("A point must be {'part','edge'}, {'part','face'} or a plane name")
    f = {"id": uid("F"), "type": "plane", "name": a.get("name") or next_name(s.studio, "Plane"), "flipNormal": bool(a.get("flip_normal"))}
    if typ == "offset":
        _, ref = s.plane_ref(a["from"])
        off = num(a.get("offset", 0))
        f.update(planeType="offset", ref=ref, offset=off, flip=False)
    elif typ == "through_point":
        f.update(planeType="planePoint", ref=s.plane_ref(a["from"])[1], point=pt(a["point"]))
    elif typ == "mid":
        f.update(planeType="midPlane", ref=s.plane_ref(a["from"])[1], ref2=s.plane_ref(a["to"])[1])
    elif typ == "line_angle":
        ang = num(a.get("angle", 0))
        f.update(planeType="lineAngle", line=pt(a["line"]), angle=ang, flip=False,
                 ref=s.plane_ref(a["from"])[1] if a.get("from") else None)
    elif typ == "normal_to_edge":
        f.update(planeType="pointNormal", line=pt(a["line"]), position=num(a.get("position", 50)))
    elif typ == "three_points":
        pts = a.get("points") or []
        if len(pts) != 3:
            raise AgentError("three_points needs exactly three points")
        f.update(planeType="threePoint", points=[pt(p) for p in pts])
    else:
        raise AgentError("Unknown plane type %r" % typ)
    return s.add_feature(f)


SEED = {
    "parts": dict(PARTS, description="Parts to repeat: ids/names, or 'all'. Leave out when giving features."),
    "features": {"type": "array", "items": {"type": "string"}, "description": "Repeat what these features add to or cut from their part "
                 "(hole, extrude, revolve, sweep, loft ... names), instead of whole parts"},
}
SKIP = {"type": "string", "description": "Instances to leave out, e.g. '3, 5-7' (the original is 1)"}
PATTERN_OP = {"type": "string", "enum": ["new", "add"], "description": "Whole parts only: new = separate parts (default), add = merge into the original"}


def seed_fields(s, a, mirror=False):
    """The fields of a pattern or mirror that say what it repeats."""
    key = "mirrorType" if mirror else "what"
    if a.get("features"):
        if a.get("parts"):
            raise AgentError("Give parts or features, not both")
        refs = []
        for n in a["features"]:
            x = s.find_feature(n)
            refs.append({"kind": "feature", "id": x["id"], "key": "F|" + x["id"], "label": x["name"]})
        out = {key: "feature", "features": refs}
    elif a.get("parts"):
        out = {key: "part", "parts": s.parts_refs(a["parts"]), "op": a.get("operation", "new")}
    else:
        raise AgentError("Give the parts or the features to repeat")
    if a.get("skip"):
        out["skip"] = str(a["skip"])
    return out


@tool("linear_pattern", "Copy parts, or what features add and cut, along one or two directions (a grid).",
      dict(SEED, direction={"description": "'x'|'y'|'z'|'-x'..., {'origin','direction'}, or {'part','edge'}"},
           spacing={"type": ["number", "string"]}, count={"type": ["integer", "string"], "description": "Total instances including the original"},
           direction2={"description": "Second direction of a grid, like direction"}, spacing2={"type": ["number", "string"]}, count2={"type": ["integer", "string"]},
           skip=SKIP, operation=PATTERN_OP, name={"type": "string"}), ["direction", "spacing", "count"])
def t_lp(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "linearPattern", "name": a.get("name") or next_name(s.studio, "Linear pattern"),
         "direction": s.direction_ref(a["direction"]), "distance": num(a["spacing"]), "count": whole(a["count"]), "flip": False}
    f.update(seed_fields(s, a))
    if a.get("direction2") is not None:
        f.update(second=True, direction2=s.direction_ref(a["direction2"]), distance2=num(a.get("spacing2", a["spacing"])),
                 count2=whole(a.get("count2", 2)), flip2=False)
    return s.add_feature(f)


@tool("circular_pattern", "Copy parts, or what features add and cut, around an axis.",
      dict(SEED, axis={"description": "'x'|'y'|'z' (through origin), {'origin','direction'}, or {'part','edge'} (a circular edge's axis)"},
           count={"type": ["integer", "string"]}, angle={"type": ["number", "string"], "description": "Total angle, default 360 (equal spacing)"},
           skip=SKIP, operation=PATTERN_OP, name={"type": "string"}), ["axis", "count"])
def t_cp(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "circularPattern", "name": a.get("name") or next_name(s.studio, "Circular pattern"),
         "axis": s.direction_ref(a["axis"]), "angle": num(a.get("angle", 360)), "count": whole(a["count"]), "flip": False}
    f.update(seed_fields(s, a))
    return s.add_feature(f)


@tool("curve_pattern", "Copy parts, or what features add and cut, along a curve. Spread evenly over it, or every 'spacing' mm.",
      dict(SEED, path=PATH, count={"type": ["integer", "string"], "description": "Total instances including the original"},
           spacing={"type": ["number", "string"], "description": "mm along the curve. Leave out to spread evenly"},
           keep_direction={"type": "boolean", "description": "Do not turn the copies with the curve"},
           reverse={"type": "boolean", "description": "Start at the curve's other end"}, skip=SKIP, operation=PATTERN_OP, name={"type": "string"}),
      ["path", "count"])
def t_curve_pattern(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "curvePattern", "name": a.get("name") or next_name(s.studio, "Curve pattern"), "path": path_refs(s, a["path"]),
         "count": whole(a["count"]), "spacing": "distance" if a.get("spacing") else "equal", "distance": num(a.get("spacing") or 10),
         "orient": "keep" if a.get("keep_direction") else "follow", "flip": bool(a.get("reverse"))}
    f.update(seed_fields(s, a))
    return s.add_feature(f)


@tool("sketch_pattern", "Put a copy of parts, or of what features add and cut, on every point of a sketch (type 'point' entities; without any, "
      "the centres of its circles). measured_from: the spot of the original that lands on each point (default its middle).",
      dict(SEED, sketch={"type": "string"}, measured_from={"type": "array", "items": {"type": "number"}, "description": "[x, y, z]"},
           skip=SKIP, operation=PATTERN_OP, name={"type": "string"}), ["sketch"])
def t_sketch_pattern(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    f = {"id": uid("F"), "type": "sketchPattern", "name": a.get("name") or next_name(s.studio, "Sketch pattern"),
         "sketch": {"kind": "sketch", "sketch": sk["id"], "key": "S|" + sk["id"], "label": sk["name"]},
         "from": xyz_ref(a["measured_from"]) if a.get("measured_from") else None}
    f.update(seed_fields(s, a))
    return s.add_feature(f)


@tool("fill_pattern", "Fill a sketch region or a flat face with copies of parts, or of what features add and cut (vent holes, lightening holes). "
      "area: {'sketch':..., 'region': region selector} or {'part':..., 'face': face selector}.",
      dict(SEED, area={"type": "object"}, spacing={"type": ["number", "string"], "description": "mm between neighbours"},
           layout={"type": "string", "enum": ["staggered", "square"]}, margin={"type": ["number", "string"], "description": "Gap kept to the border, mm. Default 1"},
           angle={"type": ["number", "string"], "description": "Grid angle, degrees"}, skip=SKIP, operation=PATTERN_OP, name={"type": "string"}), ["area", "spacing"])
def t_fill_pattern(host, a):
    s = Session(host, a)
    ar = a["area"]
    area = s.region_refs(s.find_feature(ar["sketch"]), ar.get("region", "largest"))[0] if "sketch" in ar else s.face_refs(ar.get("part"), ar.get("face", "top"))[0]
    f = {"id": uid("F"), "type": "fillPattern", "name": a.get("name") or next_name(s.studio, "Fill pattern"), "area": area,
         "distance": num(a["spacing"]), "layout": "square" if a.get("layout") == "square" else "hex", "margin": num(a.get("margin", 1)),
         "angle": num(a.get("angle", 0))}
    f.update(seed_fields(s, a))
    return s.add_feature(f)


@tool("transform", "Move or rotate parts, or add moved copies. type 'translate': 'distance' along 'direction'; "
      "'translate_xyz': dx, dy, dz in mm; 'rotate': 'angle' degrees about 'axis' (right-hand rule). copy: true keeps the "
      "originals and adds the moved copies as new parts; otherwise the parts move and keep their ids.",
      {"parts": PARTS, "type": {"type": "string", "enum": ["translate", "translate_xyz", "rotate"]},
       "direction": {"description": "translate: 'x'|'y'|'z'|'-x'..., {'origin','direction'}, {'part','edge'} (straight edge) "
                                    "or {'part','face'} (planar face normal)"},
       "distance": {"type": ["number", "string"]}, "dx": {"type": ["number", "string"]}, "dy": {"type": ["number", "string"]}, "dz": {"type": ["number", "string"]},
       "axis": {"description": "rotate: 'x'|'y'|'z' (through origin), {'origin','direction'}, {'part','edge'} (straight edge or a "
                               "circular edge's axis) or {'part','face'} (a cylindrical face's axis)"},
       "angle": {"type": ["number", "string"]}, "copy": {"type": "boolean"}, "name": {"type": "string"}}, ["parts"])
def t_transform(host, a):
    s = Session(host, a)
    typ = a.get("type") or ("rotate" if "axis" in a else "translate_xyz" if any(k in a for k in ("dx", "dy", "dz")) else "translate")
    ct = {"translate": "translate", "translate_xyz": "translateXYZ", "rotate": "rotate"}.get(typ)
    if ct is None:
        raise AgentError("type must be translate, translate_xyz or rotate")
    f = {"id": uid("F"), "type": "transform", "name": a.get("name") or next_name(s.studio, "Transform"),
         "transformType": ct, "parts": s.parts_refs(a["parts"]), "copy": bool(a.get("copy")), "flip": False}
    if ct == "translate":
        if "direction" not in a or "distance" not in a:
            raise AgentError("translate needs direction and distance")
        f.update(direction=s.direction_ref(a["direction"]), distance=num(a["distance"]))
    elif ct == "translateXYZ":
        f.update(dx=num(a.get("dx", 0)), dy=num(a.get("dy", 0)), dz=num(a.get("dz", 0)))
    else:
        if "axis" not in a or "angle" not in a:
            raise AgentError("rotate needs axis and angle")
        f.update(axis=s.direction_ref(a["axis"]), angle=num(a["angle"]))
    return s.add_feature(f)


@tool("mirror", "Mirror parts, or what features add and cut, about a plane.",
      dict(SEED, plane=PLANE, operation=PATTERN_OP, name={"type": "string"}), ["plane"])
def t_mirror(host, a):
    s = Session(host, a)
    _, ref = s.plane_ref(a["plane"])
    f = {"id": uid("F"), "type": "mirror", "name": a.get("name") or next_name(s.studio, "Mirror"), "plane": ref}
    f.update(seed_fields(s, a, mirror=True))
    return s.add_feature(f)


@tool("boolean", "Combine parts: union, or subtract/intersect tools from targets.",
      {"operation": {"type": "string", "enum": ["union", "subtract", "intersect"]}, "tools": PARTS, "targets": PARTS,
       "keep_tools": {"type": "boolean"}, "name": {"type": "string"}}, ["operation", "tools"])
def t_bool(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "boolean", "name": a.get("name") or next_name(s.studio, "Boolean"), "op": a["operation"],
         "tools": s.parts_refs(a["tools"]), "targets": s.parts_refs(a["targets"]) if a.get("targets") else [], "keepTools": bool(a.get("keep_tools"))}
    return s.add_feature(f)


@tool("import_model", "Import a 3D model into a Part Design as parts: STEP/STP, IGES/IGS, BREP (exact CAD) or STL, OBJ, 3MF, "
      "PLY (meshes: the flat and round faces in them are found again, so a hole or a side can be sketched on, moved or filleted; "
      "free-form areas stay triangles, simplified above max_triangles). The note in the answer says how much was found and how "
      "closely it fits. Give the file as "
      "path (a file on this computer), url (downloaded), or data_base64 + filename. units: what one unit in the file means "
      "(mm default; STL from many sites is mm, some are inches). placement: 'file' (keep the file's coordinates), 'center' "
      "(centre on the origin) or 'floor' (centred, standing on the Top plane). position [x,y,z] mm and rotation [rx,ry,rz] deg "
      "(applied X, Y, Z) move it after that. Imported parts can be used like any other: booleans, fillets on STEP edges, "
      "assemblies, simulations. Check the result with get_part_geometry or screenshot.",
      {"path": {"type": "string"}, "url": {"type": "string"}, "data_base64": {"type": "string"}, "filename": {"type": "string"},
       "units": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"]}, "placement": {"type": "string", "enum": ["file", "center", "floor"]},
       "position": {"type": "array", "items": {"type": "number"}}, "rotation": {"type": "array", "items": {"type": "number"}},
       "faces": {"type": "string", "enum": ["find", "triangles"], "description": "Meshes: find real faces (default) or keep the triangles"},
       "tolerance": {"type": "number", "description": "Meshes: how far, in mm, a point of the mesh may be from its face. 0 (default) = automatic; "
                                                    "raise it (0.05 to 0.3) for scans and rough meshes"},
       "max_triangles": {"type": "integer"}, "part_name": {"type": "string"}, "name": {"type": "string"},
       "bodies": {"type": "string", "enum": ["auto", "one", "separate"],
                  "description": "One part, or a part per body in the file. auto (default): separate up to 12 bodies, otherwise one part "
                                 "(component models such as circuit boards often hold hundreds of small solids)."}}, [])
def t_import(host, a):
    import base64
    import os
    s = Session(host, a)
    if a.get("path"):
        p, data = host.read_agent_file(a["path"], limit=300 * 1024 * 1024)
        fname = os.path.basename(p)
    elif a.get("url"):
        data = host.fetch_url(a["url"], timeout=60, limit=300 * 1024 * 1024)
        fname = a.get("filename") or os.path.basename(a["url"].split("?")[0]) or "model.stl"
    elif a.get("data_base64"):
        data = base64.b64decode(a["data_base64"])
        fname = a.get("filename") or "model.stl"
    else:
        raise AgentError("Give path, url or data_base64")
    stored = host.store_import(fname, data)
    f = {"id": uid("F"), "type": "import", "name": a.get("name") or next_name(s.studio, "Import"), "file": stored["file"],
         "label": stored["name"], "units": a.get("units") or "mm", "placement": a.get("placement") or "file",
         "position": a.get("position") or [0, 0, 0], "rotation": a.get("rotation") or [0, 0, 0],
         "maxTriangles": int(a.get("max_triangles") or 60000), "meshFaces": a.get("faces") or "find",
         "meshTolerance": num(a.get("tolerance") or 0), "showMatch": False, "partName": a.get("part_name"), "bodies": a.get("bodies") or "auto"}
    out = s.add_feature(f)
    note = (s.result().get("notes") or {}).get(f["id"])
    if note and isinstance(out, dict):
        out["note"] = note
    return out


@tool("derive_parts", "Bring parts of another document, or of another Part Design of this one, into this Part Design. They stay linked: when "
      "the source changes, they follow.",
      {"from_document": {"type": "string", "description": "Default: this document"}, "from_part_studio": {"type": "string", "description": "Name or id. Default: the first one"},
       "parts": PARTS, "name": {"type": "string"}}, [])
def t_derive(host, a):
    s = Session(host, a)
    src = Session(host, strip_none({"document": a.get("from_document") or s.doc_name, "part_studio": a.get("from_part_studio")}))
    if src.doc_name == s.doc_name and src.studio["id"] == s.studio["id"]:
        raise AgentError("Parts can't be derived from the same Part Design: name another from_part_studio or from_document")
    pids = [r["part"] for r in src.parts_refs(a.get("parts"))]
    if not pids:
        raise AgentError("%s has no parts" % src.studio["name"])
    f = {"id": uid("F"), "type": "derived", "name": a.get("name") or next_name(s.studio, "Derived"), "doc": src.doc_name, "tab": src.studio["id"],
         "parts": pids, "names": {p: src.part_name(p) for p in pids}}
    return s.add_feature(f)


@tool("split", "Split parts with a plane or planar face.", {"parts": PARTS, "plane": PLANE, "name": {"type": "string"}}, ["parts", "plane"])
def t_split(host, a):
    s = Session(host, a)
    _, ref = s.plane_ref(a["plane"])
    f = {"id": uid("F"), "type": "split", "name": a.get("name") or next_name(s.studio, "Split"), "splitType": "part",
         "parts": s.parts_refs(a["parts"]), "tool": ref}
    return s.add_feature(f)


@tool("sweep", "Sweep sketch regions along a path made of another sketch's curves (all of them, in order), or along a Helix "
      "feature (path_sketch = the helix's name) for springs and threads: sketch the profile on a plane through the helix axis, "
      "at the helix start (radius away from the axis, at the base). 3D curve features work as paths too. twist turns the profile "
      "along the way, scale is its size at the end.",
      {"profile_sketch": {"type": "string"}, "regions": REGIONS, "path_sketch": {"type": "string", "description": "Sketch, Helix or 3D curve name/id"},
       "twist": {"type": ["number", "string"], "description": "Total twist in degrees (right-handed along the path)"},
       "scale": {"type": ["number", "string"], "description": "Size at the end of the path, 1 = the same"},
       "operation": OP, "keep_orientation": {"type": "boolean"}, "body": BODY, "curves": CURVES, "name": {"type": "string"}}, ["profile_sketch", "path_sketch"])
def t_sweep(host, a):
    s = Session(host, a)
    prof = s.find_feature(a["profile_sketch"])
    path = s.find_feature(a["path_sketch"])
    refs = path_refs(s, path["id"])
    surf = a.get("body") == "surface"
    f = {"id": uid("F"), "type": "sweep", "name": a.get("name") or next_name(s.studio, "Sweep"), "op": a.get("operation", "new"),
         "regions": _surface_inputs(s, prof, a) if surf else s.region_refs(prof, a.get("regions", "all")), "path": refs,
         "profileControl": "fixed" if a.get("keep_orientation") else "frenet", "mergeAll": True,
         **signed("twist", "twistFlip", a.get("twist", 0)), "scale": num(a.get("scale", 1))}
    if surf:
        f["body"] = "surface"
    return s.add_feature(f)


@tool("loft", "Loft through profiles in order. Each profile is {sketch, region} (region selector as in extrude, default 'largest'), "
      "or in surface mode {sketch, curve: curve id} for an open curve. A profile can also be a part's flat face: {part, face}. "
      "guides are curves that touch every profile and shape the sides. start / end: 'normal' leaves the profile square to it, "
      "'tangent' carries on from the sides of the part whose face is that profile.",
      {"profiles": {"type": "array", "items": {"type": "object"}}, "guides": PATH,
       "start": {"type": "string", "enum": ["free", "normal", "tangent"]}, "end": {"type": "string", "enum": ["free", "normal", "tangent"]},
       "start_strength": {"type": ["number", "string"], "description": "How far the start condition reaches, default 1"}, "end_strength": {"type": ["number", "string"]}, "ruled": {"type": "boolean"}, "operation": OP, "body": BODY,
       "name": {"type": "string"}}, ["profiles"])
def t_loft(host, a):
    s = Session(host, a)
    refs = []
    for p in a["profiles"]:
        if "face" in p:
            refs += s.face_refs(p.get("part"), p["face"])[:1]
            continue
        sk = s.find_feature(p["sketch"])
        refs += curve_refs(sk, [p["curve"]]) if p.get("curve") else s.region_refs(sk, p.get("region", "largest"))[:1]
    f = {"id": uid("F"), "type": "loft", "name": a.get("name") or next_name(s.studio, "Loft"), "op": a.get("operation", "new"),
         "profiles": refs, "ruled": bool(a.get("ruled")), "closed": False, "mergeAll": True,
         "guides": path_refs(s, a["guides"]) if a.get("guides") else [], "startCondition": a.get("start", "free"), "endCondition": a.get("end", "free"),
         "startWeight": num(a.get("start_strength", 1)), "endWeight": num(a.get("end_strength", 1))}
    if a.get("body") == "surface":
        f["body"] = "surface"
    return s.add_feature(f)


SURFACES = {"description": "Surfaces: part ids/names (a surface body, or a solid's whole skin), or {'part':..., 'faces': face selector} for faces of a part, or a list of these."}


def _surface_refs(s, spec):
    out = []
    for it in spec if isinstance(spec, list) else [spec]:
        if isinstance(it, dict) and "faces" in it:
            out += s.face_refs(it.get("part"), it["faces"])
        else:
            out.append(s.part_ref(it))
    return out


@tool("helix", "A helix curve (a sweep path for springs, coils and threads). around: {'sketch':..., 'curve': circle id} (its centre, "
      "normal and radius), a plane name (axis = its normal through its origin), {'part':..., 'edge': ...} (circular or straight edge), "
      "{'part':..., 'face': ...} (cylindrical face: starts at its end) or 'x'|'y'|'z'. Give two of pitch, height, turns. radius "
      "overrides the circle's (required for planes/axes). Then sweep a profile along it (sweep path_sketch = the helix name).",
      {"around": {"description": "see above"}, "pitch": {"type": ["number", "string"]}, "height": {"type": ["number", "string"]}, "turns": {"type": ["number", "string"]},
       "radius": {"type": ["number", "string"]}, "left_handed": {"type": "boolean"}, "start_angle": {"type": ["number", "string"]},
       "reverse": {"type": "boolean", "description": "grow the other way along the axis"}, "name": {"type": "string"}}, ["around"])
def t_helix(host, a):
    s = Session(host, a)
    sp = a["around"]
    if isinstance(sp, dict) and "curve" in sp:
        base = curve_refs(s.find_feature(sp["sketch"]), [sp["curve"]])[0]
    elif isinstance(sp, str) and sp.lower() in AXES:
        base = s.direction_ref(sp)
    elif isinstance(sp, dict) and ("edge" in sp or ("face" in sp and "plane" not in sp)):
        base = s.direction_ref(sp)
    else:
        base = s.plane_ref(sp)[1]
    given = [k for k in ("pitch", "height", "turns") if a.get(k) is not None]
    if len(given) != 2:
        raise AgentError("Give exactly two of pitch, height and turns")
    mode = {"pitch,height": "pitchHeight", "height,turns": "turnsHeight", "pitch,turns": "pitchTurns"}[",".join(given)]
    f = {"id": uid("F"), "type": "helix", "name": a.get("name") or next_name(s.studio, "Helix"), "base": base, "mode": mode,
         "pitch": num(a.get("pitch") or 5), "height": num(a.get("height") or 20), "turns": num(a.get("turns") or 4),
         "radius": num(a.get("radius") or 10), "setRadius": a.get("radius") is not None,
         "leftHanded": bool(a.get("left_handed")), "flip": bool(a.get("reverse")), "startAngle": num(a.get("start_angle") or 0)}
    return s.add_feature(f)


def xyz_ref(p):
    p = [num(v) for v in p]
    if len(p) != 3:
        raise AgentError("A point is [x, y, z]")
    return {"kind": "xyz", "p": p, "key": "xyz|%s" % ",".join("%g" % v for v in p), "label": "(%g, %g, %g)" % tuple(p)}


@tool("curve_through_points", "A 3D curve through points, to sweep along, guide a loft, or place copies on. start_direction / end_direction fix "
      "how a smooth curve leaves its first and reaches its last point.",
      {"points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}, "description": "[[x, y, z], ...] in order"},
       "straight": {"type": "boolean", "description": "Straight segments instead of a smooth curve"}, "closed": {"type": "boolean"},
       "start_direction": {"description": "'x'|'-z'..., {'direction':[x,y,z]} or {'part','edge'}"}, "end_direction": {"description": "Same"},
       "name": {"type": "string"}}, ["points"])
def t_curve_points(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "curvePoints", "name": a.get("name") or next_name(s.studio, "Curve"), "points": [xyz_ref(p) for p in a["points"]],
         "curveKind": "straight" if a.get("straight") else "smooth", "closed": bool(a.get("closed")),
         "startDir": s.direction_ref(a["start_direction"]) if a.get("start_direction") else None,
         "endDir": s.direction_ref(a["end_direction"]) if a.get("end_direction") else None}
    return s.add_feature(f)


@tool("project_curve", "Put curves onto faces of a part (curves + faces), or combine two sketches seen from two sides into one 3D curve "
      "(curves + curves2, no faces). The result can be swept along or used as a loft guide.",
      {"curves": PATH, "part": PART, "faces": FACES, "curves2": PATH,
       "direction": {"description": "Default: square to the curves' sketch. 'x'|'-z'..., {'direction':[x,y,z]} or {'part','edge'}"},
       "both_sides": {"type": "boolean", "description": "Also the far side of a round part"}, "name": {"type": "string"}}, ["curves"])
def t_project_curve(host, a):
    s = Session(host, a)
    two = a.get("curves2") is not None
    if not two and a.get("faces") is None:
        raise AgentError("Give the faces to project onto, or curves2")
    f = {"id": uid("F"), "type": "projectCurve", "name": a.get("name") or next_name(s.studio, "Project curve"), "mode": "sketches" if two else "face",
         "curves": path_refs(s, a["curves"]), "curves2": path_refs(s, a["curves2"]) if two else [],
         "faces": [] if two else s.face_refs(a.get("part"), a["faces"]),
         "direction": s.direction_ref(a["direction"]) if a.get("direction") else None, "flip": False, "bothSides": bool(a.get("both_sides"))}
    return s.add_feature(f)


@tool("intersection_curve", "The curve where two things cross. a and b: a part name (all its faces), {'part':..., 'face': face selector} or a plane.",
      {"a": {"description": "see above"}, "b": {"description": "see above"}, "name": {"type": "string"}}, ["a", "b"])
def t_intersect_curve(host, a):
    s = Session(host, a)

    def ref(spec):
        if isinstance(spec, dict) and "face" in spec:
            return s.face_refs(spec.get("part"), spec["face"])[0]
        try:
            return s.plane_ref(spec)[1]
        except AgentError:
            return s.part_ref(spec)
    return s.add_feature({"id": uid("F"), "type": "intersectCurve", "name": a.get("name") or next_name(s.studio, "Intersection curve"),
                          "a": ref(a["a"]), "b": ref(a["b"])})


@tool("move_face", "Push, pull, move or turn faces of a part, imported models included; the faces around them follow. type 'offset' (default): "
      "distance along the outward normal (negative = inward; on a hole's wall it changes the radius), 'translate': distance along direction "
      "(a hole's wall moves the hole), 'rotate': angle about axis.",
      {"part": PART, "faces": FACES, "type": {"type": "string", "enum": ["offset", "translate", "rotate"]}, "distance": {"type": ["number", "string"]},
       "direction": {"description": "'x'|'-z'..., {'direction':[x,y,z]}, {'part','edge'} or {'part','face'}"},
       "axis": {"description": "'x'|'y'|'z', {'origin','direction'} or {'part','edge'}"}, "angle": {"type": ["number", "string"]}, "name": {"type": "string"}}, ["faces"])
def t_move_face(host, a):
    s = Session(host, a)
    typ = a.get("type", "offset")
    v = num(a.get("angle" if typ == "rotate" else "distance") or 0)
    if not v:
        raise AgentError("Give a%s" % ("n angle" if typ == "rotate" else " distance"))
    f = {"id": uid("F"), "type": "moveFace", "name": a.get("name") or next_name(s.studio, "Move face"), "moveType": typ,
         "faces": s.face_refs(a.get("part"), a["faces"]), **signed("angle" if typ == "rotate" else "distance", "flip", v)}
    if typ != "offset":
        k = "axis" if typ == "rotate" else "direction"
        if a.get(k) is None:
            raise AgentError("%s needs %s" % (typ, k))
        f[k] = s.direction_ref(a[k])
    return s.add_feature(f)


@tool("reverse_fillet", "Take fillets off: the faces beside a rounded edge run on until they meet in a sharp corner again. Mainly meant for STEP imports "
      "and other exact models; on parts from triangle meshes (STL, OBJ, 3MF, PLY) the result is approximate and some corners may not work. "
      "Give one face of each fillet: the whole rounded edge comes off, and a smaller fillet around it is put back. connected: also every "
      "fillet they connect to. Where a fillet runs into a curve, the corner carries on along the curve's tangent. Give several fillets in one call, "
      "it is quicker. Free-form fillets along curved edges often can't come off. Not for holes (delete_face) or the rounded ends of slots. What can't come off is left as it was and reported.",
      {"part": PART, "faces": FACES, "connected": {"type": "boolean"}, "name": {"type": "string"}}, ["faces"])
def t_reverse_fillet(host, a):
    s = Session(host, a)
    return s.add_feature({"id": uid("F"), "type": "reverseFillet", "name": a.get("name") or next_name(s.studio, "Reverse fillet"),
                          "faces": s.face_refs(a.get("part"), a["faces"]), "connected": bool(a.get("connected"))})


@tool("thread", "Cut a real metric thread into a round rod or hole (for 3D printing). The rod's diameter is the thread's outside diameter; a hole is "
      "opened to its thread's core. Threads take seconds to rebuild, so add them last. Printed pairs need about 0.1-0.2 mm clearance on both.",
      {"part": PART, "face": FACES, "size": {"type": "string", "description": "'auto' (nearest coarse size, default), 'M8' ... or 'custom' with pitch"},
       "pitch": {"type": ["number", "string"]}, "length": {"type": ["number", "string"], "description": "Leave out to thread the whole face"},
       "clearance": {"type": ["number", "string"]}, "left_handed": {"type": "boolean"}, "other_end": {"type": "boolean"}, "name": {"type": "string"}}, ["face"])
def t_thread(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "thread", "name": a.get("name") or next_name(s.studio, "Thread"), "face": s.face_refs(a.get("part"), a["face"])[0],
         "size": a.get("size") or ("custom" if a.get("pitch") else "auto"), "pitch": num(a.get("pitch") or 1),
         "extent": "length" if a.get("length") else "full", "length": num(a.get("length") or 10), "clearance": num(a.get("clearance") or 0),
         "leftHanded": bool(a.get("left_handed")), "flip": bool(a.get("other_end"))}
    return s.add_feature(f)


@tool("wrap", "Raise or engrave sketch regions on a face (labels, grips, grooves). style 'wrap' (default) rolls the sketch around a cylinder or cone "
      "and keeps its size: draw it on a plane along the axis. 'project' puts it straight onto any face.",
      {"sketch": {"type": "string"}, "regions": REGIONS, "part": PART, "face": FACES, "depth": {"type": ["number", "string"], "description": "Height or depth, mm"},
       "engrave": {"type": "boolean"}, "style": {"type": "string", "enum": ["wrap", "project"]}, "name": {"type": "string"}}, ["sketch", "face", "depth"])
def t_wrap(host, a):
    s = Session(host, a)
    return s.add_feature({"id": uid("F"), "type": "wrap", "name": a.get("name") or next_name(s.studio, "Wrap"), "op": "remove" if a.get("engrave") else "add",
                          "regions": s.region_refs(s.find_feature(a["sketch"]), a.get("regions", "all")), "face": s.face_refs(a.get("part"), a["face"])[0],
                          "depth": num(a["depth"]), "style": a.get("style", "wrap")})


@tool("thicken", "Turn surfaces (or faces of a part) into a solid of the given thickness. side 'one' (default, along the face "
      "normal; reverse flips it) or 'both'. A surface body used whole is consumed unless keep_surface.",
      {"surfaces": SURFACES, "thickness": {"type": ["number", "string"]}, "side": {"type": "string", "enum": ["one", "both"]}, "reverse": {"type": "boolean"},
       "operation": OP, "keep_surface": {"type": "boolean"}, "name": {"type": "string"}}, ["surfaces", "thickness"])
def t_thicken(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "thicken", "name": a.get("name") or next_name(s.studio, "Thicken"), "surfaces": _surface_refs(s, a["surfaces"]),
         "thickness": num(a["thickness"]), "side": a.get("side") or "one", "flip": bool(a.get("reverse")),
         "op": a.get("operation", "new"), "keepSurface": bool(a.get("keep_surface")), "mergeAll": True}
    return s.add_feature(f)


@tool("offset_surface", "A new surface body at a distance from surfaces or faces (along their normals; reverse for the other side).",
      {"surfaces": SURFACES, "distance": {"type": ["number", "string"]}, "reverse": {"type": "boolean"}, "name": {"type": "string"}}, ["surfaces", "distance"])
def t_offset_surface(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "offsetSurface", "name": a.get("name") or next_name(s.studio, "Offset surface"),
         "surfaces": _surface_refs(s, a["surfaces"]), "distance": num(a["distance"]), "flip": bool(a.get("reverse"))}
    return s.add_feature(f)


@tool("fill_surface", "A surface across a closed loop: part edges ({'part':..., 'edges': selector}) and/or sketch curves "
      "({'sketch':..., 'curves': 'all' | [ids]}), as a list. tangent: blend smoothly into the faces next to the picked part edges.",
      {"boundary": {"type": "array", "items": {"type": "object"}}, "tangent": {"type": "boolean"}, "name": {"type": "string"}}, ["boundary"])
def t_fill_surface(host, a):
    s = Session(host, a)
    refs = []
    for b in a["boundary"]:
        if "sketch" in b:
            refs += curve_refs(s.find_feature(b["sketch"]), b.get("curves", "all"))
        else:
            refs += s.edge_refs(b.get("part"), b.get("edges", b.get("edge")))
    f = {"id": uid("F"), "type": "fillSurface", "name": a.get("name") or next_name(s.studio, "Fill"), "edges": refs, "tangent": bool(a.get("tangent"))}
    return s.add_feature(f)


@tool("knit", "Join surface bodies along shared edges (gaps up to tolerance mm). If they close up, the result is a solid (unless make_solid false).",
      {"parts": PARTS, "tolerance": {"type": ["number", "string"]}, "make_solid": {"type": "boolean"}, "name": {"type": "string"}}, ["parts"])
def t_knit(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "knit", "name": a.get("name") or next_name(s.studio, "Knit"), "parts": s.parts_refs(a["parts"]),
         "tolerance": num(a.get("tolerance") or 0.01), "makeSolid": a.get("make_solid", True) is not False}
    return s.add_feature(f)


@tool("delete_face", "Remove faces from a part. heal (default true) closes the gap from the neighbouring faces so the part stays "
      "solid (removes holes, fillets, bosses); heal false leaves an open surface body.",
      {"part": PART, "faces": FACES, "heal": {"type": "boolean"}, "name": {"type": "string"}}, ["faces"])
def t_delete_face(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "deleteFace", "name": a.get("name") or next_name(s.studio, "Delete face"),
         "faces": s.face_refs(a.get("part"), a["faces"]), "heal": a.get("heal", True) is not False}
    return s.add_feature(f)


@tool("trim_surface", "Cut surface bodies with a plane, a face or a solid part and keep one side (flip keeps the other side: for a "
      "plane, the default keeps the side its normal points to; for a solid, the outside).",
      {"parts": PARTS, "tool": {"description": "A plane (as in PLANE), {'part':..., 'face': selector}, or a solid part id/name"},
       "flip": {"type": "boolean"}, "name": {"type": "string"}}, ["parts", "tool"])
def t_trim_surface(host, a):
    s = Session(host, a)
    t = a["tool"]
    if isinstance(t, dict) and "face" in t:
        tool = s.face_refs(t.get("part"), t["face"])[0]
    else:
        try:
            tool = s.plane_ref(t)[1]
        except AgentError:
            tool = s.part_ref(t)
    f = {"id": uid("F"), "type": "trimSurface", "name": a.get("name") or next_name(s.studio, "Trim surface"),
         "parts": s.parts_refs(a["parts"]), "tool": tool, "flip": bool(a.get("flip"))}
    return s.add_feature(f)


@tool("update_feature", "Change fields of an existing feature (e.g. {'depth': 12} on an extrude, {'radius': 3} on a fillet, {'suppressed': true}, "
      "{'suppressedWhen': 'not #holes'} to suppress it in some configurations, '' to clear). Use get_feature to see the fields.",
      {"feature": {"type": "string"}, "changes": {"type": "object"}}, ["feature", "changes"])
def t_update(host, a):
    s = Session(host, a)
    f = s.find_feature(a["feature"])
    if f["type"] == "sketch" and "sketch" in a["changes"]:
        raise AgentError("Use update_sketch to change a sketch's shapes")
    old = dict(f)
    for k, v in a["changes"].items():
        if k in ("id", "type"):
            continue
        f[k] = v
    res = s.result(refresh=True)
    if f["id"] in res.get("errors", {}):
        f.clear(); f.update(old)
        raise AgentError("%s failed with those changes: %s" % (old["name"], res["errors"][old["id"]]))
    s.save()
    return s.summary(feature=f)


@tool("delete_feature", "Delete a feature. Features that depended on it may then show errors (reported in the result).", {"feature": {"type": "string"}}, ["feature"])
def t_delete(host, a):
    s = Session(host, a)
    f = s.find_feature(a["feature"])
    i = s.studio["features"].index(f)
    s.studio["features"].remove(f)
    rb = s.studio.get("rollback")
    if rb is not None and i < rb:
        s.studio["rollback"] = rb - 1
    s.result(refresh=True)
    s.save()
    return dict(s.summary(), deleted=f["name"])


@tool("set_part_properties", "Rename a part and/or set its colour (hex like '#d9706a').", {"part": PART, "name": {"type": "string"}, "color": {"type": "string"}})
def t_partprops(host, a):
    s = Session(host, a)
    p = s.find_part(a.get("part"))
    if a.get("name"):
        s.studio.setdefault("partNames", {})[p["id"]] = a["name"]
    if a.get("color"):
        s.studio.setdefault("partColors", {})[p["id"]] = a["color"]
    s.save()
    return s.summary()


# sheet metal and foam board tools come from the Sheet metal plugin (plugins/sheetmetal/engine/agent_tools.py)


@tool("export_part", "Export a part as STEP (other CAD programs), STL or 3MF (3D printing) into the Groma 'exports' folder; returns the file path.",
      {"part": PART, "format": {"type": "string", "enum": ["step", "stl", "3mf"]}}, ["format"])
def t_export(host, a):
    s = Session(host, a)
    p = s.find_part(a.get("part"))
    path = host.export(s.studio["features"], p["id"], a["format"], s.part_name(p["id"]))
    return {"path": path, "part": s.part_name(p["id"])}


@tool("screenshot", "PNG image of the model. A Groma window has to be open, at any document: the user's view does not move. "
      "Pass tab for another tab, e.g. a Simulation tab to see its result colours. Pass section to cut the model open.",
      {"view": {"type": "string", "enum": ["current", "iso", "top", "front", "right", "back", "left", "bottom"]},
       "tab": {"type": "string", "description": "Tab name or id (Part Design, Assembly or Simulation). Default: the one on screen."},
       "sim_view": {"type": "object", "description": "For an airflow result: what to show, e.g. {'surface': 'pressure'|'cp'|'shear'|'yplus'|'none', "
                    "'slice': {'on': true, 'axis': 'y', 'pos': 0.5, 'field': 'speed'|'p'|'cp'|'ux'|'uy'|'uz'|'k'|'vorticity'|'q', 'vectors': true}, "
                    "'stream': {'on': true, 'count': 150, 'animate': false}, 'iso': {'on': true, 'field': 'speed', 'level': 0.3}}. For strength results: {'field': 'stress'|'disp'|'fos'}."},
       "section": {"description": "Section view for this picture only (Part Design or Assembly; the model is not changed): "
                   "{'plane': 'Top'|'Front'|'Right'|<plane feature name>, 'offset': mm along the plane normal, 'flip': false} or "
                   "{'origin': [x,y,z], 'normal': [x,y,z], 'offset': 0, 'flip': false}. The side the normal points to is cut away "
                   "(flip cuts the other side); cut faces are shown filled. 'off' hides a section the user has on in the window. "
                   "Use it to see inside: wall thickness, holes, internal clearances, parts hidden inside an assembly."},
       "surface_check": {"type": "object", "description": "Colour the parts of a Part Design for this picture only: {'show': 'thickness' (red = thinner "
                         "than 'min_thickness' mm, default 0.8), 'draft' (red = leans less than 'min_draft' deg from 'direction' 'x'|'y'|'z'|[x,y,z]), "
                         "'stripes' (zebra reflections: a break is a bend in the surface) or 'bend' (orange bulges, blue hollows)}. "
                         "check_surfaces gives the same as numbers."}})
def t_shot(host, a):
    name = a.get("document") or host.active_document()
    tab = None
    if a.get("tab"):
        doc = host.load_document(name)
        t = next((t for t in (doc or {}).get("tabs", []) if a["tab"] in (t["id"], t["name"])), None)
        if t is None:
            raise AgentError("Tab %r not found" % a["tab"])
        tab = t["id"]
    sec = a.get("section")
    if sec is not None and sec != "off" and not isinstance(sec, dict):
        raise AgentError("section must be an object like {'plane': 'Front', 'offset': 0} or 'off'")
    sc = a.get("surface_check")
    if sc is not None:
        if not isinstance(sc, dict) or sc.get("show") not in ("thickness", "draft", "stripes", "bend"):
            raise AgentError("surface_check must be an object like {'show': 'thickness', 'min_thickness': 0.8}; show: thickness, draft, stripes or bend")
        sc = dict(sc, direction=pull_direction(sc.get("direction")))
    png = host.screenshot(name, a.get("view", "iso"), tab, a.get("sim_view"), sec, sc)
    return {"__image__": png}


# ======================================================================== simulation
def find_sim(s, sel):
    sims = [t for t in s.doc["tabs"] if t["type"] == "simulation"]
    if not sims:
        raise AgentError("This document has no simulation yet. Call create_simulation.")
    if sel in (None, "last"):
        return sims[-1]
    for t in sims:
        if sel in (t["id"], t["name"]):
            return t
    raise AgentError("Simulation %r not found. Simulations: %s" % (sel, ", ".join(t["name"] for t in sims)))


SIM = {"type": "string", "description": "Simulation tab name or id. Default: the last one."}


def resolve_part_materials(s, t, spec):
    """{'part or instance name/id': material} -> {part id or instance id: MATERIAL}."""
    out = {}
    asm = next((x for x in s.doc["tabs"] if x["id"] == t.get("assembly")), None) if t.get("assembly") else None
    for k, v in (spec or {}).items():
        key = find_inst(asm, k)["id"] if asm else s.find_part(k)["id"]
        if v:
            out[key] = str(v).upper()
    return out


@tool("create_simulation", "Add a Simulation tab for a Part Design. kind 'structural' = static stress analysis with CalculiX "
      "(3D-print aware: walls + infill, build direction, layer adhesion); kind 'fluid' = wind tunnel with OpenFOAM.",
      {"kind": {"type": "string", "enum": ["structural", "fluid"]}, "name": {"type": "string"},
       "parts": PARTS, "material": {"type": "string", "description": "PLA, PETG, ABS, ASA, PA, PLA-CF, PETG-CF, PA-CF, TPU, RESIN, AL6061, STEEL, SS304, WOOD. Default PLA."},
       "print": {"type": "object", "description": "3D print settings: {enabled, infill (%), pattern (gyroid|grid|rectilinear|triangles|cubic|honeycomb|lines|lightning), walls, lineWidth, shells (top/bottom layers), layerHeight, buildDir ('z'|'-z'|'x'|'-x'|'y'|'-y' = model axis pointing up on the bed)}. Defaults: enabled, 15% gyroid, 2 walls, 0.42 mm lines, 4 shells, 0.2 mm layers, z."},
       "mesh": {"type": "string", "enum": ["coarse", "medium", "fine"]},
       "fluid": {"type": "object", "description": "For kind 'fluid': {medium: 'air'|'water', speed (m/s), direction: 'x'|'-x'|'y'|'-y'|'z'|'-z' (flow direction), ground: bool, quality: coarse|medium|fine}. Expert, all optional: time 'steady'|'transient' (pimpleFoam; end_time s, max_courant), flow_detail 'low'|'medium'|'high' (3D flow kept for viewing and probes), custom {controlDict|fvSchemes|fvSolution|snappyHexMeshDict|transportProperties: raw OpenFOAM entries appended to that file}; angle_of_attack, yaw (deg); turbulence 'kOmegaSST'|'kEpsilon'|'realizableKE'|'laminar'; intensity (%); iterations; convergence (residual); upstream, downstream, sides (tunnel size in part lengths); surface_level [min, max]; wake (bool); layers (boundary-layer cells); rho (kg/m3), nu (m2/s); ref_area (mm2); rotation {rpm, axis 'x'|'y'|'z', origin [x,y,z] mm, radius mm} for propellers/fans (moving reference frame: results add thrust, torque, power, efficiency)."},
       "assembly": {"type": "string", "description": "Simulate this Assembly instead of a Part Design: instances placed by their mates, bonded where they touch (one part can pull on another)."},
       "part_materials": {"type": "object", "description": "Different material per part (or per instance for assemblies): {'Bolt <1>': 'STEEL', 'Bracket <1>': 'PETG'}. Others use material. 'CUSTOM' uses custom_material."},
       "custom_material": {"type": "object", "description": "{base: 'PLA', name, E (MPa), nu, rho (g/cm3), Sxy (strength, MPa), Sz (layer bond strength, MPa), Ez (stiffness across layers, fraction), printed (bool)}; used where material is 'CUSTOM'."},
       "element_size": {"type": "number", "description": "Mesh element size in mm (default automatic)"}},
      ["kind"])
def t_create_sim(host, a):
    s = Session(host, a)
    n = sum(1 for t in s.doc["tabs"] if t["type"] == "simulation") + 1
    pr = {"enabled": True, "infill": 15, "pattern": "gyroid", "walls": 2, "lineWidth": 0.42, "shells": 4, "layerHeight": 0.2, "buildDir": "z"}
    pr.update(a.get("print") or {})
    fl = {"medium": "air", "speed": 10, "direction": "x", "ground": False, "quality": "medium"}
    fl.update(a.get("fluid") or {})
    asm = find_asm(s, a["assembly"]) if a.get("assembly") else None
    parts = None
    if a.get("parts") not in (None, "all"):
        sel = a["parts"] if isinstance(a["parts"], list) else [a["parts"]]
        parts = [find_inst(asm, x)["id"] for x in sel] if asm else [r["part"] for r in s.parts_refs(sel)]
    t = {"id": uid("T"), "type": "simulation", "name": a.get("name") or "Simulation %d" % n, "kind": a["kind"], "studio": s.studio["id"],
         "assembly": asm["id"] if asm else None,
         "parts": parts, "material": (a.get("material") or "PLA").upper(), "mesh": a.get("mesh", "medium"), "print": pr, "loads": [], "fluid": fl}
    if a.get("custom_material"):
        t["customMaterial"] = dict(a["custom_material"])
    if a.get("element_size"):
        t["elementSize"] = float(a["element_size"])
    t["partMaterials"] = resolve_part_materials(s, t, a.get("part_materials"))
    s.doc["tabs"].append(t)
    s.save()
    return {"simulation": t["name"], "id": t["id"], "model": asm["name"] if asm else s.studio["name"]}


def sim_face_refs(host, s, sim_t, part, faces, instance=None):
    """Load faces in world coordinates: Part Design faces, or faces of an assembly instance (placed by its mates)."""
    asm = next((x for x in s.doc["tabs"] if x["id"] == sim_t.get("assembly") and x["type"] == "assembly"), None) if sim_t.get("assembly") else None
    if asm is None:
        s.studio = next(t for t in s.doc["tabs"] if t["id"] == sim_t["studio"])
        s._res = None
        return [{k: f[k] for k in ("kind", "part", "c", "n", "planar", "key", "label")} for f in s.face_refs(part, faces)]
    if not instance:
        raise AgentError("This simulation studies an assembly: give instance (see get_assembly) and faces")
    inst = find_inst(asm, instance)
    if inst.get("whole"):
        raise AgentError("%s is a whole Part Design with joints: loads on it are not supported yet; insert its parts one by one to load them" % inst["name"])
    M = solve_assembly(asm, s.doc)[inst["id"]]
    ps = Session(host, {"document": s.doc_name, "part_studio": inst["studio"]})
    out = []
    for f in ps.face_refs(inst["part"], faces):
        c = [sum(M[r][k] * f["c"][k] for k in range(3)) + M[r][3] for r in range(3)]
        n = [sum(M[r][k] * f["n"][k] for k in range(3)) for r in range(3)]
        idx = f["key"].split("|")[-1]
        out.append({"kind": "face", "part": inst["part"], "inst": inst["id"], "c": c, "n": n, "planar": f.get("planar"),
                    "key": "f|%s|%s" % (inst["id"], idx), "label": "Face of " + inst["name"]})
    return out


@tool("add_simulation_load", "Add a support or load to a structural simulation. type fixed (faces held in place), force (N, total, shared over the faces), "
      "pressure (MPa, pushes on the faces), gravity (in g, whole part).",
      {"simulation": SIM, "type": {"type": "string", "enum": ["fixed", "force", "pressure", "gravity"]}, "part": PART, "faces": FACES,
       "value": {"type": "number"}, "direction": {"type": "string", "description": "force: 'normal' (push, default) | '-normal' (pull) | 'x'|'-x'|'y'|'-y'|'z'|'-z'. gravity: default '-z'."},
       "instance": {"type": "string", "description": "For assembly simulations: the instance whose faces you select"},
       "name": {"type": "string"}}, ["type"])
def t_add_load(host, a):
    s = Session(host, a)
    sim_t = find_sim(s, a.get("simulation"))
    typ = a["type"]
    L = {"id": uid("L"), "type": typ, "name": a.get("name") or "", "faces": [],
         "value": float(a.get("value", 1 if typ == "gravity" else 0)), "direction": a.get("direction") or ("-z" if typ == "gravity" else "normal")}
    if typ != "gravity":
        if a.get("faces") is None:
            raise AgentError("faces is required for %s" % typ)
        L["faces"] = sim_face_refs(host, s, sim_t, a.get("part"), a["faces"], a.get("instance"))
        if typ != "fixed" and "value" not in a:
            raise AgentError("value is required (N for force, MPa for pressure)")
    sim_t["loads"].append(L)
    s.save()
    return {"simulation": sim_t["name"], "loads": [{"type": x["type"], "value": x.get("value"), "faces": len(x.get("faces") or [])} for x in sim_t["loads"]]}


@tool("set_flow_openings", "Flow inside a part (pipes, ducts, nozzles, manifolds): switch a fluid simulation to flow inside and set where "
      "the fluid enters and leaves. Pick the end faces of a hollow part (ring faces: Groma closes the holes with lids and fills the "
      "inside) or faces of a solid that is the fluid volume. Every opening must be an inlet or an outlet; all other faces are walls. "
      "inlet_speed in m/s or flow_rate in L/min (total over the inlet faces), outlet_pressure in Pa gauge (default 0 = open to the air). "
      "Results: pressure drop, flow rate, Reynolds number, loss coefficient, and the 3D flow inside.",
      {"simulation": SIM, "part": PART, "inlet_faces": FACES, "outlet_faces": FACES,
       "inlet_speed": {"type": "number"}, "flow_rate": {"type": "number", "description": "L/min (instead of inlet_speed)"},
       "outlet_pressure": {"type": "number"}, "instance": {"type": "string"},
       "around": {"type": "boolean", "description": "true: switch back to flow around the part"}}, [])
def t_set_openings(host, a):
    s = Session(host, a)
    sim_t = find_sim(s, a.get("simulation"))
    if sim_t.get("kind") != "fluid":
        raise AgentError("This is a structural simulation; create one with kind 'fluid'")
    fl = sim_t.setdefault("fluid", {})
    if a.get("around"):
        fl["internal"] = None
        s.save()
        return {"simulation": sim_t["name"], "mode": "around"}
    ins = fl.get("internal") or {"inlets": [], "outlets": [], "inlet": "speed", "speed": 1, "flow_rate": None, "outlet_pressure": 0}
    if a.get("inlet_faces") is not None:
        ins["inlets"] = sim_face_refs(host, s, sim_t, a.get("part"), a["inlet_faces"], a.get("instance"))
    if a.get("outlet_faces") is not None:
        ins["outlets"] = sim_face_refs(host, s, sim_t, a.get("part"), a["outlet_faces"], a.get("instance"))
    if a.get("flow_rate") is not None:
        ins["inlet"], ins["flow_rate"] = "flow_rate", float(a["flow_rate"])
    if a.get("inlet_speed") is not None:
        ins["inlet"], ins["speed"] = "speed", float(a["inlet_speed"])
    if a.get("outlet_pressure") is not None:
        ins["outlet_pressure"] = float(a["outlet_pressure"])
    fl["internal"] = ins
    s.save()
    return {"simulation": sim_t["name"], "mode": "inside", "inlets": len(ins["inlets"]), "outlets": len(ins["outlets"]),
            "inlet": ins["inlet"], "speed": ins.get("speed"), "flow_rate_lpm": ins.get("flow_rate"), "outlet_pressure": ins.get("outlet_pressure")}


@tool("set_spinning_part", "Make one part spin in a flow simulation (a propeller on an aircraft, a fan in a duct) while the rest stays "
      "still. The axis comes from a mate connector on that part: connector {'edge': selector} (a circular edge gives its centre and "
      "axis, a straight edge its midpoint and direction) or {'face': selector} (centre and normal), or {'origin': [x,y,z] mm, 'axis': "
      "[x,y,z]}. flip reverses the axis. rpm > 0 turns counter-clockwise looking from the axis tip (right-hand rule). Results then give "
      "the propeller's thrust, torque, power and efficiency, and the lift and drag of the still parts (airframe) separately. "
      "part null with the whole model spinning: give part 'all'. rpm 0 or off true removes the rotation.",
      {"simulation": SIM, "part": PART, "connector": {"type": "object"}, "rpm": {"type": "number"}, "flip": {"type": "boolean"},
       "radius": {"type": "number", "description": "spinning zone radius, mm (default: just around the part)"},
       "length": {"type": "number", "description": "spinning zone length along the axis, mm (default: just around the part)"},
       "instance": {"type": "string", "description": "assembly simulations: the spinning instance"}, "off": {"type": "boolean"}}, [])
def t_set_spin(host, a):
    s = Session(host, a)
    sim_t = find_sim(s, a.get("simulation"))
    if sim_t.get("kind") != "fluid":
        raise AgentError("Spinning parts are for fluid simulations")
    fl = sim_t.setdefault("fluid", {})
    if a.get("off") or a.get("rpm") == 0:
        fl["rotation"] = None
        s.save()
        return {"simulation": sim_t["name"], "rotation": None}
    rot = dict(fl.get("rotation") or {"rpm": 5000, "axis": "z"})
    if a.get("rpm") is not None:
        rot["rpm"] = float(a["rpm"])
    asm = next((x for x in s.doc["tabs"] if x["id"] == sim_t.get("assembly") and x["type"] == "assembly"), None) if sim_t.get("assembly") else None
    part_id = None
    if asm is not None and a.get("instance"):
        part_id = find_inst(asm, a["instance"])["id"]
    elif a.get("part") not in (None, "all"):
        s.studio = next(t for t in s.doc["tabs"] if t["id"] == sim_t["studio"])
        s._res = None
        part_id = s.find_part(a["part"])["id"]
    if a.get("part") == "all":
        rot["part"] = None
    elif part_id:
        rot["part"] = part_id
    con = a.get("connector")
    if con:
        if con.get("axis") is not None:
            o, z, label = [float(v) for v in (con.get("origin") or [0, 0, 0])], [float(v) for v in con["axis"]], "point and axis"
        else:
            if asm is not None:
                cc = connector_for(host, s, asm, dict(con, instance=a.get("instance")))
                M = solve_assembly(asm, s.doc)[find_inst(asm, a["instance"])["id"]]
                o = [sum(M[r][k] * cc["o"][k] for k in range(3)) + M[r][3] for r in range(3)]
                z = [sum(M[r][k] * cc["z"][k] for k in range(3)) for r in range(3)]
                label = cc["label"].lower()
            else:
                s.studio = next(t for t in s.doc["tabs"] if t["id"] == sim_t["studio"])
                s._res = None
                pname = a.get("part") if a.get("part") not in (None, "all") else None
                p = s.find_part(pname)
                if con.get("face") is not None:
                    f = s.face_refs(p["id"], con["face"])[0]
                    Fr = p["faces"][int(f["key"].split("|")[-1])]
                    if Fr.get("axis") and Fr.get("axisPt"):      # round face: its own axis
                        ax_, p0 = Fr["axis"], Fr["axisPt"]
                        tt = dot(sub(f["c"], p0), ax_) / (dot(ax_, ax_) or 1.0)
                        o, z, label = [p0[k] + ax_[k] * tt for k in range(3)], ax_, "round face axis"
                    else:
                        o, z, label = f["c"], f["n"], "face centre" if f.get("planar") else "face"
                elif con.get("edge") is not None:
                    e = s.edge_refs(p["id"], con["edge"])[0]
                    E = p["edges"][int(e["key"].split("|")[-1])]
                    if E.get("kind") == "circle":
                        o, z, label = E["center"], E["axis"], "circular edge"
                    elif E.get("kind") == "line":
                        dv = sub(E["b"], E["a"])
                        L = norm(dv) or 1.0
                        o, z, label = [(E["a"][k] + E["b"][k]) / 2 for k in range(3)], [v / L for v in dv], "straight edge"
                    else:
                        raise AgentError("Use a circular or straight edge, or a face, for the axis")
                else:
                    raise AgentError("connector needs edge, face, or origin and axis")
        n_ = norm(z) or 1.0
        z = [v / n_ for v in z]
        rot["connector"] = {"o": [float(v) for v in o], "z": z, "label": label, "key": None}
        rot["axis"], rot["origin"] = z, [float(v) for v in o]
    if a.get("flip") and isinstance(rot.get("axis"), list):
        rot["axis"] = [-v for v in rot["axis"]]
        if rot.get("connector"):
            rot["connector"]["z"] = rot["axis"]
    for k in ("radius", "length"):
        if a.get(k) is not None:
            rot[k] = float(a[k]) if a[k] else None
    fl["rotation"] = rot
    s.save()
    return {"simulation": sim_t["name"], "rotation": {k: rot.get(k) for k in ("rpm", "part", "axis", "origin", "radius", "length")}}


@tool("update_simulation", "Change simulation settings, e.g. {'material': 'PETG'}, {'print': {'infill': 40}}, {'fluid': {'speed': 25}}, {'mesh': 'fine'}, or {'loads': []} to clear loads.",
      {"simulation": SIM, "changes": {"type": "object"}}, ["changes"])
def t_update_sim(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    alias = {"part_materials": "partMaterials", "custom_material": "customMaterial", "element_size": "elementSize"}
    for k, v in a["changes"].items():
        k = alias.get(k, k)
        if k in ("print", "fluid", "customMaterial") and isinstance(v, dict):
            t[k] = dict(t.get(k) or {}, **v)
        elif k == "partMaterials":
            t[k] = dict(t.get(k) or {}, **resolve_part_materials(s, t, v))
        elif k == "assembly":
            t[k] = find_asm(s, v)["id"] if v else None
            t["parts"], t["loads"], t["partMaterials"] = None, [], {}
        elif k == "material":
            t[k] = str(v).upper()
        elif k not in ("id", "type"):
            t[k] = v
    s.save()
    return {k: t[k] for k in ("name", "kind", "assembly", "material", "partMaterials", "customMaterial", "elementSize", "print", "mesh", "fluid") if k in t}


@tool("run_simulation", "Run a simulation and return the results summary (structural: lowest safety factor and what governs it, max stress MPa, "
      "max displacement mm; fluid: drag/lift N, Cd). Results also appear in the open Groma window. Structural runs take seconds to a minute; "
      "fluid runs take minutes.",
      {"simulation": SIM, "wait": {"type": "boolean", "description": "Wait for the result (default true)."}})
def t_run_sim(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    req = sim_req(s, t)
    req["_sig"] = sim_sig(req)
    if t["kind"] == "structural":
        if not any(L["type"] == "fixed" for L in req["loads"]):
            raise AgentError("Add a fixed support first (add_simulation_load type 'fixed')")
        if not any(L["type"] != "fixed" for L in req["loads"]):
            raise AgentError("Add a force, pressure or gravity load first")
    out = host.run_simulation(s.doc_name, t["id"], req, a.get("wait", True))
    if out.get("state") == "error":
        raise AgentError("Simulation failed: %s" % out.get("error"))
    out["simulation"] = t["name"]
    return out



# Generative Part tools come from the Generative plugin (plugins/generative/engine/agent_tools.py)


# ======================================================================== math & variables
@tool("compute", "Run a small calculation (sandboxed Python subset: assignments, def, lambda, for/if/while, lists, comprehensions, "
      "and math functions sin cos tan (radians), sind cosd tand asind acosd atand atan2d (degrees), sqrt exp log log10 pow hypot "
      "abs min max round floor ceil sum mean linspace range interp(x, xs, ys) trapz cumsum polyval solve(f, lo, hi), constants pi e g0). "
      "The document's variables are available by name. Returns every variable assigned plus the value of the last expression. "
      "Use it instead of doing arithmetic yourself.",
      {"program": {"type": "string", "description": "e.g. \"R = 120\\nchords = [30*(1 - r/R) + 8 for r in linspace(20, R, 6)]\\nchords\""}},
      ["program"])
def t_compute(host, a):
    env = {}
    try:
        env = Session(host, a).env(a)
    except AgentError:
        pass
    try:
        scope, last = mathx.run_program(a["program"], env)
    except mathx.MathError as e:
        raise AgentError(str(e))
    out = {k: mathx.jsonable(v) for k, v in scope.items() if k not in env and not callable(v)}
    return {"variables": out, "result": mathx.jsonable(last)}


@tool("set_variable", "Create or change a document variable (a Variable feature, #name). Any number field of a feature "
      "can then be an expression string starting with '=' that uses it: extrude {'depth': '=L/2'}, fillet {'radius': '=r'}, update_feature changes "
      "{'depth': '=L/2'}, and sizes and positions in create_sketch. Changing the variable later updates every feature and sketch that uses it. Units: mm and degrees.",
      {"name": {"type": "string", "description": "Identifier, e.g. 'L' or 'blade_len'"},
       "value": {"description": "Number or expression over earlier variables, e.g. 40 or '2*L + 5'"},
       "description": {"type": "string"}}, ["name", "value"])
def t_setvar(host, a):
    s = Session(host, a)
    name = a["name"].lstrip("#").strip()
    if not mathx.valid_name(name):
        raise AgentError("%r is not a valid variable name (letters, digits, _; not a built-in function)" % name)
    expr = a["value"]
    expr = repr(expr) if isinstance(expr, (int, float)) else str(expr).lstrip("=").strip()
    f = next((f for f in s.studio["features"] if f["type"] == "variable" and f.get("varName") == name), None)
    if f is None:
        f = {"id": uid("F"), "type": "variable", "name": "#" + name, "varName": name, "expr": expr}
        if a.get("description"):
            f["description"] = a["description"]
        feats = s.studio["features"]
        k = max([i + 1 for i, g in enumerate(feats) if g["type"] == "variable"], default=0)   # variables stay together at the top
        feats.insert(k, f)
        rb = s.studio.get("rollback")
        if rb is not None and k <= rb:
            s.studio["rollback"] = rb + 1
        res = s.result(refresh=True)
        if f["id"] in res.get("errors", {}):
            feats.remove(f)
            if rb is not None:
                s.studio["rollback"] = rb
            raise AgentError("Variable failed: %s" % res["errors"][f["id"]])
    else:
        old = f["expr"]
        f["expr"] = expr
        if a.get("description"):
            f["description"] = a["description"]
        res = s.result(refresh=True)
        if f["id"] in res.get("errors", {}):
            f["expr"] = old
            raise AgentError("Variable failed: %s" % res["errors"][f["id"]])
    s.save()
    out = s.summary(feature=f)
    out["variables"] = mathx.variables_of(s.studio["features"])
    return out


INPUTS = {"type": "array", "items": {"type": "object"}, "description":
          "Inputs, each {key, label?, type: 'list'|'number'|'bool', default?, ...}. list: options ['Short','Long'] and optionally "
          "columns ['L','d'] with rows {'Short': {'L': 20, 'd': 3}, 'Long': {...}} (each column becomes a number name). "
          "number: min?, max?, unit? ('mm'|'deg'). An input with an existing key is replaced."}


def config_summary(s, st):
    cf = config_feature(st)
    if not cf:
        return {"inputs": [], "values": {}, "note": "No configuration yet: add inputs with set_configuration_inputs"}
    res = s.result()
    keys = [q["key"] for q in cf.get("inputs", [])]
    cols = [c for q in cf.get("inputs", []) for c in q.get("columns") or []]
    uses = {}
    for f in st["features"]:
        if f is cf:
            continue
        txt = " ".join(str(v) for k, v in f.items() if isinstance(v, str) and (v.startswith("=") or k == "suppressedWhen"))
        if f.get("type") == "variable":
            txt += " " + str(f.get("expr"))
        for k in keys + cols:
            if re.search(r"(?<![A-Za-z0-9_])#?%s(?![A-Za-z0-9_])" % re.escape(k), txt):
                uses.setdefault(k, []).append(f["name"] + (" (suppress when %s)" % f["suppressedWhen"] if f.get("suppressedWhen") and k in f["suppressedWhen"] else ""))
    out = {"inputs": cf.get("inputs", []), "values": config_values(st), "used_by": uses}
    if cf["id"] in res.get("errors", {}):
        out["error"] = res["errors"][cf["id"]]
    return out


@tool("set_configuration_inputs", "Add, change or remove configuration inputs of a Part Design (or, with assembly, of an assembly). "
      "Inputs are named values the user picks in the Configuration panel; features use them like variables: number fields "
      "'=#length/2' or '= 3 if size == \"M3\" else 4', and update_feature {'suppressedWhen': 'not #holes'} suppresses a feature "
      "while that is true. Assembly inputs drive instance configurations, suppression and mate values (edit_assembly).",
      {"inputs": INPUTS, "remove": {"type": "array", "items": {"type": "string"}, "description": "Input keys to delete"},
       "assembly": {"type": "string", "description": "Set the inputs of this assembly instead of a Part Design"}})
def t_setcfginputs(host, a):
    s = Session(host, a)
    new = [check_input(q) for q in a.get("inputs") or []]
    drop = set(a.get("remove") or [])
    if a.get("assembly"):
        asm = find_asm(s, a["assembly"])
        cfg = asm.setdefault("config", {"inputs": [], "values": {}})
        ins = [q for q in cfg["inputs"] if q["key"] not in drop and q["key"] not in {n["key"] for n in new}]
        cfg["inputs"] = ins + new
        cfg["values"] = {k: v for k, v in (cfg.get("values") or {}).items() if k in {q["key"] for q in cfg["inputs"]}}
        asm_env(asm)
        errs = apply_asm_config(s.doc, asm)
        s.save()
        return {"assembly": asm["name"], "inputs": cfg["inputs"], "values": asm_values(asm), **({"errors": errs} if errs else {})}
    st = s.studio
    cf = config_feature(st)
    if cf is None:
        cf = {"id": uid("F"), "type": "configuration", "name": "Configuration", "inputs": [], "values": {}}
        st["features"].insert(0, cf)
        if st.get("rollback") is not None:
            st["rollback"] += 1
    taken = {f.get("varName") for f in st["features"] if f.get("type") == "variable"}
    clash = [n["key"] for n in new if n["key"] in taken] + [c for n in new for c in n.get("columns", []) if c in taken]
    if clash:
        raise AgentError("%s already names a Variable; pick another name" % ", ".join(clash))
    cf["inputs"] = [q for q in cf["inputs"] if q["key"] not in drop and q["key"] not in {n["key"] for n in new}] + new
    cf["values"] = {k: v for k, v in cf.get("values", {}).items() if k in {q["key"] for q in cf["inputs"]}}
    if not cf["inputs"]:
        st["features"].remove(cf)
        if st.get("rollback") is not None:
            st["rollback"] -= 1
    s._res = None
    s.save()
    return dict(s.summary(), configuration=config_summary(s, st))


@tool("set_configuration", "Pick the configuration shown in a Part Design (or, with assembly, an assembly), e.g. "
      "{'size': 'M4', 'holes': true}. The parts rebuild for it; assembly instances keep their own configurations.",
      {"values": {"type": "object"}, "assembly": {"type": "string", "description": "Configure this assembly instead"}}, ["values"])
def t_setcfg(host, a):
    s = Session(host, a)
    if a.get("assembly"):
        asm = find_asm(s, a["assembly"])
        cfg = asm.get("config") or {}
        known = {q["key"]: q for q in cfg.get("inputs") or []}
        bad = [k for k in a["values"] if k not in known]
        if bad:
            raise AgentError("Unknown input(s) %s. Inputs: %s" % (", ".join(bad), ", ".join(known) or "none"))
        old = dict(cfg.get("values") or {})
        cfg["values"] = dict(old, **{k: typed_value(known[k], v) for k, v in a["values"].items()})
        try:
            asm_env(asm)
        except AgentError:
            cfg["values"] = old
            raise
        errs = apply_asm_config(s.doc, asm)
        s.save()
        out = t_getasm(host, {k: a.get(k) for k in ("document",)} | {"assembly": asm["id"]})
        if errs:
            out["errors"] = errs
        return out
    cf = config_feature(s.studio)
    if cf is None:
        raise AgentError("%s has no configuration inputs (set_configuration_inputs)" % s.studio["name"])
    known = {q["key"]: q for q in cf["inputs"]}
    bad = [k for k in a["values"] if k not in known]
    if bad:
        raise AgentError("Unknown input(s) %s. Inputs: %s" % (", ".join(bad), ", ".join(known)))
    old = dict(cf.get("values") or {})
    cf["values"] = dict(old, **{k: typed_value(known[k], v) for k, v in a["values"].items()})
    res = s.result(refresh=True)
    if cf["id"] in res.get("errors", {}):
        cf["values"] = old
        raise AgentError("Configuration failed: %s" % res["errors"][cf["id"]])
    s.save()
    return dict(s.summary(), configuration=config_summary(s, s.studio))


@tool("get_configurations", "Configuration inputs of a Part Design (or an assembly), the values shown, which features use "
      "each input, and any error.", {"assembly": {"type": "string", "description": "Read this assembly's inputs instead"}})
def t_getcfg(host, a):
    s = Session(host, a)
    if a.get("assembly"):
        asm = find_asm(s, a["assembly"])
        cfg = asm.get("config") or {}
        bound = {i["name"]: i["configExpr"] for i in asm["instances"] if i.get("configExpr")}
        return {"assembly": asm["name"], "inputs": cfg.get("inputs") or [], "values": asm_values(asm) if cfg.get("inputs") else {},
                "instances_driven": bound,
                "suppressed_when": {x.get("name") or x["id"]: x["suppressedWhen"] for x in asm["instances"] + asm.get("mates", []) if x.get("suppressedWhen")},
                "mate_values": {m.get("name") or m["id"]: m["valueExpr"] for m in asm.get("mates", []) if m.get("valueExpr")}}
    return dict({"part_studio": s.studio["name"]}, **config_summary(s, s.studio))


@tool("design_propeller", "Design a minimum-induced-loss (maximum efficiency) propeller with the Adkins-Liebeck method. Pure math, "
      "nothing is drawn: returns blade stations (radius, chord, pitch_angle in mm/deg) and predicted thrust, power, torque, efficiency. "
      "Pass the result's stations to build_propeller (or build_blade).",
      {"diameter": {"type": "number", "description": "mm"}, "rpm": {"type": "number"},
       "speed": {"type": "number", "description": "Design flight/inflow speed, m/s (> 0; for hover use the induced velocity ~ sqrt(T/(2*rho*A)))"},
       "thrust": {"type": "number", "description": "N (give thrust or power)"}, "power": {"type": "number", "description": "W"},
       "blades": {"type": "integer"}, "hub_diameter": {"type": "number", "description": "mm, default 15% of diameter"},
       "stations": {"type": "integer", "description": "Sections along the blade, default 10"},
       "airfoil": {"type": "string", "description": "NACA 4-digit code used for alpha estimate, default '4412'"},
       "cl": {"type": "number", "description": "Design lift coefficient, default 0.7"}, "cd": {"type": "number", "description": "Section drag coefficient, default 0.012"},
       "alpha": {"type": "number", "description": "Section angle of attack at cl, deg (default: estimated from the NACA camber)"},
       "medium": {"type": "string", "enum": ["air", "water"]}, "min_chord": {"type": "number", "description": "mm, floor for the tip chord (printability)"}},
      ["diameter", "rpm", "speed"])
def t_designprop(host, a):
    kw = {k: a[k] for k in ("thrust", "power", "blades", "hub_diameter", "cl", "cd", "alpha", "airfoil", "medium", "min_chord") if a.get(k) is not None}
    try:
        return mathx.design_propeller(a["diameter"], a["rpm"], a["speed"], stations=a.get("stations", 10), **kw)
    except mathx.MathError as e:
        raise AgentError(str(e))


def atomic(fn):
    """Composite tools: if any step fails, put the Part Design back as it was."""
    def run(host, a):
        s = Session(host, a)
        before = copy.deepcopy(s.studio)
        try:
            return fn(host, a, s)
        except Exception:
            s.studio.clear()
            s.studio.update(before)
            s._res = None
            s.save()
            raise
    run.__name__ = fn.__name__
    return run


STATIONS = {"type": "array", "items": {"type": "object"},
            "description": "Sections in order: {offset (mm from the plane along its normal; for build_propeller use radius), chord (mm), "
                           "pitch (deg; positive lifts the leading edge toward +sketch y), x, y (mm, moves the pivot: sweep / dihedral), "
                           "airfoil (NACA code, overrides the default)}"}


def station_numbers(s, st):
    """A station's values with its expressions worked out. The distance goes on following its variable."""
    out = {}
    for k, v in st.items():
        if isinstance(v, str) and k != "airfoil":
            try:
                v = s.env().live(v)
            except mathx.MathError as e:
                raise AgentError("Station %s %r: %s" % (k, v, e))
            if isinstance(v, Live) and k not in ("offset", "radius"):
                s.once = getattr(s, "once", []) + ["%s (%s)" % (k, v.text)]
                v = float(v)
        out[k] = v
    return out


def say_once(s, out):
    if getattr(s, "once", None):
        out["does_not_follow"] = "Kept as plain numbers, so these will NOT follow when a variable changes: " + "; ".join(dict.fromkeys(s.once))
    return out


def build_sections(s, plane_spec, stations, airfoil, pivot, mirror, prefix, coords=None):
    """Offset planes + one airfoil sketch per station. Returns the sketch features."""
    _, base_ref = s.plane_ref(plane_spec)
    sketches = []
    for i, st in enumerate(stations):
        st = station_numbers(s, st)
        off = num(st.get("offset", st.get("radius", 0)))
        if same(off, 0):
            plane_ref = plane_spec
        else:
            pf = {"id": uid("F"), "type": "plane", "name": next_name(s.studio, "%s plane" % prefix), "planeType": "offset",
                  "ref": base_ref, "offset": off, "flip": False, "flipNormal": False, "visible": False}
            s.add_feature(pf)
            plane_ref = pf["name"]
        pitch = float(st.get("pitch", st.get("pitch_angle", 0)))
        ent = {"type": "airfoil", "chord": float(st["chord"]), "x": float(st.get("x", 0)), "y": float(st.get("y", 0)),
               "pivot": pivot, "mirror": mirror, "angle": pitch if mirror else -pitch, "points": 30}
        if coords and not st.get("airfoil"):
            ent["coords"] = coords
        else:
            ent["naca"] = str(st.get("airfoil") or airfoil)
        plane, _ = s.plane_ref(plane_ref)
        b = SketchBuilder(env=s.env())
        b.add(ent)
        f = {"id": uid("F"), "type": "sketch", "name": next_name(s.studio, "%s section" % prefix), "plane": plane,
             "sketch": b.result(), "visible": False}
        s.add_feature(f)
        sketches.append(f)
    return sketches


@tool("build_blade", "Loft a blade or wing through airfoil sections on planes offset from one base plane. Creates ordinary, editable "
      "features: offset planes, one airfoil sketch per station, and a loft. On the 'Right' plane the span runs along +X, chord along "
      "Y (leading edge toward -Y) and thickness along Z.",
      {"plane": PLANE, "stations": STATIONS, "airfoil": {"type": "string", "description": "NACA 4-digit, default '4412'"},
       "coords": {"type": "array", "items": {"type": "array"}, "description": "Custom airfoil coordinates instead of NACA (any chord, Selig or Lednicer order)"},
       "pivot": {"type": "number", "description": "Twist axis as a fraction of chord, default 0.25"},
       "mirror": {"type": "boolean", "description": "Leading edge toward +sketch x"}, "ruled": {"type": "boolean"},
       "operation": OP, "name": {"type": "string"}}, ["stations"])
@atomic
def t_blade(host, a, s):
    st = a["stations"]
    if len(st) < 2:
        raise AgentError("A blade needs at least two stations")
    sks = build_sections(s, a.get("plane", "Right"), st, a.get("airfoil", "4412"), float(a.get("pivot", 0.25)),
                         bool(a.get("mirror")), a.get("name") or "Blade", a.get("coords"))
    refs = [s.region_refs(f, "largest")[0] for f in sks]
    f = {"id": uid("F"), "type": "loft", "name": a.get("name") or next_name(s.studio, "Blade"), "op": a.get("operation", "new"),
         "profiles": refs, "ruled": bool(a.get("ruled")), "closed": False, "mergeAll": True}
    out = s.add_feature(f)
    out["sections"] = [f["name"] for f in sks]
    return say_once(s, out)


@tool("build_propeller", "Model a complete propeller: hub (with bore), one lofted blade through airfoil sections, a circular pattern "
      "and a union. Axis = Z, thrust toward +Z, blades along X/Y. Every step is an ordinary editable feature. Typical use: "
      "design_propeller, then build_propeller with its stations.",
      {"stations": {"type": "array", "items": {"type": "object"}, "description": "From design_propeller (radius, chord, pitch_angle) or written by hand."},
       "blades": {"type": "integer", "description": "Default 2"}, "airfoil": {"type": "string", "description": "NACA 4-digit, default '4412'"},
       "hub_diameter": {"type": "number", "description": "mm (default: about 0.9 x the first station radius x 2)"},
       "hub_length": {"type": "number", "description": "mm along the axis (default: covers the root section)"},
       "bore": {"type": "number", "description": "Shaft hole diameter, mm (0 = none, default 5)"},
       "hand": {"type": "string", "enum": ["right", "left"], "description": "right (default) = turns clockwise seen from behind (from -Z), "
                "the usual tractor propeller; left = counter-clockwise"},
       "min_chord": {"type": "number", "description": "mm; tip sections narrower than this are widened"},
       "name": {"type": "string"}}, ["stations"])
@atomic
def t_prop(host, a, s):
    sts = [station_numbers(s, x) for x in a["stations"]]
    if len(sts) < 2:
        raise AgentError("A propeller needs at least two stations")
    for x in sts:
        x.setdefault("offset", x.get("radius"))
        x.setdefault("pitch", x.get("pitch_angle", 0))
        if x.get("offset") is None:
            raise AgentError("Each station needs radius (or offset)")
        if a.get("min_chord"):
            x["chord"] = max(float(x["chord"]), float(a["min_chord"]))
    sts.sort(key=lambda x: float(x["offset"]))
    r0 = float(sts[0]["offset"])
    hub_d = float(a.get("hub_diameter") or 2 * r0 * 0.95)
    root = sts[0]
    proj = float(root["chord"]) * abs(math.sin(math.radians(float(root["pitch"])))) + 0.12 * float(root["chord"])
    hub_len = float(a.get("hub_length") or max(proj * 1.15, hub_d * 0.6))
    # root section continues inside the hub so the union is solid
    inner = dict(root, offset=max(hub_d / 2 * 0.55, 0.5))
    if inner["offset"] < r0 - 0.5:
        sts = [inner] + sts
    name = a.get("name") or "Propeller"
    mirror = a.get("hand", "right") == "right"
    nb = int(a.get("blades", 2))
    # hub
    b = SketchBuilder(env=s.env())
    b.add({"type": "circle", "cx": 0, "cy": 0, "d": hub_d})
    bore = float(a.get("bore", 5) or 0)
    if bore > 0:
        b.add({"type": "circle", "cx": 0, "cy": 0, "d": bore})
    hub_sk = {"id": uid("F"), "type": "sketch", "name": next_name(s.studio, name + " hub sketch"), "plane": "Top", "sketch": b.result(), "visible": False}
    s.add_feature(hub_sk)
    hub_regions = s.region_refs(hub_sk, [[hub_d / 2 * 0.5 + bore / 4, 0]] if bore > 0 else "all")
    hub = {"id": uid("F"), "type": "extrude", "name": name + " hub", "op": "new", "endType": "symmetric", "depth": hub_len,
           "flip": False, "regions": hub_regions, "mergeAll": True, "targets": []}
    s.add_feature(hub)
    hub_pid = s.result()["parts"][-1]["id"]
    # blade
    sks = build_sections(s, "Right", sts, a.get("airfoil", "4412"), 0.33, mirror, name)
    refs = [s.region_refs(f, "largest")[0] for f in sks]
    loft = {"id": uid("F"), "type": "loft", "name": name + " blade", "op": "new", "profiles": refs, "ruled": False, "closed": False, "mergeAll": True}
    s.add_feature(loft)
    blade_pid = s.result()["parts"][-1]["id"]
    parts = [hub_pid, blade_pid]
    if nb > 1:
        cp = {"id": uid("F"), "type": "circularPattern", "name": name + " blades", "parts": [s.part_ref(blade_pid)],
              "axis": s.direction_ref("z"), "angle": 360.0, "count": nb, "flip": False, "op": "new"}
        s.add_feature(cp)
        parts = [p["id"] for p in s.result()["parts"]]
    bf = {"id": uid("F"), "type": "boolean", "name": name + " union", "op": "union",
          "tools": [s.part_ref(p) for p in parts], "targets": [], "keepTools": False}
    out = s.add_feature(bf, keep_on_error=True)
    pid = s.result()["parts"][-1]["id"]
    s.studio.setdefault("partNames", {})[pid] = name
    s.save()
    out = s.summary(feature=bf)
    out["hub"] = {"diameter": round(hub_d, 3), "length": round(hub_len, 3), "bore": bore}
    out["hand"] = a.get("hand", "right")
    return say_once(s, out)


# ======================================================================== feature order, tabs, versions
@tool("move_feature", "Reorder a feature (like dragging it in the feature list). Give to_index (0-based) or before/after another feature.",
      {"feature": {"type": "string"}, "to_index": {"type": "integer"}, "before": {"type": "string"}, "after": {"type": "string"}}, ["feature"])
def t_move(host, a):
    s = Session(host, a)
    f = s.find_feature(a["feature"])
    feats = s.studio["features"]
    old = list(feats)
    feats.remove(f)
    if a.get("before"):
        k = feats.index(s.find_feature(a["before"]))
    elif a.get("after"):
        k = feats.index(s.find_feature(a["after"])) + 1
    elif a.get("to_index") is not None:
        k = max(0, min(int(a["to_index"]), len(feats)))
    else:
        raise AgentError("Give to_index, before or after")
    feats.insert(k, f)
    res = s.result(refresh=True)
    if f["id"] in res.get("errors", {}):
        s.studio["features"][:] = old
        raise AgentError("%s cannot go there: %s" % (f["name"], res["errors"][f["id"]]))
    s.save()
    return dict(s.summary(), order=[g["name"] for g in feats])


@tool("set_rollback", "Move the rollback bar: features after it are not built (new features are inserted at the bar). "
      "Give after (feature name), index (number of features kept), or 'end'.",
      {"after": {"type": "string"}, "index": {"type": "integer"}, "end": {"type": "boolean"}})
def t_rollback(host, a):
    s = Session(host, a)
    if a.get("end") or (a.get("after") is None and a.get("index") is None):
        s.studio["rollback"] = None
    elif a.get("after") is not None:
        s.studio["rollback"] = s.studio["features"].index(s.find_feature(a["after"])) + 1
    else:
        s.studio["rollback"] = max(0, min(int(a["index"]), len(s.studio["features"])))
    if s.studio["rollback"] == len(s.studio["features"]):
        s.studio["rollback"] = None
    s.result(refresh=True)
    s.save()
    return dict(s.summary(), rollback_index=s.studio["rollback"])


def find_tab(s, sel, typ=None):
    for t in s.doc["tabs"]:
        if sel in (t["id"], t["name"]) and (typ is None or t["type"] == typ):
            return t
    raise AgentError("Tab %r not found. Tabs: %s" % (sel, ", ".join(t["name"] for t in s.doc["tabs"])))


# also as the window calls them
TAB_TYPES = {"partstudio": "part_studio", "partdesign": "part_studio", "assembly": "assembly", "library": "library"}


@tool("create_tab", "Add a Part Design, Assembly or Library tab (simulations: create_simulation). folder: put it in this tab folder "
      "(created if needed).",
      {"type": {"type": "string", "enum": ["part_studio", "assembly", "library"]}, "name": {"type": "string"}, "folder": {"type": "string"}}, ["type"])
def t_newtab(host, a):
    typ = TAB_TYPES.get(re.sub(r"[^a-z]", "", str(a.get("type")).lower()))
    if typ is None:          # before the document is touched
        raise AgentError("There is no tab type %r. type: part_studio (a Part Design), assembly or library. Other tabs have their own tools: "
                         "create_drawing, create_simulation, create_generative_part." % (a.get("type"),))
    s = Session(host, a)
    if typ == "part_studio":
        n = sum(1 for t in s.doc["tabs"] if t["type"] == "partStudio") + 1
        t = {"id": uid("T"), "type": "partStudio", "name": a.get("name") or "Part Design %d" % n, "features": [], "rollback": None,
             "partNames": {}, "partColors": {}, "hidden": {}}
    elif typ == "library":
        t = {"id": uid("T"), "type": "library", "name": a.get("name") or "Library", "items": []}
    else:
        n = sum(1 for t in s.doc["tabs"] if t["type"] == "assembly") + 1
        t = {"id": uid("T"), "type": "assembly", "name": a.get("name") or "Assembly %d" % n, "instances": [], "mates": []}
    if a.get("folder"):
        t["folder"] = tab_folder(s.doc, a["folder"])["id"]
    s.doc["tabs"].append(t)
    s.save()
    return {"tab": t["name"], "id": t["id"], "folder": a.get("folder")}


def tab_folder(doc, name, create=True):
    """The tab folder called name (folders sit in the bottom tab bar and group tabs)."""
    fs = doc.setdefault("folders", [])
    f = next((f for f in fs if f["id"] == name or f["name"].lower() == str(name).strip().lower()), None)
    if f is None and "/" in str(name):        # "Outer/Inner", where two folders have the same name
        up, path = folder_parents(doc), [p.strip().lower() for p in str(name).split("/")]
        byid = {x["id"]: x for x in fs}

        def names(x):
            return (names(byid[up[x["id"]]]) if up[x["id"]] else []) + [x["name"].lower()]
        f = next((x for x in fs if names(x)[-len(path):] == path), None)
    if f is None:
        if not create:
            raise AgentError("No tab folder %r. Folders: %s" % (name, ", ".join(x["name"] for x in fs) or "none"))
        f = {"id": uid("G"), "name": str(name).strip(), "open": True}
        fs.append(f)
    return f


def folder_parents(doc):
    """folder id -> id of the folder it lies in, or None; a circle or a folder that is gone counts as none (ui/js/tabfolders.js parents)"""
    byid, out = {f["id"]: f for f in doc.get("folders") or []}, {}
    for i, f in byid.items():
        p = q = f.get("parent") if f.get("parent") in byid else None
        while q:
            if q == i:
                p = None
                break
            q = out.get(q)
        out[i] = p
    return out


def folders_summary(doc):
    fs = doc.get("folders") or []
    name, up = {f["id"]: f["name"] for f in fs}, folder_parents(doc)
    lying = {f["name"]: name[up[f["id"]]] for f in fs if up[f["id"]]}
    return {"folders": [f["name"] for f in fs], **({"folder_inside": lying} if lying else {})}


def tabs_summary(doc):
    names = {f["id"]: f["name"] for f in doc.get("folders") or []}
    out = []
    for x in doc["tabs"]:
        r = {"name": x["name"], "id": x["id"], "type": x["type"]}
        if names.get(x.get("folder")):
            r["folder"] = names[x["folder"]]
        out.append(r)
    return {"tabs": out, **folders_summary(doc)}


@tool("edit_tab", "Rename, duplicate (Part Designs) or delete a tab, or organise tabs into folders in the bottom bar: "
      "move_to_folder (folder name; created if needed; \"\" takes it out of its folder), rename_folder (tab = the folder's "
      "name, name = new name), delete_folder (tab = the folder's name; its tabs and inner folders stay, in the folder around it if any), "
      "move_folder (folders can lie in folders: tab = the folder's name, folder = the one it goes into, created if needed; \"\" takes it "
      "out of all; \"Outer/Inner\" names a folder whose name is there twice), move (put it in front of the tab "
      "named in before; without before it goes to the end).",
      {"tab": {"type": "string"}, "action": {"type": "string", "enum": ["rename", "duplicate", "delete", "move_to_folder", "rename_folder",
                                                                       "delete_folder", "move_folder", "move"]},
       "before": {"type": "string", "description": "move: tab name or id"},
       "name": {"type": "string"}, "folder": {"type": "string"}},
      ["tab", "action"])
def t_edittab(host, a):
    s = Session(host, a)
    act = a["action"]
    if act in ("rename_folder", "delete_folder", "move_folder"):
        f = tab_folder(s.doc, a["tab"], create=False)
        if act == "rename_folder":
            if not a.get("name"):
                raise AgentError("name is required")
            f["name"] = a["name"]
        elif act == "move_folder":
            if a.get("folder") is None:
                raise AgentError("folder is required: the folder it goes into, or \"\" to take it out")
            into = tab_folder(s.doc, a["folder"]) if a["folder"] else None
            up, q = folder_parents(s.doc), into and into["id"]
            while q:
                if q == f["id"]:
                    raise AgentError("%s can't go into %s, which is the same folder or lies in it" % (f["name"], into["name"]))
                q = up[q]
            if into:
                f["parent"] = into["id"]
            else:
                f.pop("parent", None)
        else:
            up = folder_parents(s.doc)[f["id"]]
            s.doc["folders"].remove(f)
            for x, key in [(x, "folder") for x in s.doc["tabs"]] + [(x, "parent") for x in s.doc["folders"]]:
                if x.get(key) == f["id"]:
                    x.pop(key)
                    if up:
                        x[key] = up
        s.save()
        return tabs_summary(s.doc)
    t = find_tab(s, a["tab"])
    if act == "move_to_folder":
        name = a.get("folder") if a.get("folder") is not None else a.get("name")
        if name:
            t["folder"] = tab_folder(s.doc, name)["id"]
        else:
            t.pop("folder", None)
        s.save()
        return tabs_summary(s.doc)
    if act == "move":
        other = find_tab(s, a["before"]) if a.get("before") else None
        if other is not t:
            s.doc["tabs"].remove(t)
            s.doc["tabs"].insert(s.doc["tabs"].index(other) if other else len(s.doc["tabs"]), t)
            t.pop("folder", None)
            if other and other.get("folder"):
                t["folder"] = other["folder"]
            s.save()
        return tabs_summary(s.doc)
    if act == "rename":
        if not a.get("name"):
            raise AgentError("name is required")
        t["name"] = a["name"]
    elif act == "duplicate":
        if t["type"] != "partStudio":
            raise AgentError("Only Part Designs can be duplicated")
        c = copy.deepcopy(t)
        c = incontext.renamed(c, lambda: uid("A"))
        c["id"] = uid("T")
        c["name"] = a.get("name") or t["name"] + " (copy)"
        s.doc["tabs"].insert(s.doc["tabs"].index(t) + 1, c)
    elif act == "delete":
        if len(s.doc["tabs"]) < 2:
            raise AgentError("A document needs at least one tab")
        s.doc["tabs"].remove(t)
        if t["type"] == "generative":     # its own Part Design goes with it
            s.doc["tabs"] = [x for x in s.doc["tabs"] if x.get("genOf") != t["id"]]
        if s.doc.get("activeTab") == t["id"]:
            s.doc["activeTab"] = s.doc["tabs"][0]["id"]
    s.save()
    return tabs_summary(s.doc)


@tool("versions", "Document versions (named snapshots), as in the Versions panel: list, create, restore (the current state is replaced; "
      "make a version first if you may want it back), or delete.",
      {"action": {"type": "string", "enum": ["list", "create", "restore", "delete"]}, "name": {"type": "string", "description": "Version name"}},
      ["action"])
def t_versions(host, a):
    s = Session(host, a)
    vs = s.doc.setdefault("versions", [])
    act = a["action"]
    import time as _t
    if act == "create":
        snap = copy.deepcopy(s.doc)
        snap.pop("versions", None)
        snap.pop("comments", None)        # comments stay as they are when a version is restored
        vs.append({"id": uid("V"), "name": a.get("name") or "V%d" % (len(vs) + 1), "time": int(_t.time() * 1000), "snapshot": snap})
        s.save()
    elif act in ("restore", "delete"):
        v = next((v for v in vs if a.get("name") in (v["id"], v["name"])), None)
        if v is None:
            raise AgentError("Version %r not found. Versions: %s" % (a.get("name"), ", ".join(v["name"] for v in vs)))
        if act == "restore":
            keep = vs
            s.doc.clear()
            s.doc.update(copy.deepcopy(v["snapshot"]))
            s.doc["versions"] = keep
        else:
            vs.remove(v)
        s.save()
    return {"versions": [{"name": v["name"], "id": v["id"], "time": v.get("time")} for v in s.doc.get("versions", [])]}


# ======================================================================== assemblies
def m_mul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def m_inv(M):
    R = [[M[j][i] for j in range(3)] for i in range(3)]
    t = [-sum(R[i][k] * M[k][3] for k in range(3)) for i in range(3)]
    return [R[0] + [t[0]], R[1] + [t[1]], R[2] + [t[2]], [0, 0, 0, 1]]


def m_rot(axis, ang):
    c, s_ = math.cos(ang), math.sin(ang)
    if axis == "x":
        return [[1, 0, 0, 0], [0, c, -s_, 0], [0, s_, c, 0], [0, 0, 0, 1]]
    if axis == "y":
        return [[c, 0, s_, 0], [0, 1, 0, 0], [-s_, 0, c, 0], [0, 0, 0, 1]]
    return [[c, -s_, 0, 0], [s_, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]


def m_trans(t):
    return [[1, 0, 0, t[0]], [0, 1, 0, t[1]], [0, 0, 1, t[2]], [0, 0, 0, 1]]


def placement_matrix(pl):
    t = (pl or {}).get("t") or [0, 0, 0]
    r = [math.radians(v) for v in ((pl or {}).get("r") or [0, 0, 0])]
    return m_mul(m_trans(t), m_mul(m_rot("x", r[0]), m_mul(m_rot("y", r[1]), m_rot("z", r[2]))))   # three.js Euler 'XYZ'


def matrix_placement(M):
    m13 = max(-1.0, min(1.0, M[0][2]))
    ry = math.asin(m13)
    if abs(m13) < 0.9999999:
        rx, rz = math.atan2(-M[1][2], M[2][2]), math.atan2(-M[0][1], M[0][0])
    else:
        rx, rz = math.atan2(M[2][1], M[1][1]), 0.0
    r6 = lambda v: round(v, 6)
    return {"t": [r6(M[i][3]) for i in range(3)], "r": [r6(math.degrees(x)) for x in (rx, ry, rz)]}


def connector_matrix(c):
    z = c["z"]
    L = norm(z) or 1.0
    z = [v / L for v in z]
    x = c.get("x") or ([1, 0, 0] if abs(z[0]) < 0.9 else [0, 1, 0])
    d = dot(x, z)
    x = [x[i] - z[i] * d for i in range(3)]
    L = norm(x)
    x = [v / L for v in x]
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    o = c["o"]
    return [[x[0], y[0], z[0], o[0]], [x[1], y[1], z[1], o[1]], [x[2], y[2], z[2], o[2]], [0, 0, 0, 1]]


def clamp_range(v, lo, hi):
    v = float(v or 0)
    if lo is not None and v < lo:
        v = float(lo)
    if hi is not None and v > hi:
        v = float(hi)
    return v


def mate_value(m):
    return clamp_range(m.get("value"), m.get("min"), m.get("max"))


# Mate types and their free motions (twin of ui/js/assembly.js MATE_TYPES): [key, "a" (deg) | "d" (mm), label].
# The first is the primary motion (m["value"], m["min"], m["max"]); the others are in m["dofs"][key].
MATE_DOFS = {
    "fastened": [],
    "revolute": [("rz", "a", "Angle")],
    "slider": [("tz", "d", "Distance")],
    "cylindrical": [("rz", "a", "Angle"), ("tz", "d", "Along axis")],
    "pin_slot": [("tx", "d", "Along slot"), ("rz", "a", "Angle")],
    "planar": [("tx", "d", "X"), ("ty", "d", "Y"), ("rz", "a", "Angle")],
    "ball": [("rz", "a", "Spin"), ("ry", "a", "Tilt Y"), ("rx", "a", "Tilt X")],
    "parallel": [("tx", "d", "X"), ("ty", "d", "Y"), ("tz", "d", "Gap (Z)"), ("rz", "a", "Angle")],
    "screw": [("rz", "a", "Angle")],
    "tangent": [],
}
# the document spells pin slot "pinSlot" (the UI's key); agents use "pin_slot"
MATE_TYPE_DOC = {"pin_slot": "pinSlot"}
MATE_TYPE_AGENT = {v: k for k, v in MATE_TYPE_DOC.items()}


def mate_dofs(m):
    return MATE_DOFS.get(MATE_TYPE_AGENT.get(m.get("type"), m.get("type")), [])


def dof_get(m, k):
    ds = mate_dofs(m)
    if ds and ds[0][0] == k:
        return {"value": m.get("value"), "min": m.get("min"), "max": m.get("max")}
    return dict((m.get("dofs") or {}).get(k) or {})


def _num(v):
    return None if v is None or v == "" else float(v)


def dof_value(m, k):
    d = dof_get(m, k)
    return clamp_range(d.get("value"), _num(d.get("min")), _num(d.get("max")))


def dof_put(m, k, v, f="value"):
    ds = mate_dofs(m)
    if ds and ds[0][0] == k:
        tgt = m
    else:
        m["dofs"] = dict(m.get("dofs") or {})
        tgt = m["dofs"][k] = dict(m["dofs"].get(k) or {})
    if v is None and f != "value":
        tgt.pop(f, None)
    else:
        tgt[f] = v
    if f == "value":
        tgt["value"] = clamp_range(v, _num(tgt.get("min")), _num(tgt.get("max")))


def dof_key(m, k):
    ds = mate_dofs(m)
    return "M|%s" % m["id"] if ds and ds[0][0] == k else "M|%s|%s" % (m["id"], k)


def relation_k(r):
    return float(r.get("ratio") or 0) * (-1 if r.get("reverse") else 1) / (360.0 if r.get("type") == "rack" else 1.0)


def live_relations(asm):
    return [r for r in asm.get("relations") or [] if not r.get("suppressed") and (r.get("a") or {}).get("mate")
            and (r.get("b") or {}).get("mate") and r["a"]["mate"] != r["b"]["mate"]]


def driving_relation(asm, mate_id, k):
    return next((r for r in live_relations(asm) if r["b"]["mate"] == mate_id and r["b"].get("dof") == k), None)


def apply_relations(asm, mates):
    """copies of the mates with every gear / rack relation's follower set from its driver"""
    rels = live_relations(asm)
    if not rels:
        return mates
    out = [dict(m, dofs=dict(m.get("dofs") or {})) for m in mates]
    byid = {m["id"]: m for m in out}
    for _ in range(min(8, len(rels))):
        for r in rels:
            A, B = byid.get(r["a"]["mate"]), byid.get(r["b"]["mate"])
            if A is None or B is None or A.get("suppressed") or B.get("suppressed"):
                continue
            dof_put(B, r["b"]["dof"], float(r.get("offset") or 0) + relation_k(r) * dof_value(A, r["a"]["dof"]))
    return out


def _free_matrix(m):
    t = MATE_TYPE_AGENT.get(m.get("type"), m.get("type"))
    v = lambda k: dof_value(m, k)
    rz = lambda d: m_rot("z", math.radians(d))
    if t == "revolute":
        return rz(v("rz"))
    if t == "slider":
        return m_trans([0, 0, v("tz")])
    if t == "cylindrical":
        return m_mul(rz(v("rz")), m_trans([0, 0, v("tz")]))
    if t == "screw":
        a_ = v("rz")
        return m_mul(rz(a_), m_trans([0, 0, float(m.get("lead") or 0) * a_ / 360.0]))
    if t == "pin_slot":
        return m_mul(m_trans([v("tx"), 0, 0]), rz(v("rz")))
    if t == "planar":
        return m_mul(m_trans([v("tx"), v("ty"), 0]), rz(v("rz")))
    if t == "parallel":
        return m_mul(m_trans([v("tx"), v("ty"), v("tz")]), rz(v("rz")))
    if t == "ball":   # Euler order ZYX as three.js: Rz * Ry * Rx
        return m_mul(m_mul(rz(v("rz")), m_rot("y", math.radians(v("ry")))), m_rot("x", math.radians(v("rx"))))
    return m_trans([0, 0, 0])


def mate_transform(m):
    M = m_mul(m_rot("z", math.radians(90 * (m.get("rot") or 0))), _free_matrix(m))
    if not m.get("flip"):
        M = m_mul(M, m_rot("x", math.pi))
    return M


# ---- part motion: joints of a Part Design / Library item (twin of ui/js/assembly.js)
# joint: {id, name, type: revolute|slider, axis: {o, z, part, label}, parts: [moving part ids], min, max, value, suppressed}
def node_of(iid):
    return str(iid or "").split("/")[0]


def sub_part(iid):
    s_ = str(iid or "")
    return s_.split("/", 1)[1] if "/" in s_ else None


def live_joints(st):
    return [j for j in ((st or {}).get("joints") or []) if not j.get("suppressed") and j.get("axis") and j.get("parts")]


def joint_num(v, st, fallback=0.0):
    if v is None or v == "":
        return fallback
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(mathx.evaluate(str(v), mathx.variables_of((st or {}).get("features", []))))
    except Exception:
        return fallback


def joint_limits(j, st):
    return joint_num(j.get("min"), st, None), joint_num(j.get("max"), st, None)


def joint_value(j, st, values=None):
    v = float(values[j["id"]]) if values and j["id"] in values else joint_num(j.get("value"), st, 0.0)
    lo, hi = joint_limits(j, st)
    return clamp_range(v, lo, hi)


def joint_matrix(j, v):
    z = j["axis"]["z"]
    L = norm(z) or 1.0
    z = [c / L for c in z]
    if j["type"] == "slider":
        return m_trans([z[0] * v, z[1] * v, z[2] * v])
    o = j["axis"]["o"]
    a = math.radians(v)
    c, s_, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    x, y, w = z
    R = [[t * x * x + c, t * x * y - s_ * w, t * x * w + s_ * y, 0],
         [t * x * y + s_ * w, t * y * y + c, t * y * w - s_ * x, 0],
         [t * x * w - s_ * y, t * y * w + s_ * x, t * w * w + c, 0], [0, 0, 0, 1]]
    return m_mul(m_trans(o), m_mul(R, m_trans([-o[0], -o[1], -o[2]])))


def joint_chain(st, pid):
    js = live_joints(st)
    out = []

    def visit(j, d):
        if any(x is j for x in out) or d > 20:
            return
        out.append(j)
        for q in js:
            if q is not j and j["axis"].get("part") in q.get("parts", []):
                visit(q, d + 1)

    for j in js:
        if pid in j.get("parts", []):
            visit(j, 0)

    def depth(j, d=0):
        par = next((q for q in js if q is not j and j["axis"].get("part") in q.get("parts", [])), None)
        return depth(par, d + 1) if par is not None and d < 20 else d

    return sorted(out, key=depth)


def part_local(st, pid, values=None):
    ch = joint_chain(st, pid)
    if not ch:
        return None
    M = m_trans([0, 0, 0])
    for j in ch:
        M = m_mul(M, joint_matrix(j, joint_value(j, st, values)))
    return M


class AsmMats(dict):
    """instance id -> world matrix; '<instance>/<part>' gives a part of a whole instance, moved by its joints"""
    doc = None
    insts = None
    # filled in when mates close a loop or touch (see solve_assembly)
    failed, loops, q, floats, linked = {}, frozenset(), {}, (), frozenset()

    def __missing__(self, key):
        pid = sub_part(key)
        if pid is None:
            raise KeyError(key)
        inst = self.insts.get(node_of(key))
        if inst is None:
            raise KeyError(key)
        M = dict.__getitem__(self, inst["id"])
        L = part_local(studio_by_id(self.doc, inst["studio"]), pid, inst.get("joints")) if self.doc is not None else None
        return m_mul(M, L) if L else M

    def __contains__(self, key):
        return dict.__contains__(self, key) or (sub_part(key) is not None and node_of(key) in self.insts)

    def get(self, key, d=None):
        try:
            return self[key]
        except KeyError:
            return d


CONTACT_TYPES = ("tangent",)       # mates that only make two faces touch: they never place a part on their own


def solve_assembly(asm, doc=None, held=(), search=False):
    """Python twin of ui/js/assembly.js solveAssembly: instance id (or '<instance>/<part>') -> world matrix.
    held: 'mate id|dof' keys whose values must stay. Mates that close a loop are solved together (matesolver.py); the
    result then also has failed {mate id: mm off}, loops, q {mate id: {dof: value}}, floats and linked."""
    insts = asm.get("instances", [])
    byid = {i["id"]: i for i in insts}

    def cm(c):
        M = connector_matrix(c)
        pid = sub_part(c["inst"])
        if pid is None or doc is None:
            return M
        inst = byid.get(node_of(c["inst"]))
        L = inst and part_local(studio_by_id(doc, inst["studio"]), pid, inst.get("joints"))
        return m_mul(L, M) if L else M

    def alive(m):
        a, b = node_of((m.get("a") or {}).get("inst")), node_of((m.get("b") or {}).get("inst"))
        return (not m.get("suppressed") and a in byid and b in byid and a != b
                and not byid[a].get("suppressed") and not byid[b].get("suppressed"))

    live = [m for m in asm.get("mates", []) if alive(m)]
    contacts = [m for m in live if m["type"] in CONTACT_TYPES]
    mates = [m for m in apply_relations(asm, asm.get("mates", [])) if alive(m) and m["type"] not in CONTACT_TYPES]
    mats = AsmMats()
    mats.doc, mats.insts = doc, byid
    order, loose = [], set()
    roots = [i for i in insts if i.get("fixed")] or insts[:1]
    for r in roots:
        mats[r["id"]] = placement_matrix(r.get("placement"))
    progress = True
    while progress:
        progress = False
        for m in mates:
            na, nb = node_of(m["a"]["inst"]), node_of(m["b"]["inst"])
            A, B = dict.get(mats, na), dict.get(mats, nb)
            if (A is None) == (B is None):
                continue
            T = m_mul(m_mul(cm(m["a"]), mate_transform(m)), m_inv(cm(m["b"])))
            if A is not None:
                mats[nb] = m_mul(A, T)
                order.append({"mate": m["id"], "child": nb, "parent": na})
            else:
                mats[na] = m_mul(B, m_inv_full(T))
                order.append({"mate": m["id"], "child": na, "parent": nb})
            progress = True
        if not progress:
            free = next((i for i in insts if not dict.__contains__(mats, i["id"]) and any(node_of(m["a"]["inst"]) == i["id"] or node_of(m["b"]["inst"]) == i["id"] for m in mates)), None)
            if free:
                mats[free["id"]] = placement_matrix(free.get("placement"))
                loose.add(free["id"])
                progress = True
    for i in insts:
        if not dict.__contains__(mats, i["id"]):
            mats[i["id"]] = placement_matrix(i.get("placement"))
            loose.add(i["id"])
    if len(order) < len(mates) or contacts:
        _solve_loops(asm, doc, mats, [m for m in live if m["type"] not in CONTACT_TYPES], contacts, order, loose, cm, held, search)
    return mats


def _solve_loops(asm, doc, mats, mates, contacts, order, loose, cm, held, search):
    up = {e["child"]: e["parent"] for e in order}

    def root(i):
        while i in up:
            i = up[i]
        return i

    # a loose part (or loose group) that touches something is moved by that contact
    flt = {r for m in contacts for r in (root(node_of(m["a"]["inst"])), root(node_of(m["b"]["inst"]))) if r in loose}
    hold = set(held)
    # a value that follows the assembly's configuration is not the solver's to change
    hold |= {"%s|%s" % (m["id"], mate_dofs(m)[0][0]) for m in mates if m.get("valueExpr") and mate_dofs(m)}
    rows = lambda M: [float(x) for r in M[:3] for x in r]
    sm = []
    for m in mates:
        ds = {d[0]: dof_get(m, d[0]) for d in mate_dofs(m)}
        sm.append({"id": m["id"], "a": node_of(m["a"]["inst"]), "b": node_of(m["b"]["inst"]), "Ca": rows(cm(m["a"])), "Cb": rows(cm(m["b"])),
                   "type": MATE_TYPE_DOC.get(m["type"], m["type"]), "rot": m.get("rot") or 0, "flip": bool(m.get("flip")), "lead": float(m.get("lead") or 0),
                   "q": {k: float(d.get("value") or 0) for k, d in ds.items()}, "lim": {k: [_num(d.get("min")), _num(d.get("max"))] for k, d in ds.items()}})
    sol = matesolver.solve_mechanism({
        "bodies": {i["id"]: {"M": rows(dict.__getitem__(mats, i["id"])), "float": i["id"] in flt} for i in asm["instances"]},
        "order": order, "mates": sm, "held": hold,
        "contacts": [{"id": m["id"], "a": node_of(m["a"]["inst"]), "b": node_of(m["b"]["inst"]), "sa": _contact_surface(asm, doc, m["a"]),
                      "sb": _contact_surface(asm, doc, m["b"]), "flip": bool(m.get("flip"))} for m in contacts],
        "ties": [{"a": "%s|%s" % (r["a"]["mate"], r["a"]["dof"]), "b": "%s|%s" % (r["b"]["mate"], r["b"]["dof"]), "k": relation_k(r),
                  "off": float(r.get("offset") or 0)} for r in live_relations(asm)]}, search=search)
    for i, M in sol["bodies"].items():
        mats[i] = [M[0:4], M[4:8], M[8:12], [0, 0, 0, 1]]
    mats.failed = {i: e for i, e in sol["err"].items() if not e < matesolver.HOLDS}
    mats.loops, mats.q, mats.floats, mats.linked = sol["loops"], sol["q"], sol["floats"], sol["linked"]


def _contact_surface(asm, doc, c):
    """the face or edge a tangent mate touches, in its instance's frame"""
    s = dict({"t": "plane"}, **(c.get("surf") or {}))
    s.update(o=c["o"], z=c["z"])
    pid = sub_part(c["inst"])
    if pid is not None and doc is not None:
        inst = next((i for i in asm["instances"] if i["id"] == node_of(c["inst"])), None)
        L = inst and part_local(studio_by_id(doc, inst["studio"]), pid, inst.get("joints"))
        if L:
            turn = lambda v: [sum(L[r][k] * v[k] for k in range(3)) for r in range(3)]
            s["o"] = [x + L[r][3] for r, x in enumerate(turn(s["o"]))]
            s["z"] = turn(s["z"])
            if s.get("x"):
                s["x"] = turn(s["x"])
    return s


def write_solved(asm, mats):
    """twin of writeSolved: store what a solve moved, so the next one starts from this pose"""
    for m in asm.get("mates", []):
        q = mats.q.get(m["id"])
        if q is None or m["id"] in mats.failed:
            continue
        for d in mate_dofs(m):
            k = d[0]
            if k in q and not driving_relation(asm, m["id"], k) and abs(q[k] - dof_value(m, k)) > 2e-6:
                dof_put(m, k, round(q[k], 6))
    for i in asm.get("instances", []):
        if i["id"] in mats.floats:
            i["placement"] = matrix_placement(mats[i["id"]])


def pose_drivers(asm, doc, vals):
    """Twin of poseDrivers: move motions to new values ([(key, value)], keys "M|mate", "M|mate|dof", "J|instance|joint")
    and let the rest of the mechanism follow, a closed loop in small steps. Changes asm. Returns (mats, blocked)."""
    ds = []
    for key, v in vals:
        p = key.split("|")
        if p[0] == "M":
            m = next((m for m in asm.get("mates", []) if m["id"] == p[1]), None)
            k = p[2] if len(p) > 2 else (mate_dofs(m)[0][0] if m is not None and mate_dofs(m) else None)
            if k:
                ds.append((m, k, float(v)))
        else:
            i = next((i for i in asm.get("instances", []) if i["id"] == p[1]), None)
            if i is not None:
                ds.append((i, "J|" + p[2], float(v)))
    held = {"%s|%s" % (o["id"], k) for o, k, _ in ds if not k.startswith("J|")}

    def put(o, k, v):
        if k.startswith("J|"):
            o["joints"] = dict(o.get("joints") or {}, **{k[2:]: v})
        else:
            dof_put(o, k, v)

    def now(o, k):
        if not k.startswith("J|"):
            return dof_value(o, k)
        st = studio_by_id(doc, o["studio"]) if doc is not None else None
        j = next((j for j in live_joints(st) if j["id"] == k[2:]), None)
        return joint_value(j, st, o.get("joints")) if j else 0.0

    mats = solve_assembly(asm, doc)
    if not mats.loops:
        for o, k, v in ds:
            put(o, k, v)
        return solve_assembly(asm, doc), False
    write_solved(asm, mats)
    before = len(mats.failed)
    start = [now(o, k) for o, k, _ in ds]
    go = lambda t: [put(o, k, a + (v - a) * t) for (o, k, v), a in zip(ds, start)]
    n = min(120, max(1, math.ceil(max([abs(v - a) for (o, k, v), a in zip(ds, start)] or [0]) / 5)))
    at, dt = 0.0, 1.0 / n
    while at < 1 - 1e-9:
        t = min(1.0, at + dt)
        go(t)
        nxt = solve_assembly(asm, doc, held)
        if len(nxt.failed) > before:          # too far: a smaller step, down to about 0.01 degree
            go(at)
            dt /= 4
            if dt * n < 1 / 300.0:
                return solve_assembly(asm, doc, held), True
            continue
        at, mats = t, nxt
        write_solved(asm, mats)
    return mats, False


def studio_parts(host, st):
    feats = st["features"][:st["rollback"]] if st.get("rollback") is not None else st["features"]
    return host.regen(feats, None).get("parts", []) if feats else []


def flat_instances(host, s, asm):
    """one entry per body: plain instances as they are, whole instances split into their parts (id '<instance>/<part>')"""
    out = []
    for i in asm.get("instances", []):
        if not i.get("whole"):
            out.append(i)
            continue
        st = studio_by_id(s.doc, i["studio"])
        if st is None:
            continue
        for p in studio_parts(host, st):
            if (st.get("hidden") or {}).get(p["id"]):
                continue
            nm = (st.get("partNames") or {}).get(p["id"]) or p.get("defaultName") or p["id"]
            out.append(dict(i, id="%s/%s" % (i["id"], p["id"]), part=p["id"], owner=i["id"], name="%s > %s" % (i["name"], nm)))
    return out


def m_inv_full(M):
    return m_inv(M)    # rigid transforms only


def find_asm(s, sel):
    asm = _find_asm(s, sel)
    for sid in {str(i.get("studio")).split("@")[0] for i in asm.get("instances", [])}:
        st = studio_by_id(s.doc, sid)
        if st is not None and st is not s.studio and st.get("fits"):
            follow_fits(s, st)
    follow_connectors(s, asm)
    return asm


def follow_connectors(s, asm):
    """keep mates on their faces and edges when parts changed size (connectors.py), as the window does after a rebuild"""
    got = {}
    insts = {i["id"]: i for i in asm.get("instances", [])}

    def parts(sid):
        if sid not in got:
            st = studio_by_id(s.doc, sid)
            res = None
            if st is not None and (st.get("rollback") is None or st["rollback"] >= len(st["features"])):
                try:
                    res = s.host.regen(st["features"], None)
                except Exception:
                    res = None
            got[sid] = {} if not res or res.get("errors") else {p["id"]: p for p in res.get("parts", [])}
        return got[sid]

    for m in asm.get("mates", []):
        for c in (m.get("a"), m.get("b")):
            inst = insts.get(node_of((c or {}).get("inst")))
            if inst is None or not (c.get("ref") or c.get("label") in ("Face center", "Circular edge", "Edge midpoint")):
                continue
            p = parts(inst["studio"]).get(sub_part(c["inst"]) or inst.get("part"))
            if p is not None:
                connectors.follow(m, c, p, lambda i, inst=inst, p=p: _outline(s, inst["studio"], p, i))


def _outline(s, sid, part, index):
    st = studio_by_id(s.doc, sid)
    fn = getattr(s.host, "face_outline", None)
    return fn(st["features"], None, part["id"], index, part["faces"][index]["c"]) if fn else None


def _find_asm(s, sel):
    asms = [t for t in s.doc["tabs"] if t["type"] == "assembly"]
    if not asms:
        raise AgentError("This document has no Assembly. Call create_tab type 'assembly'.")
    if sel in (None, ""):
        act = next((t for t in asms if t["id"] == active_tab(s)), None)
        return act or asms[0]
    return find_tab(s, sel, "assembly")


def find_inst(asm, sel):
    for i in asm["instances"]:
        if sel in (i["id"], i["name"]):
            return i
    raise AgentError("Instance %r not found. Instances: %s" % (sel, ", ".join(i["name"] for i in asm["instances"])))


ASM = {"type": "string", "description": "Assembly tab name or id. Default: the active one, else the first."}


def _mate_motion_summary(asm, m):
    """free motions of a mate for get_assembly: {dof: {value, min, max, unit, driven_by}} (mates with more than one), lead"""
    ds = mate_dofs(m)
    out = {}
    if m.get("lead") is not None:
        out["lead"] = m["lead"]
    if len(ds) > 1 or any(driving_relation(asm, m["id"], d[0]) for d in ds):
        eff = next((x for x in apply_relations(asm, [m] + [y for y in asm.get("mates", []) if y is not m]) if x["id"] == m["id"]), m)
        mo = {}
        for k, kind, label in ds:
            d = dof_get(m, k)
            e = {"value": round(dof_value(eff, k), 6), "unit": "deg" if kind == "a" else "mm", "label": label}
            for f in ("min", "max"):
                if d.get(f) is not None:
                    e[f] = d[f]
            r = driving_relation(asm, m["id"], k)
            if r:
                e["driven_by"] = r.get("name") or r["id"]
            mo[k] = e
        out["motions"] = mo
    return out


@tool("get_assembly", "Instances (part, studio, solved world position/rotation, fixed), mates and their values, and flags for "
      "mate mistakes.", {"assembly": ASM})
def t_getasm(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    mats = solve_assembly(asm, s.doc)
    if mats.loops:                 # show the values the mates have in the solved pose
        asm = dict(asm, mates=[dict(m) for m in asm.get("mates", [])], instances=[dict(i) for i in asm["instances"]])
        write_solved(asm, mats)
    names = {t["id"]: t["name"] for t in s.doc["tabs"]}
    insts = []
    for i in asm["instances"]:
        pl = matrix_placement(mats[i["id"]])
        src = studio_by_id(s.doc, i["studio"]) or {}
        extra = {"library_item": src.get("name"), "parameters": library_values(studio_by_id(s.doc, i["studio"].partition("@")[0]) or src, i["studio"])} if src.get("lib") else {}
        if not src.get("lib") and config_feature(src):
            extra["configuration"] = config_values(base_studio(s.doc, i["studio"]), i["studio"])
        if i.get("configExpr"):
            extra["configuration_driven_by"] = i["configExpr"]
        if i.get("suppressed"):
            extra["suppressed"] = True
        if i.get("suppressedWhen"):
            extra["suppressed_when"] = i["suppressedWhen"]
        if i.get("whole"):
            extra["whole"] = True
            extra["joints"] = [joint_summary(j, src, i) for j in live_joints(src)]
        insts.append(dict({"id": i["id"], "name": i["name"], "part": i["part"], "part_studio": names.get(i["studio"].partition("@")[0]) if not src.get("lib") else None,
                      "fixed": bool(i.get("fixed")),
                      "position": pl["t"], "rotation_deg": pl["r"]}, **extra))
    mates = [{"id": m["id"], "name": m.get("name"), "type": MATE_TYPE_AGENT.get(m["type"], m["type"]), "value": m.get("value"), "flip": bool(m.get("flip")),
              "quarter_turns": m.get("rot", 0), "suppressed": bool(m.get("suppressed")),
              **({"closes_loop": True} if m["id"] in mats.loops and m["type"] not in CONTACT_TYPES else {}),
              "first": conn_summary(s, asm, m["a"]), "second": conn_summary(s, asm, m["b"]),
              **({"min": m["min"]} if m.get("min") is not None else {}), **({"max": m["max"]} if m.get("max") is not None else {}),
              **({"value_expression": m["valueExpr"]} if m.get("valueExpr") else {}),
              **({"suppressed_when": m["suppressedWhen"]} if m.get("suppressedWhen") else {}),
              **_mate_motion_summary(asm, m)}
             for m in asm.get("mates", [])]
    out = {"assembly": asm["name"], "instances": insts, "mates": mates}
    if asm.get("patterns"):       # the fastened mates of a pattern's copies are its own business
        own = {m["id"] for m in asm["mates"] if m.get("pattern")}
        out["mates"] = [m for m in mates if m["id"] not in own]
        nm = {i["id"]: i["name"] for i in asm["instances"]}
        out["patterns"] = [{"name": p["name"], "type": p["type"], "of": nm.get(p["seed"]), "count": p["count"], "step": p["step"]} for p in asm["patterns"]]
    if asm.get("relations"):
        mn = {m["id"]: m.get("name") or m["id"] for m in asm.get("mates", [])}
        out["relations"] = [{"id": r["id"], "name": r.get("name"), "type": r["type"], "driver": mn.get((r.get("a") or {}).get("mate"), "(deleted)"),
                             "driven": mn.get((r.get("b") or {}).get("mate"), "(deleted)"), "ratio": r.get("ratio"), "reverse": bool(r.get("reverse")),
                             "suppressed": bool(r.get("suppressed"))} for r in asm["relations"]]
    if (asm.get("config") or {}).get("inputs"):
        out["configuration"] = {"inputs": [q["key"] for q in asm["config"]["inputs"]], "values": asm_values(asm)}
    fl = quick_asm_flags(host, s, asm)
    if fl:
        out["flags"] = fl
    return out


def joint_summary(j, st, inst=None):
    lo, hi = joint_limits(j, st)
    out = {"id": j["id"], "name": j.get("name"), "type": j["type"], "unit": "deg" if j["type"] == "revolute" else "mm",
           "value": round(joint_value(j, st, (inst or {}).get("joints")), 4), "min": lo, "max": hi}
    if inst is not None and (inst.get("locked") or {}).get(j["id"]):
        out["locked"] = True
    return out


def conn_summary(s, asm, c):
    inst = next((i for i in asm["instances"] if i["id"] == node_of(c.get("inst"))), None)
    out = {"instance": inst["name"] if inst else None, "connector": c.get("label")}
    pid = sub_part(c.get("inst"))
    if pid and inst:
        st = studio_by_id(s.doc, inst["studio"]) or {}
        out["part"] = (st.get("partNames") or {}).get(pid) or next((p.get("defaultName") for p in studio_parts(s.host, st) if p["id"] == pid), pid)
    return out


def quick_asm_flags(host, s, asm):
    """problems worth telling an agent at once: mate/fix mistakes (not the 'info' ones, and never the slow overlap test)"""
    try:
        return [f["message"] for f in asm_flags(s, asm) if f["severity"] != "info"]
    except Exception:
        return []


# ---------------------------------------------------------------- a part edited in place, fitted to its neighbours
def full_features(doc, st):
    """a Part Design's features up to its rollback bar, with the parts they are fitted to (incontext.expand)"""
    from mock_engine import sketches_to_entities     # plain Python, no FreeCAD needed
    rb = st.get("rollback")
    feats = st.get("features", [])
    return incontext.expand(feats if rb is None else feats[:rb], sketches_to_entities, doc)


def sketch_frame(s, plane):
    """{o, x, y, n} of a sketch plane, before the sketch is built (regen.py resolve_frame)"""
    from mock_engine import PLANES
    if isinstance(plane, str):
        return dict(zip("oxyn", PLANES[plane]))
    if plane.get("kind") == "datum":
        fr = next((p["frame"] for p in s.result().get("planes", []) if p["id"] == plane["id"]), None)
        if fr is None:
            raise AgentError("That plane is not built")
        return fr
    n = [x / norm(plane["n"]) for x in plane["n"]]
    ref = [1, 0, 0] if abs(n[0]) < 0.9 else [0, 1, 0]
    x = [r - dot(ref, n) * v for r, v in zip(ref, n)]
    x = [v / norm(x) for v in x]
    return {"o": [v * dot(plane["c"], n) for v in n], "x": x, "y": [n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0]], "n": n}


def use_edges(s, f, entities):
    """the {type:'use', part, edges} entries of create_sketch / update_sketch"""
    frame = None
    for e in entities:
        if e.get("type") != "use":
            continue
        frame = frame or sketch_frame(s, f["plane"])
        p = s.find_part(e.get("part"))
        for r in s.edge_refs(p["id"], e.get("edges", e.get("edge", "all"))):
            rec = p["edges"][int(r["key"].rsplit("|", 1)[1])]
            n0 = len(f["sketch"]["curves"])
            if not incontext.project(f["sketch"], p["id"], p.get("_edges", p["edges"])[p["edges"].index(rec)], p.get("_m") or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0], frame, uid):
                raise AgentError("The edge at %s can't be projected into this sketch (a circle must be parallel to it)" % r3(rec["c"]))
            for c in f["sketch"]["curves"][n0:]:
                if e.get("construction"):
                    c["construction"] = True
                if not incontext.is_around(p["id"]):
                    c.pop("src", None)


def _poses(s, asm, iid):
    """where every part of an assembly is now, seen from the instance that is edited: {flat instance id: 12 numbers}"""
    mats = solve_assembly(asm, s.doc)
    inv = m_inv(mats[iid])
    return {i["id"]: incontext.rows(m_mul(inv, mats[i["id"]])) for i in flat_instances(s.host, s, asm) if node_of(i["id"]) != iid}


def _fit_of(s, asm=None, inst=None):
    """The fit of this Part Design to use: for one instance of an assembly when given, else the last one chosen; made when new."""
    st = s.studio
    if inst is None:
        fits = [f for f in st.get("fits") or [] if any(t["id"] == f["asm"] and any(i["id"] == f["inst"] for i in t["instances"]) for t in s.doc["tabs"] if t["type"] == "assembly")]
        if fits:
            return fits[-1]
        at = [(t, i) for t in s.doc["tabs"] if t["type"] == "assembly" for i in t.get("instances", []) if str(i.get("studio")).split("@")[0] == st["id"]]
        if len(at) != 1:
            raise AgentError("%s is %s: call edit_in_place first to say as which instance it is edited" % (st["name"], "used %d times in assemblies" % len(at) if at else "in no assembly"))
        asm, inst = at[0]
    fits = st.setdefault("fits", [])
    fit = next((f for f in fits if f["asm"] == asm["id"] and f["inst"] == inst["id"]), None)
    if fit is None:
        fit = {"id": uid("A"), "asm": asm["id"], "inst": inst["id"], "poses": _poses(s, asm, inst["id"]), "parts": {}}
    else:
        fits.remove(fit)
        if not any(incontext.split(p)[0] == fit["id"] for f in st["features"] for p in incontext.used_ids(f)):
            fit["poses"] = _poses(s, asm, inst["id"])        # nothing depends on the old places yet
    fits.append(fit)
    return fit


def around_part(s, sel):
    """A neighbour of the part that is edited in place, as a part record in this Part Design's coordinates."""
    fit = incontext.find_fit(s.doc, incontext.split(sel)[0]) if incontext.is_around(sel) else _fit_of(s)
    asm = next((t for t in s.doc["tabs"] if t["id"] == (fit or {}).get("asm")), None)
    if asm is None:
        raise AgentError("The assembly this part was fitted in is gone")
    want = incontext.split(sel)[1] if incontext.is_around(sel) else sel.split(":", 1)[1].strip()
    flat = [i for i in flat_instances(s.host, s, asm) if node_of(i["id"]) != fit["inst"]]
    i = next((i for i in flat if want in (i["id"], i["name"])), None)
    if i is None:
        raise AgentError("No part %r around it. There are: %s" % (want, ", ".join(x["name"] for x in flat)))
    if incontext.depends_on(s.doc, i["studio"], s.studio["id"]):
        raise AgentError("%s is made in this Part Design, or is itself fitted to it, so this part can't be fitted to it" % i["name"])
    if i["id"] not in fit["poses"]:           # inserted after the part was first edited in place
        fit["poses"][i["id"]] = _poses(s, asm, fit["inst"])[i["id"]]
    fit.setdefault("parts", {})[i["id"]] = {"studio": i["studio"], "part": i["part"], "name": i["name"]}
    st, m = studio_by_id(s.doc, i["studio"]), fit["poses"][i["id"]]
    p = next((p for p in studio_parts(s.host, st) if p["id"] == i["part"]), None) if st else None
    if p is None:
        raise AgentError("%s does not build" % i["name"])
    b = p.get("bbox") or [0, 0, 0, 0, 0, 0]
    c = [incontext.point(m, [b[x], b[y], b[z]]) for x in (0, 3) for y in (1, 4) for z in (2, 5)]
    return dict(p, id=fit["id"] + incontext.SEP + i["id"], faces=[incontext.moved_record(x, m) for x in p["faces"]],
                edges=[incontext.moved_record(x, m) for x in p["edges"]], bbox=[f(q[k] for q in c) for f in (min, max) for k in range(3)], _edges=p["edges"], _m=m)


def follow_fits(s, st, res=None):
    """Keep a Part Design's references on the faces and edges of its neighbours when those changed, as the window does
    (ui/js/fits.js). With its own result also the edges projected into its sketches. True when something changed."""
    got, changed = {}, False

    def part(pid):
        if pid not in got:
            q = incontext.source(s.doc, pid)
            src = studio_by_id(s.doc, q["studio"]) if q else None
            p = None
            if src is not None:
                r = s.host.regen(src["features"], src.get("rollback"))
                p = next((p for p in r.get("parts", []) if p["id"] == q["part"]), None) if not r.get("errors") else None
            got[pid] = (p, q["m"]) if p else None
        return got[pid]
    for f in st.get("features", []):
        if f.get("suppressed"):
            continue
        if res is None:
            for r in incontext.refs(f):
                hit = part(r["part"])
                changed = bool(hit and incontext.follow_ref(r, *hit)) or changed
            continue
        used = incontext.used_edges(f)
        frame = next((k["frame"] for k in res.get("sketches", []) if k["id"] == f["id"]), None) if used else None
        if not frame:
            continue
        sk, moved = copy.deepcopy(f["sketch"]), set()
        for c in incontext.used_edges(dict(f, sketch=sk)):
            hit = part(c["src"]["part"])
            if hit:
                moved |= incontext.follow_curve(sk, c, hit[0], hit[1], frame)
        if not moved:
            continue
        held = {v for k in sk.get("cons", []) for v in [*k.values(), *(k.get("pts") or [])] if isinstance(v, str)}
        loose = {p for c in sk["curves"] if not c.get("src") for p in c.values() if isinstance(p, str)}
        if moved & (held | loose) or any(c["id"] in held for c in incontext.used_edges(dict(f, sketch=sk))):
            s.waiting = getattr(s, "waiting", []) + [f["name"]]      # needs the sketch solver, which is in the window
            continue
        f["sketch"], changed = sk, True
    return changed


def _around_list(s, fit, asm):
    now = _poses(s, asm, fit["inst"])
    used = {p for f in s.studio["features"] for p in incontext.used_ids(f)}
    out = []
    for i in flat_instances(s.host, s, asm):
        if node_of(i["id"]) == fit["inst"] or i.get("suppressed"):
            continue
        d = {"part": "around:" + i["name"], "fitted_to_it": fit["id"] + incontext.SEP + i["id"] in used}
        if incontext.depends_on(s.doc, i["studio"], s.studio["id"]):
            d = {"part": i["name"], "not_usable": "made in this Part Design or fitted to it"}
        else:
            p = around_part(s, fit["id"] + incontext.SEP + i["id"])
            d.update(bbox_min=r3(p["bbox"][:3]), bbox_max=r3(p["bbox"][3:]))
            if incontext.moved(fit["poses"][i["id"]], now[i["id"]]):
                d["moved_since"] = True
        out.append(d)
    return out


@tool("edit_in_place", "Edit a part inside an assembly: fit it to the parts around it. Says as which instance of which assembly the Part Design is "
      "edited and lists the neighbours, in the part's own coordinates. After this, every tool that takes a reference in this Part Design accepts "
      "'around:<instance name>' as the part: a sketch plane {'part':'around:Plate <1>','face':'top'}, extrude up_to, create_plane, axes, "
      "{type:'use', part, edges} in a sketch, and get_part_geometry to see a neighbour's faces and edges. The part then follows the SHAPE of that "
      "neighbour. Where the neighbour SITS is remembered from now on: moving the assembly or playing a mechanism never changes the part. "
      "moved_since marks neighbours that sit elsewhere now; update_positions: true takes the new positions.",
      {"assembly": ASM, "instance": {"type": "string", "description": "Instance name or id of the part to edit."},
       "update_positions": {"type": "boolean", "description": "Refit the part to where its neighbours are now."}}, ["instance"])
def t_edit_in_place(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    inst = find_inst(asm, a["instance"])
    st = studio_by_id(s.doc, str(inst["studio"]).split("@")[0])
    if st is None or st.get("type") != "partStudio":
        raise AgentError("%s comes from a Library: only parts of a Part Design can be edited in place" % inst["name"])
    s.studio, s._res = st, None
    fit = _fit_of(s, asm, inst)
    out = {}
    if a.get("update_positions"):
        now, n = _poses(s, asm, inst["id"]), 0
        for k, m in now.items():
            old = fit["poses"].get(k)
            if old and incontext.moved(old, m):
                n += 1
                for f in st["features"]:
                    incontext.retarget(f, fit["id"] + incontext.SEP + k, incontext.times(m, incontext.inverse(old)))
        fit["poses"].update(now)
        out["positions_updated"] = n
        s.result(refresh=True)
        errs = s._res.get("errors") or {}
        if errs:
            out["feature_errors"] = [{"feature": f["name"], "error": errs[f["id"]]} for f in st["features"] if f["id"] in errs]
        if s.waiting:
            out["waiting_for_window"] = s.waiting
    around = _around_list(s, fit, asm)
    s.save()
    return dict({"part_studio": st["name"], "assembly": asm["name"], "instance": inst["name"], "around": around}, **out)


@tool("add_instance", "Insert a part into an assembly, or a Library model (screw, nut, ESP32...) with library_item + parameters. "
      "Part coordinates are those of its Part Design. The first instance is fixed. "
      "Fix only one part per assembly: never set fixed on a second part; attach the others with mates instead.",
      {"assembly": ASM, "part": PART, "part_studio": {"type": "string", "description": "Studio that holds the part (default: active)"},
       "position": {"type": "array", "items": {"type": "number"}, "description": "[x,y,z] mm (default: placed beside the others)"},
       "rotation": {"type": "array", "items": {"type": "number"}, "description": "[rx,ry,rz] degrees, applied X then Y then Z"},
       "fixed": {"type": "boolean", "description": "Only for the one part that anchors the assembly (the first is fixed already). Never fix more than one part."},
       "library_item": {"type": "string", "description": "Insert a model from a Library tab instead of a Part Design part (name or id)"},
       "whole": {"type": "boolean", "description": "Insert every part of the Part Design (or Library item) as ONE instance that keeps its joints "
                 "(add_joint), so the parts can move in the assembly (set_joint_value, Animate). part is then ignored."},
       "parameters": {"type": "object", "description": "With library_item: parameter values, e.g. {\"size\": \"M3\", \"length\": 12}"},
       "configuration": {"type": "object", "description": "For a configured Part Design: input values, e.g. {\"length\": 40, \"holes\": false} "
                         "(missing ones: the configuration shown in the Part Design). '=expr' follows the assembly's inputs, e.g. '=#span - 10'."},
       "name": {"type": "string"}}, [])
def t_addinst(host, a):
    if a.get("library_item"):
        s = Session(host, dict(a, part_studio=None))
        it = library_item(s.doc, a["library_item"])
        if it is None:
            names = [i["name"] for _, i in library_items(s.doc)]
            raise AgentError("Library item %r not found. Items: %s" % (a["library_item"], ", ".join(names) or "none (create_library_item)"))
        vals = {k: str(v) for k, v in (a.get("parameters") or {}).items()}
        bad = [k for k in vals if k not in {q["key"] for q in it.get("params", [])}]
        if bad:
            raise AgentError("Unknown parameter(s) %s. Parameters of %s: %s" % (", ".join(bad), it["name"], json.dumps(it.get("params", []))))
        s.studio = studio_by_id(s.doc, it["id"] + ("@" + config_id(vals) if vals else ""))
        s._res = None
        res = s.result()
        if res.get("errors"):
            raise AgentError("%s with %s fails: %s" % (it["name"], vals, "; ".join(res["errors"].values())))
        if a.get("part") is None:
            a = dict(a, part=0)
    else:
        s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    exprs = {}
    if not a.get("library_item") and (config_feature(s.studio) or a.get("configuration")):
        # a configured Part Design: the instance always names its whole configuration, so switching the one shown
        # in the Part Design tab leaves it alone. Values starting with '=' follow the assembly's inputs.
        cfg = dict(a.get("configuration") or {})
        exprs = {k: v for k, v in cfg.items() if isinstance(v, str) and v.startswith("=")}
        sid = configured_id(s.doc, s.studio["id"], {k: v for k, v in cfg.items() if k not in exprs})
        s.studio = studio_by_id(s.doc, sid)
        s._res = None
        res = s.result()
        if res.get("errors"):
            raise AgentError("%s with %s fails: %s" % (s.studio["name"], cfg, "; ".join(res["errors"].values())))
    if a.get("whole"):
        return add_whole_instance(host, s, asm, a)
    p = s.find_part(a.get("part"))
    base = s.studio["id"].partition("@")[0]   # every size of a Library item counts as the same model, like the UI
    count = sum(1 for i in asm["instances"] if i.get("part") == p["id"] and i["studio"].partition("@")[0] == base) + 1
    pos = a.get("position")
    if pos is None:
        pos = beside_others(host, s, asm, p.get("bbox") or [0, 0, 0, 0, 0, 0])
    inst = {"id": uid("I"), "studio": s.studio["id"], "part": p["id"], "name": a.get("name") or "%s <%d>" % (s.part_name(p["id"]), count),
            "placement": {"t": [float(v) for v in pos], "r": [float(v) for v in (a.get("rotation") or [0, 0, 0])]}}
    if a.get("fixed") or not asm["instances"]:
        inst["fixed"] = True
    if exprs:
        inst["configExpr"] = exprs
    asm["instances"].append(inst)
    errs = apply_asm_config(s.doc, asm)
    s.save()
    out = {"assembly": asm["name"], "instance": inst["name"], "id": inst["id"]}
    if config_feature(s.studio):
        out["configuration"] = config_values(base_studio(s.doc, inst["studio"]), inst["studio"])
    if errs:
        out["errors"] = errs
    fl = quick_asm_flags(host, s, asm)
    if fl:
        out["flags"] = fl
    return out


def beside_others(host, s, asm, bb):
    mats = solve_assembly(asm, s.doc)
    right = -1e18
    for i in asm["instances"]:
        st = studio_by_id(s.doc, i["studio"])
        if st is None:
            continue
        res = host.regen(st["features"], st.get("rollback"))
        for q in res["parts"]:
            if (i.get("whole") or q["id"] == i.get("part")) and q.get("bbox"):
                right = max(right, q["bbox"][3] + mats[i["id"]][0][3])
    return [right + 10 - bb[0] if right > -1e17 else 0, 0, 0]


def add_whole_instance(host, s, asm, a):
    st = s.studio
    parts = s.result()["parts"]
    if len(parts) < 2 or not live_joints(st):
        raise AgentError("%s has no joints: add_joint first (a whole instance is for parts that move), or insert single parts" % st["name"])
    bb = [min(p["bbox"][k] for p in parts if p.get("bbox")) if k < 3 else max(p["bbox"][k] for p in parts if p.get("bbox")) for k in range(6)]
    pos = a.get("position")
    if pos is None:
        pos = beside_others(host, s, asm, bb)
    count = sum(1 for i in asm["instances"] if i.get("whole") and i["studio"] == st["id"]) + 1
    inst = {"id": uid("I"), "studio": st["id"], "whole": True, "part": None, "joints": {}, "name": a.get("name") or "%s <%d>" % (st["name"], count),
            "placement": {"t": [float(v) for v in pos], "r": [float(v) for v in (a.get("rotation") or [0, 0, 0])]}}
    if a.get("fixed") or not asm["instances"]:
        inst["fixed"] = True
    asm["instances"].append(inst)
    s.save()
    return {"assembly": asm["name"], "instance": inst["name"], "id": inst["id"], "joints": [joint_summary(j, st, inst) for j in live_joints(st)],
            "note": "Mate it through one of its parts: connector {'instance': name, 'part': part name, 'face'|'edge': selector}"}


def apply_pattern(asm, p, doc):
    """make the instances and mates of an assembly match a pattern; twin of applyPattern in ui/js/asmpattern.js"""
    seed = next(i for i in asm["instances"] if i["id"] == p["seed"])
    S = solve_assembly(asm, doc)[p["seed"]]
    old = {i["nth"]: i for i in asm["instances"] if i.get("pattern") == p["id"]}
    want = [n for n in range(1, p["count"]) if n not in (p.get("skip") or [])]
    gone = {i["id"] for n, i in old.items() if n not in want}
    node = lambda c: str((c or {}).get("inst") or "").split("/")[0]
    asm["instances"] = [i for i in asm["instances"] if i["id"] not in gone]
    asm["mates"] = [m for m in asm.get("mates") or [] if m.get("pattern") != p["id"] and node(m.get("a")) not in gone and node(m.get("b")) not in gone]
    base, used, q = re.sub(r" <\d+>$", "", seed["name"]), {i["name"] for i in asm["instances"]}, 2
    names = []
    for n in want:
        M = joint_matrix({"type": "slider" if p["type"] == "linear" else "revolute", "axis": p["axis"]}, p["step"] * n)
        c = old.get(n)
        if not c:
            while "%s <%d>" % (base, q) in used:
                q += 1
            c = dict(copy.deepcopy(seed), id=uid("I"), name="%s <%d>" % (base, q), pattern=p["id"], nth=n)
            c.pop("fixed", None)
            used.add(c["name"])
            asm["instances"].append(c)
        c["placement"] = matrix_placement(m_mul(S, M))
        names.append(c["name"])
        x, z, o = ([M[r][j] for r in range(3)] for j in (0, 2, 3))
        asm["mates"].append({"id": uid("M"), "type": "fastened", "name": "%s %d" % (p["name"], n + 1), "pattern": p["id"], "value": 0, "flip": True,
                             "a": {"inst": seed["id"], "o": o, "x": x, "z": z, "label": "Pattern"},
                             "b": {"inst": c["id"], "o": [0, 0, 0], "x": [1, 0, 0], "z": [0, 0, 1], "label": "Pattern"}})
    return names


@tool("pattern_instance", "Repeat an instance in a row (linear: step mm along the direction) or round an axis (circular: step deg, default a full "
      "circle). The copies are fastened to it and move with it. axis gives the direction or centre line: a connector ({'instance', 'face'|'edge'}; a hole's "
      "edge = its axis) or {'z': [dx, dy, dz], 'origin': [x, y, z]} in assembly coordinates. To change or remove one, give pattern (its name) with a new "
      "count, step or axis, or delete: true, which removes its copies.",
      {"assembly": ASM, "instance": {"type": "string"}, "type": {"type": "string", "enum": ["linear", "circular"]}, "axis": {"type": "object"},
       "count": {"type": "integer", "description": "how many in all, the first one included"}, "step": {"type": "number"}, "name": {"type": "string"},
       "pattern": {"type": "string", "description": "an existing pattern to change"}, "restore_copies": {"type": "boolean", "description": "with pattern: bring back copies that were deleted one by one"},
       "delete": {"type": "boolean"}}, [])
def t_patinst(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    pats = asm.setdefault("patterns", [])
    if a.get("pattern"):
        p = next((x for x in pats if a["pattern"] in (x["name"], x["id"])), None)
        if not p:
            raise AgentError("No pattern '%s'. Patterns: %s" % (a["pattern"], ", ".join(x["name"] for x in pats) or "none"))
        if not any(i["id"] == p["seed"] for i in asm["instances"]):
            raise AgentError("The part this pattern repeats is gone")
        if a.get("restore_copies"):
            p.pop("skip", None)
    else:
        lack = [k for k in ("instance", "type", "axis", "count") if not a.get(k)]
        if lack:
            raise AgentError("pattern_instance needs " + ", ".join(lack))
        if a["type"] not in ("linear", "circular"):
            raise AgentError("type is linear or circular")
        p = {"id": uid("P"), "name": a.get("name") or "%s pattern %d" % (a["type"].capitalize(), len(pats) + 1), "type": a["type"],
             "seed": find_inst(asm, a["instance"])["id"]}
        pats.append(p)
    n = 1 if a.get("delete") else int(a.get("count") or p["count"])
    if not a.get("delete") and not 2 <= n <= 200:
        raise AgentError("count must be from 2 to 200")
    if a.get("axis"):
        ax, mats = a["axis"], solve_assembly(asm, s.doc)
        if ax.get("instance"):
            c = connector_for(host, s, asm, ax)
            W, p["label"] = m_mul(mats[c["inst"]], connector_matrix(c)), c["label"]
        elif ax.get("z") and norm(ax["z"]) > 1e-9:
            W = connector_matrix({"o": [float(v) for v in ax.get("origin") or [0, 0, 0]], "z": [float(v) for v in ax["z"]]})
            p["label"] = "Direction"
        else:
            raise AgentError("axis is {'instance': name, 'edge'|'face': selector} or {'z': [dx, dy, dz], 'origin': [x, y, z]}")
        L = m_mul(m_inv(mats[p["seed"]]), W)
        p["axis"] = {"o": [L[r][3] for r in range(3)], "z": [L[r][2] for r in range(3)]}
    full = p["type"] == "circular" and (p.get("step") is None or abs(p["step"] * p["count"] - 360) < 1e-6)
    if a.get("step") is not None:
        p["step"] = float(a["step"])
    elif full and n > 1:
        p["step"] = 360.0 / n
    if not p.get("step"):
        raise AgentError("step (mm between two copies) is required for a linear pattern and must not be 0")
    p["count"] = n
    names = apply_pattern(asm, p, s.doc)
    if a.get("delete"):
        asm["patterns"] = [x for x in pats if x is not p]
    s.save()
    out = {"assembly": asm["name"], "pattern": p["name"], "copies": names}
    if a.get("delete"):
        out["deleted"] = True
    fl = quick_asm_flags(host, s, asm)
    return dict(out, flags=fl) if fl else out


@tool("transform_instance", "Move/rotate an instance (absolute placement), or fix/unfree it. Mated instances follow their mates instead.",
      {"assembly": ASM, "instance": {"type": "string"}, "position": {"type": "array", "items": {"type": "number"}},
       "rotation": {"type": "array", "items": {"type": "number"}},
       "fixed": {"type": "boolean", "description": "Keep exactly one fixed part per assembly; use mates for the rest, never a second fix"},
       "name": {"type": "string"}}, ["instance"])
def t_xform(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    i = find_inst(asm, a["instance"])
    pl = i.setdefault("placement", {"t": [0, 0, 0], "r": [0, 0, 0]})
    if a.get("position") is not None:
        pl["t"] = [float(v) for v in a["position"]]
    if a.get("rotation") is not None:
        pl["r"] = [float(v) for v in a["rotation"]]
    if a.get("fixed") is not None:
        if a["fixed"]:
            i["fixed"] = True
        else:
            i.pop("fixed", None)
    if a.get("name"):
        i["name"] = a["name"]
    s.save()
    return t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})


def connector_for(host, s, asm, spec, tangent=False):
    if not isinstance(spec, dict) or not spec.get("instance"):
        raise AgentError("A mate connector is {'instance': name, 'face': selector} or {'instance': name, 'edge': selector}")
    inst = find_inst(asm, spec["instance"])
    st = studio_by_id(s.doc, inst["studio"])
    if st is None:
        raise AgentError("The instance's Part Design no longer exists")
    ps = Session(host, {"document": s.doc_name, "part_studio": st["id"]})
    iid, part = inst["id"], inst.get("part")
    if inst.get("whole"):
        if spec.get("part") is None:
            raise AgentError("%s is a whole Part Design: give part (one of %s) with the face or edge"
                             % (inst["name"], ", ".join(ps.part_name(p["id"]) for p in ps.result()["parts"])))
        part = ps.find_part(spec["part"])["id"]
        iid = "%s/%s" % (inst["id"], part)
    if tangent:
        return dict(touch_from_spec(ps, part, spec), inst=iid)
    ax = axis_from_spec(ps, part, spec, "mate connector")
    return dict(ax, inst=iid)


def touch_from_spec(ps, part, spec):
    """what a tangent mate touches: a face (flat, round, ball, cone; or its smooth outline) or a straight edge"""
    kind = "face" if spec.get("face") is not None else "edge" if spec.get("edge") is not None else None
    if kind is None:
        raise AgentError("A tangent mate needs a face (flat, round, ball, cone or a cam's side) or a straight edge of each instance")
    p = ps.find_part(part)
    ref = (ps.face_refs if kind == "face" else ps.edge_refs)(part, spec[kind])[0]
    i = int(ref["key"].split("|")[-1])
    e = p["faces" if kind == "face" else "edges"][i]
    c = connectors.touch_of(kind, e)
    if c is None:
        raise AgentError("Use a face or a straight edge for a tangent mate")
    c["ref"] = connectors.ref_of(kind, e)
    want = spec.get("outline")
    if kind == "face" and want is not False and (want or c["surf"] is None or c["ref"]["t"] == "cylinder"):
        o = _outline(ps, ps.studio["id"], p, i)
        if o and (c["surf"] is None or len(o["faces"]) > 1):
            c.update(o=o["o"], z=o["z"], surf=o["surf"], stamp=connectors.stamp(p))
    if c["surf"] is None:
        raise AgentError("That face is neither flat, round nor a ball, and not the side of an extrusion, so nothing can roll along it")
    return c


def axis_from_spec(ps, part, spec, what):
    """{face|edge|origin(+z)} on a part -> {o, z, label} in its Part Design's coordinates"""
    if spec.get("face") is not None:
        f = ps.face_refs(part, spec["face"])[0]
        F = ps.find_part(part)["faces"][int(f["key"].split("|")[-1])]
        if what == "joint" and F.get("axis") and F.get("axisPt"):
            return {"o": F["axisPt"], "z": F["axis"], "label": "Cylinder axis"}
        if what == "mate connector":
            return dict(connectors.frame_of("face", F), ref=connectors.ref_of("face", F))
        return {"o": f["c"], "z": f["n"], "label": "Face center" if f.get("planar") else "Face"}
    if spec.get("edge") is not None:
        p = ps.find_part(part)
        e = ps.edge_refs(part, spec["edge"])[0]
        idx = int(e["key"].split("|")[-1])
        E = p["edges"][idx]
        if what == "mate connector" and connectors.frame_of("edge", E):
            return dict(connectors.frame_of("edge", E), ref=connectors.ref_of("edge", E))
        if E.get("kind") == "circle":
            return {"o": E["center"], "z": E["axis"], "label": "Circular edge"}
        if E.get("kind") == "line":
            d = sub(E["b"], E["a"])
            L = norm(d) or 1.0
            return {"o": [(E["a"][k] + E["b"][k]) / 2 for k in range(3)], "z": [v / L for v in d], "label": "Edge midpoint" if what != "joint" else "Straight edge"}
        raise AgentError("Use a straight or circular edge, or a face, for the %s" % what)
    if spec.get("origin") is not None:
        return {"o": [float(v) for v in spec["origin"]], "z": [float(v) for v in (spec.get("z") or spec.get("axis") or [0, 0, 1])], "label": "Point"}
    raise AgentError("Give face or edge for the %s" % what)


CONNECTOR = {"type": "object", "description": "{'instance': name, 'face': face selector} or {'instance': name, 'edge': edge selector} "
             "(circular edge = its centre and axis). Selectors as in get_part_geometry. On a whole instance (add_instance whole) also give "
             "'part': the part of it to mate."}


def _set_dofs(m, values=None, limits=None):
    """values {dof: v} / limits {dof: [min, max]} on a mate's free motions (AgentError on a dof it does not have)"""
    keys = [d[0] for d in mate_dofs(m)]
    for k, rng in (limits or {}).items():
        if k not in keys:
            raise AgentError("A %s mate has no %r motion (it has: %s)" % (m["type"], k, ", ".join(keys) or "none"))
        lo, hi = (list(rng) + [None, None])[:2] if isinstance(rng, (list, tuple)) else (None, None)
        dof_put(m, k, None if lo is None else float(lo), "min")
        dof_put(m, k, None if hi is None else float(hi), "max")
        dof_put(m, k, dof_get(m, k).get("value") or 0)
    for k, v in (values or {}).items():
        if k not in keys:
            raise AgentError("A %s mate has no %r motion (it has: %s)" % (m["type"], k, ", ".join(keys) or "none"))
        dof_put(m, k, float(v))


@tool("add_mate", "Mate two instances: the connectors' Z axes are made to face each other (flip = same direction). "
      "fastened = rigid; revolute = turns about the connector axis (value = angle, deg); slider = slides along it (value = mm); "
      "cylindrical = turns and slides on the axis; pin_slot = slides along the first connector's X axis and turns about Z; "
      "planar = slides in the connector plane (X, Y) and turns about Z; ball = turns any way about the connector point; "
      "parallel = axes stay parallel, moves in X, Y, Z and turns about Z; screw = turning moves it along the axis by `lead` mm per turn; "
      "tangent = two faces stay in touch and roll or slide on each other (roller or ball on a flat face, pin in a slot, follower on a cam): give "
      "a flat, round, ball or cone face or a straight edge of each; a round or curved side face counts with its whole smooth outline (a cam), "
      "unless the connector has outline: false; flip = the other side. It places nothing by itself: give the parts their guides (slider, revolute...) first. "
      "value / min / max are for the first free motion (revolute, screw, cylindrical, ball: rz; slider: tz; pin_slot, planar, parallel: tx); "
      "the others go in values {dof: value} and limits {dof: [min, max]} (dof keys tx, ty, tz in mm, rx, ry, rz in deg). "
      "Tie two mates together with add_mate_relation (gears, rack and pinion).",
      {"assembly": ASM, "type": {"type": "string", "enum": ["fastened", "revolute", "slider", "cylindrical", "pin_slot", "planar", "ball", "parallel", "screw", "tangent"]},
       "first": CONNECTOR, "second": CONNECTOR,
       "value": {"type": "number"}, "flip": {"type": "boolean"}, "quarter_turns": {"type": "integer", "description": "Extra 90-degree turns about the axis (pin_slot: turns the slot direction)"},
       "min": {"type": "number", "description": "lowest value of the first free motion (dragging and Animate stay inside)"}, "max": {"type": "number"},
       "values": {"type": "object", "description": "{dof: value} for any free motion, e.g. {'tx': 5, 'ty': -2, 'rz': 30} on a planar mate"},
       "limits": {"type": "object", "description": "{dof: [min, max]} for any free motion; null for no limit on one side"},
       "lead": {"type": "number", "description": "screw: mm travelled along the axis per turn (negative = left-hand)"},
       "name": {"type": "string"}}, ["type", "first", "second"])
def t_mate(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    A = connector_for(host, s, asm, a["first"], a["type"] in CONTACT_TYPES)
    B = connector_for(host, s, asm, a["second"], a["type"] in CONTACT_TYPES)
    if a["type"] in CONTACT_TYPES and not matesolver.can_touch(A["surf"], B["surf"]):
        raise AgentError("A cone can only touch a flat face" if "cone" in (A["surf"]["t"], B["surf"]["t"]) else
                         "Two outlines cannot touch each other: give one side as a flat, round or ball face (outline: false)")
    if node_of(A["inst"]) == node_of(B["inst"]):
        raise AgentError("Pick connectors on two different instances (parts of one whole instance move with its joints instead)")
    typ = MATE_TYPE_DOC.get(a["type"], a["type"])
    if MATE_TYPE_AGENT.get(typ, typ) not in MATE_DOFS:
        raise AgentError("Unknown mate type %r" % a["type"])
    n = sum(1 for m in asm.get("mates", []) if m["type"] == typ) + 1
    label = {"pinSlot": "Pin slot"}.get(typ, typ.capitalize())
    m = {"id": uid("M"), "type": typ, "name": a.get("name") or "%s %d" % (label, n), "a": A, "b": B,
         "value": float(a.get("value", 0) or 0)}
    if a.get("flip"):
        m["flip"] = True
    if a.get("quarter_turns"):
        m["rot"] = int(a["quarter_turns"]) % 4
    if typ == "screw":
        m["lead"] = float(a.get("lead", 1) if a.get("lead") is not None else 1)
    for k in ("min", "max"):
        if a.get(k) is not None and typ != "fastened":
            m[k] = float(a[k])
    _set_dofs(m, a.get("values"), a.get("limits"))
    asm.setdefault("mates", []).append(m)
    # closing a loop: what was asked for stays, the rest of the mechanism follows; connectors can face either way
    given = [dof_key(m, d[0]) for d in mate_dofs(m) if d[0] in (a.get("values") or {}) or (a.get("value") is not None and d is mate_dofs(m)[0])]
    vals = [(k, dof_value(m, (k.split("|") + [mate_dofs(m)[0][0]])[2])) for k in given]
    mats = solve_assembly(asm, s.doc, search=True)
    if m["id"] in mats.failed and a.get("flip") is None:
        m["flip"] = not m.get("flip")
        other = solve_assembly(asm, s.doc, search=True)
        if len(other.failed) < len(mats.failed):
            mats = other
        else:
            m["flip"] = not m["flip"]
    if mats.loops:
        write_solved(asm, mats)
        if vals:
            pose_drivers(asm, s.doc, vals)
    s.save()
    return t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})


@tool("add_mate_relation", "Tie two mates' motions together. gear: the driven mate turns `ratio` times per turn of the driver "
      "(gear teeth: driver / driven; reverse true for two meshing gears, which turn opposite ways). rack: one turn of the driver "
      "(the pinion, a mate that turns) slides the driven mate (the rack: slider, cylindrical, pin slot...) by `ratio` mm "
      "(pi x pitch diameter). The driven motion keeps its current value at the driver's current value, so nothing jumps. "
      "Dragging or animating either mate moves the other. Give relation (name or id) to change an existing one, delete true removes it.",
      {"assembly": ASM, "type": {"type": "string", "enum": ["gear", "rack"]}, "driver": {"type": "string", "description": "mate name or id"},
       "driven": {"type": "string", "description": "mate name or id"}, "ratio": {"type": "number"}, "reverse": {"type": "boolean"},
       "relation": {"type": "string"}, "delete": {"type": "boolean"}, "suppressed": {"type": "boolean"}, "name": {"type": "string"}})
def t_relation(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    rels = asm.setdefault("relations", [])
    find_m = lambda q: next((m for m in asm.get("mates", []) if q in (m["id"], m.get("name"))), None)
    r = None
    if a.get("relation"):
        r = next((x for x in rels if a["relation"] in (x["id"], x.get("name"))), None)
        if r is None:
            raise AgentError("Relation %r not found" % a["relation"])
        if a.get("delete"):
            # the follower keeps the value the relation gave it
            eff = {m["id"]: m for m in apply_relations(asm, asm.get("mates", []))}
            asm["mates"] = [eff.get(m["id"], m) for m in asm.get("mates", [])]
            rels.remove(r)
            s.save()
            return t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})
    typ = a.get("type") or (r or {}).get("type")
    if typ not in ("gear", "rack"):
        raise AgentError("type must be gear or rack")
    new = dict(r or {"id": uid("R"), "type": typ, "name": a.get("name") or "%s %d" % ("Gear" if typ == "gear" else "Rack and pinion",
                                                                                     sum(1 for x in rels if x["type"] == typ) + 1)})
    new["type"] = typ
    for w, key in (("a", "driver"), ("b", "driven")):
        if a.get(key) is None and r is not None:
            continue
        m = find_m(a.get(key) or "")
        if m is None:
            raise AgentError("Mate %r not found (give %s as a mate name or id)" % (a.get(key), key))
        want = "a" if (w == "a" or typ == "gear") else "d"
        dof = next((d[0] for d in mate_dofs(m) if d[1] == want), None)
        if dof is None:
            raise AgentError("%s (%s) cannot %s" % (m.get("name"), MATE_TYPE_AGENT.get(m["type"], m["type"]), "turn" if want == "a" else "slide"))
        new[w] = {"mate": m["id"], "dof": dof}
    if new["a"]["mate"] == new["b"]["mate"]:
        raise AgentError("Pick two different mates")
    other = driving_relation(asm, new["b"]["mate"], new["b"]["dof"])
    if other is not None and other["id"] != new["id"]:
        raise AgentError("%s already drives that mate" % other.get("name"))
    if a.get("ratio") is not None:
        new["ratio"] = float(a["ratio"])
    new.setdefault("ratio", 1.0 if typ == "gear" else 31.42)
    if not new["ratio"]:
        raise AgentError("ratio must not be 0")
    if a.get("reverse") is not None:
        new["reverse"] = bool(a["reverse"])
    if a.get("suppressed") is not None:
        new["suppressed"] = bool(a["suppressed"])
    if a.get("name"):
        new["name"] = a["name"]
    others = dict(asm, relations=[x for x in rels if x["id"] != new["id"]])
    eff = {m["id"]: m for m in apply_relations(others, asm.get("mates", []))}
    new["offset"] = round(dof_value(eff[new["b"]["mate"]], new["b"]["dof"]) - relation_k(new) * dof_value(eff[new["a"]["mate"]], new["a"]["dof"]), 6)
    if r is not None:
        rels[rels.index(r)] = new
    else:
        rels.append(new)
    s.save()
    return t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})


@tool("edit_assembly", "Change or delete a mate or instance: changes on a mate {value, flip, quarter_turns, suppressed, type, name, min, max, "
      "values {dof: v}, limits {dof: [min, max]}, lead} (min/max null removes the limit; value '=#gap + 1' follows the assembly's configuration inputs; suppressed_when '#short' "
      "suppresses it while true); changes on an instance: configuration {input: value or '=expr'} (a configured Part Design), "
      "suppressed, suppressed_when, or placement fields as in transform_instance; "
      "delete:true removes it (deleting an instance removes its mates).",
      {"assembly": ASM, "mate": {"type": "string"}, "instance": {"type": "string"}, "changes": {"type": "object"}, "delete": {"type": "boolean"}})
def t_editasm(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    blocked = False
    if a.get("mate"):
        m = next((m for m in asm.get("mates", []) if a["mate"] in (m["id"], m.get("name"))), None)
        if m is None:
            raise AgentError("Mate %r not found" % a["mate"])
        was = {d[0]: dof_value(m, d[0]) for d in mate_dofs(m)}
        kind = m["type"]
        mats = solve_assembly(asm, s.doc)
        if mats.loops:                    # nothing jumps when a mate of a closed loop goes away
            write_solved(asm, mats)
        if a.get("delete"):
            asm["mates"].remove(m)
            if asm.get("relations"):
                asm["relations"] = [r for r in asm["relations"] if m["id"] not in ((r.get("a") or {}).get("mate"), (r.get("b") or {}).get("mate"))]
        ch = dict(a.get("changes") or {})
        if ch.get("type"):
            ch["type"] = MATE_TYPE_DOC.get(ch["type"], ch["type"])
            if (ch["type"] in CONTACT_TYPES) != (m["type"] in CONTACT_TYPES):
                raise AgentError("A tangent mate touches faces, other mates sit on connectors: delete it and add_mate the new one")
            if MATE_TYPE_AGENT.get(ch["type"], ch["type"]) not in MATE_DOFS:
                raise AgentError("Unknown mate type %r" % ch["type"])
            if ch["type"] == "screw" and m.get("lead") is None:
                m["lead"] = 1.0
            # motions with the same key keep their value and limits, the rest go (as the mate dialog does)
            keep = {d[0]: dof_get(m, d[0]) for d in mate_dofs(m)}
            for f in ("value", "min", "max", "dofs"):
                m.pop(f, None)
            m["type"] = ch.pop("type")
            for k, kind, lab in mate_dofs(m):
                d = keep.get(k) or {}
                for f in ("min", "max"):
                    if d.get(f) not in (None, ""):
                        dof_put(m, k, d[f], f)
                dof_put(m, k, d.get("value") or 0)
            m.setdefault("value", 0.0)
        dv, dl = ch.pop("values", None), ch.pop("limits", None)
        if "lead" in ch:
            m["lead"] = float(ch.pop("lead") or 0)
        for k, v in ch.items():
            key = {"quarter_turns": "rot", "suppressed_when": "suppressedWhen"}.get(k, k)
            if key in ("min", "max") and v is None:
                m.pop(key, None)
            elif key == "value" and isinstance(v, str) and v.startswith("="):
                m["valueExpr"] = v          # follows the assembly's configuration inputs
            elif key == "suppressedWhen":
                if v:
                    m["suppressedWhen"] = str(v)
                else:
                    m.pop("suppressedWhen", None)
            elif key in ("value", "flip", "rot", "suppressed", "type", "name", "min", "max"):
                m[key] = v
                if key == "value":
                    m.pop("valueExpr", None)
                if key == "suppressed":
                    m.pop("suppressedWhen", None)
        if not a.get("delete") and (dv or dl):
            _set_dofs(m, dv, dl)
        if not a.get("delete") and mats.loops:
            # a new value: walk there from the present one and let the loop follow
            now_ = {d[0]: dof_value(m, d[0]) for d in mate_dofs(m)} if m["type"] == kind else {}
            asked = [k for k in now_ if k in (dv or {}) or ("value" in ch and mate_dofs(m)[0][0] == k)]
            if asked and not m.get("valueExpr"):
                for k in asked:
                    dof_put(m, k, was[k])
                blocked = pose_drivers(asm, s.doc, [(dof_key(m, k), now_[k]) for k in asked])[1]
            else:
                write_solved(asm, solve_assembly(asm, s.doc, search=True))
    elif a.get("instance"):
        i = find_inst(asm, a["instance"])
        if a.get("delete"):
            pose_ = solve_assembly(asm, s.doc)
            for x in asm["instances"]:             # nothing that hung on it jumps
                x["placement"] = matrix_placement(pose_[x["id"]])
            for p in asm.get("patterns") or []:
                if p["seed"] == i["id"]:           # its copies stay, free
                    for x in asm["instances"]:
                        if x.get("pattern") == p["id"]:
                            x.pop("pattern", None)
                            x.pop("nth", None)
                elif i.get("pattern") == p["id"]:
                    p["skip"] = sorted(set(p.get("skip") or []) | {i["nth"]})
            if asm.get("patterns"):
                asm["patterns"] = [p for p in asm["patterns"] if p["seed"] != i["id"]]
            asm["instances"].remove(i)
            asm["mates"] = [m for m in asm.get("mates", []) if i["id"] not in (node_of(m["a"]["inst"]), node_of(m["b"]["inst"]))]
        else:
            ch = dict(a.get("changes") or {})
            if "configuration" in ch or "suppressed_when" in ch or "suppressed" in ch:
                if "configuration" in ch:
                    cfg = ch.pop("configuration") or {}
                    exprs = {k: v for k, v in cfg.items() if isinstance(v, str) and v.startswith("=")}
                    keep = {k: v for k, v in (i.get("configExpr") or {}).items() if k not in cfg}
                    i["studio"] = configured_id(s.doc, i["studio"], {k: v for k, v in cfg.items() if k not in exprs})
                    if keep or exprs:
                        i["configExpr"] = dict(keep, **exprs)
                    else:
                        i.pop("configExpr", None)
                    st = studio_by_id(s.doc, i["studio"])
                    errs = host.regen(st["features"], st.get("rollback")).get("errors") or {}
                    if errs:
                        raise AgentError("%s with that configuration fails: %s" % (i["name"], "; ".join(errs.values())))
                if "suppressed_when" in ch:
                    v = ch.pop("suppressed_when")
                    if v:
                        i["suppressedWhen"] = str(v)
                    else:
                        i.pop("suppressedWhen", None)
                if "suppressed" in ch:
                    i["suppressed"] = bool(ch.pop("suppressed"))
                    i.pop("suppressedWhen", None)
                errs = apply_asm_config(s.doc, asm)
                s.save()
                if ch:
                    return t_xform(host, dict(a, **ch))
                out = t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})
                if errs:
                    out["errors"] = errs
                return out
            return t_xform(host, dict(a, **ch))
    else:
        raise AgentError("Give mate or instance")
    errs = apply_asm_config(s.doc, asm)
    s.save()
    out = t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})
    if errs:
        out["errors"] = errs
    if blocked:
        out["note"] = "The mechanism cannot reach that value (its closed loop ends before it); it stopped as close as it gets"
    return out


@tool("open_in_slicer", "Export parts (or a whole assembly, as placed) as STL and open them in an installed slicer "
      "(Bambu Studio, OrcaSlicer, PrusaSlicer, Cura, Creality Print, ElegooSlicer, SuperSlicer). Call without slicer to list them.",
      {"slicer": {"type": "string", "description": "Slicer id from the list"}, "parts": PARTS, "assembly": ASM,
       "whole_assembly": {"type": "boolean", "description": "Send every instance of the assembly instead of parts"}})
def t_slicer(host, a):
    found = host.slicers()
    if not a.get("slicer"):
        return {"slicers": found}
    s = Session(host, a)
    items = []
    if a.get("whole_assembly"):
        asm = find_asm(s, a.get("assembly"))
        mats = solve_assembly(asm, s.doc)
        for i in flat_instances(host, s, asm):
            st = studio_by_id(s.doc, i["studio"])
            if st is None:
                continue
            M = mats[i["id"]]
            items.append({"features": st["features"][:st["rollback"]] if st.get("rollback") is not None else st["features"],
                          "part": i["part"], "name": i["name"], "matrix": [M[r][c] for c in range(4) for r in range(4)]})
    else:
        feats = s.studio["features"][:s.studio["rollback"]] if s.studio.get("rollback") is not None else s.studio["features"]
        for r in s.parts_refs(a.get("parts", "all")):
            items.append({"features": feats, "part": r["part"], "name": r["label"]})
    return host.open_in_slicer({"slicer": a["slicer"], "items": items})


# ======================================================================== part motion (joints)
def find_joint(st, sel):
    for j in st.get("joints") or []:
        if sel in (j["id"], j.get("name")):
            return j
    raise AgentError("Joint %r not found in %s. Joints: %s" % (sel, st["name"], ", ".join(j.get("name", j["id"]) for j in st.get("joints") or []) or "none (add_joint)"))


AXIS = {"type": "object", "description": "The joint axis on the part that stays put: {'part': part, 'edge': selector} (circular edge = its centre and axis; "
        "straight edge = along it), {'part', 'face'} (a round face = its axis; a flat face = its normal), or {'part', 'origin': [x,y,z], 'z': [dx,dy,dz]}."}


@tool("add_joint", "Let parts of a Part Design (or Library item) turn or slide: revolute = turn about the axis (deg), slider = move along it (mm). "
      "Joints only move parts on screen, the features keep the pose as modelled (value 0). Insert the Part Design into an assembly with "
      "add_instance whole:true and the parts keep moving there (set_joint_value, Animate). A joint whose axis part is moved by another joint rides on it.",
      {"part_studio": {"type": "string"}, "type": {"type": "string", "enum": ["revolute", "slider"]}, "axis": AXIS,
       "moving_parts": PARTS, "min": {"description": "Lowest value (number or '=expression' of variables)"}, "max": {"description": "Highest value"},
       "value": {"description": "Home value shown in the Part Design (default 0)"}, "name": {"type": "string"}}, ["type", "axis", "moving_parts"])
def t_addjoint(host, a):
    s = Session(host, a)
    st = s.studio
    parts = s.result()["parts"]
    if len(parts) < 2:
        raise AgentError("A joint moves some parts against the others: the Part Design needs at least two parts")
    ax_part = s.find_part((a["axis"] or {}).get("part"))["id"]
    ax = axis_from_spec(s, ax_part, a["axis"], "joint")
    ax["part"] = ax_part
    moving = [r["part"] for r in s.parts_refs(a["moving_parts"])]
    if len(set(moving)) >= len(parts):
        raise AgentError("At least one part has to stay still")
    n = len(st.get("joints") or []) + 1
    j = {"id": uid("J"), "type": a["type"], "name": a.get("name") or "%s %d" % (a["type"].capitalize(), n), "axis": ax, "parts": moving,
         "min": a.get("min", -90 if a["type"] == "revolute" else 0), "max": a.get("max", 90 if a["type"] == "revolute" else 20), "value": a.get("value", 0)}
    st.setdefault("joints", []).append(j)
    s.save()
    return {"part_studio": st["name"], "joint": joint_summary(j, st), "moving": [s.part_name(p) for p in moving], "axis": ax}


@tool("edit_joint", "Change or delete a joint of a Part Design: changes {name, min, max, value, suppressed, type, moving_parts, axis}; delete:true removes it.",
      {"part_studio": {"type": "string"}, "joint": {"type": "string"}, "changes": {"type": "object"}, "delete": {"type": "boolean"}}, ["joint"])
def t_editjoint(host, a):
    s = Session(host, a)
    st = s.studio
    j = find_joint(st, a["joint"])
    if a.get("delete"):
        st["joints"].remove(j)
        s.save()
        return {"part_studio": st["name"], "joints": [joint_summary(x, st) for x in st.get("joints") or []]}
    for k, v in (a.get("changes") or {}).items():
        if k == "moving_parts":
            j["parts"] = [r["part"] for r in s.parts_refs(v)]
        elif k == "axis":
            pid = s.find_part(v.get("part"))["id"]
            j["axis"] = dict(axis_from_spec(s, pid, v, "joint"), part=pid)
        elif k in ("min", "max") and v is None:
            j.pop(k, None)
        elif k in ("name", "min", "max", "value", "suppressed", "type"):
            j[k] = v
        else:
            raise AgentError("Unknown change %r" % k)
    s.save()
    return {"part_studio": st["name"], "joint": joint_summary(j, st)}


@tool("set_joint_value", "Pose a joint of a whole instance in an assembly (kept inside the joint's min/max), and/or lock it so dragging and Animate leave it.",
      {"assembly": ASM, "instance": {"type": "string"}, "joint": {"type": "string"}, "value": {"type": "number"},
       "locked": {"type": "boolean"}}, ["instance", "joint"])
def t_setjoint(host, a):
    s = Session(host, a)
    asm = find_asm(s, a.get("assembly"))
    inst = find_inst(asm, a["instance"])
    if not inst.get("whole"):
        raise AgentError("%s is a single part; joints move whole instances (add_instance whole:true)" % inst["name"])
    st = studio_by_id(s.doc, inst["studio"])
    j = find_joint(st, a["joint"])
    if a.get("value") is not None:
        lo, hi = joint_limits(j, st)
        inst.setdefault("joints", {})[j["id"]] = clamp_range(a["value"], lo, hi)
    if a.get("locked") is not None:
        lk = inst.setdefault("locked", {})
        if a["locked"]:
            lk[j["id"]] = True
        else:
            lk.pop(j["id"], None)
    s.save()
    out = t_getasm(host, {k: a.get(k) for k in ("document", "assembly")})
    out["joint"] = joint_summary(j, st, inst)
    return out


# ======================================================================== simulation: full access
def sim_req(s, t):
    base = {"kind": t["kind"], "parts": t.get("parts"), "material": t.get("material"), "print": t.get("print"),
            "loads": [L for L in t.get("loads", []) if not L.get("suppressed")], "mesh": t.get("mesh"), "fluid": t.get("fluid"),
            "partMaterials": t.get("partMaterials") or None, "customMaterial": t.get("customMaterial") or None,
            "elementSize": t.get("elementSize") or None}
    asm = next((x for x in s.doc["tabs"] if x["id"] == t.get("assembly") and x["type"] == "assembly"), None) if t.get("assembly") else None
    if asm is not None:
        mats = solve_assembly(asm, s.doc)
        bodies = []
        for i in flat_instances(s.host, s, asm):
            if i.get("hidden") or (t.get("parts") and i["id"] not in t["parts"] and i.get("owner") not in t["parts"]):
                continue
            st = studio_by_id(s.doc, i["studio"])
            if st is None:
                continue
            M = mats[i["id"]]
            feats = st["features"][:st["rollback"]] if st.get("rollback") is not None else st["features"]
            bodies.append({"id": i["id"], "features": feats, "part": i["part"], "name": i["name"], "matrix": [M[r][c] for c in range(4) for r in range(4)],
                           "material": (t.get("partMaterials") or {}).get(i["id"]) or t.get("material")})
        if not bodies:
            raise AgentError("The simulation's assembly has no instances to simulate")
        base["bodies"] = bodies
        return base
    st = next((x for x in s.doc["tabs"] if x["id"] == t["studio"]), None)
    if st is None:
        raise AgentError("The simulation's Part Design no longer exists")
    base["features"] = st["features"][:st["rollback"]] if st.get("rollback") is not None else st["features"]
    base["partNames"] = dict(st.get("partNames") or {})
    return base


def sim_sig(req):
    """Fingerprint of what a simulation result depends on: the built geometry inputs and the settings.
    Sketches count by their solved geometry, and display-only fields are ignored, so opening the
    document in the app (which may tidy sketches) does not make a result stale."""
    import hashlib
    from mock_engine import sketch_to_entities     # pure Python twin, no FreeCAD needed
    from sketchsolve import followed

    def rnd(v):
        if isinstance(v, float):
            return round(v, 5)
        if isinstance(v, list):
            return [rnd(x) for x in v]
        return v

    def geo(f):
        g = {k: v for k, v in f.items() if k not in ("visible", "name", "description", "sketch", "entities")}
        if f.get("type") == "sketch":
            ents = sketch_to_entities(f["sketch"]) if f.get("sketch") else f.get("entities", [])
            g["entities"] = [{k: rnd(v) for k, v in e.items() if k != "id"} for e in ents]
        return g
    body = {k: v for k, v in req.items() if not k.startswith("_") and k != "partNames"}
    body["features"] = [geo(f) for f in followed(req.get("features") or [])]
    if req.get("bodies"):
        body["bodies"] = [dict(b, features=[geo(f) for f in followed(b["features"])], matrix=[round(v, 5) for v in b["matrix"]]) for b in req["bodies"]]
    return hashlib.sha1(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def find_load(t, sel):
    for i, L in enumerate(t.get("loads", [])):
        if sel in (L["id"], L.get("name")) or (isinstance(sel, int) and sel == i) or str(sel) == str(i):
            return L
    raise AgentError("Load %r not found. Loads: %s" % (sel, [(i, L["type"], L.get("name") or L["id"]) for i, L in enumerate(t.get("loads", []))]))


def describe_load(i, L):
    return {"index": i, "id": L["id"], "name": L.get("name") or "", "type": L["type"], "value": L.get("value"),
            "unit": {"force": "N", "pressure": "MPa", "gravity": "g", "fixed": None}.get(L["type"]),
            "direction": L.get("direction"), "suppressed": bool(L.get("suppressed")),
            "faces": [{"center": r3(f["c"]), "normal": r3(f["n"]) if f.get("n") else None, "part": f.get("part")} for f in L.get("faces") or []]}


@tool("get_simulation", "Everything about a simulation: kind, parts, material, 3D-print settings, mesh, fluid settings, loads (with faces), "
      "the last run's state and summary, and whether that result is stale (model or settings changed since). Without a name, lists all simulations.",
      {"simulation": SIM})
def t_getsim(host, a):
    s = Session(host, a)
    sims = [t for t in s.doc["tabs"] if t["type"] == "simulation"]
    if not a.get("simulation") and len(sims) != 1:
        return {"simulations": [{"name": t["name"], "id": t["id"], "kind": t["kind"]} for t in sims]}
    t = find_sim(s, a.get("simulation"))
    st = next((x for x in s.doc["tabs"] if x["id"] == t["studio"]), None)
    asm = next((x for x in s.doc["tabs"] if x["id"] == t.get("assembly")), None) if t.get("assembly") else None
    out = {"name": t["name"], "id": t["id"], "kind": t["kind"], "part_studio": st["name"] if st and not asm else None,
           "assembly": asm["name"] if asm else None, "parts": t.get("parts") or "all", "material": t.get("material"),
           "part_materials": t.get("partMaterials") or {}, "custom_material": t.get("customMaterial"), "element_size": t.get("elementSize"),
           "mesh": t.get("mesh")}
    if t["kind"] == "structural":
        out["print"] = t.get("print")
        out["loads"] = [describe_load(i, L) for i, L in enumerate(t.get("loads", []))]
    else:
        out["fluid"] = t.get("fluid")
    last = host.sim_last(s.doc_name, t["id"])
    if last:
        out["last_run"] = {k: last[k] for k in ("state", "stage", "progress", "elapsed", "error") if k in last}
        if last.get("summary"):
            out["last_run"]["summary"] = last["summary"]
        if last.get("sig"):
            out["last_run"]["stale"] = last["sig"] != sim_sig(sim_req(s, t))
    return out


@tool("edit_simulation_load", "Change, suppress or delete one load/support of a structural simulation (by index, id or name). "
      "changes may include value, direction, name, suppressed, and faces (a face selector, with part).",
      {"simulation": SIM, "load": {"description": "Index, id or name (see get_simulation)"}, "changes": {"type": "object"},
       "part": PART, "instance": {"type": "string"}, "delete": {"type": "boolean"}}, ["load"])
def t_editload(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    L = find_load(t, a["load"])
    if a.get("delete"):
        t["loads"].remove(L)
    else:
        for k, v in (a.get("changes") or {}).items():
            if k == "faces":
                ch = a.get("changes") or {}
                L["faces"] = sim_face_refs(host, s, t, ch.get("part", a.get("part")), v, ch.get("instance", a.get("instance")))
            elif k in ("value", "direction", "name", "suppressed", "type"):
                L[k] = float(v) if k == "value" else v
    s.save()
    return {"simulation": t["name"], "loads": [describe_load(i, x) for i, x in enumerate(t["loads"])]}


@tool("simulation_status", "Progress of a running (or the last) simulation: stage, percent, elapsed, recent log lines, mesh/solver "
      "numbers and the latest residuals (fluid). Use with run_simulation wait=false.", {"simulation": SIM})
def t_simstatus(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    st = host.sim_last(s.doc_name, t["id"])
    if not st:
        return {"simulation": t["name"], "state": "never run"}
    out = {k: st.get(k) for k in ("state", "stage", "progress", "elapsed", "log", "live", "error")}
    ser = (st.get("series") or {}).get("residuals") or {}
    if ser:
        out["residuals_latest"] = {k: v[-1][1] for k, v in ser.items() if v}
        out["iterations"] = max((v[-1][0] for v in ser.values() if v), default=0)
    out["simulation"] = t["name"]
    return out


@tool("cancel_simulation", "Stop a running simulation.", {"simulation": SIM})
def t_simcancel(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    return {"simulation": t["name"], "cancelled": host.sim_cancel(s.doc_name, t["id"])}


FIELDS = {"structural": {"stress": ("MPa", "max"), "disp": ("mm", "max"), "fos": ("", "min")},
          "fluid": {"pressure": ("Pa", "max")}}


_FLOW_CACHE = {}


def flow_arrays(flow):
    import base64
    import struct
    key = id(flow)
    hit = _FLOW_CACHE.get(key)
    if hit and hit[0] is flow:
        return hit[1]
    dec = lambda b: struct.unpack("<%df" % (len(base64.b64decode(b)) // 4), base64.b64decode(b))
    arr = {k: dec(v) for k, v in flow["fields"].items()}
    if len(_FLOW_CACHE) > 6:
        _FLOW_CACHE.clear()
    _FLOW_CACHE[key] = (flow, arr)
    return arr


def flow_sample(flow, q):
    """Air speed, velocity and pressure at a point (mm), trilinear on the kept 3D flow grid
    (the finer grid near the part where it covers the point)."""
    fine = flow.get("fine")
    if fine:
        fo, fh, fd = fine["origin"], fine["h"], fine["dims"]
        if all(fo[k] <= q[k] <= fo[k] + (fd[k] - 1) * fh for k in range(3)):
            return flow_sample(fine, q)
    A = flow_arrays(flow)
    nx, ny, nz = flow["dims"]
    o, h = flow["origin"], flow["h"]
    f = [(q[k] - o[k]) / h for k in range(3)]
    if any(f[k] < 0 or f[k] > (nx, ny, nz)[k] - 1 for k in range(3)):
        return {"outside": True}
    i, j, k = (min(int(f[0]), nx - 2), min(int(f[1]), ny - 2), min(int(f[2]), nz - 2))
    t = (f[0] - i, f[1] - j, f[2] - k)
    U, p, wsum = [0.0, 0.0, 0.0], 0.0, 0.0
    for a in (0, 1):
        for b in (0, 1):
            for c in (0, 1):
                w = (t[0] if a else 1 - t[0]) * (t[1] if b else 1 - t[1]) * (t[2] if c else 1 - t[2])
                n = ((i + a) * ny + (j + b)) * nz + (k + c)
                pv = A["p"][n]
                if pv != pv:      # NaN: inside the part
                    continue
                for m in range(3):
                    U[m] += w * A["U"][3 * n + m]
                p += w * pv
                wsum += w
    if wsum < 0.5:
        return {"inside_part": True}
    U = [v / wsum for v in U]
    return {"speed": round(math.sqrt(sum(v * v for v in U)), 4), "velocity": [round(v, 4) for v in U], "pressure": round(p / wsum, 3)}


@tool("get_simulation_results", "Read the last result in detail. Always returns the summary. Options: stats (min/max/mean of every "
      "field, share of the surface under safety factor 1, 1.5, 2), hotspots (the N worst separate locations of a field), probe (values "
      "at given points: nearest surface node; fluid also samples the flow-speed slice). Fields: structural stress (von Mises, MPa), "
      "disp (mm), fos (safety factor, with failure mode); fluid surface pressure (Pa, gauge), cp, shear (wall shear stress, Pa), yplus; fluid probes also sample the 3D flow (speed, velocity vector, pressure) anywhere around the part.",
      {"simulation": SIM, "stats": {"type": "boolean"}, "hotspots": {"type": "integer", "description": "How many, e.g. 5"},
       "field": {"type": "string", "description": "Field for hotspots (default: fos for structural, pressure for fluid)"},
       "probe": {"type": "array", "items": {"type": "array"}, "description": "[[x,y,z], ...] mm"}})
def t_simres(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    last = host.sim_last(s.doc_name, t["id"], full=True)
    if not last or last.get("state") != "done" or not last.get("result"):
        state = (last or {}).get("state", "never run")
        raise AgentError("No finished result (state: %s). Call run_simulation first%s." % (state, " and wait" if state == "running" else ""))
    res = last["result"]
    out = {"simulation": t["name"], "kind": res.get("kind"), "summary": res.get("summary")}
    if last.get("sig"):
        out["stale"] = last["sig"] != sim_sig(sim_req(s, t))
    V = res.get("verts") or []
    P = [V[i:i + 3] for i in range(0, len(V), 3)]
    fields = res.get("fields") or {}
    units = {"stress": "MPa", "disp": "mm", "fos": "", "pressure": "Pa"}
    if a.get("stats"):
        st = {}
        for k, arr in fields.items():
            if k in ("mode", "body") or not arr:
                continue
            st[k] = {"min": round(min(arr), 5), "max": round(max(arr), 5), "mean": round(sum(arr) / len(arr), 5), "unit": units.get(k)}
        if "fos" in fields and fields["fos"]:
            n = len(fields["fos"])
            st["fos"]["share_below"] = {str(x): round(sum(1 for v in fields["fos"] if v < x) / n, 4) for x in (1, 1.5, 2)}
        if res.get("flow"):
            A = flow_arrays(res["flow"])
            sp = [math.sqrt(A["U"][3 * n] ** 2 + A["U"][3 * n + 1] ** 2 + A["U"][3 * n + 2] ** 2) for n in range(len(A["p"])) if A["p"][n] == A["p"][n]]
            if sp:
                st["air_speed"] = {"min": round(min(sp), 4), "max": round(max(sp), 4), "mean": round(sum(sp) / len(sp), 4), "unit": "m/s"}
            st["flow_grid"] = {"dims": res["flow"]["dims"], "spacing_mm": res["flow"]["h"]}
        if res.get("history"):
            hh = res["history"]
            st["history_last"] = ({hh["labels"][0]: hh["drag"][-1], hh["labels"][1]: hh["lift"][-1], "unit": hh["unit"]} if hh.get("labels")
                                  else {"drag": hh["drag"][-1], "lift": hh["lift"][-1], "unit": hh["unit"]})
        if res.get("slice") and res["slice"].get("fields", {}).get("speed"):
            sp = res["slice"]["fields"]["speed"]
            st["slice_speed"] = {"min": round(min(sp), 4), "max": round(max(sp), 4), "mean": round(sum(sp) / len(sp), 4), "unit": "m/s"}
        out["stats"] = st
    if a.get("hotspots"):
        fld = a.get("field") or ("fos" if res.get("kind") == "structural" else "pressure")
        arr = fields.get(fld)
        if not arr:
            raise AgentError("Field %r not in this result. Fields: %s" % (fld, [k for k in fields if k != "mode"]))
        lo = fld == "fos"
        order = sorted(range(len(arr)), key=lambda i: arr[i], reverse=not lo)
        xs = [p[0] for p in P] or [0]
        ys = [p[1] for p in P] or [0]
        zs = [p[2] for p in P] or [0]
        diag = math.sqrt((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2) or 1.0
        picked = []
        for i in order:
            if all(norm(sub(P[i], P[j])) > 0.08 * diag for j in picked):
                picked.append(i)
            if len(picked) >= int(a["hotspots"]):
                break
        hs = []
        for i in picked:
            h = {"at": r3(P[i]), fld: arr[i]}
            if res.get("kind") == "structural":
                h.update(stress=fields["stress"][i], fos=fields["fos"][i], disp=fields["disp"][i])
                if fields.get("mode"):
                    h["fos_mode"] = "layer adhesion" if fields["mode"][i] == 1 else "material"
                if fields.get("body") and res.get("bodies"):
                    h["part"] = res["bodies"][fields["body"][i]]
            hs.append(h)
        out["hotspots"] = {"field": fld, "unit": units.get(fld), "locations": hs}
    if a.get("probe"):
        probes = []
        sl = res.get("slice") or {}
        SV = sl.get("verts") or []
        SP = [SV[i:i + 3] for i in range(0, len(SV), 3)]
        for q in a["probe"]:
            q = [float(v) for v in q]
            d = {"point": q}
            if P:
                i = min(range(len(P)), key=lambda k: (P[k][0] - q[0]) ** 2 + (P[k][1] - q[1]) ** 2 + (P[k][2] - q[2]) ** 2)
                d["surface"] = {"node": r3(P[i]), "distance": round(norm(sub(P[i], q)), 3)}
                for k, arr in fields.items():
                    if arr:
                        d["surface"][k] = arr[i] if k not in ("mode", "body") else (
                            ("layer adhesion" if arr[i] == 1 else "material") if k == "mode" else (res.get("bodies") or [None] * (arr[i] + 1))[arr[i]])
            if res.get("flow"):
                fv = flow_sample(res["flow"], q)
                if fv:
                    d["flow"] = fv
            elif SP:
                j = min(range(len(SP)), key=lambda k: (SP[k][0] - q[0]) ** 2 + (SP[k][1] - q[1]) ** 2 + (SP[k][2] - q[2]) ** 2)
                d["flow"] = {"node": r3(SP[j]), "distance": round(norm(sub(SP[j], q)), 3), "speed": sl["fields"]["speed"][j]}
            probes.append(d)
        out["probe"] = probes
    return out


@tool("list_materials", "Materials, infill patterns and fluids the simulator knows (strengths, stiffness, density).", {})
def t_materials(host, a):
    return host.sim_catalog()


# ---------------------------------------------------------------- Library tabs (tools)
LIB = {"type": "string", "description": "Library tab name or id. Default: the first Library tab (created if there is none)."}


def find_library(s, sel, create=True):
    libs = [t for t in s.doc["tabs"] if t["type"] == "library"]
    for t in libs:
        if sel in (None, "", t["id"], t["name"]):
            return t
    if sel and not create:
        raise AgentError("Library %r not found. Libraries: %s" % (sel, ", ".join(t["name"] for t in libs) or "none"))
    t = {"id": uid("T"), "type": "library", "name": sel or "Library", "items": []}
    s.doc["tabs"].append(t)
    return t


def new_item(name, category, features, params):
    return {"id": uid("L"), "type": "partStudio", "lib": True, "name": name, "category": category or "Other",
            "features": features, "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "params": params}


def item_summary(it):
    return {"name": it["name"], "id": it["id"], "category": it.get("category"),
            "parameters": [dict({k: q[k] for k in ("key", "label", "type", "options", "unit") if q.get(k) is not None},
                                default=library_values(it, it["id"]).get(q["key"], q.get("default"))) for q in it.get("params", [])]}


@tool("list_library", "Models in the document's Library tabs (screws, nuts, electronics...) with their parameters, and the "
      "standard parts you can add with create_library_item.", {})
def t_listlib(host, a):
    s = Session(host, a)
    libs = []
    for t in s.doc["tabs"]:
        if t["type"] == "library":
            libs.append({"library": t["name"], "items": [item_summary(i) for i in t.get("items", [])]})
    cat = [{"kind": c["kind"], "label": c["label"], "category": c["category"],
            "parameters": {q["key"]: (q.get("options") or q["type"]) for q in c["params"]}} for c in host.standards()]
    return {"libraries": libs, "standard_parts": cat}


@tool("create_library_item", "Add a model to a Library tab. One of: standard (a catalogue kind from list_library, e.g. "
      "'socket_screw', with values for its parameters as defaults); or empty (a blank model you then build with the usual "
      "Part Design tools, passing part_studio = the item's name; expose Variables as parameters with "
      "set_library_parameters). To add a downloaded model, create an empty item and call import_model with part_studio = the item.",
      {"library": LIB, "standard": {"type": "string"}, "values": {"type": "object", "description": "Default parameter values"},
       "empty": {"type": "boolean"}, "name": {"type": "string"}, "category": {"type": "string"}}, [])
def t_newitem(host, a):
    s = Session(host, dict(a, part_studio=None))
    lib = find_library(s, a.get("library"))
    if a.get("standard"):
        spec = next((c for c in host.standards() if c["kind"] == a["standard"]), None)
        if spec is None:
            if not host.standards():
                raise AgentError("Standard parts need the Libraries plugin, which is not loaded (GET /api/plugins)")
            raise AgentError("Unknown standard part %r. Kinds: %s" % (a["standard"], ", ".join(c["kind"] for c in host.standards())))
        vals = {q["key"]: q["default"] for q in spec["params"]}
        for k, v in (a.get("values") or {}).items():
            if k not in vals:
                raise AgentError("%s has no parameter %r. Parameters: %s" % (a["standard"], k, ", ".join(vals)))
            vals[k] = v
        params = [dict(q, default=vals[q["key"]]) for q in spec["params"]]
        feat = dict({"id": uid("F"), "type": "standard", "kind": spec["kind"], "name": spec["label"]}, **vals)
        it = new_item(a.get("name") or spec["label"], a.get("category") or spec["category"], [feat], params)
    elif a.get("empty"):
        it = new_item(a.get("name") or "Model", a.get("category") or "Other", [], [])
    else:
        raise AgentError("Give standard (a kind) or empty: true")
    lib.setdefault("items", []).append(it)
    s.save()
    res = host.regen(it["features"], None)
    if res.get("errors"):
        lib["items"].remove(it)
        s.save()
        raise AgentError("The model failed: %s" % "; ".join(res["errors"].values()))
    out = item_summary(it)
    out["library"] = lib["name"]
    out["parts"] = [{"name": p["defaultName"], "bbox_min": r3(p["bbox"][:3]), "bbox_max": r3(p["bbox"][3:])} for p in res["parts"] if p.get("bbox")]
    return out


@tool("set_library_parameters", "Choose which Variables of a Library model are its parameters (what an assembly instance can "
      "change). Each: {key: variable name, label, type: 'number' or 'choice', options (for choice), unit}.",
      {"item": {"type": "string"}, "parameters": {"type": "array", "items": {"type": "object"}}}, ["item", "parameters"])
def t_libparams(host, a):
    s = Session(host, dict(a, part_studio=None))
    it = library_item(s.doc, a["item"])
    if it is None:
        raise AgentError("Library item %r not found" % a["item"])
    vars_ = {f.get("varName"): f for f in it["features"] if f.get("type") == "variable"}
    std = next((f for f in it["features"] if f.get("type") == "standard"), None)
    params = []
    for q in a["parameters"]:
        k = q.get("key")
        if k not in vars_ and not (std and k in std):
            raise AgentError("%r is not a Variable of %s (Variables: %s)" % (k, it["name"], ", ".join(vars_) or "none"))
        d = {"key": k, "label": q.get("label") or k, "type": q.get("type") or ("choice" if q.get("options") else "number"),
             "default": q.get("default", vars_[k].get("expr") if k in vars_ else std.get(k))}
        if q.get("options"):
            d["options"] = [str(o) for o in q["options"]]
        if d["type"] == "number":
            d["unit"] = q.get("unit", "mm")
        params.append(d)
    it["params"] = params
    s.save()
    return item_summary(it)


@tool("edit_library_item", "Rename, recategorize, duplicate or delete a model of a Library tab.",
      {"item": {"type": "string", "description": "Name or id"}, "action": {"type": "string", "enum": ["change", "duplicate", "delete"], "description": "Default change"},
       "name": {"type": "string"}, "category": {"type": "string"}}, ["item"])
def t_edititem(host, a):
    s = Session(host, dict(a, part_studio=None))
    it = library_item(s.doc, a["item"])
    if it is None:
        raise AgentError("Library item %r not found" % a["item"])
    lib = next(t for t in s.doc["tabs"] if t["type"] == "library" and it in (t.get("items") or []))
    act = a.get("action") or "change"
    if act == "delete":
        used = [t["name"] for t in s.doc["tabs"] if t["type"] == "assembly" and any(i["studio"].split("@")[0] == it["id"] for i in t["instances"])]
        if used:
            raise AgentError("%s is used in %s; remove those instances first" % (it["name"], ", ".join(used)))
        lib["items"].remove(it)
    elif act == "duplicate":
        c = dict(copy.deepcopy(it), id=uid("L"), name=a.get("name") or it["name"] + " (copy)")
        c["category"] = a.get("category") or c.get("category")
        lib["items"].insert(lib["items"].index(it) + 1, c)
    elif act == "change":
        if not (a.get("name") or a.get("category")):
            raise AgentError("Give name or category")
        it["name"] = a.get("name") or it["name"]
        it["category"] = a.get("category") or it.get("category")
    else:
        raise AgentError("action must be change, duplicate or delete")
    s.save()
    return {"library": lib["name"], "items": [item_summary(i) for i in lib["items"]]}


# ---------------------------------------------------------------- checks
def asm_bodies(s, asm):
    mats = solve_assembly(asm, s.doc)
    bodies = []
    for i in flat_instances(s.host, s, asm):
        if i.get("suppressed"):
            continue
        st = studio_by_id(s.doc, i["studio"])
        if st is None:
            continue
        bodies.append({"id": i["id"], "name": i["name"], "features": st["features"], "part": i["part"], "matrix": mats[i["id"]]})
    return bodies


def asm_flags(s, asm):
    """mate/fix problems that need no geometry"""
    flags = []
    insts = asm["instances"]
    fixed = [i for i in insts if i.get("fixed")]
    if len(fixed) > 1:
        flags.append({"severity": "warning", "code": "several_fixed", "message": "%d instances are fixed (%s); fix only one and mate the rest"
                      % (len(fixed), ", ".join(i["name"] for i in fixed))})
    if insts and not fixed:
        flags.append({"severity": "info", "code": "none_fixed", "message": "No instance is fixed; %s is used as the anchor" % insts[0]["name"]})
    mated = set()
    ids = {i["id"] for i in insts}
    for m in asm.get("mates", []):
        if m.get("suppressed"):
            continue
        a_, b_ = node_of((m.get("a") or {}).get("inst")), node_of((m.get("b") or {}).get("inst"))
        if a_ not in ids or b_ not in ids:
            flags.append({"severity": "error", "code": "mate_missing_instance", "message": "Mate %s refers to a deleted instance" % m.get("name", m["id"])})
            continue
        mated.update((a_, b_))
    for i in insts:
        if not i.get("fixed") and i["id"] not in mated:
            flags.append({"severity": "info", "code": "floating", "instance": i["name"],
                          "message": "%s is neither fixed nor mated (it stays where it was placed)" % i["name"]})
        if studio_by_id(s.doc, i["studio"]) is None:
            flags.append({"severity": "error", "code": "missing_source", "instance": i["name"], "message": "%s's Part Design or Library model was deleted" % i["name"]})
    # mates that disagree with the solved positions (a loop of mates that cannot all hold)
    mats = solve_assembly(asm, s.doc)
    names = {m["id"]: m.get("name", m["id"]) for m in asm.get("mates", [])}
    for i, err in mats.failed.items():
        flags.append({"severity": "warning", "code": "mate_not_satisfied", "message": "Mate %s cannot hold together with the other mates (off by about %.2g mm)"
                      % (names[i], err)})
    return flags


def _new_motion_flags(flags, motion_flags):
    """motion findings, less collisions that last the whole motion between parts already listed as overlapping"""
    static = {frozenset((f.get("a"), f.get("b"))) for f in flags if f.get("code") == "overlap"}
    return [f for f in motion_flags if not (f.get("whole_range") and frozenset((f.get("a"), f.get("b"))) in static)]


@tool("check_design", "Find problems without screenshots: in a Part Design, failed features, surfaces that are not "
      "solids, invalid geometry; in an Assembly, more than one fixed part, floating parts, broken or conflicting mates. Run it "
      "after a series of edits. Overlapping parts and collisions are only tested with overlaps: true, which can take minutes "
      "in a big model: use it when the user asks whether parts overlap, collide or fit, not as a routine check.",
      {"part_studio": {"type": "string"}, "assembly": {"type": "string", "description": "Check this assembly instead (empty string = the active or first one)"},
       "overlaps": {"type": "boolean", "description": "Also test every pair of parts for overlap: volume and region of each (default false; slow with many parts)"},
       "motion": {"type": "boolean", "description": "Also move every joint and limited revolute/slider mate through its range and report "
                  "parts that collide on the way (motion_collision flags with the ranges where they hit; default: the same as "
                  "overlaps, when something can move). Only moving parts are tested, and the test cannot step over a collision between samples."}}, [])
def t_check(host, a):
    s = Session(host, a)
    test_overlaps = bool(a.get("overlaps", False))      # only when asked for: it can take long
    want_motion = a.get("motion", test_overlaps) and hasattr(host, "check_motion")
    if a.get("assembly") is not None:
        asm = find_asm(s, a.get("assembly"))
        flags = asm_flags(s, asm)
        bodies = asm_bodies(s, asm) if test_overlaps or want_motion else []
        if test_overlaps:
            flags += host.check_bodies(bodies)
        if want_motion and (any(mate_dofs(m) and not m.get("suppressed") for m in asm.get("mates", []))
                            or any(i.get("whole") for i in asm["instances"])):
            f, _ = host.check_motion(s.doc, asm=asm, bodies=bodies)
            flags += _new_motion_flags(flags, f)
        where = {"assembly": asm["name"]}
    else:
        names = {f["id"]: f["name"] for f in s.studio["features"]}
        pn = {p["id"]: s.part_name(p["id"]) for p in s.result()["parts"]}
        flags = host.check_studio(s.studio["features"], s.studio.get("rollback"), pn, names, test_overlaps)
        if want_motion and live_joints(s.studio):
            f, _ = host.check_motion(s.doc, studio=dict(s.studio, partNames=pn))
            flags += _new_motion_flags(flags, f)
        where = {"part_studio": s.studio["name"]}
    n = {k: sum(1 for f in flags if f["severity"] == k) for k in ("error", "warning", "info")}
    return dict(where, ok=not n["error"] and not n["warning"], counts=n, flags=flags, overlaps_tested=test_overlaps)


def pull_direction(d):
    """'z', '-x' or [x, y, z] -> [x, y, z]"""
    if d is None:
        return [0, 0, 1]
    v = AXES.get(str(d).lower()) if isinstance(d, str) else d
    try:
        v = [float(x) for x in v]
    except (TypeError, ValueError):
        v = []
    if len(v) != 3 or not norm(v) > 1e-9:
        raise AgentError("The direction must be 'x', 'y', 'z', '-x', '-y', '-z' or [x, y, z]")
    return v


@tool("check_surfaces", "Check the faces of the parts in a Part Design. thickness: walls thinner than min_thickness, e.g. too thin to 3D "
      "print (0.8 mm is two lines of a 0.4 mm nozzle): per thin wall its thinnest spot, where, its area and faces; 'tapers' means it runs "
      "out to a sharp edge. draft: faces that lean less than min_draft from the pull direction, so they stick in a mould. smoothness: the "
      "tightest bulge and hollow radius, and 'kinks', edges where two faces meet at 0.3 to 10 degrees, almost smooth but not quite. "
      "faces and edges are index numbers as in get_part_geometry. To see it in colour: screenshot with surface_check.",
      {"checks": {"type": "array", "items": {"type": "string", "enum": ["thickness", "draft", "smoothness"]}, "description": "Default: thickness only"},
       "part": {"type": "string", "description": "Part name or id. Default: every part"},
       "min_thickness": {"type": "number", "description": "mm, default 0.8"},
       "min_draft": {"type": "number", "description": "Degrees, default 1"},
       "direction": {"description": "The way the mould opens, for draft: 'x', 'y', 'z' (default), '-x', '-y', '-z' or [x, y, z]"},
       "part_studio": {"type": "string"}})
def t_check_surfaces(host, a):
    from usererror import UserError
    checks = a.get("checks") or ["thickness"]
    checks = [checks] if isinstance(checks, str) else checks
    bad = [c for c in checks if c not in ("thickness", "draft", "smoothness")]
    if bad:
        raise AgentError("Unknown check %r: use thickness, draft or smoothness" % bad[0])
    least = {"thickness": float(a.get("min_thickness") or 0.8), "draft": float(1.0 if a.get("min_draft") is None else a["min_draft"])}
    if not 0 < least["thickness"] < 1e4 or not 0 <= least["draft"] < 90:
        raise AgentError("min_thickness must be above 0 mm, and min_draft from 0 to 90 degrees")
    way = pull_direction(a.get("direction"))
    s = Session(host, a)
    parts = [s.find_part(a["part"])] if a.get("part") else s.result()["parts"]
    if not parts:
        raise AgentError("There are no parts yet")
    out, found = [], 0
    for p in parts:
        d = {"part": p["id"], "name": s.part_name(p["id"])}
        for c in checks:
            try:
                d[c] = host.check_surface({"features": s.studio["features"], "rollback": s.studio.get("rollback"), "part": p["id"], "what": c,
                                           "min": least.get(c), "direction": way})
                found += len(d[c].get({"thickness": "walls", "draft": "faces", "smoothness": "kinks"}[c]) or [])
            except UserError as e:
                d[c] = {"note": str(e)}
        out.append(d)
    return {"part_studio": s.studio["name"], "ok": not found, "parts": out}


@tool("measure", "Exact measurements between parts or assembly instances: minimum distance (clearance; 0 = touching or "
      "overlapping) with the closest points, and each one's volume, area, bounding box and centre of mass.",
      {"a": {"type": "string", "description": "Part name/id (Part Design) or instance name (with assembly)"},
       "b": {"type": "string", "description": "Optional second part/instance"},
       "part_studio": {"type": "string"}, "assembly": {"type": "string"}}, ["a"])
def t_measure(host, a):
    s = Session(host, a)
    if a.get("assembly") is not None:
        asm = find_asm(s, a.get("assembly"))
        bodies = {b["name"]: b for b in asm_bodies(s, asm)}
        bodies.update({b["id"]: b for b in list(bodies.values())})
        sel = []
        for k in ("a", "b"):
            if a.get(k):
                if a[k] not in bodies:
                    raise AgentError("Instance %r not found" % a[k])
                sel.append(bodies[a[k]])
    else:
        sel = []
        for k in ("a", "b"):
            if a.get(k):
                p = s.find_part(a[k])
                sel.append({"id": p["id"], "name": s.part_name(p["id"]), "features": s.studio["features"], "part": p["id"], "matrix": None})
    return host.measure(sel)


# ---------------------------------------------------------------- engine log
@tool("read_log", "Recent lines of the Groma engine log (logs/engine.log): requests with their times, your own tool calls, "
      "simulations, errors with tracebacks, and what the Groma window reported (lines 'window <id>: ...', e.g. a failed "
      "rebuild, 'Engine offline', a slow rebuild). Use it when the user says the app is stuck, slow or shows an error, "
      "or when one of your calls failed unexpectedly. level 'warn' gives warnings and errors only.",
      {"lines": {"type": "integer", "description": "How many of the newest lines (default 100, max 2000)"},
       "level": {"type": "string", "enum": ["all", "warn", "error"]},
       "contains": {"type": "string", "description": "Only lines containing this text (case-insensitive)"}})
def t_read_log(host, a):
    lvl = a.get("level")
    return host.read_log(a.get("lines") or 100, None if lvl in (None, "all") else lvl, a.get("contains"))


# technical drawings: the Drawings plugin registers its tools (plugins/drawings/engine/agent_tools.py)


# ---------------------------------------------------------------- the guide, one topic at a time (engine/guide.py)
@tool("get_guide", "How to work well in GromaCAD. Call it first, without a topic: a short list of all tools by kind of work. "
      "With a topic: its instructions, examples and tools. Read a topic before you begin that kind of work: GromaCAD "
      "usually has a tool made for it. Topics: " + ", ".join(guide.TOPICS) + ".",
      {"topic": {"description": "One topic, or a list of them", "anyOf": [
          {"type": "string", "enum": list(guide.TOPICS)}, {"type": "array", "items": {"type": "string", "enum": list(guide.TOPICS)}}]}})
def t_guide(host, a):
    have = {t["name"] for t in all_tools()}
    want = a.get("topic") or []
    want = [want] if isinstance(want, str) else list(want)
    for t in want:
        if t not in guide.TOPICS:
            raise AgentError("No topic %r. Topics: %s" % (t, ", ".join(guide.TOPICS)))
    if not want:
        return guide.start(have)
    got = [guide.topic(t, have) for t in want]
    return got[0] if len(got) == 1 else {"topics": got}


# ---------------------------------------------------------------- reaching tools the client has not loaded yet
@tool("list_tools", "Every Groma tool with a one-line description. Your app may load Groma's tool list only when it starts, "
      "so tools added in a Groma update can be missing from your list: use call_tool to run them.", {})
def t_listtools(host, a):
    return {"tools": [{"name": t["name"], "description": t["description"].split(". ")[0][:160],
                       "parameters": sorted(k for k in t["inputSchema"]["properties"] if k != "document")} for t in all_tools()]}


@tool("call_tool", "Run any Groma tool by name, e.g. one missing from your tool list after a Groma update "
      "(see list_tools): {name: 'import_model', arguments: {...}}.",
      {"name": {"type": "string"}, "arguments": {"type": "object"}}, ["name"])
def t_calltool(host, a):
    if a["name"] in ("call_tool",):
        raise AgentError("call_tool cannot call itself")
    args = dict(a.get("arguments") or {})
    if a.get("document") and "document" not in args:
        args["document"] = a["document"]
    return call(host, a["name"], args)


def all_tools():
    """The core's tools and the ones loaded plugins registered (engine/plugins.py), plugin tools with COMMON too."""
    import plugins
    extra = []
    for t in plugins.agent_tools():
        if any(c["name"] == t["name"] for c in TOOLS):
            continue          # a core tool keeps its name
        sch = dict(t["inputSchema"], properties=dict(COMMON, **t["inputSchema"]["properties"]))
        extra.append({"name": t["name"], "description": t["description"], "inputSchema": sch, "fn": t["fn"]})
    return TOOLS + extra


def call(host, name, args):
    t = next((t for t in all_tools() if t["name"] == name), None)
    if t is None:
        import plugins
        if plugins.missing_tool_message(name):
            raise AgentError(plugins.missing_tool_message(name))
        raise AgentError("Unknown tool %r. Call list_tools (GET /api/agent/tools)." % name)
    return t["fn"](host, with_formulas(host, t, args or {}))


def _takes(schema, kind):
    t = schema.get("type") if isinstance(schema, dict) else None
    return kind in t if isinstance(t, list) else t == kind


def with_formulas(host, t, args):
    """"=expression" in a number field -> a number that keeps its formula (live.py), in the tools that can store one."""
    env, out = None, dict(args)

    def value(v, key):
        nonlocal env
        if env is None:
            env = Session(host, args).env(args)
        try:
            v = env.live(v)
        except mathx.MathError as e:
            raise AgentError("%s %r: %s" % (key, v, e))
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise AgentError("%s is not a number" % key)
        return v
    props = t["inputSchema"]["properties"]
    for k, v in args.items():
        p = props.get(k) or {}
        if isinstance(v, str) and not (v.strip().lower() == "max" and p.get("description") == SIZE_OR_MAX["description"]):
            if _takes(p, "string") and (_takes(p, "number") or _takes(p, "integer")):
                out[k] = value(v, k)
            elif v.strip().startswith("=") and (_takes(p, "number") or _takes(p, "integer")):
                raise AgentError("%s of %s can't follow a variable: give a number (compute works out an expression)" % (k, t["name"]))
        elif k == "second" and t["name"] == "extrude" and isinstance(v, dict):
            out[k] = {q: value(x, "second " + q) if q in ("depth", "end_offset") and isinstance(x, str) else x for q, x in v.items()}
    return out


# What a tool can do, for apps that ask the user before a tool runs (Codex asks before every tool that says nothing).
# Tools in neither list, and get_* / list_* aside, say nothing, so the app asks: they delete, restore, write files,
# download, or start other programs.
READ_TOOLS = {"project_file_status", "get_part_geometry", "max_edge_size", "screenshot", "compute", "design_propeller",
              "simulation_status", "check_design", "check_surfaces", "measure", "read_log"}
EDIT_TOOLS = {   # ordinary edits of the open document: visible in the window and undone with Ctrl+Z
    "create_document", "create_sketch", "update_sketch", "extrude", "revolve", "hole", "draft", "rib", "fillet", "chamfer", "shell",
    "create_plane", "edit_in_place",
    "linear_pattern", "circular_pattern", "transform", "mirror", "boolean", "split", "sweep", "loft", "helix", "thicken",
    "offset_surface", "fill_surface", "knit", "delete_face", "trim_surface", "curve_through_points", "project_curve",
    "intersection_curve", "curve_pattern", "sketch_pattern", "fill_pattern", "move_face", "reverse_fillet", "thread", "wrap", "update_feature", "move_feature", "set_rollback",
    "set_part_properties", "set_variable", "set_configuration_inputs", "set_configuration", "build_blade", "build_propeller",
    "create_tab", "add_instance", "transform_instance", "add_mate", "add_mate_relation", "add_joint", "set_joint_value",
    "create_library_item", "set_library_parameters", "create_simulation", "add_simulation_load", "set_flow_openings",
    "set_spinning_part", "update_simulation", "run_simulation", "derive_parts", "rename_document",
    # the window (engine/agentview.py)
    "set_view", "select", "set_visibility", "play_motion", "run_window_command",
    # comments (engine/commenttools.py)
    "answer_comment", "add_comment", "edit_comment", "show_comment",
    # bundled plugins
    "add_frame", "sheet_metal_base", "edge_flange", "fold", "flat_pattern", "create_drawing", "set_drawing_sheet", "add_drawing_view",
    "add_drawing_dimension", "add_drawing_note", "add_balloons", "move_drawing_item", "create_generative_part",
    "set_generative_part", "add_generative_load", "run_generative_part", "create_custom_feature", "add_custom_feature",
    "set_parts_list", "set_part_details"}


def annotations(name):
    """MCP tool annotations, None for a tool the user should be asked about."""
    if name in READ_TOOLS or name.startswith(("get_", "list_")):
        return {"readOnlyHint": True, "openWorldHint": False}
    if name in EDIT_TOOLS:
        return {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
    return None


def tool_list():
    out = []
    for t in all_tools():
        d = {k: v for k, v in t.items() if k != "fn"}
        a = annotations(t["name"])
        if a:
            d["annotations"] = a
        out.append(d)
    return out


import agentview  # noqa: E402,F401   the tools for what is on screen; it needs everything above
import agentsketch  # noqa: E402,F401   DXF drawings and pictures in sketches
import commenttools  # noqa: E402,F401   the tools for the comments pinned in the window
