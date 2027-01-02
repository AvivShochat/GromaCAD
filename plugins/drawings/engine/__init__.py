"""Drawings plugin, engine side: lays out a Drawing tab's views with FreeCAD's TechDraw hidden-line projection
(drawing.py), renders it for the window (POST /api/p/drawings/render), exports PDF / DXF / SVG
(POST /api/p/drawings/export), offers the "drawings" service (the core's Host.drawing / export_drawing) and
registers the drawing agent tools (agent_tools.py)."""
import re
from types import SimpleNamespace

from . import drawing


def register(groma):
    def result(doc, tab_id, pick=None):
        import agent
        if groma.mock:
            raise agent.AgentError("Drawings need the FreeCAD engine (the server is running with --mock)")
        tab = next((t for t in doc.get("tabs", []) if t.get("id") == tab_id or t.get("name") == tab_id), None)
        if tab is None or tab.get("type") != "drawing":
            raise agent.AgentError("Drawing %r not found" % tab_id)
        if groma.engine_lock is not None:
            groma.engine_lock.label("drawing")
        return tab, drawing.compose(doc, tab, groma.service("geometry"), lists=groma.service("partslist"), pick=pick)

    def file(doc, tab_id, fmt):
        """-> (bytes, file name)"""
        import agent
        tab, r = result(doc, tab_id)
        fmt = (fmt or "pdf").lower()
        title = (tab.get("title") or {}).get("title") or tab.get("name") or "Drawing"
        if fmt == "pdf":
            body = drawing.to_pdf(r, title)
        elif fmt == "svg":
            body = drawing.to_svg(r).encode("utf-8")
        elif fmt == "dxf":
            body = drawing.to_dxf(r)
        else:
            raise agent.AgentError("Unknown drawing format %r (use pdf, dxf or svg)" % fmt)
        return body, re.sub(r"[^\w\- ]", "_", tab.get("name") or "Drawing") + "." + fmt

    groma.provide("drawings", SimpleNamespace(result=result, file=file, DrawingError=drawing.DrawingError))

    @groma.route("render", methods=("POST",), geometry=True)
    def render(req):
        import agent
        body = req.json()
        try:
            _, r = result(body.get("doc") or {}, body.get("tab"))
        except (agent.AgentError, drawing.DrawingError) as e:
            return {"error": str(e)}
        out = {k: r[k] for k in ("W", "H", "size", "scale", "angle", "views", "items", "errors", "dims", "tips", "tb", "plAt")}
        out["svg"] = drawing.to_svg(r, interactive=True)
        return out

    @groma.route("pick", methods=("POST",), geometry=True)
    def pick(req):
        """the part seen at a point of a view: a balloon put there by hand stays with it"""
        import agent
        body = req.json()
        try:
            return {"part": result(body.get("doc") or {}, body.get("tab"), (body.get("view"), body.get("p")))[1]["picked"]}
        except (agent.AgentError, drawing.DrawingError) as e:
            return {"error": str(e)}

    @groma.route("export", methods=("POST",), geometry=True)
    def export(req):
        import agent
        body = req.json()
        try:
            data, name = file(body.get("doc") or {}, body.get("tab"), body.get("format"))
        except (agent.AgentError, drawing.DrawingError) as e:
            return {"error": str(e)}, 400
        ctype = {"pdf": "application/pdf", "svg": "image/svg+xml", "dxf": "application/dxf"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
        return groma.Response(data, ctype, headers={"Content-Disposition": 'attachment; filename="%s"' % name})

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)

    groma.tab_kind("drawing", "Drawing")
