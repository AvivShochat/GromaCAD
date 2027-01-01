"""The parts list under an assembly (plugins/partslist): the toolbar button, counting, typing a material and part number with
Tab and Enter, selecting both ways, sorting, leaving out, an own column, undo, export, the part menu and the guide.

Usage: GROMA_PORT=8765 python tests/partslist_smoke.py [screenshot dir]     with a running engine (--mock works: no masses)
Exits 1 on a failed check or a page error. Uses a document "Parts list smoke <time>"; move it to _to_delete/ afterwards.
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Parts list smoke %d-%d" % (time.time(), os.getpid())
REAL = json.load(urllib.request.urlopen(URL + "api/status"))["engine"] == "freecad"
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def call(tool_, **args):
    r = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool_, "arguments": dict({"document": DOC}, **args)}).encode(),
                               {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=180))["result"]


call("create_document", name=DOC)
call("create_sketch", plane="Top", name="S", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}])
call("extrude", sketch="S", depth=6)
call("create_tab", type="part_studio", name="Post")
call("create_sketch", part_studio="Post", plane="Top", name="S", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 10, "h": 10}])
call("extrude", part_studio="Post", sketch="S", depth=40)
call("add_instance", part_studio="Part Design 1", position=[0, 0, 0])
for x in (-25, 0, 25):
    call("add_instance", part_studio="Post", position=[x, 0, 6])
if REAL:
    call("create_library_item", standard="socket_screw", name="Cap screw")
    for x in (-35, 35):
        call("add_instance", library_item="Cap screw", parameters={"size": "M5", "length": 16}, position=[x, 15, 6])

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850}, accept_downloads=True)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.groma?.app?.docName === %s" % json.dumps(DOC))
    pg.evaluate("groma.app.activeTabId = groma.app.doc.tabs.find(t => t.type === 'assembly').id; groma.app.emit('tab')")
    call("run_window_command", command="asm.partsList")           # an AI agent opens it too, and closes it
    pg.wait_for_selector("#bomPanel", timeout=10000)
    call("run_window_command", command="asm.partsList")
    pg.wait_for_selector("#bomPanel", state="hidden", timeout=10000)
    check("an agent opens and closes the parts list", True)
    pg.locator("[data-tool='asm.partsList']").click()
    pg.wait_for_selector("#bomPanel tbody tr")
    pg.wait_for_function("!document.querySelector('#bomPanel .bom-wait')", timeout=30000)
    n = 3 if REAL else 2

    def cells(key):
        return pg.locator(f"#bomPanel tbody td[data-key='{key}']").all_inner_texts()

    def cell(name, key):
        return pg.locator("#bomPanel tbody tr").filter(has_text=name).first.locator(f"td[data-key='{key}']")

    def settled(js, what):
        try:
            pg.wait_for_function(js, timeout=5000)
            check(what, True)
        except Exception:
            check(what, False, pg.locator("#bomPanel").inner_text()[:600])
    check("one row for every different part", cells("name")[:2] == ["Part Design 1", "Post"] and len(cells("name")) == n, cells("name"))
    check("counts", cells("qty")[:2] == ["1", "3"], cells("qty"))
    box = pg.evaluate("[document.getElementById('gl').getBoundingClientRect().bottom, document.getElementById('bomPanel').getBoundingClientRect().top]")
    check("the list is under the view, not over it", box[0] <= box[1] + 1, box)
    pg.screenshot(path=os.path.join(OUT, "partslist-1-open.png"))

    # typing: material, then Enter goes down the column
    cell("Part Design 1", "material").click()
    pg.keyboard.type("pla")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(400)
    check("Enter goes on to the next row's material", pg.evaluate("document.activeElement?.closest('td')?.dataset.key + '|' + document.activeElement?.closest('tr')?.innerText.includes('Post')") == "material|true",
          pg.evaluate("document.activeElement.outerHTML")[:200])
    pg.keyboard.type("Aluminium 6061-T6")
    pg.keyboard.press("Enter")
    pg.keyboard.press("Escape")
    settled("[...document.querySelectorAll('#bomPanel td[data-key=material]')].slice(0, 2).map(x => x.innerText).join() === 'PLA,Aluminium 6061-T6'", "materials are set and shown by name")
    st = pg.evaluate("groma.app.doc.tabs.filter(t => t.type === 'partStudio').map(t => Object.values(t.partDetails || {})[0]?.material)")
    check("they are kept with the parts", st == ["PLA", "AL6061"], st)
    if REAL:
        check("masses", cell("Post", "totalMass").inner_text() == "32.4 g", cells("totalMass"))      # 3 x 10 x 10 x 40 x 2.7
        check("a standard part has its usual material", cell("socket", "material").inner_text() == "Steel S235" and cell("socket", "size").inner_text() == "M5 × 16 mm", cells("material"))
    # a material the list doesn't know asks for its density
    cell("Post", "material").click()
    pg.keyboard.type("Delrin")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".modal h3")
    check("an unknown material asks for its density", "Density of Delrin" in pg.locator(".modal h3").inner_text())
    pg.keyboard.type("1,42")
    pg.keyboard.press("Enter")
    settled("[...document.querySelectorAll('#bomPanel td[data-key=material]')][1].innerText === 'Delrin'", "and is used then")
    pg.locator("#bomPanel .bom-title").click()
    pg.keyboard.press("Control+z")
    settled("[...document.querySelectorAll('#bomPanel td[data-key=material]')][1].innerText === 'Aluminium 6061-T6'", "undo")

    # together with the model
    cell("Post", "qty").click()
    check("a row selects its parts in the model", pg.evaluate("groma.app.selection.filter(s => s.kind === 'instance').length") == 3)
    pg.evaluate("groma.app.selection = [{kind: 'instance', inst: groma.app.doc.tabs.find(t => t.type === 'assembly').instances[0].id, key: 'x', label: ''}]; groma.app.emit('selection')")
    check("a part selected in the model lights up its row", pg.locator("#bomPanel tr.on").count() == 1 and "Part Design 1" in pg.locator("#bomPanel tr.on").inner_text())
    pg.screenshot(path=os.path.join(OUT, "partslist-2-filled.png"))

    # layout
    # a click sorts fewest first, or most first when they are in that order already (the mock engine's two rows are)
    qty = pg.locator("#bomPanel th").filter(has_text="Qty")
    first, second = ("1,2,3", "3,2,1") if REAL else ("3,1", "1,3")
    shows = "[...document.querySelectorAll('#bomPanel td[data-key=qty]')].map(x => x.innerText).join() === '%s'"
    qty.click()
    settled(shows % first, "sorting by quantity")
    qty.click()
    settled(shows % second, "another click sorts the other way round")
    order = "JSON.stringify(groma.app.doc.tabs.find(t => t.type === 'assembly').bom.order)"
    was = pg.evaluate(order)
    pg.evaluate("for (let i = 0; i < 2; i++) [...document.querySelectorAll('#bomPanel th')].find(x => x.innerText === 'Qty').click()")
    check("two clicks at once turn it round twice", pg.evaluate(order) == was, (was, pg.evaluate(order)))
    settled(shows % second, "and the list shows that")
    pg.locator("#bomPanel tbody tr").filter(has_text="Part Design 1").click(button="right", position={"x": 20, "y": 8})
    pg.locator(".ctx .mi").filter(has_text="Leave out").click()
    settled("document.querySelectorAll('#bomPanel tbody tr').length === %d && document.querySelector('#bomPanel').innerText.includes('1 item is left out')" % (n - 1), "leave a part out")
    pg.locator("#bomPanel .bom-note a").filter(has_text="Show").click()
    check("left out parts can be shown", pg.locator("#bomPanel tr.bom-out").count() == 1)
    pg.locator("#bomPanel .btn").filter(has_text="Columns").click()
    pg.locator(".ctx .mi").filter(has_text="Add a column").click()
    pg.wait_for_selector(".modal input")
    pg.keyboard.type("Supplier")
    pg.keyboard.press("Enter")
    settled("[...document.querySelectorAll('#bomPanel th')].some(x => x.innerText === 'Supplier')", "a column of your own")
    cell("Post", "x_supplier").click()
    pg.keyboard.type("Metal shop")
    pg.keyboard.press("Tab")
    settled("document.querySelector('#bomPanel td[data-key=x_supplier]').innerText === 'Metal shop'", "typed into it")
    pg.keyboard.press("Escape")
    with pg.expect_download() as dl:
        pg.locator("#bomPanel .btn").filter(has_text="Export").click()
        pg.locator(".ctx .mi").filter(has_text="Excel").click()
    data = open(dl.value.path(), "rb").read()
    check("Excel export", dl.value.suggested_filename.endswith("parts list.xlsx") and data[:2] == b"PK", dl.value.suggested_filename)
    pg.wait_for_timeout(1500)       # the window saves a moment after the last change; an agent's edit before that would win
    # the sheet stays when an agent changes the document, and shows it
    call("set_part_details", item="Post", description="From the agent")
    settled("document.querySelector('#bomPanel').innerText.includes('From the agent')", "an AI agent's change shows at once")

    # guide
    pg.locator("#bomPanel .icon-btn[title='How parts lists work']").click()
    pg.wait_for_selector("#helpPanel.open .hp-doc h2")
    check("the guide opens", "could not be loaded" not in pg.locator("#helpPanel").inner_text())
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(OUT, "partslist-3-guide.png"))
    pg.locator("#helpPanel .hp-btn").last.click()
    # the other tab: the list makes way, and the same details are in a part's menu
    pg.evaluate("groma.app.activeTabId = groma.app.doc.tabs[0].id; groma.app.emit('tab')")
    pg.wait_for_function("!document.getElementById('bomPanel')")
    pg.locator("#leftPanel .parts-list .row").first.click(button="right")
    pg.locator(".ctx .mi").filter(has_text="Material and part number").click()
    pg.wait_for_selector(".modal .dw-form")
    check("the part menu knows the material", pg.locator(".modal input").first.input_value() == "PLA")
    pg.locator(".modal input").nth(2).fill("GR-7")
    pg.screenshot(path=os.path.join(OUT, "partslist-4-part.png"))
    pg.locator(".modal .btn.primary").click()
    pg.wait_for_timeout(200)
    st = pg.evaluate("Object.values(groma.app.doc.tabs[0].partDetails)[0]")
    check("and keeps what was typed", st.get("partNumber") == "GR-7" and st.get("material") == "PLA", st)
    pg.evaluate("groma.app.activeTabId = groma.app.doc.tabs.find(t => t.type === 'assembly').id; groma.app.emit('tab')")
    pg.wait_for_selector("#bomPanel tbody tr")
    check("back in the assembly the list is open again", True)
    b.close()

check("no page errors", not errors, errors)
print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
