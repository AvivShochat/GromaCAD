"""Libraries plugin, engine side: the 'standard' Part Design feature (a standard part built from the ISO tables in
standards.py), the catalogue route GET/POST /api/p/libraries/catalog, and the "standards" service the core's agent
tools use (list_library, create_library_item)."""
from . import standards


def register(groma):
    @groma.feature("standard")
    def build_standard(ctx, f):
        """a standard part from the catalogue for Library tabs"""
        from groma_sdk import set_face_colours     # FreeCAD only: the rebuild imports it, never the mock engine
        try:
            shape, cols, name = standards.build(f)
        except ValueError as e:
            raise groma.FeatureError(str(e))
        pid = "%s.0" % f["id"]
        ctx.add_part(pid, shape)
        ctx.part_default_names[pid] = f.get("partName") or name
        if cols and len(cols) == len(shape.Faces):
            set_face_colours(shape, cols)

    @groma.route("catalog")
    def catalog(req):
        return {"catalog": standards.catalog()}

    groma.provide("standards", standards)
    groma.tab_kind("library", "Library")
