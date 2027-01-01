"""The questions about AI agents in a real window: a new app (Don't allow, Allow, what is remembered), actions that
reach outside a design, a window that was closed, and the settings in menu > AI agent permissions.

Starts its own mock engine (port 8782) with an empty settings folder. Exits 1 on any failure.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8782
URL = "http://127.0.0.1:%d/" % PORT
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=150))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": e.read().decode(errors="replace")}


tmp = tempfile.mkdtemp(prefix="groma-allow-")
env = dict(os.environ, GROMA_PORT=str(PORT), XDG_CONFIG_HOME=os.path.join(tmp, "config"), HOME=tmp)
env.pop("GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW", None)
saved = os.path.join(tmp, "config", "gromacad", "agents.json")
out = os.path.join(tmp, "out.groma")
log = open(os.path.join(tmp, "engine.log"), "w")
eng = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--mock"], env=env, stdout=log, stderr=log, cwd=ROOT)
DOC = "Agent question %d" % int(time.time())
try:
    for _ in range(60):
        try:
            urllib.request.urlopen(URL + "api/status", timeout=2)
            break
        except OSError:
            time.sleep(0.5)
    check("no window: an ordinary call works", call("create_document", name=DOC).get("ok"))
    check("no window: nothing is remembered", not os.path.exists(saved))

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                              args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        pg = b.new_page(viewport={"width": 1400, "height": 850})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(URL)
        pg.evaluate("(d) => localStorage.setItem('groma.lastDoc', d)", DOC)
        pg.reload()
        pg.wait_for_function("() => window.groma?.app?.doc")
        pg.wait_for_timeout(3000)

        def asked(tool, button, shot=None, **args):
            """Make the call, answer the question in the window, return (what the question said, the answer to the agent)"""
            box = {}
            t = threading.Thread(target=lambda: box.update(r=call(tool, **args)))
            t.start()
            said = None
            if button:
                m = pg.locator(".modal", has=pg.get_by_role("button", name="Don't allow")).first
                try:
                    m.wait_for(timeout=15000)
                    said = m.inner_text()
                    if shot and len(sys.argv) > 1:
                        os.makedirs(sys.argv[1], exist_ok=True)
                        pg.screenshot(path=os.path.join(sys.argv[1], shot))
                    m.get_by_role("button", name=button, exact=True).click()
                except Exception as e:
                    print("   no question: " + str(e).splitlines()[0])
            end = time.time() + 20
            while t.is_alive() and time.time() < end:
                pg.wait_for_timeout(100)
            return said, box.get("r") or {"error": "no answer"}

        said, r = asked("list_documents", "Don't allow", "agent-allow.png")
        check("the window asks", said and "wants to use GromaCAD" in said and "Program: " in said, said)
        check("Don't allow: the agent is refused", not r.get("ok") and "not allowed" in str(r), r)
        check("Don't allow: nothing is remembered", not os.path.exists(saved))
        said, r = asked("list_documents", "Allow")
        check("Allow: the call works", said and r.get("ok"), r)
        check("Allow: remembered", os.path.exists(saved) and len(json.load(open(saved))["apps"]) == 1)
        _, r = asked("list_documents", None)
        check("after Allow: no more questions", r.get("ok") and not pg.locator(".modal").count(), r)

        said, r = asked("save_project_file", "Don't allow", "agent-save.png", document=DOC, path=out, link=False)
        check("saving a file asks, with its path", said and out in said, said)
        check("Don't allow: no file", not r.get("ok") and not os.path.exists(out), r)
        said, r = asked("save_project_file", "Allow", document=DOC, path=out, link=False)
        check("Allow: the file is there", said and r.get("ok") and os.path.exists(out), r)
        said, r = asked("open_project_file", "Don't allow", path=out, link=False)
        check("opening a file by its path asks", said and out in said and not r.get("ok"), (said, r))
        for t in ("export_simulation_results", "import_simulation_results"):
            f = os.path.join(tmp, "x.gromaresults")
            said, r = asked(t, "Don't allow", document=DOC, path=f)
            check("%s asks" % t, said and f in said and not r.get("ok"), (said, r))
        os.path.exists(out) and os.remove(out)

        # --- the settings: menu > AI agent permissions
        def shot(name):
            if len(sys.argv) > 1:
                pg.screenshot(path=os.path.join(sys.argv[1], name))

        def level(v):
            pg.click("#docMenuBtn")
            pg.get_by_text("AI agent permissions…").click()
            pg.locator(f".perm-level input[value={v}]").check()
            pg.wait_for_selector(f".perm-level.on input[value={v}]")
            shot("agent-perms-%s.png" % v)
            pg.get_by_role("button", name="Done").click()

        pg.click("#docMenuBtn")
        pg.get_by_text("AI agent permissions…").click()
        pg.wait_for_selector(".perm-level.on input[value=files]")
        check("settings: the app that was allowed is listed", pg.locator(".perm-app").count() == 1)
        pg.get_by_role("button", name="Done").click()
        level("all")
        said, r = asked("create_tab", "Don't allow", "agent-change.png", document=DOC, type="part_design", name="Lid")
        check("every change: asks, with the project and what", said and DOC in said and "Lid" in said, said)
        check("every change: Don't allow changes nothing", not r.get("ok") and "Lid" not in json.dumps(call("get_document", document=DOC)), r)
        said, r = asked("create_tab", "Allow for an hour", document=DOC, type="part_design", name="Lid")
        check("every change: Allow for an hour does it", said and r.get("ok"), r)
        _, r = asked("create_tab", None, document=DOC, type="part_design", name="Base")
        check("every change: the next one doesn't ask", r.get("ok"), r)
        pg.click("#docMenuBtn")
        pg.get_by_text("AI agent permissions…").click()
        shot("agent-perms-hour.png")
        pg.get_by_role("button", name="End now").click()
        pg.wait_for_selector(".perm-until", state="detached")
        pg.get_by_role("button", name="Done").click()
        said, r = asked("create_tab", "Don't allow", document=DOC, type="part_design", name="Third")
        check("End now: asks again", said and not r.get("ok"), r)
        level("none")
        _, r = asked("save_project_file", None, document=DOC, path=out, link=False)
        check("allow everything: saves without asking", r.get("ok") and os.path.exists(out), r)
        os.path.exists(out) and os.remove(out)

        # an agent can't change the settings or answer for the user
        def post(path, body, **headers):
            req = urllib.request.Request(URL + path, json.dumps(body).encode(), dict({"Content-Type": "application/json"}, **headers))
            try:
                return urllib.request.urlopen(req, timeout=20).status
            except urllib.error.HTTPError as e:
                return e.code
        level("big")
        allow = {"rules": dict.fromkeys(("edit", "new", "remove", "files"), "allow")}
        check("a program can't change the settings", post("api/agent/permissions", allow) == 403)
        check("... also when it poses as the window", post("api/agent/permissions", allow, Origin=URL.rstrip("/")) == 403)
        check("there is no tool for it", not any("permission" in t["name"] for t in json.load(urllib.request.urlopen(URL + "api/agent/tools"))["tools"]))
        box = {}
        pg.route("**/api/ui/answer", lambda route: route.abort())       # the window stays silent: only the program answers
        ids = []
        pg.on("response", lambda x: ids.append(x) if "/api/ui/poll" in x.url else None)
        t = threading.Thread(target=lambda: box.update(r=call("create_document", name=DOC + " b")))
        t.start()
        rid = None
        end = time.time() + 15
        while not rid and time.time() < end:
            pg.wait_for_timeout(200)
            for x in ids:
                try:
                    rid = rid or ((x.json() or {}).get("ask") or {}).get("id")
                except Exception:
                    pass
        check("a program can't answer the question", rid and post("api/ui/answer", {"id": rid, "result": {"ok": True}}, Origin=URL.rstrip("/")) == 403, rid)
        while t.is_alive() and time.time() < end + 10:
            pg.wait_for_timeout(100)
        check("... and trying counts as no", "did not allow" in str(box.get("r")), box)
        b.close()
    time.sleep(12)          # the engine counts a window as gone after 10 s
    r = call("save_project_file", document=DOC, path=out, link=False)
    check("window closed: a file action is declined", not r.get("ok") and not os.path.exists(out) and "Open GromaCAD" in str(r), r)
    check("window closed: an ordinary call works", call("list_documents").get("ok"))
    check("no page errors", not errors, errors)
finally:
    eng.terminate()
    eng.wait(20)
    log.close()
    if fails:
        print(open(log.name).read()[-3000:])
    for f in (DOC, DOC + " b"):
        f = os.path.join(ROOT, "documents", f + ".json")
        if os.path.exists(f):
            os.remove(f)
    shutil.rmtree(tmp, ignore_errors=True)
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
