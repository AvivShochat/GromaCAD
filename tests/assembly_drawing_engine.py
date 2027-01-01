"""Drawings of assemblies with the real engine: as the window asks for them (the builder process), as an AI agent does, exported,
with a mate and a whole Part Design as one instance. Starts its own engines on ports 8785
and 8786 (one without the builder process); run with FreeCAD's Python like chamfer_smoke.py."""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def drawings(port, builder):
    url, root = "http://127.0.0.1:%d" % port, tempfile.mkdtemp(prefix="groma-asmdraw-")
    os.makedirs(os.path.join(root, "documents"))
    for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
        os.symlink(os.path.join(REPO, x), os.path.join(root, x))
    env = dict(os.environ, GROMA_ROOT=root, GROMA_DEV="1", GROMA_PORT=str(port))
    if not builder:
        env["GROMA_BUILDER"] = "0"
    label = "" if builder else ", without the builder"

    def ask(path, body=None, raw=False):
        req = urllib.request.Request(url + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            data = urllib.request.urlopen(req, timeout=120).read()
        except urllib.error.HTTPError as e:
            data = e.read()
        return data if raw else json.loads(data)

    def call(tool, **args):
        r = ask("/api/agent/call", {"tool": tool, "arguments": args})
        if not r.get("ok"):
            raise AssertionError("%s failed: %s" % (tool, r.get("error")))
        return r["result"]

    eng = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)
    try:
        for _ in range(120):
            try:
                ask("/api/status")
                break
            except OSError:
                time.sleep(0.25)
        A = {"assembly": "Stack"}
        call("create_document", name="Assembly drawing")
        call("create_tab", type="assembly", name="Stack")
        for name, w, h, depth in (("Base", 80, 50, 5), ("Peg", 10, 10, 10)):
            call("create_tab", type="part_studio", name=name)
            call("create_sketch", part_studio=name, plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": w, "h": h}])
            call("extrude", part_studio=name, sketch="Sketch 1", depth=depth)
        call("add_instance", part_studio="Base", name="Base", **A)
        try:
            call("create_drawing", model="Stack", name="One part")
            ok, why = True, ""
        except AssertionError as e:
            ok, why = False, str(e)
        check("an AI agent draws an assembly of one plate" + label, ok, why)
        call("add_instance", part_studio="Peg", name="Peg", position=[0, 0, 40], **A)
        call("add_mate", type="fastened", first={"instance": "Base", "face": "top"}, second={"instance": "Peg", "face": "bottom"}, **A)
        doc = ask("/api/doc?name=Assembly%20drawing")
        asm = next(t for t in doc["tabs"] if t["name"] == "Stack")
        peg = next(i for i in asm["instances"] if i["name"] == "Peg")
        # the same Part Design once more, inserted whole (the app does that for one with joints)
        asm["instances"].append(dict({k: v for k, v in peg.items() if k != "part"}, id="Iwhole", name="Loose", whole=True))
        tid = next(t["id"] for t in doc["tabs"] if t["name"] == "Stack")
        sheet = {"id": "D1", "type": "drawing", "name": "Sheet", "sheet": {"size": "A3", "orient": "landscape", "angle": "first", "scale": "1:1", "decimals": 1},
                 "title": {}, "views": [{"id": "V1", "kind": "base", "source": {"tab": tid}, "orientation": "front"}], "dims": [], "notes": [],
                 "balloons": [], "partsList": {"show": True}}
        doc["tabs"].append(sheet)

        def render(d):
            return ask("/api/p/drawings/render", {"doc": d, "tab": "D1"})

        r = render(doc)
        snaps = (r.get("views") or [{}])[0].get("snaps") or []
        check("every part is in its place" + label, all(p in snaps for p in ([40.0, 5.0], [-5.0, 5.0], [-5.0, 15.0], [-5.0, 40.0], [5.0, 50.0])), snaps)
        check("the window draws it" + label, not r.get("error") and not r.get("errors") and "<path" in (r.get("svg") or ""), r.get("error") or r.get("errors"))
        check("with both parts in its parts list" + label, sorted(i["name"] for i in r.get("items") or []) == ["Base", "Peg"], r.get("items"))
        for fmt, start in (("pdf", b"%PDF"), ("svg", b"<"), ("dxf", b"")):
            data = ask("/api/p/drawings/export", {"doc": doc, "tab": "D1", "format": fmt}, raw=True)
            check("%s export%s" % (fmt.upper(), label), len(data) > 1000 and data.startswith(start) and b'"error"' not in data[:200], data[:200])
    finally:
        eng.terminate()
        eng.wait(20)
        shutil.rmtree(root, ignore_errors=True)


drawings(8785, True)
drawings(8786, False)
print("all passed" if not fails else "FAILED: " + ", ".join(fails))
sys.exit(1 if fails else 0)
