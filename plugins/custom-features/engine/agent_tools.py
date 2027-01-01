"""Agent tools of the Custom features plugin: an agent that misses a feature writes it in Groma Script. What it makes is
for the user as much as for the agent: a feature with a dialog, in the toolbar, whose build can be looked at step by step."""
import copy
import os

from groma_sdk import AgentError, Session, describe_script, next_name, report_progress, tab_folder, uid

from . import generality

GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guides", "language.md")
NUMBERS = generality.NUMBERS
SELECTIONS = generality.SELECTIONS
VALUES = ("Inputs by key. Numbers in mm / deg, or expressions ('L/2', '2in'). Choices and texts as text. Selections: face(s) {'part':..., 'face': "
          "face selector}; edge(s) {'part':..., 'edges': edge selector}; part(s) a name or list; region(s) {'sketch':..., 'region': region selector}; "
          "plane 'Top' | 'Front' | 'Right' | a plane feature | {'part':..., 'face':...}; axis 'x' | 'y' | 'z' | {'part':..., 'edge':...}.")


def spec_of(code):
    """The one feature a script defines; raises AgentError with the line when the code is wrong"""
    d = describe_script(code)
    if not d["ok"]:
        raise AgentError("The code has an error. " + "; ".join("Line %d: %s" % (e["line"], e["message"]) for e in d["errors"])
                         + ". get_feature_language has the whole language.")
    if len(d["features"]) != 1:
        raise AgentError("Give one feature per script (this one has %d). Use 'define' for helpers." % len(d["features"]))
    return d["features"][0]


def refs_for(s, p, v):
    """The references a selection input stores, from an agent's selector"""
    t, many = p["type"], p["type"].endswith("s") and p["type"] != "axis"
    if v in (None, "", []):
        return [] if many else None
    if t in ("face", "faces"):
        out = [r for x in (v if isinstance(v, list) and v and isinstance(v[0], dict) else [v])
               for r in (s.face_refs(x.get("part"), x.get("face", x.get("faces"))) if isinstance(x, dict) and ("face" in x or "faces" in x) else s.face_refs(None, x))]
    elif t in ("edge", "edges"):
        out = [r for x in (v if isinstance(v, list) and v and isinstance(v[0], dict) else [v])
               for r in (s.edge_refs(x.get("part"), x.get("edges", x.get("edge"))) if isinstance(x, dict) and ("edge" in x or "edges" in x) else s.edge_refs(None, x))]
    elif t in ("part", "parts"):
        out = s.parts_refs(v)
    elif t in ("region", "regions"):
        out = []
        for x in v if isinstance(v, list) else [v]:
            x = x if isinstance(x, dict) else {"sketch": x}
            sk = s.find_feature(x.get("sketch"))
            out += s.region_refs(sk, x.get("region", "largest" if not many else "all"))
    elif t == "plane":
        out = [s.plane_ref(v)[1]]
    else:
        out = [s.direction_ref(v)]
    if not many and len(out) != 1:
        raise AgentError("%s takes one %s, the selector matched %d" % (p["label"], t, len(out)))
    return out if many else out[0]


def fields(s, spec, values):
    """Feature fields (p_<key>) for an agent's values, defaults for the rest"""
    values = dict(values or {})
    by = {p["key"]: p for p in spec["params"]}
    lab = {p["label"].lower(): p["key"] for p in spec["params"]}
    out = {}
    for k, v in values.items():
        key = k if k in by else lab.get(str(k).lower())
        if key is None:
            raise AgentError("%s has no input %r. Inputs: %s" % (spec["label"], k, ", ".join("%s (%s)" % (p["key"], p["type"]) for p in spec["params"]) or "none"))
        p = by[key]
        if p["type"] in SELECTIONS:
            v = refs_for(s, p, v)
        elif p["type"] in NUMBERS:
            if isinstance(v, bool) or not isinstance(v, (int, float, str)):
                raise AgentError("%s needs a number" % p["label"])
            if isinstance(v, str):
                v = v if v.startswith("=") else "=" + v
        elif p["type"] == "choice" and v not in p["options"]:
            raise AgentError("%s: use one of %s" % (p["label"], ", ".join(p["options"])))
        elif p["type"] == "boolean":
            v = bool(v)
        elif p["type"] == "text":
            v = str(v)
        out["p_" + key] = v
    for p in spec["params"]:
        out.setdefault("p_" + p["key"], ([] if p["type"].endswith("s") else None) if p["type"] in SELECTIONS else p.get("default"))
    return out


