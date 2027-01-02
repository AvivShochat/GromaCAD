"""Folders inside folders in the tab bar, and the list of all tabs: python tests/tab_folders_smoke.py [screenshot dir]
(GROMA_URL picks the engine, default http://127.0.0.1:8765/; CHROME the browser)"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "."
os.makedirs(OUT, exist_ok=True)
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def call(tool, fail=False, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    assert bool(r.get("ok")) != fail, (tool, r)
    return r.get("error") if fail else r["result"]


NAME = "Tab folders %d" % int(time.time())
GROUPS = {"Scripts": 6, "Gimbal": 6, "Old": 5, "Archive": 2, "Plane": 9}
call("create_document", name=NAME)
first = call("get_document", document=NAME)["tabs"]
for g, n in GROUPS.items():
    for i in range(n):
        call("create_tab", document=NAME, type="part_studio", name="%s %d" % (g, i + 1), folder=g)
for t in first:
    call("edit_tab", document=NAME, tab=t["name"], action="move_to_folder", folder="Plane")

# ---------------------------------------------------------------- AI agents
r = call("edit_tab", document=NAME, tab="Old", action="move_folder", folder="Archive")
check("agent: a folder into a folder", r.get("folder_inside") == {"Old": "Archive"}, r.get("folder_inside"))
check("agent: not in a circle", "can't go into" in str(call("edit_tab", fail=True, document=NAME, tab="Archive", action="move_folder", folder="Old")))
call("edit_tab", document=NAME, tab="Archive", action="move_folder", folder="Older things")
r = call("edit_tab", document=NAME, tab="Archive", action="delete_folder")
check("agent: what was in a deleted folder goes to the one around it", r["folder_inside"] == {"Old": "Older things"}
      and [t.get("folder") for t in r["tabs"] if t["name"] == "Archive 1"] == ["Older things"], r)
r = call("edit_tab", document=NAME, tab="Old", action="move_folder", folder="")
check("agent: and out again", "folder_inside" not in r, r.get("folder_inside"))

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s); localStorage.setItem('groma.welcome', 'done')" % json.dumps(NAME))
    pg.goto(URL)
    pg.wait_for_function("() => window.groma?.app?.doc?.tabs?.length > 25", timeout=20000)
    pg.wait_for_timeout(800)
    wait = pg.wait_for_timeout
    doc = lambda: pg.evaluate("() => JSON.parse(JSON.stringify(groma.app.doc))")
    around = lambda n: (lambda d: next((f["name"] for f in d["folders"] if f["id"] == next(x for x in d["folders"] if x["name"] == n).get("parent")), None))(doc())
    chip = lambda n: pg.locator("#tabs .tab.folder", has_text=n).first
    names = {t["name"] for t in doc()["tabs"]}

    # ------------------------------------------------------------ the list of all tabs
    def listed(h):
        pg.set_viewport_size({"width": 1600, "height": h})
        wait(300)
        pg.locator("#tabListBtn").click()
        wait(150)
        return pg.evaluate("""() => { const m = document.querySelector('.ctx'), r = m.getBoundingClientRect(), b = document.getElementById('tabListBtn').getBoundingClientRect(), c = m.querySelector('.current')?.getBoundingClientRect();
            return { top: r.top, gap: b.top - r.bottom, scrolls: m.scrollHeight > m.clientHeight, first: m.firstElementChild.className, rows: [...m.querySelectorAll('.mi')].map((x) => x.textContent), open: !!c && c.top >= r.top - 1 && c.bottom <= r.bottom + 1 }; }""")
    for h in (1000, 620):
        m = listed(h)
        pg.screenshot(path=os.path.join(OUT, "tab_list_%d.png" % h))
        check("%d px: the list sits on its button" % h, 0 <= m["gap"] < 12, m["gap"])
        check("%d px: it leaves the top free and scrolls" % h, m["top"] > h * .15 and m["scrolls"], m["top"])
        check("%d px: every tab is in it" % h, names <= set(m["rows"]), names - set(m["rows"]))
        check("%d px: no stray line on top, the open tab in view" % h, m["first"] != "sep" and m["open"], m)
        pg.mouse.click(900, 300)
    pg.set_viewport_size({"width": 1600, "height": 1000})
    wait(300)

    # ------------------------------------------------------------ dragging, as a person does
    def drag(a, z, dx=8):
        r, q = a.bounding_box(), z.bounding_box()
        pg.mouse.move(r["x"] + 20, r["y"] + 12); pg.mouse.down(); pg.mouse.move(r["x"] + 32, r["y"] + 12, steps=3)
        pg.mouse.move(q["x"] + dx, q["y"] + 12, steps=6); wait(60); pg.mouse.up(); wait(400)
    for f in doc()["folders"]:          # closed, so that all are on screen
        if f["open"]:
            chip(f["name"]).click(); wait(200)
    drag(chip("Gimbal"), chip("Scripts"))
    check("a folder dragged onto a folder goes in", around("Gimbal") == "Scripts", around("Gimbal"))
    check("its chip stands inside the other", pg.locator(".tabgroup .tabgroup .tab.folder", has_text="Gimbal").count() == 1)
    check("the outer one counts all its tabs", chip("Scripts").locator(".count").inner_text() == "12", chip("Scripts").inner_text())
    before = doc()["folders"]
    drag(chip("Scripts"), chip("Gimbal"))
    check("not into what lies in it", doc()["folders"] == before)
    chip("Gimbal").click(); wait(300)
    pg.screenshot(path=os.path.join(OUT, "tab_folders_nested.png"))
    check("both open, its tabs are there", pg.locator("#tabs .tab.infolder", has_text="Gimbal 3").count() == 1)
    pg.keyboard.press("Control+z"); pg.keyboard.press("Control+y"); wait(300)
    listed(1000)
    pg.screenshot(path=os.path.join(OUT, "tab_list_nested.png"))
    pg.mouse.click(900, 300)

    # ------------------------------------------------------------ the menu
    def menu(c, label):
        c.click(button="right"); wait(150)
        pg.locator(".ctx .mi", has_text=label).first.dispatch_event("mousedown"); wait(300)
    menu(chip("Gimbal"), "New folder inside…")
    pg.locator(".modal input").fill("Motors"); pg.keyboard.press("Enter"); wait(400)
    check("New folder inside", around("Motors") == "Gimbal", around("Motors"))
    menu(chip("Gimbal"), "Take out of")
    check("Take out of: on its own again, with what is in it", around("Gimbal") is None and around("Motors") == "Gimbal")
    chip("Gimbal").click(button="right"); wait(150)
    into = pg.locator(".ctx .mi").all_inner_texts()
    check("the menu doesn't offer a folder that lies in it", "Motors" not in into and "Scripts" in into, into)
    pg.screenshot(path=os.path.join(OUT, "tab_folder_menu.png"))
    pg.locator(".ctx .mi", has_text="Scripts").last.dispatch_event("mousedown"); wait(300)
    check("Move this folder into", around("Gimbal") == "Scripts", around("Gimbal"))
    menu(chip("Gimbal"), "Delete folder")
    d = doc()
    scripts = next(f["id"] for f in d["folders"] if f["name"] == "Scripts")
    check("deleting it keeps tabs and inner folders, in the outer one", around("Motors") == "Scripts" and {t["name"] for t in d["tabs"]} == names
          and all(t["folder"] == scripts for t in d["tabs"] if t["name"].startswith("Gimbal")))
    wait(1200)
    pg.reload()
    pg.wait_for_function("() => window.groma?.app?.doc?.tabs?.length > 25", timeout=20000)
    wait(500)
    check("it is the same after a restart", around("Motors") == "Scripts")
    pg.locator("#addTabBtn").click(); wait(150)
    r = pg.evaluate("() => [document.querySelector('.ctx').getBoundingClientRect().bottom, document.getElementById('addTabBtn').getBoundingClientRect().top]")
    check("the + menu sits on its button too", 0 <= r[1] - r[0] < 12, r)
    b.close()
check("no page errors", not errors, errors)
print("\n%d failed: %s" % (len(fails), ", ".join(fails)) if fails else "\nall passed")
sys.exit(1 if fails else 0)
