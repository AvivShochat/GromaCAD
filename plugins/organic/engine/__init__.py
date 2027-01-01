"""Organic shapes plugin, engine side: the "organic" feature (a flat face sculpted in the window, plugins/organic/ui).

grid.py turns the sculpted grid into a surface (numpy only), builder.py puts that surface into the exact part (FreeCAD,
imported only when a feature is built). brushes.py and agent_tools.py are the same brushes for AI agents (sculpt)."""


def register(groma):
    @groma.feature("organic")
    def build(ctx, f):
        from . import builder
        builder.f_organic(ctx, f)

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)