def instance(s, spec, code, tab, values, name=None):
    return dict({"id": uid("F"), "type": "custom", "name": name or next_name(s.studio, spec["label"]), "def": {"tab": tab, "fn": spec["label"]},
                 "fn": spec["label"], "code": code}, **fields(s, spec, values))


def shape_list(res, fid=None):
    out = []
    for p in res["parts"]:
        if fid is None or p["id"].startswith(fid + "."):
            bb = p.get("bbox") or [0] * 6
            out.append({"id": p["id"], "name": p.get("defaultName"), "volume_mm3": round(p.get("volume") or 0, 3),
                        "bbox_min": [round(x, 3) for x in bb[:3]], "bbox_max": [round(x, 3) for x in bb[3:]]})
    return out


def missing(spec, f):
    return [p for p in spec["params"] if p["type"] in SELECTIONS and not p.get("optional") and not f.get("p_" + p["key"])]


def users(doc, tab_id, fn):
    """(Part Design, feature) of every use of a feature written in this tab"""
    studios = [t for t in doc["tabs"] if t.get("features")] + [i for t in doc["tabs"] if t["type"] == "library" for i in t.get("items") or []]
    return [(st, f) for st in studios for f in st.get("features") or [] if f.get("type") == "custom" and (f.get("def") or {}).get("tab") == tab_id and f.get("fn") == fn]


def script_tabs(doc):
    return [t for t in doc["tabs"] if t["type"] == "customFeatures"]


