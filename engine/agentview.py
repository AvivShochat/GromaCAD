"""AI agent tools for the GromaCAD window: what is on screen, the camera, exploded view, section, hide and show,
selecting, playing motion, and the toolbar commands. agent.py loads this at its end.

The tools look up names and faces here and send the rest to a window (host.window -> engine/windows.py ->
ui/js/agentview.js). Only set_visibility needs no window: what is hidden is saved in the document."""
import agent as A
from agent import AgentError, tool

VIEWS = ["iso", "top", "bottom", "front", "back", "left", "right"]
ITEM = ("{'part': name, 'face'|'edge': selector as in the modelling tools, 'vertex': [x,y,z]} (without face / edge / vertex: the whole "
        "part), {'instance': name, ...same} in an assembly (coordinates of its own Part Design; with 'part' for an instance made of several parts), "
        "{'plane': 'Top' or a plane feature}, {'sketch': name, 'region': 'all' | index | [x,y]}, {'feature': name}, {'mate': name}")
WINDOW = {"type": "string", "description": "Window id from get_view. Default: the one that shows the document, and of several the one the user touched last."}
SHOW_USER = {"type": "boolean", "description": "true only when the user asked to see this: their window then goes to this document and tab. Otherwise it stays "
             "where they work, and what isn't on their screen already opens in a background view of your own."}
TAB = {"type": "string", "description": "Tab name or id"}


def strip(d):
    return {k: v for k, v in d.items() if v is not None}


def doc_of(host, a):
    name = a.get("document") or host.active_document()
    if not name or host.load_document(name) is None:
        raise AgentError("Document %r not found. Call list_documents." % name)
    return name


def any_tab(doc, sel):
    for t in doc["tabs"]:
        if sel in (t["id"], t["name"]):
            return t
    for t in doc["tabs"]:          # a library item: the window opens it in its Library tab
        for i in t.get("items") or []:
            if sel in (i["id"], i["name"]):
                return dict(i, type="partStudio")
    raise AgentError("Tab %r not found. Tabs: %s" % (sel, ", ".join(t["name"] for t in doc["tabs"])))


def shown_tab(host, doc_name, doc, a):
    """the tab a call is about: the one it names, else the one on screen, else the document's last open one"""
    if a.get("tab"):
        return any_tab(doc, a["tab"])
    tid = host.window_tab(doc_name, a.get("window")) or doc.get("activeTab")
    try:
        return any_tab(doc, tid)
    except AgentError:
        return doc["tabs"][0]


