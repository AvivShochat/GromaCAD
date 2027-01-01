"""An AI agent works the GromaCAD window (engine/agentview.py, ui/js/agentview.js): opens tabs, turns and zooms the camera,
explodes and cuts an assembly, selects, hides, plays motion, presses toolbar buttons, and leaves the user's own dialog
alone; with two windows open the one the user touched last answers. Needs a server (--mock is enough).
Usage: python tests/agent_view_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Agent view smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def raw(tool, args):
    """The page has to go on running while the engine waits for it: the browser's own loop does, in its own process."""
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        return json.load(e)


SHOWS = ("set_view", "select", "play_motion", "run_window_command")      # here the user asked to see it; tests/work_alongside_smoke.py has the rest


def call(tool, **args):
    r = raw(tool, dict({"document": DOC}, **({"show_user": True} if tool in SHOWS else {}), **args))
    if not r.get("ok"):
        raise SystemExit("%s %r failed: %s" % (tool, args, r.get("error")))
    return r["result"]


def refused(tool, **args):
    r = raw(tool, dict({"document": DOC}, **({"show_user": True} if tool in SHOWS else {}), **args))
    return None if r.get("ok") else r.get("error")


def near(a, b, tol=0.01):
    return a is not None and len(a) == len(b) and all(abs(x - y) < tol for x, y in zip(a, b))


# ---------------------------------------------------------------- without a window
raw("create_document", {"name": DOC})
call("create_sketch", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 40, "h": 20}])
call("extrude", sketch="Sketch 1", regions="all", depth=10)
call("create_sketch", plane="Top", entities=[{"type": "rect", "x": 60, "y": 0, "w": 10, "h": 10}])
call("extrude", sketch="Sketch 2", regions="all", depth=30, operation="new")
A, B = [p["name"] for p in call("get_document")["parts"]]
for p in (A, B):
    call("add_instance", assembly="Assembly 1", part=p, part_studio="Part Design 1")
call("create_tab", type="part_studio", name="Copies")
call("derive_parts", part_studio="Copies", parts=[A], from_part_studio="Part Design 1")
check("derived part", [p["name"] for p in call("get_document", part_studio="Copies")["parts"]] != [])
call("edit_tab", tab="Copies", action="move", before="Assembly 1")
tabs = [t["name"] for t in call("get_document")["tabs"]]
check("tab moved", tabs.index("Copies") == tabs.index("Assembly 1") - 1, tabs)
call("create_library_item", empty=True, name="Screw")
call("edit_library_item", item="Screw", name="Long screw", category="Bolts")
check("library item renamed", "Long screw" in json.dumps(call("list_library")))
why = refused("set_view", view="top")
check("no window: says so", "No GromaCAD window is open" in (why or ""), why)

