"""Organic shapes plugin, engine side: the "organic" feature (a flat face sculpted in the window, plugins/organic/ui).

grid.py turns the sculpted grid into a surface (numpy only), builder.py puts that surface into the exact part (FreeCAD,
imported only when a feature is built)."""


def register(groma):
    @groma.feature("organic")
    def build(ctx, f):
        from . import builder
        builder.f_organic(ctx, f)
