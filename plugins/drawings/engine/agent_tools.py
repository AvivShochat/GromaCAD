"""Agent tools of the Drawings plugin: create_drawing, get_drawing, set_drawing_sheet, add_drawing_view,
add_drawing_dimension, add_drawing_note, add_balloons, delete_drawing_item, move_drawing_item, export_drawing.
Moved from engine/agent.py unchanged; register() in __init__.py hands them to the plugin host."""
import math

from groma_sdk import AgentError, Session, active_tab, find_tab, library_items, studio_by_id, uid

from . import anchors

TOOLS = []


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append((name, description, props, list(required), fn))
        return fn
    return deco


DRAW_ORIENTS = ["front", "back", "top", "bottom", "left", "right", "iso"]
DRAW_POS = ["right", "left", "above", "below", "ur", "ul", "dr", "dl"]


def find_drawing(s, sel):
    ds = [t for t in s.doc["tabs"] if t["type"] == "drawing"]
    if not ds:
        raise AgentError("This document has no Drawing. Call create_drawing.")
    if sel in (None, ""):
        act = next((t for t in ds if t["id"] == active_tab(s)), None)
        return act or ds[-1]
    return find_tab(s, sel, "drawing")


def drawing_source(s, model, part=None):
    """a model name -> a view source {tab, part?}: a Part Design, an assembly or a library item"""
    if not model:
        t = s.studio
    else:
        t = next((x for x in s.doc["tabs"] if model in (x["id"], x["name"]) and x["type"] in ("partStudio", "assembly")), None) \
            or next((i for _, i in library_items(s.doc) if model in (i["id"], i["name"])), None)
    if t is None:
        raise AgentError("Model %r not found: give a Part Design, Assembly or Library item name" % model)
    src = {"tab": t["id"]}
    if part:
        if t.get("type") == "assembly":
            raise AgentError("part applies to a Part Design, not an assembly")
        res = s.host.regen(t["features"], t.get("rollback"))
        p = next((q for q in res.get("parts", []) if part in (q["id"], q.get("defaultName"), (t.get("partNames") or {}).get(q["id"]))), None)
        if p is None:
            raise AgentError("Part %r not found in %s" % (part, t["name"]))
        src["part"] = p["id"]
    return src


def drawing_summary(s, d, snaps=False):
    r = s.host.drawing(s.doc, d["id"])
    views = []
    for m in r["views"]:
        spec = next((v for v in d["views"] if v["id"] == m["id"]), {})
        v = {"id": m["id"], "kind": m["kind"]}
        for k in ("orientation", "pos", "parent", "letter"):
            if spec.get(k) or m.get(k):
                v[k] = spec.get(k) or m.get(k)
        if m.get("error"):
            v["error"] = m["error"]
        else:
            v["scale"] = m["scale"]
            v["sheet_box"] = [round(x, 2) for x in m["box"]]
            v["local_centre"] = [round(x, 3) for x in m["c"]]
            if snaps:
                v["points"] = m["snaps"][:400]
                v["circles"] = [c[:3] for c in m["circles"]][:200]
                v["anchors"] = m.get("anchors")
            else:
                v["n_points"] = len(m["snaps"])
                v["n_circles"] = len(m["circles"])
        views.append(v)
    dims = [{"id": x["id"], "view": x["view"], "kind": x["kind"], "value": r["dims"].get(x["id"])} for x in d.get("dims", [])]
    return {"drawing": d["name"], "id": d["id"], "sheet": "%s %s" % (r["size"], (d.get("sheet") or {}).get("orient", "landscape")),
            "sheet_mm": [r["W"], r["H"]], "scale": r["scale"], "projection": r["angle"], "views": views, "dimensions": dims,
            "notes": [{"id": x["id"], "text": x.get("text", "")} for x in d.get("notes", [])],
            "balloons": [{"id": x["id"], "view": x["view"], "item": x.get("item") or next((it["item"] for it in r["items"] if x.get("part") in it["refs"]), None)}
                         for x in d.get("balloons", [])],
            "parts_list": [{"item": it["item"], "name": it["name"], "qty": it["qty"],
                            **{k: it[k] for k in ("size", "material", "description") if it.get(k)}} for it in r["items"]] if (d.get("partsList") or {}).get("show") else None,
            "problems": [e["message"] + (" (move_drawing_item id %s with confirm keeps it)" % e["on"][2:] if e.get("now") else "") for e in r["errors"]],
            "coordinates": "Sheet: mm from the top-left corner, y down. View points (points, circles, a, b, at for dims): the view's own "
                           "2D model mm, x right and y up on the paper (get_drawing with points=true lists them)."}