def make(saved, groma):
    def find(s, label):
        """(spec, code, tab id or None, where it is from)"""
        want = str(label).strip().lower()
        for t in script_tabs(s.doc):
            for f in describe_script(t.get("code") or "")["features"]:
                if f["label"].lower() == want:
                    return f, t["code"], t["id"], "this document"
        e, f = saved.find(want)
        if f:
            return f, e["code"], None, "example" if e["example"] else "saved"
        raise AgentError("No custom feature %r. list_custom_features shows what there is; create_custom_feature makes a new one." % label)

    def t_language(host, a):
        with open(GUIDE, encoding="utf-8") as fh:
            text = fh.read()
        e, _ = saved.find("Airfoil wing")
        return {"language": text, "example": e["code"] if e else None}

    def t_list(host, a):
        s = Session(host, a)
        out = []

        def put(f, where, description=""):
            out.append({"feature": f["label"], "from": where, "description": description,
                        "inputs": [{k: p[k] for k in ("key", "type", "label", "default", "min", "max", "options", "optional", "help") if k in p} for p in f["params"]]})
        for t in script_tabs(s.doc):
            for f in describe_script(t.get("code") or "")["features"]:
                put(f, "this document (tab %s)" % t["name"])
        for e in saved.entries():
            for f in e["features"]:
                put(f, "example that comes with GromaCAD" if e["example"] else "the user's saved features", e["description"])
        return {"features": out}

    def t_get(host, a):
        s = Session(host, a)
        f = next((x for x in s.studio["features"] if x.get("type") == "custom" and a["feature"] in (x["id"], x.get("name"))), None)
        if f is None:
            spec, code, _, where = find(s, a["feature"])
            return {"feature": spec["label"], "from": where, "inputs": spec["params"], "code": code}
        spec = next((x for x in describe_script(f.get("code") or "")["features"] if x["label"] == f.get("fn")), None)
        i = s.studio["features"].index(f)
        feats = s.studio["features"][:i + 1]

        def at(n):
            return host.regen(feats[:i] + [dict(f, showStep=n)], None)
        full = host.regen(feats, None)
        out = {"feature": f["name"], "made_by": f.get("fn"), "inputs": spec and spec["params"],
               "values": {k[2:]: v for k, v in f.items() if k.startswith("p_")}, "code": f.get("code")}
        if f["id"] in full.get("errors", {}):
            out["error"] = full["errors"][f["id"]]
        names = (full.get("logs", {}).get(f["id"]) or {}).get("steps") or []
        out["printed"] = (full.get("logs", {}).get(f["id"]) or {}).get("log") or []
        out["build_steps"] = []
        for n, name in enumerate(names, start=1):
            e = {"step": n, "name": name}
            if a.get("step") in (n, name):
                shown = shape_list(at(n), f["id"])
                e["shows"], e["shapes_shown"] = shown[:40], len(shown)
            out["build_steps"].append(e)
        return out

    def t_create(host, a):
        code = str(a["code"])
        spec = spec_of(code)
        s = Session(host, a)
        own = [p for p in spec["params"] if p["type"] not in SELECTIONS]
        if not own:
            raise AgentError("%s has no sizes or options, so it can only ever make one shape. Make it general: every size, count and angle a "
                             "person could want to change is an input (an airfoil generator with chord, thickness and camber, not one airfoil)." % spec["label"])
        reason = str(a.get("fixed_data_reason") or "").strip()
        longest, total = generality.fixed_numbers(code)
        if (longest > generality.MAX_LIST or total > generality.MAX_NUMBERS) and not reason:
            raise AgentError("The code carries a long table of fixed numbers (%d in one list, %d in all), which usually means one finished shape. "
                             "Compute the shape from inputs instead. If the numbers really are general data (a standard's table), say so in "
                             "fixed_data_reason: the user sees it with the feature." % (longest, total))
        description = str(a["description"]).strip()
        if reason:
            description += " (Fixed data: %s)" % reason
        # the tab it lives in: the one that already defines it, else a new one
        tab = next((t for t in script_tabs(s.doc) if any(f["label"] == spec["label"] for f in describe_script(t.get("code") or "")["features"])), None)
        if tab and len(describe_script(tab["code"])["features"]) > 1:
            raise AgentError("The tab %s defines %s together with other features. Pick another feature name." % (tab["name"], spec["label"]))
        report = {}
        if groma.mock:
            report["warning"] = "Not tested: this is the mock engine, without geometry"
        else:
            f = instance(s, spec, code, None, a.get("test_values"), "Test")
            need = missing(spec, f)
            if need:
                raise AgentError("To test it, give test_values for %s, on a model in this Part Design. %s" % (", ".join("%s (%s)" % (p["key"], p["type"]) for p in need), VALUES))
            feats, rb = s.studio["features"], s.studio.get("rollback")
            before = feats[:rb] if rb is not None else feats

            def build(vals):
                g = dict(f, **{"p_" + k: v for k, v in vals.items()})
                res = host.regen(before + [g], None)
                return res, res.get("errors", {}).get(f["id"])
            vals = {p["key"]: f["p_" + p["key"]] for p in own}
            if any(isinstance(v, str) and v.startswith("=") for k, v in vals.items() if k in {p["key"] for p in own if p["type"] in NUMBERS}):
                raise AgentError("Use plain numbers in test_values")
            res, err = build(vals)
            log = res.get("logs", {}).get(f["id"]) or {}
            if err:
                raise AgentError("The feature does not build: %s%s" % (err, ". It printed: " + " | ".join(log["log"][:20]) if log.get("log") else ""))
            if generality.signature(res) == generality.signature(host.regen(before, None)):
                raise AgentError("The feature builds but changes nothing in the model. Call new_part, add, subtract or intersect.")
            if not log.get("steps"):
                raise AgentError("The build has no step(...) lines. People have to be able to follow how the shape is made: after each stage call "
                                 "step(\"Name\", what was made), e.g. step(\"Root section\", outline), then step(\"Wing\", wing).")
            ex = generality.examine(build, spec["params"], vals, report_progress)
            if ex["dead"]:
                raise AgentError("These inputs change nothing in the model: %s. Use them in the build or leave them out. If they do matter on "
                                 "another model (a depth that goes right through this one), give test_values that show it." % ", ".join(ex["dead"]))
            if not ex["changed"]:
                raise AgentError("The feature only builds with its default values: %s" % ("; ".join(ex["failed"].values()) or "no input could be tried"))
            report = {"build_steps": log["steps"], "inputs_checked": ex["changed"], "test_result": shape_list(res, f["id"])}
            if ex["failed"]:
                report["values_that_fail"] = ex["failed"]
            if ex["untested"]:
                report["inputs_not_checked"] = ex["untested"]
            if log.get("log"):
                report["printed"] = log["log"]
        keep = a.get("save_for_all_documents", True) is not False
        if keep and not a.get("replace"):          # never write over a feature the user keeps without being told to
            e, _ = saved.find(spec["label"])
            if e and not e["example"] and e["code"] != code and not (tab and tab["code"] == e["code"]):
                raise AgentError("The user already has a saved feature called %s. Use it, pick another name, or pass replace: true to change it." % spec["label"])
        updated = []
        if tab:
            tab["code"] = code
            for st, g in users(s.doc, tab["id"], spec["label"]):
                g["code"] = code
                updated.append((st, g))
        else:
            tab = {"id": uid("T"), "type": "customFeatures", "name": spec["label"], "code": code, "folder": tab_folder(s.doc, "Custom features")["id"]}
            s.doc["tabs"].append(tab)
        s.save()
        broken = []
        for st in {id(x): x for x, _ in updated}.values():
            errs = host.regen(st["features"], st.get("rollback")).get("errors", {})
            broken += [{"part_design": st.get("name"), "feature": g["name"], "error": errs[g["id"]]} for x, g in updated if x is st and g["id"] in errs]
        out = dict({"feature": spec["label"], "document": s.doc_name, "code_tab": tab["name"]}, **report)
        if keep:
            saved.save(code, spec["label"], description, "AI agent", replace=True)
            out["saved_for_all_documents"] = True
        if updated:
            out["updated_features"] = [g["name"] for _, g in updated]
        if broken:
            out["now_failing"] = broken
        out["next"] = "It is in the Part Design toolbar under Custom features. Use it with add_custom_feature."
        return out

    def t_add(host, a):
        s = Session(host, a)
        spec, code, tab, _ = find(s, a["feature"])
        f = instance(s, spec, code, tab, a.get("values"), a.get("name"))
        need = missing(spec, f)
        if need:
            raise AgentError("%s needs %s. %s" % (spec["label"], ", ".join("%s (%s)" % (p["key"], p["type"]) for p in need), VALUES))
        out = s.add_feature(f, keep_on_error=groma.mock)
        out["inputs"] = {p["key"]: copy.copy(f["p_" + p["key"]]) for p in spec["params"] if p["type"] not in SELECTIONS}
        out["note"] = "Change an input later with update_feature, e.g. changes {'p_%s': ...}" % (spec["params"][0]["key"] if spec["params"] else "key")
        return out

    def t_remove(host, a):
        e, _ = saved.find(a["feature"])
        if not e or e["example"]:
            raise AgentError("The user has no saved feature %r" % a["feature"])
        saved.remove(e["id"])
        return {"removed": e["name"], "note": "Documents that use it keep their own copy."}

    feature = {"type": "string", "description": "The feature's name"}
    return [
        ("get_feature_language", "Groma Script: the small, safe language new features are written in, with every function and a full example (an airfoil "
         "generator). Read it before create_custom_feature.", {}, [], t_language),
        ("list_custom_features", "Features beyond the built-in tools that can be used right now, with their inputs: written in this document, saved by the "
         "user for all documents, and examples (airfoil wing, coil spring, bolt circle). Look here before writing a new one.", {}, [], t_list),
        ("get_custom_feature", "The code and inputs of a custom feature; for one used in the Part Design (its name in the feature list) also its values and build "
         "steps. step (number or name): what the model shows at that step.", {"feature": feature, "step": {"description": "Step number or name"}}, ["feature"], t_get),
        ("create_custom_feature", "Add a feature GromaCAD does not have, written in Groma Script (read get_feature_language first). Use it when the built-in tools "
         "can't make something well, and make a general tool that the user will use again too: asked for a wing, write an airfoil generator with chord, "
         "thickness and camber as inputs, not one airfoil. The user gets it in the toolbar with a dialog, can read the code in a tab, and can look at the "
         "build one step at a time. It is checked before it is added: it must build, every input must change the model, and the build must have "
         "step(\"Name\", what was made) lines. The same feature name again updates the feature and every use of it in this document. It does not put "
         "anything in the model: call add_custom_feature after it.",
         {"code": {"type": "string", "description": "Groma Script with one feature"},
          "description": {"type": "string", "description": "One or two sentences for the user: what it makes and when to use it"},
          "test_values": {"type": "object", "description": "Inputs to test with, needed for selections. " + VALUES},
          "save_for_all_documents": {"type": "boolean", "description": "Default true: in the toolbar of every document. false: this document only"},
          "replace": {"type": "boolean", "description": "Write over the user's saved feature with this name"},
          "fixed_data_reason": {"type": "string", "description": "Only for code with a long table of numbers: why it is general data"}},
         ["code", "description"], t_create),
        ("add_custom_feature", "Use a custom feature in the Part Design, like picking it in the toolbar. list_custom_features shows the names and inputs.",
         {"feature": feature, "values": {"type": "object", "description": VALUES}, "name": {"type": "string"}}, ["feature"], t_add),
        ("remove_saved_feature", "Take a feature out of the user's saved features (documents that use it keep working).", {"feature": feature}, ["feature"], t_remove),
    ]
