"""The rows of a parts list, from the document and the sizes of its rebuilt parts. Plain data in and out, no FreeCAD.

What people type about a part is kept with the part, so every assembly and drawing that uses it agrees:
  <Part Design or Library item>["partDetails"][<part id>] = {material, density}        for every size of it
  ...["partDetails"][<part id> or "<part id>@size=M3;length=10"] = {partNumber, description, mass (g), <own column>}
How one assembly's list is laid out is kept in the assembly:
  <assembly>["bom"] = {columns: [keys shown], custom: [{key, label}], order: [part refs], skip: [part refs], wholeAsOne}
A part ref is "<studio id>|<part id>" ("|*" for a whole Part Design counted as one item).
"""
import re

from groma_sdk import config_id, config_inputs, config_values, studio_by_id

from . import materials

COLUMNS = [      # key, heading, kind
    ("item", "Item", "int"), ("name", "Part", "text"), ("qty", "Qty", "int"), ("partNumber", "Part number", "text"),
    ("size", "Size", "text"), ("material", "Material", "text"), ("mass", "Mass each", "mass"), ("totalMass", "Mass", "mass"),
    ("description", "Description", "text")]
SHOWN = ["item", "name", "qty", "size", "material", "totalMass", "description"]
TYPED = ("partNumber", "description", "mass")           # kept per size; material and density are shared by all sizes
SHARED = ("material", "density")


def num(x):
    return "%g" % round(float(x), 2)


def is_number(v):
    try:
        float(v)
        return not isinstance(v, bool)
    except (TypeError, ValueError):
        return False


def positive(v):
    return float(v) if is_number(v) and 0 < float(v) < float("inf") else None


class Studio:
    """a Part Design or Library item at one configuration"""

    def __init__(self, doc, sid, parts_of, catalog):
        self.st = studio_by_id(doc, sid)
        self.base = str(sid).partition("@")[0]
        self.parts = parts_of(sid) if self.st is not None else []       # None: not built yet
        self.cfg, self.values, self.inputs = "", {}, []
        if self.st is not None:
            self.inputs = config_inputs(self.st)
            if self.inputs:
                self.values = config_values(self.st, sid)
                self.cfg = config_id(self.values)
            self.id = self.base + ("@" + self.cfg if self.cfg else "")
            feats = self.st.get("features") or []
            std = next((f for f in feats if f.get("type") == "standard"), None)
            self.spec = next((c for c in catalog if std and c["kind"] == std.get("kind")), None)
            self.std = std if self.spec else None

    def shown(self):
        hidden = self.st.get("hidden") or {}
        return [p for p in self.parts or [] if not hidden.get(p["id"])]

    def part(self, pid):
        return next((p for p in self.parts or [] if p["id"] == pid), None)

    def own_key(self, pid):
        return pid + ("@" + self.cfg if self.cfg else "")

    def details(self, pid):
        all_ = self.st.get("partDetails") or {}
        d = {k: v for k, v in (all_.get(pid) or {}).items() if k in SHARED}
        d.update({k: v for k, v in (all_.get(self.own_key(pid)) or {}).items() if k not in SHARED})
        return d

    def config_text(self):
        """'M3 × 10 mm' for a standard part, 'Length 40 mm, Holes yes' for a configured Part Design"""
        out = ""
        for q in self.inputs:
            v = self.values.get(q["key"])
            if isinstance(v, bool):
                v = "yes" if v else "no"
            text = num(v) if q.get("type") == "number" and is_number(v) else str(v)
            if q.get("unit") and is_number(v):
                text += " " + q["unit"]
            if not self.std:
                text = "%s %s" % (q.get("label") or q["key"], text)
            out += ("" if not out else " × " if self.std and q.get("type") == "number" else ", ") + text
        return out