def _title(d, a):
    t = dict(d.get("title") or {})
    for k in ("title", "number", "revision", "author", "checked", "date", "material", "finish", "weight", "tolerance", "company"):
        if a.get(k) is not None:
            t[k] = str(a[k])
    d["title"] = t


TITLE_PROPS = {k: {"type": "string", "description": desc} for k, desc in (
    ("title", "Title block: title"), ("number", "Drawing number"), ("revision", "Revision"), ("author", "Drawn by"),
    ("checked", "Checked by"), ("date", "Date (empty: today)"), ("material", "Material"), ("finish", "Finish"),
    ("weight", "Weight"), ("tolerance", "General tolerance (default ISO 2768-m)"), ("company", "Company"))}
SHEET_PROPS = {"size": {"type": "string", "enum": ["A4", "A3", "A2", "A1", "A0", "Letter", "Tabloid", "ANSI C", "ANSI D"]},
               "orientation_sheet": {"type": "string", "enum": ["landscape", "portrait"]},
               "projection": {"type": "string", "enum": ["first", "third"], "description": "first angle (ISO, default) or third angle (US)"},
               "scale": {"type": "string", "description": "'auto' (default: the largest standard scale that fits) or e.g. '1:2', '2:1'"},
               "decimals": {"type": "integer", "description": "Decimals on dimensions (default 1; trailing zeros dropped)"}}


def _sheet(d, a):
    sh = dict(d.get("sheet") or {})
    if a.get("size"):
        sh["size"] = a["size"]
    if a.get("orientation_sheet"):
        sh["orient"] = a["orientation_sheet"]
    if a.get("projection"):
        sh["angle"] = a["projection"]
    if a.get("scale"):
        sh["scale"] = a["scale"]
    if a.get("decimals") is not None:
        sh["decimals"] = int(a["decimals"])
    d["sheet"] = sh


NEW_COLS = ["item", "name", "qty", "size", "material", "totalMass"]
LIST_COLS = {"type": "array", "items": {"type": "string"}, "description": "Columns of the parts list: item, name, qty, partNumber, size, material, "
             "mass (each), totalMass, description, or the heading of an own column (set_parts_list)"}


def _list(s, d, a):
    if a.get("parts_list") is not None:
        d["partsList"] = dict(d.get("partsList") or {}, show=bool(a["parts_list"]))
    if a.get("parts_list_columns"):
        own = {c["label"]: c["key"] for t in s.doc["tabs"] for c in (t.get("bom") or {}).get("custom") or []}
        known = ["item", "name", "qty", "partNumber", "size", "material", "mass", "totalMass", "description"]
        bad = [c for c in a["parts_list_columns"] if c not in known and c not in own]
        if bad:
            raise AgentError("Unknown parts list column %r. Columns: %s" % (bad[0], ", ".join(known + list(own))))
        d["partsList"] = dict(d.get("partsList") or {}, cols=[own.get(c, c) for c in a["parts_list_columns"]])


@tool("create_drawing", "Make a technical drawing (a Drawing tab) of a Part Design, an assembly or a library item: a sheet with a "
      "title block and a base view, by default with the two views next to it (top and side, placed by the projection method) and an "
      "isometric view, at a scale that fits. Views have hidden lines and centre marks. Add dimensions, sections, details, notes and "
      "balloons with the other drawing tools, then export_drawing (PDF, DXF, SVG). An assembly gets a parts list.",
      dict({"model": {"type": "string", "description": "Part Design, Assembly or Library item name (default: the active Part Design)"},
            "part": {"type": "string", "description": "Only this part of the Part Design"},
            "name": {"type": "string", "description": "Tab name (default Drawing n)"},
            "orientation": {"type": "string", "enum": DRAW_ORIENTS, "description": "Base view (default front)"},
            "projected_views": {"type": "boolean", "description": "Add the top and side views (default true)"},
            "isometric": {"type": "boolean", "description": "Add an isometric view (default true)"},
            "parts_list": {"type": "boolean", "description": "Show a parts list (default: true for an assembly)"},
            "parts_list_columns": LIST_COLS}, **SHEET_PROPS, **TITLE_PROPS), [])
