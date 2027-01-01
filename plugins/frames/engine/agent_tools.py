"""Agent tools of the Frames plugin: list_beam_profiles, add_frame, get_cut_list."""
from groma_sdk import PARTS, AgentError, Session, curve_refs, next_name, studio_by_id, uid

from . import cutlist, profiles

TOOLS = []


def tool(name, description, props, required=()):
    def deco(fn):
        TOOLS.append((name, description, props, list(required), fn))
        return fn
    return deco


KINDS = [k for k in profiles.KINDS if k != "sketch"]


@tool("list_beam_profiles", "Standard beam profiles for add_frame: kinds, their sizes, and the fields of a custom size. With kind and size: "
      "outline box and weight per metre.",
      {"kind": {"type": "string", "enum": KINDS}, "size": {"type": "string"}})
def t_profiles(host, a):
    cat = [k for k in profiles.catalog() if k["kind"] != "sketch" and a.get("kind") in (None, k["kind"])]
    if a.get("size"):
        if not a.get("kind"):
            raise AgentError("Give the kind too")
        try:
            pr = profiles.resolve({"kind": a["kind"], "size": a["size"]})
        except profiles.ProfileError as e:
            raise AgentError(str(e))
        x0, y0, x1, y1 = profiles.box(pr["loops"])
        return {"name": pr["name"], "standard": pr["standard"], "width": round(x1 - x0, 3), "height": round(y1 - y0, 3),
                "kg_per_m": round(profiles.area(pr["loops"]) * profiles.DENSITY[profiles.KINDS[a["kind"]][2]] / 1000, 3)}
    return {"profiles": [{"kind": k["kind"], "label": k["label"], "standard": k["standard"], "material": k["material"],
                          "sizes": [s["id"] for s in k["sizes"]], "custom_size_fields": [f[0] for f in k["fields"]]} for k in cat]}


CORNER = {"type": "string", "enum": ["miter", "butt", "buttAlt", "none"],
          "description": "How two beams meet: miter (both cut at half the angle, default), butt (one runs past, the other ends on it), "
                         "buttAlt (the other way round), none (both cut square at the point)"}


@tool("add_frame", "Build a frame from standard beams: every sketch line or edge becomes a beam with the chosen profile, its own part, with the ends "
      "trimmed where beams meet. Draw the lines along the MIDDLE of the beams (or set anchor), sharing end points at corners; a line that ends "
      "on another line ends on that beam's face. Lines and arcs that run smoothly into each other become one bent beam. Use several sketches "
      "for a 3D frame. Sizes: list_beam_profiles. Lengths and bars to buy: get_cut_list. Change it later with update_feature.",
      {"path": {"description": "Sketch names (all their lines), {'sketch': name, 'curves': [ids]}, {'part': name, 'edges': edge selector}, or a list of these."},
       "kind": {"type": "string", "enum": KINDS + ["sketch"], "description": "shs square tube, rhs rectangular tube, chs round tube, angle, channel (UPE, UPN), ibeam (IPE, HEA, HEB), "
                "tslot aluminium slot profile, flat / round / square bar, timber (also lumber such as 2x4), sketch (own profile)"},
       "size": {"type": "string", "description": "e.g. '40x40x3', '42.4x3', 'IPE 100', '40x40 slot 8', '2x4'; 'custom' with dims"},
       "dims": {"type": "object", "description": "Custom size in mm: {b, h, t, d, tw, tf, r} as listed by list_beam_profiles"},
       "profile_sketch": {"type": "string", "description": "kind 'sketch': the sketch whose region is the profile"},
       "profile_region": {"description": "kind 'sketch': 'largest' (default), an index or a point [x, y]"},
       "profile_name": {"type": "string", "description": "kind 'sketch': its name in the cut list"},
       "material": {"type": "string", "enum": [m for m, _ in profiles.MATERIALS], "description": "For the weights; default: the usual one of the profile"},
       "corner": CORNER,
       "three_beams": {"type": "string", "enum": ["level", "upright"], "description": "Where three or more meet: level = the two flattest are joined and the "
                       "others end on them (default), upright = the steepest runs through and the others end on it"},
       "corners": {"type": "array", "items": {"type": "object"}, "description": "Corners that differ: [{'at': [x,y,z], 'type': 'miter' | 'none' | 'run', "
                   "'direction': [x,y,z] of the beam that runs through, pointing away from the corner (type run)}]"},
       "fit": {"type": "string", "enum": ["auto", "flat", "shaped"], "description": "Ends on another beam: flat cut, or shaped to its outside. auto: shaped on round tubes, else flat"},
       "gap": {"type": "number", "description": "Gap left between beams, e.g. for welding (mm)"},
       "anchor": {"type": "string", "enum": [v + h for v in "tmb" for h in "lcr"], "description": "Which point of the profile lies on the line: t/m/b + l/c/r. Default mc, the middle"},
       "angle": {"type": "number", "description": "Turn the profile about the line, deg"}, "mirror": {"type": "boolean"},
       "join_straight": {"type": "boolean", "description": "Lines that carry straight on become one beam (default false)"},
       "trim_to": dict(PARTS, description="Parts made before (other frames, plates) that these beams should end on"),
       "name": {"type": "string"}}, ["path"])
