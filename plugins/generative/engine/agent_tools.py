"""Agent tools of the Generative plugin: create_generative_part, set_generative_part, add_generative_load,
run_generative_part, get_generative_part, export_generative_part. Moved from engine/agent.py unchanged; register() in
__init__.py hands them to the plugin host."""
from groma_sdk import FACES, PART, PARTS, AgentError, Session, describe_load, next_name, uid

TOOLS = []


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append((name, description, props, list(required), fn))
        return fn
    return deco


GEN_ROLES = ("design", "keep", "avoid", "off")
GEN = {"type": "string", "description": "Generative Part tab name or id. Default: the last one."}


def find_gen(s, sel):
    gens = [t for t in s.doc["tabs"] if t["type"] == "generative"]
    if not gens:
        raise AgentError("This document has no Generative Part yet. Call create_generative_part.")
    if sel in (None, "last"):
        return gens[-1]
    for t in gens:
        if sel in (t["id"], t["name"]):
            return t
    raise AgentError("Generative Part %r not found. Generative Parts: %s" % (sel, ", ".join(t["name"] for t in gens)))


def gen_session(host, a, t, s=None):
    """A Session on the Generative Part's own Part Design (its parts), sharing s's document when given."""
    gs = Session(host, dict(a, part_studio=t["studio"]))
    if s is not None:
        gs.doc = s.doc
        gs.studio = next(x for x in s.doc["tabs"] if x["id"] == t["studio"])
    return gs


def gen_parts(gs, t):
    return [{"id": p["id"], "name": gs.part_name(p["id"]), "role": (t.get("roles") or {}).get(p["id"], "design")}
            for p in gs.result()["parts"]]


def gen_req(gs, t):
    st = gs.studio
    feats = st["features"][:st["rollback"]] if st.get("rollback") is not None else st["features"]
    ids = [p["id"] for p in gs.result()["parts"]]
    roles = t.get("roles") or {}
    return {"features": feats, "roles": {i: roles.get(i, "design") for i in ids}, "partNames": {i: gs.part_name(i) for i in ids},
            "loads": [L for L in t.get("loads", []) if not L.get("suppressed")], "material": t.get("material") or "PLA",
            "customMaterial": t.get("customMaterial") or None, "targetMode": t.get("targetMode") or "fill",
            "volumeFraction": t.get("fill") or 30, "targetMass": t.get("targetMass"), "minThickness": t.get("minThickness") or 0,
            "resolution": t.get("resolution") or "medium", "keepHolesOpen": t.get("keepHolesOpen", True) is not False,
            "clearLoadFaces": t.get("clearLoadFaces", t.get("flatLoadFaces", True)) is not False,
            "iterations": t.get("iterations") or None, "level": t.get("level") or 0.5, "doc": gs.doc_name, "tab": t["id"], "sig": None}


def describe_gen(gs, t):
    return {"generative_part": t["name"], "id": t["id"], "parts_tab": gs.studio["name"], "parts": gen_parts(gs, t),
            "material": t.get("material"),
            "target": ({"mass_g": t.get("targetMass")} if t.get("targetMode") == "mass" else {"fill_percent": t.get("fill")}),
            "min_thickness_mm": t.get("minThickness") or "auto", "resolution": t.get("resolution"),
            "keep_holes_open": t.get("keepHolesOpen", True) is not False,
            "clear_load_faces": t.get("clearLoadFaces", t.get("flatLoadFaces", True)) is not False,
            "loads": [describe_load(i, L) for i, L in enumerate(t.get("loads", []))]}


@tool("create_generative_part", "Add a Generative Part tab: Groma grows the lightest stiff shape inside a design space "
      "(topology optimisation) and returns a smooth, printable body. The tab has its own Part Design (parts_tab in the result): "
      "build the design space and the bits to keep there with the usual tools (part_studio = parts_tab), or bring parts in from "
      "another Part Design with from_part_design (+ parts). Then set_generative_part (roles, goal), add_generative_load, run_generative_part.",
      {"name": {"type": "string"}, "from_part_design": {"type": "string", "description": "Link parts from this Part Design (they follow its changes)."},
       "parts": PARTS}, [])
def t_create_gen(host, a):
    s = Session(host, dict(a, part_studio=None))
    n = sum(1 for t in s.doc["tabs"] if t["type"] == "generative") + 1
    name = a.get("name") or "Generative Part %d" % n
    g = {"id": uid("T"), "type": "generative", "name": name, "roles": {}, "loads": [], "material": "PLA", "targetMode": "fill",
         "fill": 30, "targetMass": None, "minThickness": 0, "resolution": "medium", "keepHolesOpen": True, "level": 0.5}
    st = {"id": uid("T"), "type": "partStudio", "name": "%s (parts)" % name, "features": [], "rollback": None,
          "partNames": {}, "partColors": {}, "hidden": {}, "genOf": g["id"]}
    g["studio"] = st["id"]
    if a.get("from_part_design"):
        src = Session(host, {"document": s.doc_name, "part_studio": a["from_part_design"]})
        sel = a.get("parts")
        refs = ([p["id"] for p in src.result()["parts"]] if sel in (None, "all")
                else [r["part"] for r in src.parts_refs(sel if isinstance(sel, list) else [sel])])
        st["features"].append({"id": uid("F"), "type": "derived", "name": "Derived 1", "doc": s.doc_name, "tab": src.studio["id"],
                               "parts": refs, "names": {p: src.part_name(p) for p in refs}})
    s.doc["tabs"] += [g, st]
    s.save()
    return describe_gen(gen_session(host, a, g, s), g)