def t_create_drawing(host, a):
    s = Session(host, a)
    src = drawing_source(s, a.get("model"), a.get("part"))
    st = next((x for x in s.doc["tabs"] if x["id"] == src["tab"]), None) or studio_by_id(s.doc, src["tab"])
    n = sum(1 for t in s.doc["tabs"] if t["type"] == "drawing") + 1
    d = {"id": uid("T"), "type": "drawing", "name": a.get("name") or "Drawing %d" % n,
         "sheet": {"size": "A3", "orient": "landscape", "angle": "first", "scale": "auto", "decimals": 1},
         "title": {"title": (st or {}).get("name", ""), "tolerance": "ISO 2768-m"}, "views": [], "dims": [], "notes": [], "balloons": [],
         "partsList": {"show": a.get("parts_list", (st or {}).get("type") == "assembly"), "cols": NEW_COLS}}
    _sheet(d, a)
    _title(d, a)
    _list(s, d, a)
    b = {"id": uid("V"), "kind": "base", "source": src, "orientation": a.get("orientation") or "front"}
    d["views"].append(b)
    ang = d["sheet"]["angle"]
    if a.get("projected_views", True):
        d["views"].append({"id": uid("V"), "kind": "projected", "parent": b["id"], "pos": "above" if ang == "third" else "below"})
        d["views"].append({"id": uid("V"), "kind": "projected", "parent": b["id"], "pos": "right"})
    if a.get("isometric", True):
        d["views"].append({"id": uid("V"), "kind": "projected", "parent": b["id"], "pos": "ur" if ang == "third" else "dr"})
    s.doc["tabs"].append(d)
    s.doc["activeTab"] = d["id"]
    out = drawing_summary(s, d)
    s.save()
    return out


@tool("get_drawing", "A drawing's sheet, views (id, kind, scale, box on the sheet), dimensions with their measured values, parts "
      "list and problems. points=true also lists each view's snap points (edge ends, circle centres), circles [x, y, r] and "
      "balloon anchors per parts-list item, in the view's own coordinates: use them for add_drawing_dimension.",
      {"drawing": {"type": "string"}, "points": {"type": "boolean"}}, [])
def t_get_drawing(host, a):
    s = Session(host, a)
    return drawing_summary(s, find_drawing(s, a.get("drawing")), bool(a.get("points")))


@tool("set_drawing_sheet", "Change a drawing's sheet (size, orientation, projection method, scale, decimals), title block fields and parts list.",
      dict({"drawing": {"type": "string"}, "parts_list": {"type": "boolean", "description": "Show or hide the parts list"},
            "parts_list_columns": LIST_COLS}, **SHEET_PROPS, **TITLE_PROPS), [])