with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])

    def window():
        pg = b.new_context(viewport={"width": 1300, "height": 800}).new_page()
        pg.set_default_timeout(15000)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(URL + "?doc=" + urllib.parse.quote(DOC))
        pg.wait_for_function("() => window.groma?.app?.doc")
        pg.evaluate("(n) => localStorage.setItem('groma.lastDoc', n)", DOC)
        pg.reload()
        pg.wait_for_function("(n) => window.groma?.app?.docName === n", arg=DOC)
        pg.wait_for_timeout(1500)
        return pg

    pg = window()

    # ------------------------------------------------------------ tabs and camera
    v = call("set_view", tab="Part Design 1", view="top")
    check("tab shown", v["tab"]["name"] == "Part Design 1" and pg.evaluate("groma.app.doc.tabs.find((t) => t.id === groma.app.activeTabId).name") == "Part Design 1", v)
    check("top view", v["camera"]["view"] == "top" and near(v["camera"]["direction"], [0, 0, -1]), v["camera"])
    h0 = v["camera"]["height"]
    v = call("set_view", zoom=2)
    check("zoom in twice", abs(v["camera"]["height"] - h0 / 2) < 0.02 * h0, v["camera"])
    v = call("set_view", height=50, center=[10, 5, 0])
    check("exact height and centre", near([v["camera"]["height"], *v["camera"]["center"]], [50, 10, 5, 0]), v["camera"])
    v = call("set_view", direction=[1, 1, -1])
    check("own direction", near(v["camera"]["direction"], [0.577, 0.577, -0.577]) and v["camera"]["view"] is None, v["camera"])
    d0 = call("set_view", view="front")["camera"]["direction"]
    v = call("set_view", turn=[90, 0])
    check("turned by 90 degrees", near(d0, [0, 1, 0]) and abs(v["camera"]["direction"][0]) > 0.999, v["camera"])
    v = call("set_view", zoom_to={"part": B})
    check("zoomed to a part", near(v["camera"]["center"], [65, 5, 15], 6) or near(v["camera"]["center"], [60, 0, 15], 6), v["camera"])
    v = call("set_view", normal_to={"part": A, "face": "top"})
    check("looks straight at a face", near(v["camera"]["direction"], [0, 0, -1]), v["camera"])

    # ------------------------------------------------------------ selection, both ways
    v = call("select", items=[{"part": A, "face": "top"}])
    sel = v["selection"]
    check("face selected", len(sel) == 1 and sel[0]["kind"] == "face" and sel[0]["selector"]["part"] == A, sel)
    check("measured", any("Area" in x and "800" in x.replace(",", "") for x in v.get("measure_panel", [])), v.get("measure_panel"))
    again = call("select", items=[sel[0]["selector"]])["selection"]
    check("its selector finds the same face", again[0]["selector"] == sel[0]["selector"], again)
    v = call("select", items=[{"part": B, "vertex": [200, 200, 200]}], add=True)
    check("corner added", [s["kind"] for s in v["selection"]] == ["face", "vertex"], v["selection"])
    v = call("select", items=[B], zoom=True)
    check("whole part", v["selection"][0]["kind"] == "part", v["selection"])
    check("cleared", call("select", items=[])["selection"] == [] and pg.evaluate("groma.app.selection.length") == 0)
    pg.evaluate("groma.run('view.iso')")
    pg.wait_for_timeout(400)

    # ------------------------------------------------------------ hide and show
    r = call("set_visibility", only=[B], hide=["planes"])
    check("isolated", r["hidden_parts"] == [A] and len(r["hidden_planes"]) == 3, r)
    v = call("get_view")
    check("window followed", v.get("hidden", {}).get("parts") == [A], v)
    why = refused("select", items=[A])
    check("a hidden part can't be selected", "not on screen" in (why or ""), why)
    call("set_visibility", show_all=True, show=["planes"])

    # ------------------------------------------------------------ assembly: exploded view, section, motion
    insts = [i["name"] for i in call("get_assembly", assembly="Assembly 1")["instances"]]
    Z = """() => groma.vp.asm.children.map((g) => { g.updateWorldMatrix(true, false); return g.matrixWorld.elements.slice(12, 15).map((x) => +x.toFixed(2)); })"""
    call("set_view", tab="Assembly 1")
    rest = pg.evaluate(Z)
    v = call("set_view", explode=100)
    check("exploded", v.get("exploded_percent") == 100 and pg.evaluate(Z) != rest and v.get("open_dialog") == "Exploded view", v)
    pg.screenshot(path=os.path.join(OUT, "agent_explode.png"))
    call("set_visibility", show_all=True)
    pg.wait_for_timeout(1300)
    check("stays apart when the document changes", pg.evaluate(Z) != rest)
    v = call("set_view", explode=0)
    check("together again", "exploded_percent" not in v and pg.evaluate(Z) == rest, v)
    v = call("set_view", section={"plane": "Top", "offset": 5}, view="iso")
    check("cut open", v["section"]["offset"] == 5 and pg.evaluate("!!groma.vp.section"), v)
    v = call("set_view", section={"face": {"instance": insts[0], "face": "top"}})
    check("cut along a face", near(v["section"]["normal"], [0, 0, 1]), v["section"])
    pg.screenshot(path=os.path.join(OUT, "agent_section.png"))
    check("section off", "section" not in call("set_view", section="off"))
    why = refused("play_motion")
    check("nothing to play", "Nothing here can move" in (why or ""), why)

    call("add_mate", assembly="Assembly 1", type="revolute", name="Hinge", first={"instance": insts[0], "face": "top"}, second={"instance": insts[1], "face": "bottom"}, min=0, max=90)
    v = call("play_motion", tab="Assembly 1", drivers=[{"mate": "Hinge", "from": 0, "to": 60}], seconds=1)
    check("playing", v["motion"]["playing"] and v["motion"]["moving"][0]["to"] == 60, v)
    p0 = pg.evaluate(Z + "")
    m0 = pg.evaluate("groma.vp.asm.children.map((g) => g.matrix.elements[0])")
    pg.wait_for_timeout(250)
    check("parts move", m0 != pg.evaluate("groma.vp.asm.children.map((g) => g.matrix.elements[0])"), p0)
    v = call("play_motion", action="show", position=0.5)
    check("held halfway", not v["motion"]["playing"] and v["motion"]["moving"][0]["now"] == 30, v)
    v = call("play_motion", action="keep")
    mate = pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'assembly').mates[0].value")
    check("pose kept", "motion" not in v and mate == 30, mate)
    call("run_window_command", command="undo")
    check("undo takes it back", pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'assembly').mates[0].value || 0") != 30)

    # ------------------------------------------------------------ toolbar buttons and dialogs
    c = call("list_window_commands")
    ids = [x["command"] for x in c["commands"]]
    check("commands of the assembly", "asm.revolute" in ids and "tool.extrude" not in ids and "delete" not in ids, ids)
    why = refused("run_window_command", command="tool.extrude")
    check("another tab's button is refused", "No command" in (why or ""), why)
    v = call("run_window_command", command="edit", item={"feature": "Extrude 1"})
    check("a feature's dialog opens", v.get("open_dialog") and v["tab"]["name"] == "Part Design 1", v)
    why = refused("set_view", tab="Assembly 1")
    check("an open dialog is not thrown away", "dialog" in (why or "") and pg.evaluate("!!groma.app.isEditing()"), why)
    check("the camera still moves", call("set_view", view="right")["camera"]["view"] == "right")
    v = call("run_window_command", command="escape")
    check("closed", not v.get("open_dialog"), v)
    v = call("run_window_command", command="edit", item={"feature": "Sketch 1"})
    check("a sketch opens", "sketch_open" in v, v)
    sk = next(f for f in pg.evaluate("groma.app.doc.tabs[0].features") if f["name"] == "Sketch 1")
    v = call("select", items=[{"sketch_curve": sk["sketch"]["curves"][0]["id"]}])
    check("a sketch line selected", v["sketch_open"]["selected"] == ["cv:" + sk["sketch"]["curves"][0]["id"]], v)
    call("run_window_command", command="accept")
    check("versions panel", call("run_window_command", command="panel.versions").get("versions_open") is True)
    call("run_window_command", command="panel.versions")
    check("help", call("run_window_command", command="help").get("help_open") is True)
    call("run_window_command", command="help")

    # ------------------------------------------------------------ tabs of plugins, and a library item in its Library
    if "FreeCAD" not in (refused("create_drawing", name="Sheet") or ""):        # the mock engine has no drawings
        v = call("set_view", tab="Sheet", fit=True)
        h0 = v["result"]["mm_top_to_bottom"]
        v = call("set_view", zoom=2, center=[100, 80])
        check("drawing sheet zoomed", near([v["result"]["mm_top_to_bottom"], *v["result"]["center"]], [h0 / 2, 100, 80], 0.2), v)
        why = refused("set_view", view="top")
        check("no 3D view of a sheet", "can only be zoomed" in (why or ""), why)
    v = call("set_view", tab="Long screw", view="iso")
    check("a library item opens", v["tab"]["name"] == "Long screw" and v["tab"]["type"] != "library", v)
    pg.wait_for_timeout(1300)
    check("and stays the tab calls are about", "tool.extrude" in [x["command"] for x in call("list_window_commands")["commands"]] and call("set_visibility", hide=["Top"])["part_studio"] == "Long screw")
    call("set_view", tab="Part Design 1")

    # ------------------------------------------------------------ two windows: the one touched last answers
    two = window()
    two.mouse.click(700, 420)
    two.wait_for_timeout(1300)
    v = call("get_view")
    me = two.evaluate("groma.app.clientId")
    check("the window touched last", v["window"] == me and len(v["windows"]) == 2, v["windows"])
    one = pg.evaluate("groma.app.clientId")
    v = call("set_view", view="bottom", window=one)
    check("a window by its id", v["window"] == one and pg.evaluate("groma.vp.viewDir().z") > 0.99, v)
    two.close()

    # ------------------------------------------------------------ speed, other documents, renaming
    t0 = time.time()
    for name in ("top", "front", "right", "iso"):
        call("set_view", view=name)
    dt = time.time() - t0
    check("four views in a row are quick", dt < 6, "%.1f s" % dt)
    print("     4 views: %.1f s" % dt)
    other = DOC + " B"
    raw("create_document", {"name": other})
    v = call("set_view", document=other, view="iso")
    check("another document opens", v["document"] == other and pg.evaluate("groma.app.docName") == other, v)
    call("rename_document", document=other, name=other + " renamed")
    pg.wait_for_timeout(1200)
    docs = json.dumps(raw("list_documents", {})["result"])
    check("renamed, in the window too", other + " renamed" in docs and '"%s"' % other not in docs and pg.evaluate("groma.app.docName") == other + " renamed", docs[:300])
    b.close()

check("no page errors", not errors, errors[:3])
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