@tool("set_generative_part", "Set up a Generative Part. roles = {part: 'design' (material may grow there) | 'keep' (stays exactly, e.g. "
      "mounting plates, bolt bosses) | 'avoid' (stays empty, e.g. room for a shaft) | 'off' (ignored)}; parts default to 'design'. "
      "changes: material (PLA, PETG, ... see list_materials), fill_percent (share of the design space, 5-80) or target_mass_g, "
      "min_thickness_mm (0 = automatic), resolution ('coarse' ~1 min, 'medium', 'fine'), keep_holes_open (bool), "
      "clear_load_faces (bool, default true: no material grows over the faces of Keep parts that carry a support or load), "
      "level (surface threshold 0.2-0.8), loads ([] clears the loads).",
      {"generative_part": GEN, "roles": {"type": "object"}, "changes": {"type": "object"}})
def t_set_gen(host, a):
    s = Session(host, dict(a, part_studio=None))
    t = find_gen(s, a.get("generative_part"))
    gs = gen_session(host, a, t, s)
    for k, r in (a.get("roles") or {}).items():
        r = str(r).lower()
        if r not in GEN_ROLES:
            raise AgentError("Role %r: use one of %s" % (r, ", ".join(GEN_ROLES)))
        t.setdefault("roles", {})[gs.find_part(k)["id"]] = r
    for k, v in (a.get("changes") or {}).items():
        if k == "material":
            t["material"] = str(v).upper()
        elif k in ("fill_percent", "fill"):
            t["fill"], t["targetMode"] = max(5.0, min(80.0, float(v))), "fill"
        elif k in ("target_mass_g", "target_mass"):
            t["targetMass"], t["targetMode"] = float(v), "mass"
        elif k in ("min_thickness_mm", "min_thickness"):
            t["minThickness"] = max(0.0, float(v or 0))
        elif k == "resolution":
            if v not in ("coarse", "medium", "fine"):
                raise AgentError("resolution: coarse, medium or fine")
            t["resolution"] = v
        elif k == "keep_holes_open":
            t["keepHolesOpen"] = bool(v)
        elif k in ("clear_load_faces", "flat_load_faces"):
            t["clearLoadFaces"] = bool(v)
        elif k == "level":
            t["level"] = max(0.2, min(0.8, float(v)))
        elif k == "iterations":
            t["iterations"] = int(v) if v else None
        elif k == "loads":
            t["loads"] = list(v or [])
        else:
            raise AgentError("Unknown setting %r" % k)
    s.save()
    return describe_gen(gs, t)


@tool("add_generative_load", "Add a support or load to a Generative Part (faces of its own parts, usually the Keep parts): type fixed "
      "(held in place), force (N, total, shared over the faces), pressure (MPa), gravity (in g), clear (a face of a Keep part that must "
      "stay bare: a flat face stays flat, e.g. where a motor or servo sits; a round one stays round, e.g. a boss or shaft seat). It needs one fixed support and one load at least. "
      "Change or delete loads with set_generative_part changes {'loads': [...]}.",
      {"generative_part": GEN, "type": {"type": "string", "enum": ["fixed", "force", "pressure", "gravity", "clear"]}, "part": PART, "faces": FACES,
       "value": {"type": "number"},
       "direction": {"type": "string", "description": "force: 'normal' (push, default) | '-normal' (pull) | 'x'|'-x'|'y'|'-y'|'z'|'-z'. gravity: default '-z'."},
       "name": {"type": "string"}}, ["type"])
def t_add_genload(host, a):
    s = Session(host, dict(a, part_studio=None))
    t = find_gen(s, a.get("generative_part"))
    gs = gen_session(host, a, t, s)
    typ = "clear" if a["type"] == "flat" else a["type"]
    L = {"id": uid("L"), "type": typ, "name": a.get("name") or "", "faces": [],
         "value": float(a.get("value", 1 if typ == "gravity" else 0)), "direction": a.get("direction") or ("-z" if typ == "gravity" else "normal")}
    if typ != "gravity":
        if a.get("faces") is None:
            raise AgentError("faces is required for %s" % typ)
        L["faces"] = [{k: f[k] for k in ("kind", "part", "c", "n", "planar", "key", "label")} for f in gs.face_refs(a.get("part"), a["faces"])]
        if typ not in ("fixed", "clear") and "value" not in a:
            raise AgentError("value is required (N for force, MPa for pressure)")
    t.setdefault("loads", []).append(L)
    s.save()
    return {"generative_part": t["name"], "loads": [describe_load(i, x) for i, x in enumerate(t["loads"])]}