def t_set_sheet(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    old = (d.get("sheet") or {}).get("angle")
    _sheet(d, a)
    _title(d, a)
    _list(s, d, a)
    if d["sheet"].get("angle") != old:
        for v in d["views"]:
            v.pop("off", None)
    out = drawing_summary(s, d)
    s.save()
    return out


@tool("add_drawing_view", "Add a view to a drawing. kind base: another model or orientation. projected: from a parent view, at "
      "position right/left/above/below (orthographic) or ur/ul/dr/dl (pictorial corner view). section: a cut along the line "
      "cut_from -> cut_to in the parent's coordinates (get_drawing points=true), hatched; flip looks the other way. detail: the "
      "circle centre/radius of the parent enlarged (enlargement, default 2). Views are placed automatically unless at [x, y] "
      "(sheet mm) is given.",
      {"drawing": {"type": "string"}, "kind": {"type": "string", "enum": ["base", "projected", "section", "detail"]},
       "parent": {"type": "string", "description": "Parent view id (projected, section, detail)"},
       "model": {"type": "string"}, "part": {"type": "string"}, "orientation": {"type": "string", "enum": DRAW_ORIENTS},
       "position": {"type": "string", "enum": DRAW_POS}, "cut_from": {"type": "array", "items": {"type": "number"}},
       "cut_to": {"type": "array", "items": {"type": "number"}}, "flip": {"type": "boolean"},
       "centre": {"type": "array", "items": {"type": "number"}}, "radius": {"type": "number"}, "enlargement": {"type": "number"},
       "scale": {"type": "string", "description": "Own scale, e.g. '1:1' (default: the sheet's / the parent's)"},
       "hidden_lines": {"type": "boolean"}, "at": {"type": "array", "items": {"type": "number"}}}, ["kind"])
def t_add_view(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    k = a["kind"]
    v = {"id": uid("V"), "kind": k}
    if k == "base":
        v.update(source=drawing_source(s, a.get("model"), a.get("part")), orientation=a.get("orientation") or "front")
    else:
        par = next((x for x in d["views"] if x["id"] == a.get("parent")), None)
        if par is None:
            raise AgentError("parent must be a view id of this drawing: %s" % ", ".join(x["id"] for x in d["views"]))
        v["parent"] = par["id"]
        if k == "projected":
            v["pos"] = a.get("position") or "right"
            if v["pos"] not in DRAW_POS:
                raise AgentError("position must be one of %s" % ", ".join(DRAW_POS))
        elif k == "section":
            if not a.get("cut_from") or not a.get("cut_to"):
                raise AgentError("A section needs cut_from and cut_to (points in the parent view)")
            v["cut"] = {"a": list(a["cut_from"])[:2], "b": list(a["cut_to"])[:2], "flip": bool(a.get("flip"))}
        elif k == "detail":
            if not a.get("centre") or not a.get("radius"):
                raise AgentError("A detail needs centre and radius (in the parent view)")
            v.update(c=list(a["centre"])[:2], r=float(a["radius"]), k=float(a.get("enlargement") or 2))
    if a.get("scale"):
        v["scale"] = a["scale"]
    if a.get("hidden_lines") is not None:
        v["hidden"] = bool(a["hidden_lines"])
    if a.get("at"):
        v["at"] = list(a["at"])[:2]
    d["views"].append(v)
    if k in ("section", "detail"):
        _keep_look(d, v, s.host.drawing(s.doc, d["id"])["views"])
    out = drawing_summary(s, d)
    bad = next((x for x in out["views"] if x["id"] == v["id"] and x.get("error")), None)
    if bad:
        d["views"].remove(v)
        anchors.drop_unused(d)
        raise AgentError("The view failed: %s" % bad["error"])
    s.save()
    out["added"] = v["id"]
    return out


def _view_meta(s, d, vid, r=None):
    r = r or s.host.drawing(s.doc, d["id"])
    m = next((x for x in r["views"] if x["id"] == vid), None)
    if m is None or m.get("error") or not m.get("at"):
        raise AgentError("View %r not found or failed. Views: %s" % (vid, ", ".join(x["id"] for x in r["views"])))
    return m


def _keep_look(d, x, metas):
    """x (a dimension, balloon, section, detail or note arrow) remembers what the view it lies on looks like now, to find its
    place again when the model changes (anchors.py). So do balloons and the like from before drawings kept this"""
    looks = {m["id"]: m.get("look") for m in metas}
    for y, view in anchors.holders(d):
        if y is not x and ("look" in y or "kind" in y and "parent" not in y):
            continue
        y.pop("look", None)
        if looks.get(view):
            y["look"] = looks[view]["id"]
            d.setdefault("looks", {})[y["look"]] = looks[view]
    anchors.drop_unused(d)


@tool("add_drawing_dimension", "Dimension a drawing view. kind h/v/aligned: between points a and b; diameter/radius: the circle "
      "nearest point a (or give the centre in a); angle: between rays vertex->a and vertex->b; width/height: the overall "
      "size of the view (picks the outermost points). Points are in the view's coordinates and snap to the nearest edge end or "
      "circle centre (within 6 mm on paper). The dimension then follows that point when the model changes; when it can't be found again "
      "for certain, problems in get_drawing says so. at: where the text goes (view coordinates; default beside the view). "
      "text: override, <> stands for the value (e.g. '4x <> THRU'); tolerance e.g. '±0.1'.",
      {"drawing": {"type": "string"}, "view": {"type": "string"},
       "kind": {"type": "string", "enum": ["h", "v", "aligned", "diameter", "radius", "angle", "width", "height"]},
       "a": {"type": "array", "items": {"type": "number"}}, "b": {"type": "array", "items": {"type": "number"}},
       "vertex": {"type": "array", "items": {"type": "number"}}, "at": {"type": "array", "items": {"type": "number"}},
       "text": {"type": "string"}, "tolerance": {"type": "string"}}, ["view", "kind"])
def t_add_dim(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    m = _view_meta(s, d, a["view"])
    k = a["kind"]
    pts = m["snaps"] or []
    x0, y0, x1, y1 = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)) if pts else (0, 0, 0, 0)
    gap = 10.0 / m["scale"]

    def on(name, need=True):
        p = [float(x) for x in list(a[name])[:2]]
        q = min(pts, key=lambda q: math.hypot(p[0] - q[0], p[1] - q[1]), default=None)
        if q is not None and math.hypot(p[0] - q[0], p[1] - q[1]) < max(6.0 / m["scale"], 1e-3):
            return list(q)
        if need:
            raise AgentError("There is no edge end or circle centre near %s %s (get_drawing points=true lists them)" % (name, p))
        return p
    dim = {"id": uid("D"), "view": m["id"]}
    if k in ("width", "height"):
        if not pts:
            raise AgentError("This view has no points to measure")
        if k == "width":
            lo = min(pts, key=lambda p: (p[0], p[1]))
            hi = max(pts, key=lambda p: (p[0], -p[1]))
            dim.update(kind="h", a=lo, b=hi, t=a.get("at") or [(x0 + x1) / 2, y0 - gap])
        else:
            lo = min(pts, key=lambda p: (p[1], -p[0]))
            hi = max(pts, key=lambda p: (p[1], p[0]))
            dim.update(kind="v", a=lo, b=hi, t=a.get("at") or [x1 + gap, (y0 + y1) / 2])
    elif k in ("h", "v", "aligned"):
        if not a.get("a") or not a.get("b"):
            raise AgentError("Give a and b (points in the view; get_drawing points=true)")
        A, B = on("a"), on("b")
        t = a.get("at") or ([(A[0] + B[0]) / 2, y0 - gap] if k == "h" else [x1 + gap, (A[1] + B[1]) / 2] if k == "v" else [(A[0] + B[0]) / 2 + gap / 2, (A[1] + B[1]) / 2 + gap / 2])
        dim.update(kind=k, a=A, b=B, t=list(t))
    elif k in ("diameter", "radius"):
        if not a.get("a"):
            raise AgentError("Give a: a point near the circle (or its centre)")
        p = list(a["a"])[:2]
        circ = min(m["circles"] or [], key=lambda c: min(abs(math.hypot(p[0] - c[0], p[1] - c[1]) - c[2]), math.hypot(p[0] - c[0], p[1] - c[1])), default=None)
        if circ is None:
            raise AgentError("This view has no circles")
        t = a.get("at") or [circ[0] + circ[2] + gap, circ[1] + circ[2] + gap]
        dim.update(kind=k, c=circ[:2], r=circ[2], t=list(t))
    elif k == "angle":
        if not (a.get("a") and a.get("b") and a.get("vertex")):
            raise AgentError("An angle needs vertex, a and b")
        c, A, B = on("vertex", False), on("a"), on("b")
        mid = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2]
        dim.update(kind="angle", c=c, a=A, b=B, t=list(a.get("at") or mid))
    if a.get("text"):
        dim["text"] = a["text"]
    if a.get("tolerance"):
        dim["tol"] = a["tolerance"]
    d.setdefault("dims", []).append(dim)
    _keep_look(d, dim, [m])
    out = drawing_summary(s, d)
    s.save()
    out["added"] = dim["id"]
    out["value"] = next((x["value"] for x in out["dimensions"] if x["id"] == dim["id"]), None)
    return out


