"""FreeCAD's element names, which Groma does not use (see drop_names)."""


def drop_names(shape):
    """Forget FreeCAD's element names on a shape (in place) and return it.

    FreeCAD names every face, edge and vertex after the operations that made it, for its own document references.
    Groma finds geometry by position, so it never reads them, and outside a FreeCAD document the names are not
    shortened: each boolean on the same part roughly doubles the longest one. After 17 boolean features it was 22
    million characters, and the next boolean took 1.6 s instead of 0.01 s. Call this on any result that later
    operations build on."""
    try:
        shape.ElementMap = {}
    except Exception:      # a FreeCAD without element names (before 1.0)
        pass
    return shape
