"""Parts lists (plugins/partslist) against a running engine, through the agent tools and the window's routes: counting,
standard sizes, materials and masses, typed details, layout, left out parts, whole Part Designs, export, and with the FreeCAD
engine the same numbers in a drawing and its balloons.

Usage: GROMA_URL=http://127.0.0.1:8765/ python tests/partslist_engine.py      (also works with --mock: no volumes, no drawings)
The test document is named "Parts list test <time>"; move it to _to_delete/ afterwards.
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

URL = os.environ.get("GROMA_URL") or "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
DOC = "Parts list test %d-%d" % (time.time(), os.getpid())
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body):
    r = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(r, timeout=180).read()
    except urllib.error.HTTPError as e:
        return e.read()


def tool(tool_, ok=True, **args):
    r = json.loads(post("api/agent/call", {"tool": tool_, "arguments": dict({"document": DOC}, **args)}))
    if ok and not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool_, r))
    return r["result"] if ok else r


def near(a, b, tol=0.002):
    return a is not None and abs(a - b) <= tol * abs(b)


def build():
    tool("create_document", name=DOC)
    tool("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}])
    tool("extrude", sketch="Plate", depth=6)
    for name, r, h in (("Post", 8, 40), ("Knob", 12, 10)):
        tool("create_tab", type="part_studio", name=name)
        tool("create_sketch", part_studio=name, plane="Top", name="S", entities=[{"type": "circle", "cx": 0, "cy": 0, "r": r}])
        tool("extrude", part_studio=name, sketch="S", depth=h)
    # Knob gets a second part, so it can be inserted whole
    tool("create_sketch", part_studio="Knob", plane="Top", name="S2", entities=[{"type": "circle", "cx": 40, "cy": 0, "r": 5}])
    tool("extrude", part_studio="Knob", sketch="S2", depth=10, operation="new")
    tool("add_joint", part_studio="Knob", type="revolute", moving_parts=[1], axis={"part": 0, "face": "top"})
    if REAL:
        tool("create_library_item", standard="socket_screw", name="Cap screw")
        tool("create_library_item", standard="hex_nut", name="Nut")
    tool("add_instance", part_studio="Part Design 1", position=[0, 0, 0])
    for x, y in ((-25, 0), (25, 0)):
        tool("add_instance", part_studio="Post", position=[x, y, 6])
    for i, L in enumerate((10, 10, 10, 20) if REAL else ()):
        tool("add_instance", library_item="Cap screw", parameters={"size": "M3", "length": L}, position=[10 * i - 15, 15, 6])
    if REAL:
        tool("add_instance", library_item="Nut", parameters={"size": "M3"}, position=[0, -15, 6])
        tool("add_instance", part_studio="Knob", whole=True, position=[0, 0, 60])


REAL = json.load(urllib.request.urlopen(URL + "api/status"))["engine"] == "freecad"
ENGINE = REAL
N = 7 if REAL else 2          # the mock engine has no standard parts and no sizes
build()
d = tool("get_parts_list", materials=True)
by = {r["part"]: r for r in d["items"]}
names = [r["part"] for r in d["items"]]
plate = names[0]
check("every different part is one item, numbered in order", [r["item"] for r in d["items"]] == list(range(1, N + 1)), names)
check("equal parts are counted", by["Post"]["qty"] == 2, by["Post"])
if REAL:
    check("screws of one size are one item, another length is another", by["M3×10 socket head cap screw"]["qty"] == 3 and by["M3×20 socket head cap screw"]["qty"] == 1, names)
    s = by["M3×10 socket head cap screw"]
    check("a standard part shows its size, standard and usual material", s["size"] == "M3 × 10 mm" and s["description"] == "ISO 4762" and s["material"] == "Steel S235"
          and "usual" in s["material_note"], s)
    check("sizes of own parts", by[plate]["size"] == "80 × 50 × 6 mm", by[plate])
if REAL:
    check("a whole Part Design lists its parts", sum(n.startswith("Knob / ") for n in names) == 2, names)
check("no material, no mass, and the total says so", "mass_g" not in by[plate] and "no mass yet" in d["total"].get("note", ""), d["total"])
check("known materials are listed", d["materials"]["AL6061"] == "Aluminium 6061-T6" and "BRASS" in d["materials"])

d = tool("set_part_details", items=[{"item": 1, "material": "aluminium 6061-t6", "part_number": "GR-001", "description": "Base plate"},
                                    {"item": "Post", "material": "Delrin", "density": 1.42}])
by = {r["part"]: r for r in d["items"]}
check("typed details", by[plate]["part_number"] == "GR-001" and by[plate]["description"] == "Base plate" and by[plate]["material"] == "Aluminium 6061-T6", by[plate])
if REAL:
    check("mass from volume and density", near(by[plate]["mass_g"], 80 * 50 * 6 * 2.70 / 1000) and near(by["Post"]["mass_each_g"], math.pi * 64 * 40 * 1.42 / 1000)
          and near(by["Post"]["mass_g"], 2 * by["Post"]["mass_each_g"]), (by[plate], by["Post"]))
r = tool("set_part_details", ok=False, item="Post", material="Unobtainium")
check("an unknown material needs a density", not r["ok"] and "density" in r["error"], r)
r = tool("set_part_details", ok=False, item="Nothing", material="PLA")
check("an unknown item is refused with the list", not r["ok"] and "Post" in r["error"], r)
d = tool("set_part_details", item="Post", mass_g=12.5)
check("a weighed mass wins", next(r for r in d["items"] if r["part"] == "Post")["mass_g"] == 25, d)

# an edit of one size of a library item stays with that size, its material is shared
screws = [r for r in d["items"] if "Cap screw" in str(r["instances"]) or "cap screw" in r["part"]]
if REAL:
    d = tool("set_part_details", item=screws[0]["item"], part_number="S-10", material="SS304")
    screws = sorted([r for r in d["items"] if "cap screw" in r["part"].lower()], key=lambda r: -r["qty"])
    check("one size's part number, all sizes' material", [s.get("part_number") for s in screws] == ["S-10", None] and {s["material"] for s in screws} == {"Stainless 304"}, screws)

d = tool("set_parts_list", add_columns=["Supplier"], columns=["item", "qty", "name", "Supplier", "totalMass"], order=["Post"], leave_out=[N if REAL else 1])
check("layout: order, columns, left out", d["items"][0]["part"] == "Post" and d["columns_shown"] == ["Item", "Qty", "Part", "Supplier", "Mass"] and len(d["left_out"]) == 1
      and len(d["items"]) == N - 1, d)
d = tool("set_part_details", item="Post", own_columns={"Supplier": '=HYPERLINK("x") & <b>'})
r = tool("set_parts_list", ok=False, columns=["nonsense"])
check("an unknown column is refused", not r["ok"] and "partNumber" in r["error"], r)

# files
path = tool("export_parts_list", format="xlsx")["path"]
with zipfile.ZipFile(path) as z:
    check("the workbook is whole", z.testzip() is None and "xl/worksheets/sheet1.xml" in z.namelist())
try:
    import openpyxl
    ws = openpyxl.load_workbook(path).active
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    check("the workbook reads back", rows[0] == ["Item", "Qty", "Part", "Supplier", "Mass (g)"] and rows[1] == [1, 2, "Post", '=HYPERLINK("x") & <b>', 25]
          and rows[-1][2] == "Total" and ws["D2"].data_type == "s", rows[:2])
except ImportError:
    print("skip the workbook reads back (no openpyxl)")
text = open(tool("export_parts_list", format="csv")["path"], encoding="utf-8-sig").read()
check("CSV: a typed formula stays text", "'=HYPERLINK" in text and text.startswith("Item,Qty,Part,Supplier,Mass (g)"), text[:200])

if REAL:
    d = tool("set_parts_list", whole_as_one=True, put_back=[x["instances"][0] for x in d["left_out"]])
    k = [r for r in d["items"] if r["part"] == "Knob"]
    check("a whole Part Design as one item", len(k) == 1 and k[0]["qty"] == 1, [r["part"] for r in d["items"]])
    d = tool("set_part_details", item="Knob", material="PLA")
    k = next(r for r in d["items"] if r["part"] == "Knob")
    check("its material goes to all its parts, its mass is their sum", k["material"] == "PLA" and near(k["mass_g"], math.pi * (144 + 25) * 10 * 1.24 / 1000), k)

# the window's route, while only some parts are built
doc = json.load(urllib.request.urlopen(URL + "api/doc?name=" + urllib.parse.quote(DOC)))
asm = next(t for t in doc["tabs"] if t["type"] == "assembly")
r = json.loads(post("api/p/partslist/rows", {"doc": doc, "tab": asm["id"], "parts": {}}))
check("nothing built yet: the list says so and doesn't fail", r["waiting"][0] == 0 and r["waiting"][1] == (6 if REAL else 2) and not r["problems"], (r.get("waiting"), r.get("error")))
r = json.loads(post("api/p/partslist/export", {"doc": doc, "tab": asm["id"], "parts": {}, "format": "pdf"}))
check("an unknown format is a plain message", "xlsx" in r.get("error", ""), r)

if REAL:
    r = tool("create_drawing", model=asm["name"], name="Asm drawing")
    REAL = not any("TechDraw" in x for x in r["problems"])        # Linux and Mac engines up to v0.29 cannot draw
    print("drawings:", "yes" if REAL else "skipped, this engine has no TechDraw")
if REAL:
    r = tool("add_balloons")
    d = tool("get_parts_list")
    check("the drawing lists the same items and numbers", [(p["item"], p["name"], p["qty"], p.get("size")) for p in r["parts_list"]]
          == [(p["item"], p["part"], p["qty"], p.get("size")) for p in d["items"]], (r["parts_list"], d["items"]))
    check("balloons: one for every item", sorted(b["item"] for b in r["balloons"]) == [p["item"] for p in d["items"]], r["balloons"])
    was = {b["id"]: next(p["part"] for p in d["items"] if p["item"] == b["item"]) for b in r["balloons"]}
    d = tool("set_parts_list", order=["Knob"])
    r = tool("get_drawing")
    check("balloons follow their parts when the order changes", all(was[b["id"]] == d["items"][b["item"] - 1]["part"] for b in r["balloons"]), r["balloons"])
    r = tool("set_drawing_sheet", parts_list_columns=["item", "name", "qty", "partNumber", "Supplier", "material", "size", "totalMass", "description"])
    svg = open(tool("export_drawing", format="svg")["path"], encoding="utf-8").read()
    check("the sheet has the chosen columns", all(x in svg for x in ("SUPPLIER", "PART NUMBER", "GR-001", "Base plate")) and not r["problems"], r["problems"])
    tool("export_drawing", format="pdf")
    r = tool("create_drawing", model="Knob", parts_list=True, name="Knob drawing")
    check("a drawing of a Part Design lists its parts", len(r["parts_list"]) == 2 and not r["problems"], r["parts_list"])

if ENGINE:                                # beams from the Frames plugin: profile, length, steel, equal ones are one item
    tool("create_tab", type="part_studio", name="Rack")
    tool("create_sketch", part_studio="Rack", plane="Front", name="Legs", entities=[{"type": "line", "x1": x, "y1": 0, "x2": x, "y2": 600} for x in (0, 800)])
    b = tool("add_frame", part_studio="Rack", path="Legs", kind="shs", size="40x40x3")
    tool("create_tab", type="assembly", name="Rack assembly")
    for i in range(2):
        tool("add_instance", assembly="Rack assembly", part_studio="Rack", part=i, position=[i * 100, 0, 0])
    d = tool("get_parts_list", assembly="Rack assembly")
    row = d["items"][0]
    check("equal beams are one item with profile, length, material and mass", len(d["items"]) == 1 and row["qty"] == 2 and "600" in row["size"] and "40" in row["size"]
          and "teel" in row["material"] and near(row["mass_g"], 2 * 1982, 0.01) and row["part"] == "Square tube 40 x 40 x 3", (row, b["beams"]))
    if REAL:
        r = tool("create_drawing", model="Rack assembly", name="Rack drawing")
        check("a drawing shows the same beams", [(p["qty"], p.get("size")) for p in r["parts_list"]] == [(2, row["size"])], r["parts_list"])

print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