def one(s, pid):
    """what is known about one part: {name, size, material, density, mass, ..., key: parts with the same key are one item}"""
    p = s.part(pid)
    d = s.details(pid)
    info = ((p or {}).get("info") or {}).get("beam") or {}
    out = {"ref": "%s|%s" % (s.id, pid), "typed": d, "built": p is not None}
    given = (s.st.get("partNames") or {}).get(pid)
    if given:
        out["name"] = given
    elif s.std and p:
        out["name"] = p.get("defaultName") or s.st.get("name")
    elif info.get("profile"):
        out["name"] = info["profile"]                        # not "(1)": equal beams are one item
    elif len(s.shown()) <= 1:
        out["name"] = s.st.get("name") or pid
    else:
        out["name"] = "%s / %s" % (s.st.get("name", ""), (p or {}).get("defaultName") or pid)
    box, size = (p or {}).get("bbox"), (p or {}).get("size")
    if s.std:
        out["size"] = s.config_text()
    elif positive(info.get("length")):
        out["size"] = "%s, %s mm" % (info.get("size") or info.get("profile") or "", num(info["length"]))
        out["size"] = out["size"].lstrip(", ")
    elif size:
        out["size"] = " × ".join(num(x) for x in size) + " mm"
    elif box:
        out["size"] = " × ".join(num(box[i + 3] - box[i]) for i in range(3)) + " mm"
    else:
        out["size"] = ""
    # material: the user's, else what a standard part or beam is normally made of
    typed = str(d.get("material") or "").strip()
    usual = (s.spec or {}).get("material") if s.std else info.get("material")
    mid, name, rho = materials.find(typed or usual)
    rho = positive(d.get("density")) or rho
    out.update(material=name, materialId=mid, usual=bool(name and not typed), density=rho)
    vol = positive((p or {}).get("volume"))
    if positive(d.get("mass")):
        out["mass"] = positive(d["mass"])
    elif vol and rho:
        out["mass"] = vol * rho / 1000.0                     # mm3 * g/cm3
    elif not typed and positive(info.get("mass")):
        out["mass"] = positive(info["mass"]) * 1000.0        # kg
    else:
        out["mass"] = None
    out["needs"] = "density" if out["mass"] is None and name and vol and not rho else None
    out["description"] = d.get("description") or (s.spec or {}).get("standard") or info.get("standard") \
        or (s.config_text() if s.cfg and not s.std else "") or ""
    out["partNumber"] = d.get("partNumber") or ""
    # the same screw or beam made twice is one item; anything else is an item of its own
    same = None
    if s.std:
        same = ["standard", s.spec["kind"], s.values or {q["key"]: s.std.get(q["key"]) for q in s.spec["params"]}]
    elif info.get("profile") and positive(info.get("length")):
        same = ["beam", info["profile"], round(float(info["length"]), 1), sorted(round(float(a), 1) for a in info.get("angles") or [])]
    out["key"] = repr(same + [out["name"] if s.std else "", name, sorted(d.items())]) if same else out["ref"]
    out["shared"] = [{"tab": s.base, "key": pid}]
    out["own"] = [{"tab": s.base, "key": s.own_key(pid)}]
    return out


def whole(s):
    """a Part Design inserted whole, counted as one item"""
    parts = [one(s, p["id"]) for p in s.shown()]
    d = (s.st.get("partDetails") or {}).get(s.own_key("*")) or {}
    names = {p["material"] for p in parts}
    masses = [p["mass"] for p in parts]
    ref = s.id + "|*"
    return {"ref": ref, "key": ref, "typed": d, "built": s.parts is not None, "name": s.st.get("name") or s.base, "size": "",
            "material": names.pop() if len(names) == 1 else "Mixed" if names else "", "materialId": None,
            "usual": all(p["usual"] for p in parts), "density": None,
            "mass": positive(d.get("mass")) or (sum(masses) if masses and None not in masses else None),
            "needs": next((p["needs"] for p in parts if p["needs"]), None),
            "description": d.get("description") or (s.config_text() if s.cfg else ""), "partNumber": d.get("partNumber") or "",
            "shared": [t for p in parts for t in p["shared"]], "own": [{"tab": s.base, "key": s.own_key("*")}]}


