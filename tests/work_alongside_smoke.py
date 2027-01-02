"""The user and two AI agents work at the same time (engine/agentdesk.py, engine/docmerge.py, ui/js/projects.js, background.js):
each agent stays in its own project, the user's window never moves by itself, pictures come from a background view, changes of
both to one project are kept, and the project tabs show who is where. Needs a server (--mock is enough).
Usage: python tests/work_alongside_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)"""
import base64, json, os, sys, threading, time, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
T = int(time.time())
MINE, ONE, TWO = f"Mine {T}", f"Bracket {T}", f"Gear {T}"
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


class Agent:
    """one conversation of an AI app that speaks MCP over HTTP"""
    def __init__(self, name):
        self.id = None
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": name}})

    def rpc(self, method, params):
        req = urllib.request.Request(URL + "mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                     dict({"Content-Type": "application/json"}, **({"Mcp-Session-Id": self.id} if self.id else {})))
        with urllib.request.urlopen(req, timeout=100) as r:
            self.id = r.headers.get("Mcp-Session-Id") or self.id
            return json.load(r)["result"]

    def __call__(self, tool, fails=False, **args):
        r = self.rpc("tools/call", {"name": tool, "arguments": args})
        if r.get("isError"):
            if fails:
                return r["content"][0]["text"]
            raise SystemExit("%s %r: %s" % (tool, args, r["content"][0]["text"]))
        return r if r["content"][0]["type"] == "image" else r["structuredContent"]


def box(agent, w, h=20, d=10, **where):
    n = agent("create_sketch", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": w, "h": h}], **where)
    return agent("extrude", sketch=n["feature"]["name"] if isinstance(n.get("feature"), dict) else n["feature"], regions="all", depth=d, **where)


one, two = Agent("Claude"), Agent("Codex")
check("two conversations", one.id and one.id != two.id)
one("create_document", name=MINE)
box(one, 50)

with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])
    pg = b.new_page(viewport={"width": 1300, "height": 800})
    pg.set_default_timeout(15000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.getItem('groma.lastDoc') ?? localStorage.setItem('groma.lastDoc', %s)" % json.dumps(MINE))
    pg.goto(URL)
    ready = lambda n: pg.wait_for_function("(n) => window.groma?.app?.docName === n && Object.keys(groma.app.results).length", arg=n)      # noqa: E731
    ready(MINE)
    pg.wait_for_timeout(1200)
    name = lambda: pg.evaluate("groma.app.docName")      # noqa: E731
    tab = lambda: pg.evaluate("groma.app.doc.tabs.find((t) => t.id === groma.app.activeTabId).name")      # noqa: E731
    cam = lambda: pg.evaluate("JSON.stringify(groma.app.viewNow())")      # noqa: E731
    saved = lambda n: json.load(urllib.request.urlopen(URL + "api/doc?name=" + n.replace(" ", "%20")))      # noqa: E731

    def meanwhile(*jobs):
        """run agents' calls side by side while the page goes on; returns their results"""
        out = [None] * len(jobs)

        def go(i, f):
            try:
                out[i] = f()
            except BaseException as e:      # noqa: B036  a SystemExit in a thread would pass unseen
                out[i] = {"failed": str(e)}
        ts = [threading.Thread(target=go, args=(i, f)) for i, f in enumerate(jobs)]
        [t.start() for t in ts]
        while any(t.is_alive() for t in ts):
            pg.wait_for_timeout(50)
        return out

    # ------------------------------------------------------------ two agents, two projects, and the user stays put
    pg.evaluate("groma.vp.setView('front', false)")
    view = cam()

    def job(agent, doc, w):
        agent("create_document", name=doc)
        for i in range(4):
            box(agent, w + i)           # names no document
        return agent("get_document")["document"]
    got = meanwhile(lambda: job(one, ONE, 30), lambda: job(two, TWO, 60))
    check("each agent stays in its own project", got == [ONE, TWO], got)
    check("  all its parts are there", [len(saved(d)["tabs"][0]["features"]) for d in (ONE, TWO)] == [8, 8])
    check("  and nothing came into the user's", len(saved(MINE)["tabs"][0]["features"]) == 2)
    pg.wait_for_timeout(1200)
    check("the window did not move", name() == MINE and cam() == view, name())
    busy = [pg.locator(f'[data-project="{d}"] .pagent').inner_text() if pg.locator(f'[data-project="{d}"] .pagent').count() else None for d in (ONE, TWO)]
    check("the project tabs show who is where", all(busy), busy)
    pg.screenshot(path=os.path.join(OUT, "alongside_tabs.png"))

    # ------------------------------------------------------------ pictures and views without the user's window
    a, c = meanwhile(lambda: one("screenshot", view="top"), lambda: two("screenshot", tab="Part Design 1"))
    for doc, r in ((ONE, a), (TWO, c)):
        png = base64.b64decode(r["content"][0]["data"]) if "content" in r else b""
        check("a picture of another project", png[:4] == b"\x89PNG" and len(png) > 3000 and doc in r["content"][1]["text"], r if not png else len(png))
        if png:
            open(os.path.join(OUT, "alongside_%s.png" % doc.split()[0]), "wb").write(png)
    v, = meanwhile(lambda: one("set_view", view="right", zoom=2))
    check("a view of its own", v.get("shown_to_user") is False and v["camera"]["view"] == "right" and v["document"] == ONE, v)
    v, = meanwhile(lambda: one("get_view"))
    check("get_view is still what the user sees", v["document"] == MINE and v["camera"]["view"] == "front" and ONE not in v["open_projects"], v)
    check("the window did not move", name() == MINE and cam() == view and not pg.evaluate("groma.app.undoStack.length"))
    r, = meanwhile(lambda: one("run_window_command", command="fit", document=TWO, fails=True))
    check("a button of another project is refused", "show_user" in str(r), r)

    # ------------------------------------------------------------ the user opens projects, and goes back
    pg.locator(f'[data-project="{ONE}"]').click(position={"x": 15, "y": 12})
    ready(ONE)
    box(two, 90)
    pg.wait_for_timeout(1500)
    check("the user opened another project and stays", name() == ONE, name())
    pg.evaluate("groma.app.switchTab(groma.app.doc.tabs[1].id)")
    pg.locator(f'[data-project="{MINE}"]').click(position={"x": 15, "y": 12})
    ready(MINE)
    check("back, with the view as it was", cam() == view and tab() == "Part Design 1", (cam(), view))
    pg.locator(f'[data-project="{ONE}"]').click(position={"x": 15, "y": 12})
    pg.wait_for_function("(n) => groma.app.docName === n", arg=ONE)
    check("and the tab as it was", tab() == "Assembly 1", tab())
    pg.locator(f'[data-project="{MINE}"]').click(position={"x": 15, "y": 12})
    ready(MINE)

    # ------------------------------------------------------------ the same project: both changes are kept, undo is the user's own
    meanwhile(lambda: one("create_tab", document=MINE, type="part_studio", name="Lid"), lambda: two("create_tab", document=MINE, type="part_studio", name="Box"))
    meanwhile(lambda: box(one, 20, document=MINE, part_studio="Lid"), lambda: box(two, 25, document=MINE, part_studio="Box"))
    depth = lambda d: next(f for f in d["tabs"][0]["features"] if f["type"] == "extrude")["depth"]      # noqa: E731

    def user_sets(v):
        pg.evaluate("""(v) => import('/js/state.js').then((s) => s.commit((d) => { d.tabs[0].features[1].depth = v; }))""", v)
    for i in range(5):
        user_sets(11 + i)
        meanwhile(lambda: box(one, 30 + i, document=MINE, part_studio="Lid"), lambda: box(two, 30 + i, document=MINE, part_studio="Box"))
    pg.wait_for_timeout(2500)
    d = saved(MINE)
    n = {t["name"]: len(t.get("features", [])) for t in d["tabs"]}
    check("nobody's work is lost", depth(d) == 15 and n["Lid"] == 12 and n["Box"] == 12, (depth(d), n))
    w = pg.evaluate("({ d: groma.app.doc.tabs[0].features[1].depth, n: groma.app.doc.tabs.map((t) => (t.features || []).length), tab: groma.app.activeTabId, undo: groma.app.undoStack.length })")
    check("the window has it all", w["d"] == 15 and w["n"].count(12) == 2 and w["undo"] == 5, w)
    pg.mouse.click(700, 600)
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(2000)
    d = saved(MINE)
    n = {t["name"]: len(t.get("features", [])) for t in d["tabs"]}
    check("Ctrl+Z takes back the user's step, not the agents' work", depth(d) == 14 and n["Lid"] == 12 and n["Box"] == 12, (depth(d), n))
    # in one Part Design
    user_sets(33)
    meanwhile(lambda: box(one, 12, document=MINE, part_studio="Part Design 1"))
    pg.wait_for_timeout(2500)
    d = saved(MINE)
    check("one Part Design: both changes", depth(d) == 33 and len(d["tabs"][0]["features"]) == 4, (depth(d), len(d["tabs"][0]["features"])))

    # ------------------------------------------------------------ the user goes elsewhere: an agent's calls don't
    meanwhile(lambda: one("create_sketch", document=MINE, plane="Top", name="Last", entities=[{"type": "circle", "cx": 0, "cy": 0, "r": 3}]))
    pg.evaluate("groma.app.switchTab(groma.app.doc.tabs.find((t) => t.name === 'Box').id)")
    pg.wait_for_timeout(1500)
    k = len(saved(MINE)["tabs"][0]["features"])
    meanwhile(lambda: one("extrude", document=MINE, sketch="Last", regions="all", depth=3))
    check("it goes on in the tab where it began", len(saved(MINE)["tabs"][0]["features"]) == k + 1)
    meanwhile(lambda: two("get_document"))

    # ------------------------------------------------------------ shown when asked, and Follow
    v, = meanwhile(lambda: two("set_view", document=TWO, view="iso", show_user=True))
    check("show_user takes the user there", name() == TWO and "shown_to_user" not in v, (name(), v))
    meanwhile(lambda: box(one, 15, document=ONE))
    pg.wait_for_timeout(1300)
    check("another agent's work does not", name() == TWO)
    pg.locator(f'[data-project="{ONE}"] .pagent').click()
    pg.screenshot(path=os.path.join(OUT, "alongside_menu.png"))
    pg.locator(".ctx .mi", has_text="Follow it").dispatch_event("mousedown")
    pg.wait_for_function("(n) => groma.app.docName === n", arg=ONE)
    meanwhile(lambda: box(one, 15, document=MINE, part_studio="Lid"))
    try:
        pg.wait_for_function("(n) => groma.app.docName === n && groma.app.doc.tabs.find((t) => t.id === groma.app.activeTabId).name === 'Lid'", arg=MINE)
    except Exception:      # the check below says what it shows instead
        pass
    check("following: the window goes along", name() == MINE and tab() == "Lid", (name(), tab()))
    pg.screenshot(path=os.path.join(OUT, "alongside_follow.png"))
    # two polls that send the window the same way at once (a slow computer) are not the user going somewhere
    still = pg.evaluate("""async (to) => { const p = await import('/js/projects.js'), a = { ...groma.app.agents.find((x) => x.id === groma.app.following.id), doc: to, tab: null };
        await Promise.all([p.agentsAt([a]), p.agentsAt([a])]); return !!groma.app.following && groma.app.docName === to; }""", TWO)
    check("and it goes on following on a slow computer", still)
    here = pg.evaluate("""async () => { const p = await import('/js/projects.js'), f = groma.app.following; p.goTo(groma.app.docName); const off = !groma.app.following; groma.app.following = f; return off; }""")
    check("a click on the open project's own tab ends it", here)
    # the same while the window is on its way to the agent's project already (a slow computer): it stays
    pg.evaluate("""() => { const real = window.fetch; window.slowFetch = real;
        window.fetch = async (u, o) => { if (/api\\/doc\\?name=/.test(String(u))) { window.onItsWay = true; await new Promise((ok) => setTimeout(ok, 1500)); window.onItsWay = false; } return real(u, o); }; }""")
    for what, act in (("its own tab", lambda: pg.locator(f'[data-project="{TWO}"]').click(position={"x": 15, "y": 12})),
                      ("Stop", lambda: pg.locator("#followChip button").click()),
                      ("another tab in it", lambda: pg.evaluate("groma.app.switchTab(groma.app.doc.tabs.find((t) => t.id !== groma.app.activeTabId).id)"))):
        pg.evaluate("""(to) => { groma.app.following = { id: 'aTest', name: 'Test' }; groma.app.emit('doc');
            import('/js/projects.js').then((p) => p.agentsAt([{ id: 'aTest', name: 'Test', doc: to, tab: null }])); }""", ONE)
        pg.wait_for_function("window.onItsWay")
        act()
        check("  (clicked before it got there)", pg.evaluate("window.onItsWay"))
        pg.wait_for_timeout(2500)
        check("on the way to an agent, a click on %s keeps the user there" % what, name() == TWO and not pg.evaluate("!!groma.app.following"), name())
        if name() != TWO:
            pg.locator(f'[data-project="{TWO}"]').click(position={"x": 15, "y": 12})
            pg.wait_for_function("(n) => groma.app.docName === n", arg=TWO)
    pg.evaluate("window.fetch = window.slowFetch")
    pg.locator(f'[data-project="{TWO}"]').click(position={"x": 15, "y": 12})
    meanwhile(lambda: box(one, 15, document=MINE, part_studio="Lid"))
    pg.wait_for_timeout(1500)
    check("until the user goes somewhere", name() == TWO and pg.locator("#followChip").is_hidden(), name())

    # ------------------------------------------------------------ after a restart, and closing
    pg.reload()
    ready(TWO)
    tabs = pg.locator(".ptab").evaluate_all("(x) => x.map((e) => e.dataset.project)")
    check("the open projects are back", {MINE, ONE, TWO} <= set(tabs), tabs)
    pg.locator(f'[data-project="{ONE}"] .pclose').click()
    pg.keyboard.press("Alt+w")
    pg.wait_for_function("(n) => groma.app.docName === n", arg=MINE)
    check("closed", pg.evaluate("JSON.parse(localStorage.getItem('groma.projects')).open") == [MINE])
    check("a background view leaves no trace", pg.evaluate("localStorage.getItem('groma.lastDoc')") == MINE)
    b.close()

check("no page errors", not errors, errors[:3])
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