@tool("run_generative_part", "Generate the shape of a Generative Part and return its summary: mass (g), volume, fill, and the strength check "
      "of the smooth result (lowest safety factor minFos, maxStress MPa, maxDisp mm). Coarse takes about a minute, medium a few, fine longer. "
      "The open Groma window shows it growing. Follow a run started with wait=false with get_generative_part.",
      {"generative_part": GEN, "wait": {"type": "boolean", "description": "Wait for the result (default true)."},
       "check_strength": {"type": "boolean", "description": "Check the result with CalculiX (default true)."}})
def t_run_gen(host, a):
    s = Session(host, dict(a, part_studio=None))
    t = find_gen(s, a.get("generative_part"))
    req = gen_req(gen_session(host, a, t, s), t)
    if not any(r == "design" for r in req["roles"].values()):
        raise AgentError("Mark a part as the design space (set_generative_part roles)")
    if not any(L["type"] == "fixed" for L in req["loads"]):
        raise AgentError("Add a fixed support first (add_generative_load type 'fixed')")
    if not any(L["type"] not in ("fixed", "clear", "flat") for L in req["loads"]):
        raise AgentError("Add a force, pressure or gravity load first")
    if req["targetMode"] == "mass" and not (req["targetMass"] or 0) > 0:
        raise AgentError("Set a target mass (set_generative_part changes target_mass_g)")
    req["verify"] = a.get("check_strength", True) is not False
    out = host.run_generative(s.doc_name, t["id"], req, a.get("wait", True))
    if out.get("state") == "error":
        raise AgentError("Generative Part failed: %s" % out.get("error"))
    out.pop("live", None)     # the summary says it all
    out["generative_part"] = t["name"]
    return out


@tool("get_generative_part", "A Generative Part's setup (parts with roles, goal, loads) and its last run (state, progress, summary). "
      "With several Generative Parts and no name, lists them.", {"generative_part": GEN})
def t_get_gen(host, a):
    s = Session(host, dict(a, part_studio=None))
    gens = [t for t in s.doc["tabs"] if t["type"] == "generative"]
    if a.get("generative_part") is None and len(gens) > 1:
        return {"generative_parts": [t["name"] for t in gens]}
    t = find_gen(s, a.get("generative_part"))
    out = describe_gen(gen_session(host, a, t, s), t)
    last = host.sim_last(s.doc_name, t["id"])
    if last:
        out["last_run"] = {k: last[k] for k in ("state", "stage", "progress", "elapsed", "error") if k in last}
        if last.get("summary"):
            out["last_run"]["summary"] = last["summary"]
    return out


@tool("export_generative_part", "Use the result of a Generative Part: to 'file' (STL or 3MF in the exports folder), 'part_design' (an "
      "imported body in a Part Design, a new one unless part_design is given; insert it into an Assembly from there), or 'slicer' (open "
      "it in an installed slicer; slicer ids as in open_in_slicer).",
      {"generative_part": GEN, "to": {"type": "string", "enum": ["file", "part_design", "slicer"]},
       "format": {"type": "string", "enum": ["stl", "3mf"]}, "part_design": {"type": "string"}, "slicer": {"type": "string"},
       "name": {"type": "string"}}, ["to"])
def t_export_gen(host, a):
    s = Session(host, dict(a, part_studio=None))
    t = find_gen(s, a.get("generative_part"))
    res = (host.sim_last(s.doc_name, t["id"], full=True) or {}).get("result") or {}
    if res.get("kind") != "generative" or not res.get("mesh"):
        raise AgentError("No result yet: run_generative_part first")
    name = a.get("name") or t["name"]
    fmt = a.get("format") or ("3mf" if a["to"] == "slicer" else "stl")
    if a["to"] == "file":
        return {"generative_part": t["name"], "file": host.gen_file(res["mesh"], name, fmt, "file")}
    if a["to"] == "slicer":
        return host.gen_file(res["mesh"], name, fmt, "slicer", a.get("slicer"))
    stored = host.gen_file(res["mesh"], name, "stl", "store")
    if not a.get("part_design"):
        n = sum(1 for x in s.doc["tabs"] if x["type"] == "partStudio" and not x.get("genOf")) + 1
        st = {"id": uid("T"), "type": "partStudio", "name": "Part Design %d" % n, "features": [], "rollback": None,
              "partNames": {}, "partColors": {}, "hidden": {}}
        s.doc["tabs"].insert(s.doc["tabs"].index(t) + 1, st)
        s.save()
    ps = Session(host, {"document": s.doc_name, "part_studio": a.get("part_design") or st["id"]})
    f = {"id": uid("F"), "type": "import", "name": next_name(ps.studio, "Import"), "file": stored["file"], "label": stored["name"],
         "units": "mm", "placement": "file", "position": [0, 0, 0], "rotation": [0, 0, 0], "maxTriangles": 60000, "partName": name,
         "bodies": "one"}
    out = ps.add_feature(f)
    if isinstance(out, dict):
        out["part_design"] = ps.studio["name"]
    return out