@tool("add_drawing_note", "A text note on a drawing (several lines with \\n). at: sheet mm from the top-left (default: lower left). "
      "leader_view + leader_to: an arrow to a point of a view; it stays on that place of the part when the model changes.",
      {"drawing": {"type": "string"}, "text": {"type": "string"}, "at": {"type": "array", "items": {"type": "number"}},
       "size": {"type": "number", "description": "Text height mm (default 3.5)"}, "bold": {"type": "boolean"},
       "leader_view": {"type": "string"}, "leader_to": {"type": "array", "items": {"type": "number"}}}, ["text"])
def t_add_note(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    r = s.host.drawing(s.doc, d["id"])
    n = {"id": uid("N"), "text": a["text"], "at": list(a.get("at") or [r["tb"][0] - 175, r["tb"][1] + 8])[:2]}
    if a.get("size"):
        n["size"] = float(a["size"])
    if a.get("bold"):
        n["bold"] = True
    if a.get("leader_view") and a.get("leader_to"):
        n["leader"] = {"view": _view_meta(s, d, a["leader_view"], r)["id"], "p": [float(x) for x in list(a["leader_to"])[:2]]}
    d.setdefault("notes", []).append(n)
    if n.get("leader"):
        _keep_look(d, n["leader"], r["views"])
    out = drawing_summary(s, d)
    s.save()
    out["added"] = n["id"]
    return out


@tool("add_balloons", "Balloons (item numbers) pointing at each part in a view, matching the parts list (turned on if it was off). "
      "items: only these item numbers (default all).",
      {"drawing": {"type": "string"}, "view": {"type": "string", "description": "Default: the first base view"},
       "items": {"type": "array", "items": {"type": "integer"}}}, [])
def t_add_balloons(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    d["partsList"] = dict(d.get("partsList") or {}, show=True)
    vid = a.get("view") or next((v["id"] for v in d["views"] if v["kind"] == "base"), None)
    r = s.host.drawing(s.doc, d["id"])
    m = _view_meta(s, d, vid, r)
    part = {str(it["item"]): it["group"] for it in r["items"]}
    spots = m.get("anchors") or {}
    if not spots:
        raise AgentError("No parts to point at in this view")
    want = set(a.get("items") or [])
    x0, y0, x1, y1 = m["box"]
    cx, cy = m["c"]
    added = []
    keys = sorted(spots, key=lambda k: int(k))
    placed = []
    # dimension text in this view: keep bubbles off it
    busy = [x["t"] for x in d.get("dims", []) if x.get("view") == vid and x.get("t")]
    busy += [x["t"] for x in d.get("balloons", []) if x.get("view") == vid and x.get("t")]
    for i, k in enumerate(keys):
        if want and int(k) not in want:
            continue
        p = spots[k]
        # bubbles just outside the view, in the direction of the part from the view centre
        dx, dy = p[0] - cx, p[1] - cy
        n = math.hypot(dx, dy)
        if n < 1e-9:
            ang = 2 * math.pi * i / max(1, len(keys))
            dx, dy, n = math.cos(ang), math.sin(ang), 1.0
        ux, uy = dx / n, dy / n
        hw, hh = (x1 - x0) / 2 / m["scale"], (y1 - y0) / 2 / m["scale"]
        reach = min(hw / abs(ux) if abs(ux) > 1e-9 else 1e18, hh / abs(uy) if abs(uy) > 1e-9 else 1e18)
        R = reach + 12.0 / m["scale"]
        t = [cx + ux * R, cy + uy * R]
        # keep bubbles apart
        # slide along the view's edge until clear of the bubbles already placed
        tx, ty = (1.0, 0.0) if abs(uy) >= abs(ux) else (0.0, 1.0)
        for step in range(1, 30):
            if all(math.hypot(t[0] - q[0], t[1] - q[1]) * m["scale"] >= 11 for q in placed) and \
               all(math.hypot(t[0] - q[0], t[1] - q[1]) * m["scale"] >= 14 for q in busy):
                break
            k2 = (step + 1) // 2 * (1 if step % 2 else -1)
            t = [cx + ux * R + tx * k2 * 11 / m["scale"], cy + uy * R + ty * k2 * 11 / m["scale"]]
        placed.append(t)
        b = {"id": uid("B"), "view": vid, "p": p, "t": t, "part": part[str(k)]}
        d.setdefault("balloons", []).append(b)
        _keep_look(d, b, r["views"])
        added.append(b["id"])
    out = drawing_summary(s, d)
    s.save()
    out["added"] = added
    return out


@tool("delete_drawing_item", "Remove a view (with the views made from it and their dimensions), a dimension, note or balloon by id.",
      {"drawing": {"type": "string"}, "id": {"type": "string"}}, ["id"])
def t_del_drawing_item(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    i = a["id"]
    if any(v["id"] == i for v in d["views"]):
        gone = {i}
        grew = True
        while grew:
            grew = False
            for v in d["views"]:
                if v.get("parent") in gone and v["id"] not in gone:
                    gone.add(v["id"])
                    grew = True
        d["views"] = [v for v in d["views"] if v["id"] not in gone]
        d["dims"] = [x for x in d.get("dims", []) if x["view"] not in gone]
        d["balloons"] = [x for x in d.get("balloons", []) if x["view"] not in gone]
    else:
        n0 = sum(len(d.get(k, [])) for k in ("dims", "notes", "balloons"))
        for k in ("dims", "notes", "balloons"):
            d[k] = [x for x in d.get(k, []) if x["id"] != i]
        if sum(len(d.get(k, [])) for k in ("dims", "notes", "balloons")) == n0:
            raise AgentError("Nothing with id %r in this drawing" % i)
    anchors.drop_unused(d)
    out = drawing_summary(s, d)
    s.save()
    return out


@tool("move_drawing_item", "Move a view (at: sheet mm, its centre), a note (sheet mm), or a dimension's text / balloon (view coordinates). "
      "confirm: true keeps a dimension, balloon, note arrow, section line or detail circle that lost its place (get_drawing problems) where it is drawn now; check it first.",
      {"drawing": {"type": "string"}, "id": {"type": "string"}, "at": {"type": "array", "items": {"type": "number"}}, "confirm": {"type": "boolean"}}, ["id"])
def t_move_drawing_item(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    if a.get("confirm"):
        x = next((x for k in ("dims", "balloons", "notes", "views") for x in d.get(k, []) if x["id"] == a["id"]), None)
        if x is None:
            raise AgentError("Nothing with id %r in this drawing" % a["id"])
        r = s.host.drawing(s.doc, d["id"])
        now = next((e["now"] for e in r["errors"] if e.get("on", "")[2:] == x["id"] and e.get("now")), None)
        if now:
            x = x.get("leader") or x
            x.update(now)
            _keep_look(d, x, r["views"])
    elif not a.get("at"):
        raise AgentError("Give at, or confirm for something that lost its place")
    if not a.get("at"):
        out = drawing_summary(s, d)
        s.save()
        return out
    at = list(a["at"])[:2]
    v = next((x for x in d["views"] if x["id"] == a["id"]), None)
    if v is not None:
        if v["kind"] == "projected" and v.get("pos") in ("left", "right", "above", "below"):
            pm = _view_meta(s, d, v["parent"])
            v["off"] = at[0] - pm["at"][0] if v["pos"] in ("left", "right") else at[1] - pm["at"][1]
        else:
            v["at"] = at
    else:
        it = next((x for k in ("dims", "balloons", "notes") for x in d.get(k, []) if x["id"] == a["id"]), None)
        if it is None:
            raise AgentError("Nothing with id %r in this drawing" % a["id"])
        if "view" in it:
            it["t"] = at
            r = s.host.drawing(s.doc, d["id"]) if it in d.get("balloons", []) else {}
            tip = (r.get("tips") or {}).get(it["id"])
            if tip and tip != it.get("p"):          # its tip followed the model: from now on it counts from here
                it["p"] = tip
                _keep_look(d, it, r["views"])
        else:
            it["at"] = at
    out = drawing_summary(s, d)
    s.save()
    return out


@tool("export_drawing", "Save a drawing as PDF (default), DXF (AutoCAD R12, mm, layers per line type) or SVG. Returns the file path.",
      {"drawing": {"type": "string"}, "format": {"type": "string", "enum": ["pdf", "dxf", "svg"]}}, [])
def t_export_drawing(host, a):
    s = Session(host, a)
    d = find_drawing(s, a.get("drawing"))
    path = host.export_drawing(s.doc, d["id"], a.get("format") or "pdf")
    return {"path": path, "drawing": d["name"], "format": a.get("format") or "pdf"}