def build(doc, tab_id, parts_of, catalog=()):
    """parts_of(studio id) -> its rebuilt parts [{id, defaultName, volume, size or bbox, info?}], None while it isn't built.
    -> {name, tab, rows, left_out, columns, all_columns, total, waiting, problems, materials, wholeAsOne}"""
    tab = studio_by_id(doc, tab_id)
    if tab is None:
        tab = next((t for t in doc.get("tabs", []) if t.get("name") == tab_id), None) or {}
    bom = tab.get("bom") or {}
    studios, problems, found = {}, [], []          # found: (what one() says, instance ids)

    def studio(sid):
        if sid not in studios:
            studios[sid] = Studio(doc, sid, parts_of, catalog)
        return studios[sid]
    if tab.get("type") == "assembly":
        for i in tab.get("instances") or []:
            if i.get("suppressed"):
                continue
            s = studio(i["studio"])
            if s.st is None:
                problems.append("%s: its model was deleted" % i.get("name", i["id"]))
            elif i.get("whole"):
                ids = ["%s/%s" % (i["id"], p["id"]) for p in s.shown()]
                if bom.get("wholeAsOne"):
                    found.append((whole(s), ids))
                else:
                    found += [(one(s, p["id"]), [k]) for p, k in zip(s.shown(), ids)]
            else:
                found.append((one(s, i["part"]), [i["id"]]))
                if s.parts is not None and s.part(i["part"]) is None:
                    problems.append("%s could not be built" % i.get("name", i["id"]))
    elif tab.get("features") is not None:
        s = studio(tab["id"])
        found = [(one(s, p["id"]), [p["id"]]) for p in s.shown()]

    rows = {}
    for what, ids in found:
        r = rows.get(what["key"])
        if r is None:
            r = rows[what["key"]] = dict(what, qty=0, instances=[], refs=[])
        elif what["ref"] not in r["refs"]:
            r["shared"] = r["shared"] + what["shared"]
            r["own"] = r["own"] + what["own"]
        if what["ref"] not in r["refs"]:
            r["refs"].append(what["ref"])
        r["qty"] += 1
        r["instances"] += ids
    order = {ref: n for n, ref in enumerate(bom.get("order") or [])}
    out = sorted(rows.values(), key=lambda r: min(order.get(x, len(order)) for x in r["refs"]))      # new ones at the end, as they come
    skip = set(bom.get("skip") or [])
    listed = [r for r in out if not skip.intersection(r["refs"])]
    left = [r for r in out if skip.intersection(r["refs"])]
    custom = [c for c in bom.get("custom") or [] if c.get("key")]
    for n, r in enumerate(listed + left):
        r["item"] = n + 1 if n < len(listed) else None
        r["totalMass"] = r["mass"] * r["qty"] if r["mass"] is not None else None
        for c in custom:
            r[c["key"]] = r["typed"].get(c["key"]) or ""
        for k in ("key", "typed"):
            del r[k]
    cols = [{"key": k, "label": lab, "kind": kind} for k, lab, kind in COLUMNS] + \
           [{"key": c["key"], "label": c.get("label") or c["key"], "kind": "text", "custom": True} for c in custom]
    by = {c["key"]: c for c in cols}
    shown = bom.get("columns") or SHOWN + [c["key"] for c in custom]
    return {"name": tab.get("name") or "", "tab": tab.get("id"), "rows": listed, "left_out": left,
            "columns": [by[k] for k in shown if k in by], "all_columns": cols, "wholeAsOne": bool(bom.get("wholeAsOne")),
            "hasWhole": any(i.get("whole") for i in tab.get("instances") or []),
            "total": {"items": len(listed), "parts": sum(r["qty"] for r in listed),
                      "mass": sum(r["totalMass"] for r in listed if r["totalMass"] is not None),
                      "unknown": sum(r["totalMass"] is None for r in listed)},
            "waiting": [len([s for s in studios.values() if s.parts is not None]), len(studios)],
            "problems": problems, "materials": [{"id": k, "name": n, "density": d} for k, (n, d) in sorted(materials.every().items(), key=lambda x: x[1][0].lower())]}


def mass_text(g):
    if g is None:
        return ""
    if g >= 1000:
        return "%.2f kg" % (g / 1000)
    return "%.1f g" % g if g >= 10 else "%s g" % (("%.2g" % g) if g < 1 else ("%.2f" % g).rstrip("0").rstrip("."))


def cells(row, keys):
    """a row as text, for a drawing"""
    return ["" if row.get(k) is None else mass_text(row[k]) if k in ("mass", "totalMass") else str(row[k]) for k in keys]


def set_details(doc, row, fields):
    """write what was typed about a row's part(s) into the document (the window does the same, ui/partslist.js)"""
    if "material" in fields and "density" not in fields:
        fields = dict(fields, density=None)
    for k, v in fields.items():
        for t in row["shared" if k in SHARED else "own"]:
            d = studio_by_id(doc, t["tab"]).setdefault("partDetails", {}).setdefault(t["key"], {})
            if v in (None, ""):
                d.pop(k, None)
            else:
                d[k] = v


def column_key(label, taken):
    k = "x_" + (re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "col")
    n, out = 2, k
    while out in taken:
        out = "%s_%d" % (k, n)
        n += 1
    return out
