"""The cut list: equal pieces counted together, and how to cut them from stock bars. Plain Python, no FreeCAD.

A beam is what the Frame feature noted on its part (build.py): profile, material, length along its longest side, the
saw's angles, weight. `now` is the part's volume in the finished model: holes made later make it smaller, and a beam
that was joined with something else is no longer a piece of its own."""
from .profiles import DENSITY, KINDS, MATERIALS, g

NAMES = dict(MATERIALS)


def _angle(a):
    return "shaped" if a is None else "square" if a < 0.05 else "%s°" % g(round(a, 1))


def make(beams, stock=None, kerf=None):
    """beams: [{"name", "qty", "now", "material", "beam": {...}}] -> {"rows", "totals", "notes"}. stock: bar length in mm, for every
    profile (None: the usual one); kerf: what a cut takes away (3 mm)."""
    kerf = 3.0 if kerf in (None, "") else max(0.0, float(kerf))
    stock = float(stock) if stock not in (None, "", 0) else None
    rows, notes, joined = [], [], []
    for x in beams:
        b, n = x.get("beam") or {}, int(x.get("qty") or 1)
        if not b.get("length"):
            continue
        typed = x.get("material")              # what the user typed for this part in the parts list wins
        if typed and typed != b.get("material"):
            k = DENSITY.get(typed, 0) / DENSITY[b["material"]] if typed in DENSITY and b.get("material") in DENSITY else 1
            b = dict(b, material=typed, mass=b.get("mass", 0) * k, kgPerM=b.get("kgPerM", 0) * k)
        v0, v = float(b.get("volume") or 0), float(x.get("now") or b.get("volume") or 0)
        if v > v0 * 1.002 + 1:
            joined.append(x.get("name") or b["profile"])
            continue
        worked = v < v0 * 0.9995 - 1
        ends = sorted(b.get("angles") or [0, 0], key=lambda a: -1 if a is None else a)
        r = next((r for r in rows if r["profile"] == b["profile"] and r["material"] == b.get("material") and r["_shape"] == b.get("shape")
                  and abs(r["length"] - b["length"]) < 0.06 and r["ends"] == [_angle(a) for a in ends] and abs(r["_v"] - v) <= 0.001 * max(v, 1)), None)
        if r is None:
            r = {"profile": b["profile"], "standard": b.get("standard") or "", "kind": b.get("kind"), "material": b.get("material"),
                 "materialName": NAMES.get(b.get("material"), b.get("material") or ""), "length": round(b["length"], 1), "ends": [_angle(a) for a in ends],
                 "qty": 0, "mass": round(b.get("mass", 0) * (v / v0 if v0 else 1), 3), "names": [], "bent": bool(b.get("bent")),
                 "worked": worked, "_shape": b.get("shape"), "_v": v, "_stock": b.get("stock")}
            rows.append(r)
        r["qty"] += n
        r["names"].append(x.get("name") or "")
    rows.sort(key=lambda r: (r["profile"], r["material"] or "", -r["length"]))
    totals = []
    for i, r in enumerate(rows):
        r["item"] = i + 1
        k = next((k for k in totals if k["profile"] == r["profile"] and k["material"] == r["material"]), None)
        if k is None:
            k = {"profile": r["profile"], "material": r["material"], "materialName": r["materialName"], "standard": r["standard"], "pieces": 0, "length": 0.0, "mass": 0.0,
                 "stock": stock or r["_stock"] or KINDS.get(r["kind"], KINDS["shs"])[5], "_rows": []}
            totals.append(k)
        k["pieces"] += r["qty"]
        k["length"] += r["qty"] * r["length"]
        k["mass"] += r["qty"] * r["mass"]
        k["_rows"].append(r)
    for k in totals:
        k["bars"], k["tooLong"] = nest([(r["length"], r["item"]) for r in k["_rows"] for _ in range(r["qty"])], k["stock"], kerf)
        n = sum(b["count"] for b in k["bars"])
        k["barCount"] = n
        k["waste"] = round(100.0 * (1 - sum(sum(p[0] for p in b["pieces"]) * b["count"] for b in k["bars"]) / (n * k["stock"])), 1) if n else 0.0
        k["length"], k["mass"] = round(k["length"], 1), round(k["mass"], 3)
        if k["tooLong"]:
            notes.append("%s: %s longer than a %s mm bar. Set a longer bar, or split the beam." % (
                k["profile"], "item %s is" % k["tooLong"][0] if len(k["tooLong"]) == 1 else "items %s are" % ", ".join(map(str, k["tooLong"])), g(k["stock"])))
    if joined:
        notes.append("Left out, because they are joined to another part: %s." % ", ".join(joined[:6] + (["…"] if len(joined) > 6 else [])))
    if any(r["bent"] for r in rows):
        notes.append("The length of a bent beam is measured along its middle.")
    for x in rows + totals:
        for key in [q for q in x if q.startswith("_")]:
            del x[key]
    return {"rows": rows, "totals": totals, "notes": notes, "kerf": kerf, "csv": csv(rows, totals)}


def nest(pieces, stock, kerf):
    """Longest first, each piece into the fullest bar it still fits. -> ([{"count", "pieces": [(length, item)], "left"}], too long)"""
    bars, long_ = [], []
    for length, item in sorted(pieces, key=lambda p: -p[0]):
        if length > stock + 1e-6:
            if item not in long_:
                long_.append(item)
            continue
        best = None
        for b in bars:
            left = b["left"] - kerf - length
            if left > -1e-6 and (best is None or left < best["left"] - kerf - length):
                best = b
        if best is None:
            best = {"pieces": [], "left": stock + kerf}
            bars.append(best)
        best["pieces"].append((length, item))
        best["left"] -= kerf + length
    out = []
    for b in bars:
        same = next((o for o in out if o["pieces"] == b["pieces"]), None)
        if same:
            same["count"] += 1
        else:
            out.append({"count": 1, "pieces": b["pieces"], "left": round(max(0.0, b["left"]), 1)})
    return out, sorted(long_)


def csv(rows, totals):
    def cell(v):
        v = str(v)
        if v.startswith(("=", "+", "-", "@")):                  # a spreadsheet would run it as a formula
            v = "'" + v
        return '"%s"' % v.replace('"', '""') if any(c in v for c in ',"\n') else v
    out = [["Item", "Profile", "Standard", "Material", "Length (mm)", "End 1", "End 2", "Quantity", "Weight each (kg)", "Weight (kg)", "Parts"]]
    for r in rows:
        out.append([r["item"], r["profile"], r["standard"], r["materialName"], g(r["length"]), r["ends"][0].replace("°", " deg"), r["ends"][1].replace("°", " deg"),
                    r["qty"], g(r["mass"]), g(r["mass"] * r["qty"]), "; ".join(n for n in r["names"] if n)])
    out += [[], ["Profile", "Material", "Pieces", "Total length (mm)", "Weight (kg)", "Bar length (mm)", "Bars", "Left over (%)"]]
    for k in totals:
        out.append([k["profile"], k["materialName"], k["pieces"], g(k["length"]), g(k["mass"]), g(k["stock"]), k["barCount"], g(k["waste"])])
    return "\r\n".join(",".join(cell(c) for c in row) for row in out) + "\r\n"
