"""Strata agent API: high-level CAD operations for AI agents (MCP or plain HTTP).

Everything written here uses exactly the same document format as the Strata UI, so the
result is indistinguishable from hand-made work: sketches are constraint models with
real dimensions (editable by double-click), features have the same fields, references
carry the same labels, and each operation is one undoable change in the open window.

Coordinates are millimetres. World is Z-up. Sketch planes (modern CAD conventions):
  Top   = XY plane, sketch x -> world X, sketch y -> world Y, normal +Z
  Front = XZ plane, sketch x -> world X, sketch y -> world Z, normal -Y
  Right = YZ plane, sketch x -> world Y, sketch y -> world Z, normal +X
"""
import math
import uuid


class AgentError(Exception):
    pass


def uid(p):
    return p + uuid.uuid4().hex[:7]


# ======================================================================== documents
def new_document(name):
    ps = {"id": uid("T"), "type": "partStudio", "name": "Part Studio 1", "features": [], "rollback": None,
          "partNames": {}, "partColors": {}, "hidden": {}}
    asm = {"id": uid("T"), "type": "assembly", "name": "Assembly 1", "instances": [], "mates": []}
    return {"format": "strata/1", "name": name, "tabs": [ps, asm], "activeTab": ps["id"], "versions": []}


def next_name(studio, base):
    names = {f.get("name") for f in studio["features"]}
    n = 1
    while "%s %d" % (base, n) in names:
        n += 1
    return "%s %d" % (base, n)