def resolve(host, doc_name, tab, spec):
    """one item -> (reference the window finds on screen, the tab it is in)"""
    if isinstance(spec, str):
        spec = {"instance" if tab["type"] == "assembly" else "part": spec}
    if not isinstance(spec, dict):
        raise AgentError("An item is %s" % ITEM)
    args = {"document": doc_name}
    for k in ("sketch_curve", "sketch_point", "sketch_constraint"):        # of the sketch being edited in the window
        if spec.get(k):
            return {"kind": k, "id": spec[k]}, None
    if spec.get("instance") or spec.get("mate"):
        s = A.Session(host, args)
        asm = tab if tab["type"] == "assembly" else A._find_asm(s, None)
        asm = next(t for t in s.doc["tabs"] if t["id"] == asm["id"])
        if spec.get("mate"):
            m = next((m for m in asm.get("mates") or [] if spec["mate"] in (m["id"], m.get("name"))), None)
            if m is None:
                raise AgentError("Mate %r not found" % spec["mate"])
            return {"kind": "mate", "id": m["id"], "label": m.get("name")}, asm
        i = A.find_inst(asm, spec["instance"])
        geo = next((k for k in ("face", "edge", "vertex") if spec.get(k) is not None), None)
        if geo is None and not spec.get("part"):
            return {"kind": "instance", "inst": i["id"], "label": i["name"]}, asm
        st = A.studio_by_id(s.doc, i["studio"])
        if st is None:
            raise AgentError("The Part Design of %s no longer exists" % i["name"])
        ps = A.Session(host, dict(args, part_studio=st["id"]))
        part = i.get("part")
        if i.get("whole"):
            if spec.get("part") is None:
                raise AgentError("%s is a whole Part Design: say which part as well" % i["name"])
            part = ps.find_part(spec["part"])["id"]
        iid = "%s/%s" % (i["id"], part) if i.get("whole") else i["id"]
        return dict(geometry(ps, part, spec, geo, iid), label=i["name"]), asm
    if tab["type"] == "simulation" and not spec.get("part_studio"):
        st = tab.get("studio")
        ps = A.Session(host, dict(args, part_studio=st) if st else args)
    else:
        sel = spec.get("part_studio") or (tab["id"] if tab["type"] == "partStudio" else None)
        ps = A.Session(host, dict(args, part_studio=sel) if sel else args)
        tab = ps.studio
    if spec.get("plane"):
        r = ps.plane_ref(spec["plane"])[1]
        return dict(r, kind="plane") if r["kind"] == "plane" else r, tab
    if spec.get("sketch") or spec.get("feature"):
        f = ps.find_feature(spec.get("sketch") or spec["feature"])
        if spec.get("region") is not None:
            rs = ps.region_refs(f, spec["region"])
            return [dict(r) for r in rs], tab
        return {"kind": "feature", "id": f["id"], "label": f["name"]}, tab
    if spec.get("part") is not None or any(spec.get(k) is not None for k in ("face", "edge", "vertex")):
        geo = next((k for k in ("face", "edge", "vertex") if spec.get(k) is not None), None)
        p = ps.find_part(spec.get("part"))
        return dict(geometry(ps, p["id"], spec, geo, p["id"])), tab
    raise AgentError("An item is %s" % ITEM)


def geometry(ps, part, spec, geo, owner):
    """a part, or faces / edges / a corner of it. owner: the id its drawn pieces carry (an instance, or the part)"""
    if geo is None:
        return {"kind": "part", "part": part, "owner": owner, "label": ps.part_name(part)}
    if geo == "vertex":
        return {"kind": "vertex", "part": part, "owner": owner, "p": [float(v) for v in spec["vertex"]]}
    refs = (ps.face_refs if geo == "face" else ps.edge_refs)(part, spec[geo])
    return {"kind": geo, "part": part, "owner": owner, "keys": ["%s|%s|%s" % (geo[0], owner, r["key"].split("|")[-1]) for r in refs]}


def resolve_all(host, doc_name, tab, items):
    """-> (references, id of the tab to show or None)"""
    out, where = [], None
    for spec in items if isinstance(items, list) else [items]:
        r, t = resolve(host, doc_name, tab, spec)
        out += r if isinstance(r, list) else [r]
        if t is not None and tab["type"] != "simulation":
            if where and where != t["id"]:
                raise AgentError("These items are in different tabs; give items of one tab")
            where = t["id"]
    return out, where


@tool("get_view", "What the user sees in the GromaCAD window: open document and tab, camera, section, exploded view, running motion, what is "
      "hidden, what the user has SELECTED (each with a selector the other tools take, so \"this face\" can be looked up) with the "
      "Measure panel's readings, an open dialog or sketch, and the list of open windows. Use it before acting on 'this', 'here' or 'what I see'.",
      {"window": WINDOW})
def t_get_view(host, a):
    doc = a.get("document")
    if doc and host.window_tab(doc, a.get("window")) is None:
        raise AgentError("%r is not open in a GromaCAD window. set_view with document opens it" % doc)
    return dict(host.window("state", {}, doc, a.get("window")), windows=host.windows())


