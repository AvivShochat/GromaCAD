"""Strata engine server.

Serves the UI and a small JSON API on http://127.0.0.1:8765

  POST /api/regen    {"features": [...], "rollback": n|null} -> regen result
  GET  /api/docs                    -> list of saved documents
  GET  /api/doc?name=X              -> document JSON
  POST /api/doc?name=X  (body=doc)  -> save
  POST /api/export   {"features": [...], "part": id, "format": "step"|"stl"} -> file
  GET  /api/status                  -> {"engine": "freecad"|"mock", "version": ...}

Run with FreeCAD's Python (see scripts/run.bat) or `python server.py --mock`.
"""
import json
import os
import re
import sys
import tempfile
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.environ.get("STRATA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(ROOT, "ui")
DOC_DIR = os.path.join(ROOT, "documents")
PORT = int(os.environ.get("STRATA_PORT", "8765"))
MOCK = "--mock" in sys.argv or os.environ.get("STRATA_MOCK") == "1"
IDLE_EXIT = "--idle-exit" in sys.argv   # used by Strata.vbs: stop when no window has pinged for a while
IDLE_SECONDS = 75
last_ping = [time.time()]

sys.path.insert(0, os.path.join(ROOT, "engine"))


def load_freecad():
    """Import FreeCAD, adding its install folder to the path if needed."""
    try:
        import FreeCAD  # noqa: F401
        return
    except ImportError:
        pass
    fc = os.environ.get("FREECAD_DIR")
    if not fc:
        raise SystemExit("FreeCAD not found. Set FREECAD_DIR to your FreeCAD install folder, "
                         "or run with --mock.")
    for sub in ("bin", "lib", "Mod"):
        p = os.path.join(fc, sub)
        if os.path.isdir(p):
            sys.path.append(p)
            if hasattr(os, "add_dll_directory") and sub == "bin":
                os.add_dll_directory(p)
    import FreeCAD  # noqa: F401


if MOCK:
    import mock_engine as engine
    engine.DOC_DIR = DOC_DIR
    ENGINE_NAME, ENGINE_VERSION = "mock", "-"
else:
    load_freecad()
    import FreeCAD
    import regen as engine
    engine.DOC_DIR = DOC_DIR
    ENGINE_NAME = "freecad"
    ENGINE_VERSION = ".".join(FreeCAD.Version()[:3])

MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
        ".png": "image/png", ".json": "application/json", ".ico": "image/x-icon"}
SAFE_NAME = re.compile(r"^[\w\- ]{1,80}$")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if "--verbose" in sys.argv:
            sys.stderr.write("%s\n" % (fmt % args))

    def send_json(self, obj, code=200):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def doc_path(self, q):
        name = (q.get("name") or ["Untitled"])[0]
        if not SAFE_NAME.match(name):
            raise ValueError("Bad document name")
        return os.path.join(DOC_DIR, name + ".json")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/status":
                return self.send_json({"engine": ENGINE_NAME, "version": ENGINE_VERSION})
            if u.path == "/api/ping":
                last_ping[0] = time.time()
                return self.send_json({"ok": True})
            if u.path == "/api/docs":
                os.makedirs(DOC_DIR, exist_ok=True)
                docs = []
                for fn in sorted(os.listdir(DOC_DIR)):
                    if fn.endswith(".json"):
                        p = os.path.join(DOC_DIR, fn)
                        docs.append({"name": fn[:-5], "modified": os.path.getmtime(p)})
                return self.send_json(docs)
            if u.path == "/api/doc":
                p = self.doc_path(q)
                if not os.path.exists(p):
                    return self.send_json({"error": "not found"}, 404)
                with open(p, "r", encoding="utf-8") as fh:
                    return self.send_json(json.load(fh))
            return self.serve_static(u.path)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)

    def serve_static(self, path):
        if path == "/":
            path = "/index.html"
        full = os.path.normpath(os.path.join(UI_DIR, path.lstrip("/")))
        if not full.startswith(os.path.normpath(UI_DIR)) or not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/regen":
                req = self.read_json()
                res = engine.regenerate(req.get("features", []), req.get("rollback"))
                res["engine"] = ENGINE_NAME
                return self.send_json(res)
            if u.path == "/api/doc":
                doc = self.read_json()
                os.makedirs(DOC_DIR, exist_ok=True)
                p = self.doc_path(q)
                tmp = p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh, indent=1)
                os.replace(tmp, p)
                return self.send_json({"ok": True})
            if u.path == "/api/rename":
                src = self.doc_path({"name": q.get("from", [""])})
                dst = self.doc_path({"name": q.get("to", [""])})
                if os.path.exists(dst):
                    return self.send_json({"error": "A document with that name already exists"}, 409)
                if os.path.exists(src):
                    os.replace(src, dst)
                return self.send_json({"ok": True})
            if u.path == "/api/export":
                return self.export(self.read_json())
            return self.send_json({"error": "unknown endpoint"}, 404)
        except Exception as e:
            traceback.print_exc()
            return self.send_json({"error": str(e)}, 500)

    def export(self, req):
        if MOCK:
            return self.send_json({"error": "Export needs the FreeCAD engine"}, 400)
        fmt = req.get("format", "step").lower()
        shape = engine.build_part_shape(req.get("features", []), req.get("part"))
        if shape is None:
            return self.send_json({"error": "Part not found"}, 404)
        ext = {"step": ".step", "stl": ".stl"}[fmt]
        fd, path = tempfile.mkstemp(suffix=ext)
        os.close(fd)
        try:
            if fmt == "step":
                shape.exportStep(path)
            else:
                import MeshPart
                mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.05, AngularDeflection=0.2)
                mesh.write(path)
            with open(path, "rb") as fh:
                body = fh.read()
        finally:
            os.remove(path)
        name = re.sub(r"[^\w\- ]", "_", req.get("name") or "part") + ext
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    srv = HTTPServer(("127.0.0.1", PORT), Handler)  # single-threaded: OCCT is not thread-safe
    srv.timeout = 5
    print("Strata engine (%s %s) on http://127.0.0.1:%d" % (ENGINE_NAME, ENGINE_VERSION, PORT), flush=True)
    try:
        while True:
            srv.handle_request()
            if IDLE_EXIT and time.time() - last_ping[0] > IDLE_SECONDS:
                print("No Strata window for %ds, stopping." % IDLE_SECONDS, flush=True)
                break
    except KeyboardInterrupt:
        pass
    srv.server_close()


main()
