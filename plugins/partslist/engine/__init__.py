"""Parts lists plugin, engine side: the rows of an assembly's parts list (rows.py), for the window (POST
/api/p/partslist/rows), as a spreadsheet (POST /api/p/partslist/export, sheet.py), for drawings (the "partslist"
service) and for AI agents (agent_tools.py)."""
from types import SimpleNamespace

from . import rows, sheet


def register(groma):
    def build(doc, tab, parts_of):
        svc = groma.service("standards")          # the Libraries plugin; without it standard parts are just parts
        return rows.build(doc, tab, parts_of, svc.catalog() if svc else [])

    def asked(req):
        """{doc, tab, parts: {studio id: [its rebuilt parts]}}: the window already has the sizes and volumes"""
        body = req.json()
        have = body.get("parts") or {}
        return body, build(body.get("doc") or {}, body.get("tab"), have.get)

    @groma.route("rows", methods=("POST",))
    def route_rows(req):
        return asked(req)[1]

    @groma.route("export", methods=("POST",))
    def route_export(req):
        body, out = asked(req)
        data, ctype, _ = sheet.write(out, body.get("format"))
        return groma.Response(data, ctype, headers={"Content-Disposition": "attachment"})      # the window names the file

    groma.provide("partslist", SimpleNamespace(build=build, cells=rows.cells, COLUMNS=rows.COLUMNS))

    from . import agent_tools
    for name, description, props, required, fn in agent_tools.make(build):
        groma.agent_tool(name, description, props, required, fn=fn)