@tool("set_view", "Set a view and show it: open a document or tab, turn and zoom the camera, pull an assembly apart (exploded view), cut "
      "it open (section view), or choose what a simulation result shows. Nothing in the model changes. Give any combination; what you leave out stays as it is. "
      "What the user has open changes on their screen; another document or tab opens in a background view, or in their window with show_user: true. "
      "screenshot with view 'current' shows you the same picture. Returns the view as get_view does.",
      {"tab": dict(TAB, description="Tab to show: name or id. document: opens that document first."),
       "view": {"type": "string", "enum": VIEWS, "description": "Standard view. Fits the model in the window unless fit is false."},
       "direction": {"type": "array", "items": {"type": "number"}, "description": "Look along [x,y,z], e.g. [1,1,-1] = from the front left, above. 'up' is optional."},
       "up": {"type": "array", "items": {"type": "number"}},
       "normal_to": {"description": "Look straight at a flat face, plane or sketch: {'part','face'}, {'instance','face'}, {'plane'} or {'sketch'}"},
       "turn": {"type": "array", "items": {"type": "number"}, "description": "[right, up] degrees to turn the model from the present view, like dragging it"},
       "zoom": {"type": "number", "description": "2 = twice as close, 0.5 = half"},
       "zoom_to": {"description": "Fill the window with these: an item or a list. An item is a part or instance name, or " + ITEM + ". Or 'selection'."},
       "fit": {"type": "boolean", "description": "Fit everything in the window"},
       "center": {"type": "array", "items": {"type": "number"}, "description": "[x,y,z] to put in the middle of the window (a drawing: [x,y] mm on the sheet)"},
       "height": {"type": "number", "description": "mm of model from the top to the bottom of the window"},
       "explode": {"description": "Assembly: how far apart in percent, 0-150 (60 is usual); 0 or false puts it back together"},
       "section": {"description": "Cut the model open: {'plane': 'Top'|'Front'|'Right'|plane feature, 'offset': mm, 'flip': false}, {'face': an item with a flat face, "
                   "'offset', 'flip'} or {'origin','normal','offset','flip'}. The side the normal points to is cut away. 'off' ends it."},
       "result": {"type": "object", "description": "Simulation tab: what the result shows, as screenshot's sim_view. Generative Part: {'field': 'shape'|'fos'|'stress'}."},
       "window": WINDOW, "show_user": SHOW_USER})
def t_set_view(host, a):
    name = doc_of(host, a)
    doc = host.load_document(name)
    tab = shown_tab(host, name, doc, a)
    out = {k: a.get(k) for k in ("view", "direction", "up", "turn", "zoom", "fit", "center", "height", "explode", "result")}
    if a.get("view") not in (None, *VIEWS):
        raise AgentError("view must be one of %s" % ", ".join(VIEWS))
    for k, n in (("direction", 3), ("up", 3), ("center", 2 if tab["type"] == "drawing" else 3), ("turn", 2)):
        if a.get(k) is not None and (not isinstance(a[k], list) or len(a[k]) != n):
            raise AgentError("%s needs %d numbers" % (k, n))
    for k in ("zoom", "height"):
        if a.get(k) is not None and not float(a[k]) > 0:
            raise AgentError("%s must be more than 0" % k)
    where = tab["id"] if a.get("tab") else None
    if a.get("zoom_to") == "selection":
        out["zoom_to"] = "selection"
    elif a.get("zoom_to") is not None:
        out["zoom_to"], t = resolve_all(host, name, tab, a["zoom_to"])
        where = where or t
    if a.get("normal_to") is not None:
        out["normal_to"], t = resolve_all(host, name, tab, {"plane": a["normal_to"]} if isinstance(a["normal_to"], str) else a["normal_to"])
        where = where or t
    sec = a.get("section")
    if sec in ("off", False):
        out["section"] = "off"
    elif sec is not None:
        if not isinstance(sec, dict):
            raise AgentError("section must be an object like {'plane': 'Front', 'offset': 0} or 'off'")
        sec = dict(sec)
        if sec.get("face") is not None:
            item = sec.pop("face")
            if not isinstance(item, dict):
                item = {k: sec.pop(k) for k in ("part", "instance") if k in sec}
                item["face"] = a["section"]["face"]
            sec["item"], t = resolve_all(host, name, tab, item)
            where = where or t
        out["section"] = sec
    if a.get("explode") is not None:
        k = a["explode"]
        k = 60 if k is True else float(k or 0)
        if not 0 <= k <= 150:
            raise AgentError("explode is 0 to 150 percent")
        out["explode"] = k
    return host.window("view", dict(strip(out), tab=where), name, a.get("window"), bool(a.get("show_user")))