# ======================================================================== sketch builder
class SketchBuilder:
    """Turns simple shape descriptions into a Strata constraint sketch (points/curves/cons)
    with the constraints and dimensions a careful human would add."""

    def __init__(self, existing=None):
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

    # -- primitives
    def pt(self, x, y):
        x, y = float(x), float(y)
        if abs(x) < 1e-9 and abs(y) < 1e-9:
            return "O"
        for pid, p in self.points.items():   # reuse coincident points so chains connect
            if abs(p["x"] - x) < 1e-7 and abs(p["y"] - y) < 1e-7:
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
        if abs(x) < 1e-9:
            self.con(type="vertical", p="O", q=pid)
        else:
            self.dim((x / 2, y + (label_off if y >= 0 else -label_off)), type="hDistance", p="O", q=pid, value=abs(x))
        if abs(y) < 1e-9:
            self.con(type="horizontal", p="O", q=pid)
        else:
            self.dim((x + (label_off if x >= 0 else -label_off), y / 2), type="vDistance", p="O", q=pid, value=abs(y))
        self.located[pid] = True

    # -- shapes
    def add(self, e):
        t = e.get("type")
        cons = bool(e.get("construction"))
        fn = getattr(self, "s_" + str(t), None)
        if fn is None:
            raise AgentError("Unknown sketch entity type %r. Use rect, circle, line, polyline, arc, polygon, slot, ellipse or spline." % t)
        fn(e, cons)

    def s_rect(self, e, cons):
        if "cx" in e or "cy" in e:
            w, h = float(e["w"]), float(e["h"])
            cx, cy = float(e.get("cx", 0)), float(e.get("cy", 0))
            x0, y0 = cx - w / 2, cy - h / 2
            centered = True
        else:
            x0, y0, w, h = float(e.get("x", 0)), float(e.get("y", 0)), float(e["w"]), float(e["h"])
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
        r = float(e["r"]) if "r" in e else float(e["d"]) / 2
        if r <= 0:
            raise AgentError("circle needs a positive r (or d)")
        cx, cy = float(e.get("cx", 0)), float(e.get("cy", 0))
        c = self.pt(cx, cy)
        cv = self.curve(type="circle", c=c, r=r, construction=cons)
        self.dim((cx + r * 0.75, cy + r * 0.75), type="diameter", c=cv["id"], value=2 * r)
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
            if abs(pa["y"] - pb["y"]) < 1e-9:
                self.con(type="horizontal", l=line["id"])
                union(("y", a), ("y", b))
            elif abs(pa["x"] - pb["x"]) < 1e-9:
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
                if abs(P["x"]) < 1e-9:
                    self.con(type="vertical", p="O", q=p)
                else:
                    self.dim((P["x"] / 2, P["y"] + 5), type="hDistance", p="O", q=p, value=abs(P["x"]))
            if gy not in done:
                done.add(gy)
                if abs(P["y"]) < 1e-9:
                    self.con(type="horizontal", p="O", q=p)
                else:
                    self.dim((P["x"] + 5, P["y"] / 2), type="vDistance", p="O", q=p, value=abs(P["y"]))
        for p in pts:
            self.located[p] = True

    def s_arc(self, e, cons):
        cx, cy, r = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e["r"])
        a0, a1 = math.radians(float(e["start"])), math.radians(float(e["end"]))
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
                self.dim((P["x"] + 4 * (1 if co > 0 else -1), (cy + P["y"]) / 2), type="vDistance", p=c, q=pid, value=abs(r * si))
            else:
                self.dim(((cx + P["x"]) / 2, P["y"] + 4 * (1 if si > 0 else -1)), type="hDistance", p=c, q=pid, value=abs(r * co))
            self.located[pid] = True

    def s_polygon(self, e, cons):
        n = int(e.get("sides", 6))
        if n < 3:
            raise AgentError("polygon needs at least 3 sides")
        cx, cy, r = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e["r"])
        rot = math.radians(float(e.get("rotation", 0)))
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
        flat = next((ln for ln in lines if abs(P(ln["p1"])["y"] - P(ln["p2"])["y"]) < 1e-7), None)
        if flat:
            self.con(type="horizontal", l=flat["id"])
        else:
            hv = next((q for q in ids if abs(P(q)["y"] - cy) < 1e-7 or abs(P(q)["x"] - cx) < 1e-7), None)
            if hv:
                self.con(type="horizontal" if abs(P(hv)["y"] - cy) < 1e-7 else "vertical", p=c, q=hv)
            else:
                q = ids[0]
                self.dim(((cx + P(q)["x"]) / 2, P(q)["y"] + 4), type="hDistance", p=c, q=q, value=abs(P(q)["x"] - cx))
        self.locate(c)
        for p in ids:
            self.located[p] = True

    def s_slot(self, e, cons):
        x1, y1, x2, y2 = (float(e[k]) for k in ("x1", "y1", "x2", "y2"))
        r = float(e["width"]) / 2
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-9 or r <= 0:
            raise AgentError("slot needs two different centre points and a positive width")
        d = ((x2 - x1) / L, (y2 - y1) / L)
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
        self.dim(((x1 + x2) / 2 + n[0] * (r + 4), (y1 + y2) / 2 + n[1] * (r + 4)), type="length", l=axis["id"], value=L)
        if abs(y1 - y2) < 1e-9:
            self.con(type="horizontal", l=axis["id"])
        elif abs(x1 - x2) < 1e-9:
            self.con(type="vertical", l=axis["id"])
        else:
            self.dim((x2 + 5, (y1 + y2) / 2), type="vDistance", p=A, q=B, value=abs(y2 - y1))
        self.locate(A)
        for p in (B, a1, a2, b1, b2):
            self.located[p] = True

    def s_ellipse(self, e, cons):
        cx, cy = float(e.get("cx", 0)), float(e.get("cy", 0))
        rx, ry = float(e["rx"]), float(e["ry"])
        ang = math.radians(float(e.get("angle", 0)))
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
            self.dim((self.points[a]["x"] + 5, cy + rx * si / 2), type="vDistance", p=c, q=a, value=abs(rx * si))
        else:
            self.dim((cx + rx * co / 2, self.points[a]["y"] + 5), type="hDistance", p=c, q=a, value=abs(rx * co))
        self.located[a] = True
        self.dim((cx - ry * 1.3 * si, cy + ry * 1.3 * co), type="radius", c=cv["id"], value=ry)

    def s_spline(self, e, cons):
        ids = [self.pt(p[0], p[1]) for p in e["points"]]
        if len(ids) < 2:
            raise AgentError("spline needs at least two points")
        self.curve(type="spline", pts=ids, closed=bool(e.get("closed")) and len(ids) >= 3, construction=cons)
        for p in ids:
            self.locate(p)

    def result(self):
        return {"points": self.points, "curves": self.curves, "cons": self.cons}


# ======================================================================== agent context
AXES = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1]}
FACE_DIRS = {"top": [0, 0, 1], "bottom": [0, 0, -1], "front": [0, -1, 0], "back": [0, 1, 0], "left": [-1, 0, 0], "right": [1, 0, 0],
             "+z": [0, 0, 1], "-z": [0, 0, -1], "+y": [0, 1, 0], "-y": [0, -1, 0], "+x": [1, 0, 0], "-x": [-1, 0, 0]}
