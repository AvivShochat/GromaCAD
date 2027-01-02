"""Agent tools of the Sheet metal plugin: sheet_metal_base, edge_flange, fold, flat_pattern, export_flat_pattern.
Moved from engine/agent.py unchanged; register() in __init__.py hands them to the plugin host."""
from groma_sdk import EDGES, NUM, PART, PARTS, REGIONS, AgentError, Session, curve_refs, next_name, num, uid

TOOLS = []


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append((name, description, props, list(required), fn))
        return fn
    return deco


FOLD = {"type": "string", "enum": ["bend", "afold", "bfold", "cfold", "vgroove", "round"],
        "description": "bend = sheet metal (radius + K-factor). Foam board folds (the outside paper is the hinge): bfold (strip one "
                       "thickness wide taken out, square corner, the default for foam), afold (one cut through the foam), vgroove "
                       "(two bevel cuts, mitred corner), cfold (strip two thicknesses wide, folds flat to 180 deg), round (score lines, "
                       "uses radius). Leave out to use the sheet's own."}


@tool("sheet_metal_base", "Start a sheet metal or foam board part (a base flange): a closed sketch region becomes a flat sheet; a chain "
      "of sketch lines (curves) becomes a bent profile (lines are one face of the sheet, bends added at the corners) extruded by depth "
      "along the sketch normal. material 'foam' = paper-faced foam board for RC models: thickness 5, sharp folds, fold_style bfold. "
      "Then add edge_flange / fold, cut holes with extrude remove (they unfold), and get the cutting template with export_flat_pattern.",
      {"sketch": {"type": "string"}, "regions": REGIONS, "curves": {"description": "line ids for a bent profile instead of regions ('all' or a list)"},
       "material": {"type": "string", "enum": ["metal", "foam"]}, "thickness": NUM,
       "radius": dict(NUM, description="inside bend radius (metal default = thickness, foam 0)"),
       "k_factor": dict(NUM, description="neutral line position 0..1 from the inside (metal default 0.44)"),
       "fold_style": FOLD, "depth": dict(NUM, description="bent profile only: width along the sketch normal"),
       "reverse": {"type": "boolean", "description": "thickness to the other side"}, "name": {"type": "string"}}, ["sketch"])
