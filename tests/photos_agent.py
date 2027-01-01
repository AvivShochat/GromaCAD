"""add_photo through the agent API, exports of a photo relief and a .groma file that carries its picture.
Start the server first (real engine; with --mock only the tool itself is checked):  python tests/photos_agent.py"""
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
fails = []
JPG = (        # 48 x 32, brighter to the right
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT0"
    "9PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAAgADADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUF"
    "BAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmq"
    "KjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
    "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqK"
    "mqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDhEtvap0tvatBLb2qdLb2rrlXOehiSglt7VOlt7VoJbe1Tpbe1c8q569DEmelt7VYS29qv"
    "pbe1WEtvaueVc9ehiSilt7VOlt7VoJbe1WEtvaueVc/M6GJM9Lb2qdLb2rQS29qnS29q55Vz1qGJKCW3tU6W3tWglt7VOlt7Vzyrnr0MSf/Z")


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info != "" else ""), flush=True)
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=300).read()


def raw(tool, **args):
    try:
        return json.loads(post("api/agent/call", {"tool": tool, "arguments": args}))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    r = raw(tool, **args)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


status = json.load(urllib.request.urlopen(URL + "api/status", timeout=30))
if "mock" in str(status.get("engine", "")).lower() or status.get("mock"):
    e = raw("add_photo").get("error", "")
    check("tool add_photo asks for what is missing", "Bad arguments" in e, e)
    sys.exit(1 if fails else 0)

DOC = "Photos agent %d" % int(time.time())
call("create_document", name=DOC)
call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}])
call("extrude", sketch="Plate", depth=5, name="Plate body")
r = call("add_photo", part="last", face="top", data_base64=JPG, filename="view.jpg", width=60, depth=2)
check("a JPG becomes a relief", r.get("picture_size") == [60, 40], r.get("picture_size"))
r = raw("add_photo", part="last", face="bottom", data_base64="bm90IGEgcGljdHVyZQ==", filename="x.jpg")
check("something that is no picture is refused", not r.get("ok") and "icture" in r.get("error", ""), r.get("error"))

doc = json.load(urllib.request.urlopen(URL + "api/doc?name=" + urllib.request.quote(DOC)))
feats = next(t for t in doc["tabs"] if t["type"] == "partStudio")["features"]
pts = [[0, 0], [100, 0], [100, 60], [0, 60]]        # (the window sends sketches as plain curves)
next(f for f in feats if f["type"] == "sketch")["entities"] = [{"id": "l%d" % i, "type": "line", "a": pts[i], "b": pts[(i + 1) % 4]} for i in range(4)]
next(f for f in feats if f["type"] == "extrude")["regions"] = [{"kind": "region", "sketch": feats[0]["id"], "c": [50, 30, 0]}]
res = json.loads(post("api/regen", {"features": feats}))
part = res["parts"][0]
check("no errors", not res["errors"], res["errors"])
check("the picture is known to the window", part["pictures"][0]["file"].endswith(".png"))
for fmt, limit in (("stl", 20), ("step", 20)):
    t = time.time()
    data = post("api/export", {"features": feats, "part": part["id"], "format": fmt, "name": "Relief"})
    check("export as " + fmt, len(data) > 20000 and time.time() - t < limit, "%d KB, %.1f s" % (len(data) // 1024, time.time() - t))

path = os.path.join(tempfile.mkdtemp(prefix="groma-photos-"), "Photo.groma")
post("api/project/save", {"name": DOC, "path": path})
names = zipfile.ZipFile(path).namelist()
check("a project file carries the picture", any(n.endswith(".png") and "view" in n for n in names), names)
sys.exit(1 if fails else 0)