PLANE_ALIASES = {"top": "Top", "xy": "Top", "front": "Front", "xz": "Front", "right": "Right", "yz": "Right"}

dot = lambda a, b: sum(x * y for x, y in zip(a, b))
sub = lambda a, b: [x - y for x, y in zip(a, b)]
norm = lambda a: math.sqrt(dot(a, a))
r3 = lambda v: [round(float(x), 3) for x in v]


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
        self.studio = self.pick_studio(args.get("part_studio"))
        self._res = None

    def pick_studio(self, want):
        studios = [t for t in self.doc["tabs"] if t["type"] == "partStudio"]
        if not studios:
            raise AgentError("This document has no Part Studio")
        if not want:
            act = next((t for t in studios if t["id"] == self.doc.get("activeTab")), None)
            return act or studios[0]
        for t in studios:
            if want in (t["id"], t["name"]):
                return t
        raise AgentError("Part Studio %r not found. Available: %s" % (want, ", ".join(t["name"] for t in studios)))

    # -- regeneration
    def result(self, refresh=False):
        if self._res is None or refresh:
            self._res = self.host.regen(self.studio["features"], self.studio.get("rollback"))
        return self._res

    def save(self):
        self.host.save_document(self.doc_name, self.doc)

    def add_feature(self, f, keep_on_error=False):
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
        if pid in self.studio.get("partNames", {}):
            return self.studio["partNames"][pid]
        p = next((p for p in self.result()["parts"] if p["id"] == pid), None)
        return p["defaultName"] if p else pid

    def find_part(self, sel):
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
        return [{"kind": "region", "sketch": sketch_f["id"], "c": r["_r"]["c"], "a": r["_r"]["a"],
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
        errs = res.get("errors", {})
        bad = [{"feature": f["name"], "error": errs[f["id"]]} for f in self.studio["features"] if f["id"] in errs]
        if bad:
            out["feature_errors"] = bad
        return out


# ======================================================================== tools
TOOLS = []


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append({"name": name, "description": description,
                      "inputSchema": {"type": "object", "properties": dict(COMMON, **props), "required": list(required)}, "fn": fn})
        return fn
    return deco


COMMON = {
    "document": {"type": "string", "description": "Document name. Default: the one open in Strata, else the most recent."},
    "part_studio": {"type": "string", "description": "Part Studio name or id. Default: the active one."},
}
OP = {"type": "string", "enum": ["new", "add", "remove", "intersect"],
      "description": "new = separate part, add = merge into touching parts, remove = cut, intersect = keep overlap. Default new (add when sketching on a part face)."}
PART = {"description": "Part id, part name, index, or 'last'. Default 'last'."}
PARTS = {"description": "List of parts (ids/names), or 'all'."}
EDGES = {"description": "Edge selector: 'all' | 'vertical' | 'horizontal' | 'circular' | a face name ('top','bottom','front','back','left','right') meaning that face's edges | [x,y,z] nearest edge midpoint | {'index': n} | a list of these."}
FACES = {"description": "Face selector: 'top'|'bottom'|'front'|'back'|'left'|'right' (outermost planar face facing that way) | 'largest' | [x,y,z] nearest face centre | {'index': n} | a list of these."}
PLANE = {"description": "'Top' (XY) | 'Front' (XZ) | 'Right' (YZ) | a plane feature name | {'part': ..., 'face': face selector}."}


@tool("list_documents", "List saved Strata documents and which one is open in the app.", {})
def t_list(host, a):
    return {"documents": host.list_documents(), "open_in_app": host.open_in_app(), "default_for_calls": host.active_document()}


@tool("create_document", "Create a new empty document (one Part Studio + one Assembly) and make it the default for later calls.",
      {"name": {"type": "string"}}, ["name"])
def t_create(host, a):
    name = a["name"].strip()
    if name in host.list_documents():
        raise AgentError("A document named %r already exists" % name)
    host.save_document(name, new_document(name))
    host.set_default_document(name)
    return {"document": name, "created": True}


@tool("get_document", "Overview of a Part Studio: features in order (with errors), parts with volume and bounding box, construction planes. Call this first to orient yourself.", {})
def t_get(host, a):
    s = Session(host, a)
    out = s.summary()
    out["features"] = [{"id": f["id"], "name": f["name"], "type": f["type"], "suppressed": bool(f.get("suppressed"))} for f in s.studio["features"]]
    out["rollback_index"] = s.studio.get("rollback")
    out["part_studios"] = [t["name"] for t in s.doc["tabs"] if t["type"] == "partStudio"]
    out["planes"] = [{"name": f["name"], "id": f["id"]} for f in s.studio["features"] if f["type"] == "plane"]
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
    "{type:'ellipse', cx, cy, rx, ry, angle}; {type:'spline', points:[[x,y],...], closed}. "
    "Add construction:true for construction geometry. Nested closed shapes make holes (a circle inside a rect = plate with a hole).")


@tool("create_sketch", "Create a sketch from simple shapes. The sketch gets real constraints and editable dimensions, exactly like one drawn by hand. Returns the closed regions you can extrude.",
      {"plane": PLANE, "entities": {"type": "array", "items": {"type": "object"}, "description": SKETCH_ENTITY_DOC},
       "name": {"type": "string"}}, ["plane", "entities"])
def t_sketch(host, a):
    s = Session(host, a)
    plane, ref = s.plane_ref(a["plane"])
    b = SketchBuilder()
    for e in a["entities"]:
        b.add(e)
    f = {"id": uid("F"), "type": "sketch", "name": a.get("name") or next_name(s.studio, "Sketch"), "plane": plane,
         "sketch": b.result(), "visible": True}
    out = s.add_feature(f)
    _, regs = s.sketch_regions(f["id"])
    out["regions"] = [{k: v for k, v in r.items() if k != "_r"} for r in regs]
    out["sketch_frame"] = next(x["frame"] for x in s.result()["sketches"] if x["id"] == f["id"])
    return out


@tool("update_sketch", "Replace a sketch's shapes (keeps its plane). Features built on it update automatically.",
      {"sketch": {"type": "string"}, "entities": {"type": "array", "items": {"type": "object"}, "description": SKETCH_ENTITY_DOC}}, ["sketch", "entities"])
def t_upsketch(host, a):
    s = Session(host, a)
    f = s.find_feature(a["sketch"])
    if f["type"] != "sketch":
        raise AgentError("%r is not a sketch" % a["sketch"])
    b = SketchBuilder()
    for e in a["entities"]:
        b.add(e)
    old = f["sketch"]
    new = b.result()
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
    res = s.result(refresh=True)
    if f["id"] in res.get("errors", {}):
        f["sketch"] = old
        raise AgentError("Sketch failed: " + res["errors"][f["id"]])
    s.save()
    out = s.summary(feature=f)
    _, regs = s.sketch_regions(f["id"])
    out["regions"] = [{k: v for k, v in r.items() if k != "_r"} for r in regs]
    return out


REGIONS = {"description": "'all' | 'largest' | region index | [x,y] point inside the region (sketch coordinates) | a list of these. A point inside a hole selects the hole."}


@tool("extrude", "Extrude sketch regions into a solid (or add/cut/intersect).",
      {"sketch": {"type": "string", "description": "Sketch name or id"}, "regions": REGIONS,
       "depth": {"type": "number", "description": "mm"}, "end": {"type": "string", "enum": ["blind", "symmetric", "through_all"]},
       "reverse": {"type": "boolean", "description": "Extrude against the sketch normal. Default false, except remove/intersect from a face sketch, which default to cutting into the part."}, "operation": OP, "name": {"type": "string"}},
      ["sketch"])
def t_extrude(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    regs = s.region_refs(sk, a.get("regions", "all"))
    end = {"through_all": "throughAll", "symmetric": "symmetric"}.get(a.get("end", "blind"), "blind")
    on_face = isinstance(sk.get("plane"), dict) and sk["plane"].get("kind") == "face"
    op = a.get("operation") or ("add" if on_face else "new")
    # on a face the normal points out of the part: cuts go into it unless told otherwise
    reverse = a["reverse"] if "reverse" in a else (on_face and op in ("remove", "intersect"))
    if end != "throughAll" and not a.get("depth"):
        raise AgentError("depth is required unless end is 'through_all'")
    f = {"id": uid("F"), "type": "extrude", "name": a.get("name") or next_name(s.studio, "Extrude"), "op": op,
         "endType": end, "depth": float(a.get("depth") or 25), "flip": bool(reverse), "regions": regs,
         "mergeAll": True, "targets": []}
    return s.add_feature(f)


@tool("revolve", "Revolve sketch regions around an axis line given in the same sketch's coordinates.",
      {"sketch": {"type": "string"}, "regions": REGIONS,
       "axis": {"type": "array", "items": {"type": "array"}, "description": "[[x1,y1],[x2,y2]] two points on the axis, sketch coordinates"},
       "angle": {"type": "number", "description": "Degrees, default 360"}, "operation": OP, "name": {"type": "string"}},
      ["sketch", "axis"])
def t_revolve(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    (x1, y1), (x2, y2) = [[float(v) for v in p] for p in a["axis"]]
    ang = float(a.get("angle", 360))
    regions = s.region_refs(sk, a.get("regions", "all"))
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
         "revType": "full" if abs(abs(ang) - 360) < 1e-9 else "one", "angle": abs(ang), "flip": ang < 0,
         "regions": regions, "mergeAll": True,
         "axis": {"kind": "skline", "sketch": sk["id"], "entity": line["id"], "a": [pa["x"], pa["y"]], "b": [pb["x"], pb["y"]],
                  "key": "l|%s|%s" % (sk["id"], line["id"]), "label": "Line of " + sk["name"]}}
    return s.add_feature(f)


@tool("fillet", "Round edges of a part.", {"part": PART, "edges": EDGES, "radius": {"type": "number"}, "name": {"type": "string"}}, ["edges", "radius"])
def t_fillet(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "fillet", "name": a.get("name") or next_name(s.studio, "Fillet"), "edges": s.edge_refs(a.get("part"), a["edges"]),
         "radius": float(a["radius"]), "tangentPropagation": True}
    return s.add_feature(f)


@tool("chamfer", "Bevel edges of a part.", {"part": PART, "edges": EDGES, "distance": {"type": "number"}, "name": {"type": "string"}}, ["edges", "distance"])
def t_chamfer(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "chamfer", "name": a.get("name") or next_name(s.studio, "Chamfer"), "edges": s.edge_refs(a.get("part"), a["edges"]),
         "distance": float(a["distance"]), "chamferType": "equal"}
    return s.add_feature(f)


@tool("shell", "Hollow a part, removing the selected faces.", {"part": PART, "faces": FACES, "thickness": {"type": "number"},
      "outward": {"type": "boolean"}, "name": {"type": "string"}}, ["faces", "thickness"])
def t_shell(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "shell", "name": a.get("name") or next_name(s.studio, "Shell"), "faces": s.face_refs(a.get("part"), a["faces"]),
         "thickness": float(a["thickness"]), "outward": bool(a.get("outward"))}
    return s.add_feature(f)


POINT = {"description": "A point: {'part':..., 'edge': selector} (edge midpoint, or the centre of a circular edge), {'part':..., 'face': selector} (face centre), or a plane name."}


@tool("create_plane", "Construction plane. type 'offset' (default): offset from a plane or planar face. 'through_point': parallel to 'from', "
      "through 'point'. 'mid': halfway between 'from' and 'to' (e.g. the middle of a wall). 'line_angle': through a straight edge "
      "('line'), rotated 'angle' degrees from 'from' (default horizontal). 'normal_to_edge': perpendicular to an edge ('line') at "
      "'position' percent along it (sweep profiles). 'three_points': through 'points' (three point selectors). Use its name as a sketch plane.",
      {"type": {"type": "string", "enum": ["offset", "through_point", "mid", "line_angle", "normal_to_edge", "three_points"]},
       "from": PLANE, "offset": {"type": "number"}, "to": PLANE, "point": POINT, "points": {"type": "array", "items": {"type": "object"}},
       "line": {"description": "{'part':..., 'edge': selector} for a straight edge"}, "angle": {"type": "number"},
       "position": {"type": "number", "description": "0-100, default 50"}, "flip_normal": {"type": "boolean"}, "name": {"type": "string"}})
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
        off = float(a.get("offset", 0))
        f.update(planeType="offset", ref=ref, offset=abs(off), flip=off < 0)
    elif typ == "through_point":
        f.update(planeType="planePoint", ref=s.plane_ref(a["from"])[1], point=pt(a["point"]))
    elif typ == "mid":
        f.update(planeType="midPlane", ref=s.plane_ref(a["from"])[1], ref2=s.plane_ref(a["to"])[1])
    elif typ == "line_angle":
        ang = float(a.get("angle", 0))
        f.update(planeType="lineAngle", line=pt(a["line"]), angle=abs(ang), flip=ang < 0,
                 ref=s.plane_ref(a["from"])[1] if a.get("from") else None)
    elif typ == "normal_to_edge":
        f.update(planeType="pointNormal", line=pt(a["line"]), position=float(a.get("position", 50)))
    elif typ == "three_points":
        pts = a.get("points") or []
        if len(pts) != 3:
            raise AgentError("three_points needs exactly three points")
        f.update(planeType="threePoint", points=[pt(p) for p in pts])
    else:
        raise AgentError("Unknown plane type %r" % typ)
    return s.add_feature(f)


@tool("linear_pattern", "Copy parts along a direction.", {"parts": PARTS, "direction": {"description": "'x'|'y'|'z'|'-x'..., {'origin','direction'}, or {'part','edge'}"},
      "spacing": {"type": "number"}, "count": {"type": "integer", "description": "Total instances including the original"},
      "operation": {"type": "string", "enum": ["new", "add"]}, "name": {"type": "string"}}, ["parts", "direction", "spacing", "count"])
def t_lp(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "linearPattern", "name": a.get("name") or next_name(s.studio, "Linear pattern"), "parts": s.parts_refs(a["parts"]),
         "direction": s.direction_ref(a["direction"]), "distance": float(a["spacing"]), "count": int(a["count"]), "flip": False,
         "op": a.get("operation", "new")}
    return s.add_feature(f)


@tool("circular_pattern", "Copy parts around an axis.", {"parts": PARTS, "axis": {"description": "'x'|'y'|'z' (through origin), {'origin','direction'}, or {'part','edge'} (a circular edge's axis)"},
      "count": {"type": "integer"}, "angle": {"type": "number", "description": "Total angle, default 360 (equal spacing)"},
      "operation": {"type": "string", "enum": ["new", "add"]}, "name": {"type": "string"}}, ["parts", "axis", "count"])
def t_cp(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "circularPattern", "name": a.get("name") or next_name(s.studio, "Circular pattern"), "parts": s.parts_refs(a["parts"]),
         "axis": s.direction_ref(a["axis"]), "angle": float(a.get("angle", 360)), "count": int(a["count"]), "flip": False, "op": a.get("operation", "new")}
    return s.add_feature(f)


@tool("mirror", "Mirror parts about a plane.", {"parts": PARTS, "plane": PLANE, "operation": {"type": "string", "enum": ["new", "add"]}, "name": {"type": "string"}}, ["parts", "plane"])
def t_mirror(host, a):
    s = Session(host, a)
    _, ref = s.plane_ref(a["plane"])
    f = {"id": uid("F"), "type": "mirror", "name": a.get("name") or next_name(s.studio, "Mirror"), "mirrorType": "part",
         "parts": s.parts_refs(a["parts"]), "plane": ref, "op": a.get("operation", "new")}
    return s.add_feature(f)


@tool("boolean", "Combine parts: union, or subtract/intersect tools from targets.",
      {"operation": {"type": "string", "enum": ["union", "subtract", "intersect"]}, "tools": PARTS, "targets": PARTS,
       "keep_tools": {"type": "boolean"}, "name": {"type": "string"}}, ["operation", "tools"])
def t_bool(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "boolean", "name": a.get("name") or next_name(s.studio, "Boolean"), "op": a["operation"],
         "tools": s.parts_refs(a["tools"]), "targets": s.parts_refs(a["targets"]) if a.get("targets") else [], "keepTools": bool(a.get("keep_tools"))}
    return s.add_feature(f)


@tool("split", "Split parts with a plane or planar face.", {"parts": PARTS, "plane": PLANE, "name": {"type": "string"}}, ["parts", "plane"])
def t_split(host, a):
    s = Session(host, a)
    _, ref = s.plane_ref(a["plane"])
    f = {"id": uid("F"), "type": "split", "name": a.get("name") or next_name(s.studio, "Split"), "splitType": "part",
         "parts": s.parts_refs(a["parts"]), "tool": ref}
    return s.add_feature(f)


@tool("sweep", "Sweep sketch regions along a path made of another sketch's curves (all of them, in order).",
      {"profile_sketch": {"type": "string"}, "regions": REGIONS, "path_sketch": {"type": "string"},
       "operation": OP, "keep_orientation": {"type": "boolean"}, "name": {"type": "string"}}, ["profile_sketch", "path_sketch"])
def t_sweep(host, a):
    s = Session(host, a)
    prof = s.find_feature(a["profile_sketch"])
    path = s.find_feature(a["path_sketch"])
    refs = [{"kind": "skline" if c["type"] == "line" else "skcurve", "sketch": path["id"], "entity": c["id"],
             "key": "l|%s|%s" % (path["id"], c["id"]), "label": "Curve of " + path["name"]}
            for c in path["sketch"]["curves"] if not c.get("construction")]
    f = {"id": uid("F"), "type": "sweep", "name": a.get("name") or next_name(s.studio, "Sweep"), "op": a.get("operation", "new"),
         "regions": s.region_refs(prof, a.get("regions", "all")), "path": refs,
         "profileControl": "fixed" if a.get("keep_orientation") else "frenet", "mergeAll": True}
    return s.add_feature(f)


@tool("loft", "Loft through profiles in order. Each profile is {sketch, region} (region selector as in extrude, default 'largest').",
      {"profiles": {"type": "array", "items": {"type": "object"}}, "ruled": {"type": "boolean"}, "operation": OP, "name": {"type": "string"}}, ["profiles"])
def t_loft(host, a):
    s = Session(host, a)
    refs = []
    for p in a["profiles"]:
        sk = s.find_feature(p["sketch"])
        refs += s.region_refs(sk, p.get("region", "largest"))[:1]
    f = {"id": uid("F"), "type": "loft", "name": a.get("name") or next_name(s.studio, "Loft"), "op": a.get("operation", "new"),
         "profiles": refs, "ruled": bool(a.get("ruled")), "closed": False, "mergeAll": True}
    return s.add_feature(f)


@tool("update_feature", "Change fields of an existing feature (e.g. {'depth': 12} on an extrude, {'radius': 3} on a fillet, {'suppressed': true}). Use get_feature to see the fields.",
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


@tool("export_part", "Export a part as STEP or STL into the Strata 'exports' folder; returns the file path.",
      {"part": PART, "format": {"type": "string", "enum": ["step", "stl"]}}, ["format"])
def t_export(host, a):
    s = Session(host, a)
    p = s.find_part(a.get("part"))
    path = host.export(s.studio["features"], p["id"], a["format"], s.part_name(p["id"]))
    return {"path": path, "part": s.part_name(p["id"])}


@tool("screenshot", "PNG image of the model as shown in the Strata window (the document must be open there).",
      {"view": {"type": "string", "enum": ["current", "iso", "top", "front", "right", "back", "left", "bottom"]}})
def t_shot(host, a):
    name = a.get("document") or host.active_document()
    png = host.screenshot(name, a.get("view", "iso"))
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


@tool("create_simulation", "Add a Simulation tab for a Part Studio. kind 'structural' = static stress analysis with CalculiX "
      "(3D-print aware: walls + infill, build direction, layer adhesion); kind 'fluid' = wind tunnel with OpenFOAM.",
      {"kind": {"type": "string", "enum": ["structural", "fluid"]}, "name": {"type": "string"},
       "parts": PARTS, "material": {"type": "string", "description": "PLA, PETG, ABS, ASA, PA, PLA-CF, PETG-CF, PA-CF, TPU, RESIN, AL6061, STEEL, SS304, WOOD. Default PLA."},
       "print": {"type": "object", "description": "3D print settings: {enabled, infill (%), pattern (gyroid|grid|rectilinear|triangles|cubic|honeycomb|lines|lightning), walls, lineWidth, shells (top/bottom layers), layerHeight, buildDir ('z'|'-z'|'x'|'-x'|'y'|'-y' = model axis pointing up on the bed)}. Defaults: enabled, 15% gyroid, 2 walls, 0.42 mm lines, 4 shells, 0.2 mm layers, z."},
       "mesh": {"type": "string", "enum": ["coarse", "medium", "fine"]},
       "fluid": {"type": "object", "description": "For kind 'fluid': {medium: 'air'|'water', speed (m/s), direction: 'x'|'-x'|'y'|'-y'|'z'|'-z' (flow direction), ground: bool, quality: coarse|medium|fine}"}},
      ["kind"])
def t_create_sim(host, a):
    s = Session(host, a)
    n = sum(1 for t in s.doc["tabs"] if t["type"] == "simulation") + 1
    pr = {"enabled": True, "infill": 15, "pattern": "gyroid", "walls": 2, "lineWidth": 0.42, "shells": 4, "layerHeight": 0.2, "buildDir": "z"}
    pr.update(a.get("print") or {})
    fl = {"medium": "air", "speed": 10, "direction": "x", "ground": False, "quality": "medium"}
    fl.update(a.get("fluid") or {})
    parts = None
    if a.get("parts") not in (None, "all"):
        parts = [r["part"] for r in s.parts_refs(a["parts"])]
    t = {"id": uid("T"), "type": "simulation", "name": a.get("name") or "Simulation %d" % n, "kind": a["kind"], "studio": s.studio["id"],
         "parts": parts, "material": (a.get("material") or "PLA").upper(), "mesh": a.get("mesh", "medium"), "print": pr, "loads": [], "fluid": fl}
    s.doc["tabs"].append(t)
    s.save()
    return {"simulation": t["name"], "id": t["id"], "part_studio": s.studio["name"]}


@tool("add_simulation_load", "Add a support or load to a structural simulation. type fixed (faces held in place), force (N, total, shared over the faces), "
      "pressure (MPa, pushes on the faces), gravity (in g, whole part).",
      {"simulation": SIM, "type": {"type": "string", "enum": ["fixed", "force", "pressure", "gravity"]}, "part": PART, "faces": FACES,
       "value": {"type": "number"}, "direction": {"type": "string", "description": "force: 'normal' (push, default) | '-normal' (pull) | 'x'|'-x'|'y'|'-y'|'z'|'-z'. gravity: default '-z'."},
       "name": {"type": "string"}}, ["type"])
def t_add_load(host, a):
    s = Session(host, a)
    sim_t = find_sim(s, a.get("simulation"))
    s.studio = next(t for t in s.doc["tabs"] if t["id"] == sim_t["studio"])
    s._res = None
    typ = a["type"]
    L = {"id": uid("L"), "type": typ, "name": a.get("name") or "", "faces": [],
         "value": float(a.get("value", 1 if typ == "gravity" else 0)), "direction": a.get("direction") or ("-z" if typ == "gravity" else "normal")}
    if typ != "gravity":
        if a.get("faces") is None:
            raise AgentError("faces is required for %s" % typ)
        L["faces"] = [{k: f[k] for k in ("kind", "part", "c", "n", "planar", "key", "label")} for f in s.face_refs(a.get("part"), a["faces"])]
        if typ != "fixed" and "value" not in a:
            raise AgentError("value is required (N for force, MPa for pressure)")
    sim_t["loads"].append(L)
    s.save()
    return {"simulation": sim_t["name"], "loads": [{"type": x["type"], "value": x.get("value"), "faces": len(x.get("faces") or [])} for x in sim_t["loads"]]}


@tool("update_simulation", "Change simulation settings, e.g. {'material': 'PETG'}, {'print': {'infill': 40}}, {'fluid': {'speed': 25}}, {'mesh': 'fine'}, or {'loads': []} to clear loads.",
      {"simulation": SIM, "changes": {"type": "object"}}, ["changes"])
def t_update_sim(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    for k, v in a["changes"].items():
        if k in ("print", "fluid") and isinstance(v, dict):
            t[k].update(v)
        elif k not in ("id", "type"):
            t[k] = v
    s.save()
    return {k: t[k] for k in ("name", "kind", "material", "print", "mesh", "fluid") if k in t}


@tool("run_simulation", "Run a simulation and return the results summary (structural: lowest safety factor and what governs it, max stress MPa, "
      "max displacement mm; fluid: drag/lift N, Cd). Results also appear in the open Strata window. Structural runs take seconds to a minute; "
      "fluid runs take minutes.",
      {"simulation": SIM, "wait": {"type": "boolean", "description": "Wait for the result (default true)."}})
def t_run_sim(host, a):
    s = Session(host, a)
    t = find_sim(s, a.get("simulation"))
    st = next((x for x in s.doc["tabs"] if x["id"] == t["studio"]), None)
    if st is None:
        raise AgentError("The simulation's Part Studio no longer exists")
    req = {"kind": t["kind"], "features": st["features"], "parts": t.get("parts"), "material": t.get("material"), "print": t.get("print"),
           "loads": [L for L in t.get("loads", []) if not L.get("suppressed")], "mesh": t.get("mesh"), "fluid": t.get("fluid")}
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


def call(host, name, args):
    t = next((t for t in TOOLS if t["name"] == name), None)
    if t is None:
        raise AgentError("Unknown tool %r. Call list_tools (GET /api/agent/tools)." % name)
    return t["fn"](host, args or {})


def tool_list():
    return [{k: v for k, v in t.items() if k != "fn"} for t in TOOLS]