def t_sheet_base(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    foam = a.get("material") == "foam"
    refs = curve_refs(sk, a["curves"]) if a.get("curves") is not None else s.region_refs(sk, a.get("regions", "largest"))
    t = num(a.get("thickness") or (5 if foam else 1))
    f = {"id": uid("F"), "type": "sheetBase", "name": a.get("name") or next_name(s.studio, "Base flange"), "regions": refs,
         "material": "foam" if foam else "metal", "foam": foam, "thickness": t,
         "radius": num(a["radius"]) if a.get("radius") is not None else (0.0 if foam else t),
         "kFactor": num(a["k_factor"]) if a.get("k_factor") is not None else (1.0 if foam else 0.44),
         "foldStyle": a.get("fold_style") or ("bfold" if foam else "bend"), "depth": num(a.get("depth") or 30),
         "flip": bool(a.get("reverse"))}
    return s.add_feature(f)


@tool("edge_flange", "Bend a flange up from straight edges of a sheet metal / foam board part. An edge on the sheet's top face bends "
      "up (towards the top), on the bottom face down; reverse flips it. length is to the outside corner (length_type 'tangent': from "
      "the end of the bend). position 'flush' keeps the outside of the flange flush with the old edge (shortens the sheet).",
      {"part": PART, "edges": EDGES, "length": NUM, "angle": dict(NUM, description="deg, default 90"),
       "length_type": {"type": "string", "enum": ["outside", "tangent"]}, "position": {"type": "string", "enum": ["edge", "flush"]},
       "radius": NUM, "k_factor": NUM, "fold_style": FOLD, "reverse": {"type": "boolean"},
       "start_offset": NUM, "end_offset": NUM,
       "relief": {"type": "string", "enum": ["rect", "round", "none"], "description": "bend relief beside a flange shorter than its edge"},
       "relief_width": NUM, "relief_depth": NUM, "name": {"type": "string"}}, ["edges", "length"])
def t_edge_flange(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "sheetFlange", "name": a.get("name") or next_name(s.studio, "Edge flange"),
         "edges": s.edge_refs(a.get("part"), a["edges"]), "length": num(a["length"]), "angle": num(a.get("angle") or 90),
         "lengthType": a.get("length_type") or "outside", "position": a.get("position") or "edge", "flip": bool(a.get("reverse")),
         "startOffset": num(a.get("start_offset") or 0), "endOffset": num(a.get("end_offset") or 0), "relief": a.get("relief") or "rect"}
    for k, key in (("radius", "radius"), ("k_factor", "kFactor"), ("relief_width", "reliefWidth"), ("relief_depth", "reliefDepth")):
        if a.get(k) is not None:
            f[key] = num(a[k])
    if a.get("fold_style"):
        f["foldStyle"] = a["fold_style"]
    return s.add_feature(f)


@tool("fold", "Fold a sheet metal / foam board part along a sketch line drawn on one of its flat faces (the line is the middle of "
      "the fold; the side joined to the rest of the sheet stays put). reverse folds the other way, other_side moves the other half.",
      {"sketch": {"type": "string"}, "line": {"type": "string", "description": "line id in the sketch"}, "angle": NUM,
       "fold_style": FOLD, "radius": NUM, "k_factor": NUM, "reverse": {"type": "boolean"},
       "other_side": {"type": "boolean"}, "name": {"type": "string"}}, ["sketch", "line"])
def t_fold(host, a):
    s = Session(host, a)
    sk = s.find_feature(a["sketch"])
    ref = curve_refs(sk, [a["line"]])[0]
    if ref["kind"] != "skline":
        raise AgentError("The fold line must be a straight line")
    f = {"id": uid("F"), "type": "sheetBend", "name": a.get("name") or next_name(s.studio, "Fold"), "line": ref,
         "angle": num(a.get("angle") or 90), "flip": bool(a.get("reverse")), "otherSide": bool(a.get("other_side"))}
    for k, key in (("radius", "radius"), ("k_factor", "kFactor")):
        if a.get(k) is not None:
            f[key] = num(a[k])
    if a.get("fold_style"):
        f["foldStyle"] = a["fold_style"]
    return s.add_feature(f)


@tool("flat_pattern", "Add a Flat pattern feature: show sheet metal / foam board parts unfolded (all of them unless parts is given). "
      "Sheet features must come before it.", {"parts": PARTS, "name": {"type": "string"}}, [])
def t_flat_pattern(host, a):
    s = Session(host, a)
    f = {"id": uid("F"), "type": "flatPattern", "name": a.get("name") or next_name(s.studio, "Flat pattern"),
         "parts": s.parts_refs(a["parts"]) if a.get("parts") not in (None, "all") else []}
    return s.add_feature(f)


@tool("export_flat_pattern", "The flat pattern (cutting template) of a sheet metal / foam board part. format 'dxf' (layers CUT, BEND, "
      "FOAMCUT, BEVEL, SCORE, FOLD, GROOVE; *_BACK = on the back face) or 'svg' (1:1 in mm with a legend, printable) is written into "
      "the exports folder and the path returned; 'json' returns the drawing (cut outline, fold marks, grooves, flat size, bends).",
      {"part": PART, "format": {"type": "string", "enum": ["dxf", "svg", "json"]}}, ["format"])
def t_export_flat(host, a):
    s = Session(host, a)
    p = s.find_part(a.get("part"))
    fmt = "flat" if a["format"] == "json" else a["format"]
    out = host.export(s.studio["features"], p["id"], fmt, s.part_name(p["id"]))
    if fmt == "flat":
        return dict(out, part=s.part_name(p["id"]))
    return {"path": out, "part": s.part_name(p["id"])}