@tool("select", "Select things in the user's window, as if they had clicked them: they are highlighted, and the Measure panel's readings (size, "
      "distance, angle) come back. Use it to point something out. If a dialog is open, the items go into its active field, as clicks would.",
      {"items": {"description": "A list. Each: a part or instance name, or " + ITEM + ". While a sketch is edited in the window also {'sketch_curve': id}, "
                 "{'sketch_point': id} (ids from get_feature). An empty list clears the selection."},
       "add": {"type": "boolean", "description": "Keep what is selected already"}, "tab": TAB,
       "zoom": {"type": "boolean", "description": "Also zoom to them"}, "window": WINDOW, "show_user": SHOW_USER}, ["items"])
def t_select(host, a):
    name = doc_of(host, a)
    tab = shown_tab(host, name, host.load_document(name), a)
    refs, where = resolve_all(host, name, tab, a["items"] or [])
    return host.window("select", {"items": refs, "add": bool(a.get("add")), "zoom": bool(a.get("zoom")),
                                  "tab": tab["id"] if a.get("tab") else where}, name, a.get("window"), bool(a.get("show_user")))


@tool("set_visibility", "Hide or show parts, assembly instances, sketches, planes and curves, as the eye buttons do. Saved with the document, one Ctrl+Z "
      "to undo. 'planes' means Top, Front and Right together. By itself a sketch hides once a feature uses it, and the planes once there is a part; show brings them back.",
      {"tab": dict(TAB, description="Part Design or Assembly. Default: the one on screen."),
       "hide": {"type": "array", "items": {"type": "string"}, "description": "Names or ids"},
       "show": {"type": "array", "items": {"type": "string"}},
       "only": {"type": "array", "items": {"type": "string"}, "description": "Show just these parts or instances and hide the others (isolate)"},
       "show_all": {"type": "boolean", "description": "Show every part or instance"}})
def t_visibility(host, a):
    s = A.Session(host, {"document": doc_of(host, a)})
    sel = a.get("tab") or a.get("part_studio")
    t = A.studio_by_id(s.doc, sel) or any_tab(s.doc, sel) if sel else shown_tab(host, s.doc_name, s.doc, a)
    if t["type"] not in ("partStudio", "assembly"):
        raise AgentError("%s has nothing to hide: name a Part Design or an Assembly" % t["name"])
    names = lambda k: a.get(k) if isinstance(a.get(k), list) else [a[k]] if a.get(k) else []     # noqa: E731
    only, steps = names("only"), [(x, True) for x in names("hide")] + [(x, False) for x in names("show")]
    if not (only or steps or a.get("show_all")):
        raise AgentError("Give hide, show, only or show_all")
    if t["type"] == "assembly":
        if a.get("show_all"):
            steps = [(i["id"], False) for i in t["instances"]] + steps
        if only:
            keep = {A.find_inst(t, x)["id"] for x in only}
            steps = [(i["id"], i["id"] not in keep) for i in t["instances"]] + steps
        for x, off in steps:
            A.find_inst(t, x)["hidden"] = off
        s.save()
        return {"assembly": t["name"], "hidden": [i["name"] for i in t["instances"] if i.get("hidden")],
                "shown": [i["name"] for i in t["instances"] if not i.get("hidden")]}
    s = A.Session(host, {"document": s.doc_name, "part_studio": t["id"]})
    t = s.studio
    hidden, planes = t.setdefault("hidden", {}), t.setdefault("hiddenPlanes", {})
    if a.get("show_all"):
        hidden.clear()
    if only:
        keep = {s.find_part(x)["id"] for x in only}
        for p in s.result()["parts"]:
            hidden[p["id"]] = p["id"] not in keep
    for x, off in steps:
        if x.lower() == "planes":
            planes.update({n: off for n in ("Top", "Front", "Right")})
        elif x.lower() in A.PLANE_ALIASES:
            planes[A.PLANE_ALIASES[x.lower()]] = off
        else:
            f = next((f for f in t["features"] if x in (f["id"], f.get("name"))), None)
            if f is not None and f["type"] in ("sketch", "plane", "helix") + A.SPACE_CURVES:
                f["visible"] = not off
                f.pop("showUsed", None)
                if not off and f["type"] != "plane":
                    f["showUsed"] = True      # also when a feature uses it (ui/js/state.js usedSketches)
            elif f is not None:
                raise AgentError("%s is a %s feature: hide the part it makes (parts: %s)" % (x, f["type"], ", ".join(s.part_name(p["id"]) for p in s.result()["parts"])))
            else:
                hidden[s.find_part(x)["id"]] = off
    s.save()
    return {"part_studio": t["name"], "hidden_parts": [s.part_name(k) for k, v in hidden.items() if v],
            "hidden_planes": [k for k, v in planes.items() if v],
            "hidden_sketches_and_planes": [f["name"] for f in t["features"] if f.get("visible") is False]}