def t_frame(host, a):
    s = Session(host, a)
    path = []
    for it in a["path"] if isinstance(a["path"], list) else [a["path"]]:
        if isinstance(it, dict) and ("edges" in it or "edge" in it):
            path += s.edge_refs(it.get("part"), it.get("edges", it.get("edge")))
        else:
            sk = s.find_feature(it["sketch"] if isinstance(it, dict) else it)
            path += curve_refs(sk, it.get("curves", "all") if isinstance(it, dict) else "all")
    kind = a.get("kind") or ("sketch" if a.get("profile_sketch") else "shs")
    f = {"id": uid("F"), "type": "beamFrame", "name": a.get("name") or next_name(s.studio, "Frame"), "path": path, "kind": kind,
         "size": a.get("size") or ("custom" if a.get("dims") else profiles.KINDS[kind][3]), "material": a.get("material") or profiles.KINDS[kind][2],
         "corner": a.get("corner") or "miter", "many": a.get("three_beams") or "level", "fit": a.get("fit") or "auto", "gap": float(a.get("gap") or 0),
         "anchor": a.get("anchor") or "mc", "angle": float(a.get("angle") or 0), "mirror": bool(a.get("mirror")), "joinStraight": bool(a.get("join_straight")),
         "trimTo": s.parts_refs(a["trim_to"]) if a.get("trim_to") else [], "cornerEdits": []}
    for k, v in (a.get("dims") or {}).items():
        if k not in ("b", "h", "t", "d", "tw", "tf", "r"):
            raise AgentError("Unknown dimension %r" % k)
        f[k] = v
    for c in a.get("corners") or []:
        if c.get("type") not in ("miter", "none", "run") or not c.get("at") or (c["type"] == "run" and not c.get("direction")):
            raise AgentError("A corner is {'at': [x,y,z], 'type': 'miter' | 'none' | 'run', 'direction': [x,y,z] with run}")
        f["cornerEdits"].append(dict({"p": [float(x) for x in c["at"]], "type": c["type"]}, **({"d": [float(x) for x in c["direction"]]} if c["type"] == "run" else {})))
    if kind == "sketch":
        if not a.get("profile_sketch"):
            raise AgentError("Give profile_sketch: the sketch with the profile")
        f["profile"] = s.region_refs(s.find_feature(a["profile_sketch"]), a.get("profile_region") or "largest")[0]
        f["profileName"] = a.get("profile_name") or "Own profile"
    out = s.add_feature(f)
    out["beams"] = [{"part": s.part_name(p["id"]), "profile": b["profile"], "length": b["length"], "angles": b["angles"], "mass_kg": b["mass"]}
                    for p in s.result()["parts"] for b in [(p.get("info") or {}).get("beam")] if b and p["id"].startswith(f["id"] + ".")]
    note = (s.result().get("notes") or {}).get(f["id"])
    if note:
        out["note"] = note
    return out


@tool("get_cut_list", "The cut list of the beams in a Part Design or an assembly: equal pieces counted together with length, end angles and weight, the total "
      "per profile, and how to cut them from stock bars (bars to buy, leftover). Includes the list as CSV text.",
      {"assembly": {"type": "string", "description": "An assembly's name, to count every copy in it (instead of the Part Design)"},
       "stock_length": {"type": "number", "description": "Bar length you buy, mm (default 6000, timber 4800)"},
       "saw_cut": {"type": "number", "description": "What a saw cut takes away, mm (default 3)"}})
def t_cut_list(host, a):
    s = Session(host, a)
    beams = []
    if a.get("assembly"):
        asm = next((t for t in s.doc["tabs"] if t["type"] == "assembly" and a["assembly"] in (t["id"], t["name"])), None)
        if asm is None:
            raise AgentError("Assembly %r not found" % a["assembly"])
        built = {}
        for i in asm.get("instances") or []:
            if i.get("suppressed"):
                continue
            st = studio_by_id(s.doc, i["studio"])
            if st is None:
                continue
            if i["studio"] not in built:
                built[i["studio"]] = host.regen(st["features"], st.get("rollback")).get("parts", [])
            hidden = st.get("hidden") or {}
            for p in built[i["studio"]]:
                if p["id"] == i.get("part") if not i.get("whole") else not hidden.get(p["id"]):
                    add(beams, st, p)
    else:
        for p in s.result()["parts"]:
            add(beams, s.studio, p)
    if not beams:
        raise AgentError("There are no beams here: make some with add_frame")
    return cutlist.make(beams, a.get("stock_length"), a.get("saw_cut"))


def add(beams, st, p):
    b = (p.get("info") or {}).get("beam")
    if b:
        beams.append({"name": (st.get("partNames") or {}).get(p["id"]) or p.get("defaultName"), "qty": 1, "now": p.get("volume"), "beam": b,
                      "material": ((st.get("partDetails") or {}).get(p["id"]) or {}).get("material")})
