"""Agent tools of the Parts lists plugin: get_parts_list, set_parts_list, set_part_details, export_parts_list."""
import os

from groma_sdk import AgentError, Session, find_asm, studio_parts, studio_by_id

from . import materials, rows, sheet

ASM = {"type": "string", "description": "Assembly tab name or id. Default: the active one, else the first."}
ITEM = {"description": "Item number, part name, or an instance name from the assembly ('Screw <2>')"}
KEYS = [k for k, _, _ in rows.COLUMNS]


def make(build):
    def load(host, a):
        s = Session(host, a)
        asm = find_asm(s, a.get("assembly"))
        return s, asm

    def listed(host, s, asm):
        return build(s.doc, asm["id"], lambda sid: studio_parts(host, studio_by_id(s.doc, sid)))

    def find_row(out, asm, sel):
        every = out["rows"] + out["left_out"]
        for r in every:
            if str(sel) == str(r["item"]) and r["item"] is not None or sel == r["ref"]:
                return r
        hits = [r for r in every if str(sel).casefold() in (r["name"].casefold(), str(r["partNumber"]).casefold())]
        if not hits:
            ids = {i["id"] for i in asm.get("instances") or [] if sel in (i["id"], i.get("name"))}
            hits = [r for r in every if any(x.split("/")[0] in ids for x in r["instances"])]
        if len(hits) == 1:
            return hits[0]
        raise AgentError("%r matches %s in the parts list. Items: %s" % (sel, "%d items" % len(hits) if hits else "nothing",
                         ", ".join("%s. %s" % (r["item"] or "-", r["name"]) for r in every)))

    def answer(out, asm):
        names = {i["id"]: i.get("name") for i in asm.get("instances") or []}

        def row(r):
            d = {"item": r["item"], "part": r["name"], "qty": r["qty"], "size": r["size"], "material": r["material"],
                 "mass_each_g": r["mass"] and round(r["mass"], 3), "mass_g": r["totalMass"] and round(r["totalMass"], 3),
                 "part_number": r["partNumber"], "description": r["description"]}
            d.update({c["label"]: r[c["key"]] for c in out["all_columns"] if c.get("custom")})
            if r["usual"]:
                d["material_note"] = "the usual material of this part, nobody chose it"
            if r["needs"]:
                d["needs"] = "a density (set_part_details density) to work out the mass"
            d["instances"] = list(dict.fromkeys(names.get(x.split("/")[0], x) for x in r["instances"]))[:50]
            return {k: v for k, v in d.items() if v not in (None, "")}
        t = out["total"]
        res = {"assembly": out["name"], "items": [row(r) for r in out["rows"]], "left_out": [row(r) for r in out["left_out"]],
               "total": {"items": t["items"], "parts": t["parts"], "mass_g": round(t["mass"], 3)},
               "columns_shown": [c["label"] for c in out["columns"]], "whole_part_designs_as_one": out["wholeAsOne"]}
        if t["unknown"]:
            res["total"]["note"] = "%d item(s) have no mass yet and are not in the total: give them a material" % t["unknown"]
        if out["problems"]:
            res["problems"] = out["problems"]
        return res

    def get(host, a):
        s, asm = load(host, a)
        return dict(answer(listed(host, s, asm), asm), **({"materials": {k: n for k, (n, _) in materials.every().items()}} if a.get("materials") else {}))

    def set_list(host, a):
        s, asm = load(host, a)
        bom = asm.setdefault("bom", {})
        if a.get("whole_as_one") is not None:
            bom["wholeAsOne"] = bool(a["whole_as_one"])
        custom = bom.setdefault("custom", [])
        was = [c["key"] for c in listed(host, s, asm)["columns"]]
        for label in a.get("add_columns") or []:
            label = str(label).strip()
            if label and not any(c["label"].casefold() == label.casefold() for c in custom):
                custom.append({"key": rows.column_key(label, {c["key"] for c in custom}), "label": label})
                was.append(custom[-1]["key"])
        names = {lab.casefold(): k for k, lab, _ in rows.COLUMNS}
        names.update({k.casefold(): k for k in KEYS})
        names.update({c["label"].casefold(): c["key"] for c in custom})

        def key(c):
            if str(c).casefold() not in names:
                raise AgentError("Unknown column %r. Columns: %s" % (c, ", ".join(KEYS + [c["label"] for c in custom])))
            return names[str(c).casefold()]
        if a.get("remove_columns"):
            gone = {key(c) for c in a["remove_columns"]}
            if gone & set(KEYS):
                raise AgentError("Only your own columns can be removed. Use columns to choose which ones show.")
            bom["custom"] = [c for c in custom if c["key"] not in gone]
            was = [k for k in was if k not in gone]
        if a.get("columns"):
            was = list(dict.fromkeys(key(c) for c in a["columns"]))
        if a.get("columns") or a.get("add_columns") or a.get("remove_columns"):
            bom["columns"] = was
        out = listed(host, s, asm)
        # every selector is read against the list as it was before this call
        skip = [find_row(out, asm, x) for x in a.get("leave_out") or []]
        back = [find_row(out, asm, x) for x in a.get("put_back") or []]
        first = [find_row(out, asm, x) for x in a.get("order") or []]
        if skip or back:
            gone = {x for r in skip + back for x in r["refs"]}
            bom["skip"] = [x for x in bom.get("skip") or [] if x not in gone] + [x for r in skip for x in r["refs"]]
        if first:
            rest = [r for r in out["rows"] + out["left_out"] if r["ref"] not in {q["ref"] for q in first}]
            bom["order"] = [x for r in first + rest for x in r["refs"]]
        out = listed(host, s, asm)
        s.save()
        return answer(out, asm)

    def set_details(host, a):
        s, asm = load(host, a)
        out = listed(host, s, asm)
        changes = a.get("items") or [dict(a)]
        todo = []
        own = {c["label"].casefold(): c["key"] for c in out["all_columns"] if c.get("custom")}
        for c in changes:
            if c.get("item") in (None, ""):
                raise AgentError("Say which item: its number or name in the parts list")
            f = {}
            if c.get("material") is not None:
                mid, name, rho = materials.find(c["material"])
                f["material"] = mid or name
                if name and mid is None and not c.get("density"):
                    raise AgentError("Unknown material %r. Give its density (g/cm3) too, or use one of: %s"
                                     % (c["material"], ", ".join(n for n, _ in materials.every().values())))
            for k, to in (("density", "density"), ("mass_g", "mass")):
                if c.get(k) is not None:
                    if c[k] != 0 and rows.positive(c[k]) is None:
                        raise AgentError("%s must be a positive number (0 clears it)" % k)
                    f[to] = float(c[k]) or None
            for k, to in (("part_number", "partNumber"), ("description", "description")):
                if c.get(k) is not None:
                    f[to] = str(c[k])
            for label, v in (c.get("own_columns") or {}).items():
                if str(label).casefold() not in own:
                    raise AgentError("No column %r. Add it first with set_parts_list add_columns" % label)
                f[own[str(label).casefold()]] = str(v)
            if not f:
                raise AgentError("Nothing to change for item %r" % c["item"])
            todo.append((find_row(out, asm, c["item"]), f))
        for r, f in todo:
            rows.set_details(s.doc, r, f)
        out = listed(host, s, asm)
        s.save()
        return answer(out, asm)

    def export(host, a):
        s, asm = load(host, a)
        data, _, name = sheet.write(listed(host, s, asm), a.get("format"))
        return {"path": host.write_export(name, data), "assembly": asm["name"]}

    details = {"item": ITEM, "material": {"type": "string", "description": "e.g. PLA, STEEL, 'Aluminium 6061-T6' (get_parts_list materials=true lists "
                                          "them). Any other name works when density is given. '' clears it"},
               "density": {"type": "number", "description": "g/cm3, for a material not in the list (0 clears it)"},
               "mass_g": {"type": "number", "description": "The weighed mass of one, instead of volume x density (0 clears it)"},
               "part_number": {"type": "string"}, "description": {"type": "string"},
               "own_columns": {"type": "object", "description": "Values for your own columns: {'Supplier': 'Misumi'}"}}
    return [
        ("get_parts_list", "The parts list (bill of materials) of an assembly: every different part with how many there are, size, material, "
         "mass, part number, description and own columns, and the total mass. Suppressed parts are not counted; hidden ones are. Masses are "
         "for solid parts (no infill).", {"assembly": ASM, "materials": {"type": "boolean", "description": "Also list the known materials"}}, [], get),
        ("set_parts_list", "How an assembly's parts list is laid out: which columns show and in what order, the order of the items (their numbers, "
         "also in balloons on drawings), items to leave out, your own columns such as Supplier or Price. Only what is given changes.",
         {"assembly": ASM, "columns": {"type": "array", "items": {"type": "string"}, "description": "Shown columns, left to right: %s, or own ones" % ", ".join(KEYS)},
          "add_columns": {"type": "array", "items": {"type": "string"}, "description": "Headings of new text columns"},
          "remove_columns": {"type": "array", "items": {"type": "string"}},
          "order": {"type": "array", "items": ITEM, "description": "Items to put first, in this order; the rest follow"},
          "leave_out": {"type": "array", "items": ITEM}, "put_back": {"type": "array", "items": ITEM},
          "whole_as_one": {"type": "boolean", "description": "Count a Part Design inserted whole as one item, not each of its parts"}}, [], set_list),
        ("set_part_details", "Set the material, part number, description, weighed mass or own columns of a part in an assembly's parts list. They are "
         "kept with the part, so every assembly and drawing that uses it agrees. For several at once give items: [{item, material, ...}].",
         dict({"assembly": ASM, "items": {"type": "array", "items": {"type": "object", "properties": details}}}, **details), [], set_details),
        ("export_parts_list", "Save an assembly's parts list as an Excel workbook (xlsx, default) or CSV. Returns the file path. For a PDF, put it on "
         "a drawing (create_drawing).", {"assembly": ASM, "format": {"type": "string", "enum": ["xlsx", "csv"]}}, [], export),
    ]