@tool("play_motion", "Play joints and mates in the user's window (the Animate panel): they see the mechanism move. action: play (default), pause, show "
      "(hold it at position), stop (everything goes back), keep (save the pose shown; one Ctrl+Z). Without drivers every limited mate or joint moves. "
      "To change a mate or joint for good use edit_assembly / set_joint_value; to find collisions use check_design with motion.",
      {"action": {"type": "string", "enum": ["play", "pause", "show", "stop", "keep"]}, "tab": dict(TAB, description="Assembly, or a Part Design with joints"),
       "drivers": {"type": "array", "items": {"type": "object"}, "description": "What moves, together: {mate: name, dof (when it has several), from, to} or "
                   "{joint: name, instance: name (in an assembly), from, to}; mm or degrees. from / to default to the limits."},
       "position": {"type": "number", "description": "With show: 0 = from, 1 = to, 0.5 = halfway"},
       "seconds": {"type": "number", "description": "Time from start to end, default 2"},
       "repeat": {"type": "string", "enum": ["bounce", "loop", "once"], "description": "Default bounce (back and forth)"}, "window": WINDOW, "show_user": SHOW_USER})
def t_motion(host, a):
    name = doc_of(host, a)
    doc = host.load_document(name)
    tab = shown_tab(host, name, doc, a)
    act = a.get("action") or "play"
    if act not in ("play", "pause", "show", "stop", "keep"):
        raise AgentError("action must be play, pause, show, stop or keep")
    if tab["type"] not in ("assembly", "partStudio") and not a.get("tab"):
        tab = A._find_asm(A.Session(host, {"document": name}), None)
    drivers = []
    for d in a.get("drivers") or []:
        if d.get("mate") and tab["type"] == "assembly":
            m = next((m for m in tab.get("mates") or [] if d["mate"] in (m["id"], m.get("name"))), None)
            if m is None:
                raise AgentError("Mate %r not found. Mates: %s" % (d["mate"], ", ".join(m.get("name") or m["id"] for m in tab.get("mates") or [])))
            dofs = [x[0] for x in A.mate_dofs(m)]
            if not dofs or d.get("dof") not in (None, *dofs):
                raise AgentError("%s can move by: %s" % (m.get("name"), ", ".join(dofs) or "nothing"))
            keys = [A.dof_key(m, k) for k in ([d["dof"]] if d.get("dof") else dofs[:1])]
        elif d.get("joint"):
            inst = A.find_inst(tab, d["instance"]) if tab["type"] == "assembly" and d.get("instance") else None
            insts = [inst] if inst else [i for i in tab.get("instances") or [] if i.get("whole")]
            pairs = [(i, A.studio_by_id(doc, i["studio"])) for i in insts] if tab["type"] == "assembly" else [(None, tab)]
            keys = [("J|%s|%s" % (i["id"], j["id"]) if i else j["id"]) for i, st in pairs for j in A.live_joints(st or {})
                    if d["joint"] in (j["id"], j.get("name"))]
            if not keys:
                raise AgentError("Joint %r not found in %s" % (d["joint"], tab["name"]))
        else:
            raise AgentError("A driver is {mate: name} (in an assembly) or {joint: name}")
        drivers += [strip({"key": k, "from": d.get("from"), "to": d.get("to")}) for k in keys]
    return host.window("motion", strip({"action": act, "drivers": drivers or None, "position": a.get("position"), "seconds": a.get("seconds"),
                                        "repeat": a.get("repeat"), "tab": tab["id"]}), name, a.get("window"), bool(a.get("show_user")))


