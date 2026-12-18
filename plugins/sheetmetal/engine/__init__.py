"""Sheet metal plugin, engine side: the Base flange, Edge flange, Fold and Flat pattern features (builders.py, with the
sheet model and unfolding in sheetmetal.py), the "sheetmetal" service the core uses to cut holes into a sheet, describe
a sheet part and draw its flat pattern (SVG / DXF / JSON), and the sheet metal agent tools (agent_tools.py).

FreeCAD is imported only when a feature is built, so the plugin also loads in the mock engine (where its features
say they need the FreeCAD engine)."""
from types import SimpleNamespace


def _builders():
    from . import builders
    return builders


def _sm():
    from . import sheetmetal
    return sheetmetal


def register(groma):
    for ftype in ("sheetBase", "sheetFlange", "sheetBend", "flatPattern"):
        groma.feature(ftype, (lambda name: lambda ctx, f: getattr(_builders(), name)(ctx, f))("f_" + ftype))

    def cut(ctx, pid, m, tool):
        """Extrude remove on a sheet part: the hole goes into the sheet model, so it unfolds with the part."""
        _builders().set_sheet(ctx, pid, _sm().cut(m, tool))

    def summary(m):
        return _sm().summary(m)

    def flat(m, fmt="json", name="Flat pattern"):
        sm = _sm()
        data = sm.flat_data(m)
        if fmt == "svg":
            return sm.to_svg(data, name)
        if fmt == "dxf":
            return sm.to_dxf(data)
        return data

    groma.provide("sheetmetal", SimpleNamespace(cut=cut, summary=summary, flat=flat))

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)