NOT_HERE = {"project.saveAs": "save_project_file", "project.open": "open_project_file", "skey": "list_window_commands", "dw.pdf": "export_drawing",
            "dw.dxf": "export_drawing", "dw.svg": "export_drawing"}


@tool("run_window_command", "Press a toolbar button, menu entry or shortcut in the user's window: open a feature's dialog for the user to finish, undo / redo, "
      "the Versions or Help panel, show or hide sketch constraints, or 'accept' / 'escape' an open dialog. list_window_commands has them all. "
      "To model, prefer the modelling tools; they need no window. Deleting, opening and saving files have their own tools.",
      {"command": {"type": "string", "description": "e.g. 'undo', 'tool.extrude', 'asm.insert', 'sk.toggleConstraints', 'panel.versions', or 'edit' with item"},
       "item": {"type": "object", "description": "For 'edit': whose dialog to open: {'feature': name} (a sketch opens for drawing), {'mate': name} or {'load': index} in a Simulation"},
       "tab": TAB, "window": WINDOW, "show_user": SHOW_USER}, ["command"])
def t_command(host, a):
    c = a["command"]
    if c in NOT_HERE:
        raise AgentError("Use %s for that" % NOT_HERE[c])
    if c.split(".")[-1] == "delete":
        raise AgentError("Delete with delete_feature, edit_assembly, edit_tab, edit_simulation_load, edit_joint or delete_drawing_item, which say what goes")
    name = doc_of(host, a)
    tab = shown_tab(host, name, host.load_document(name), a)
    item, where = None, tab["id"] if a.get("tab") else None
    if c == "edit":
        if not a.get("item"):
            raise AgentError("edit needs item, e.g. {'feature': 'Extrude 1'}")
        if a["item"].get("load") is not None:
            sim = tab if tab["type"] == "simulation" else A.find_sim(A.Session(host, {"document": name}), None)
            L = A.find_load(sim, a["item"]["load"])
            item, where = {"kind": "load", "index": sim["loads"].index(L), "type": L["type"]}, sim["id"]
        else:
            item, w = resolve(host, name, tab, a["item"])
            where = where or w["id"]
            if item["kind"] not in ("feature", "mate"):
                raise AgentError("edit opens a feature, a mate or a load")
    return host.window("command", strip({"command": c, "item": item, "tab": where}), name, a.get("window"), bool(a.get("show_user")))


@tool("list_window_commands", "The commands run_window_command can run in the tab on screen, with what they do and their shortcuts.", {"window": WINDOW})
def t_commands(host, a):
    r = host.window("commands", {}, a.get("document"), a.get("window"))
    r["commands"] = [c for c in r["commands"] if c["command"] not in NOT_HERE and c["command"].split(".")[-1] != "delete"]
    return r


@tool("rename_document", "Give a document another name. Derived parts in other documents that come from it lose their source.",
      {"name": {"type": "string", "description": "The new name"}}, ["name"])
def t_rename(host, a):
    old, new = doc_of(host, a), a["name"].strip()
    if new != old:
        host.rename_document(old, new)
    return {"document": new, "was": old}
