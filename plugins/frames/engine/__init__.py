"""Frames plugin, engine side: the Frame feature (beams from standard profiles along sketch lines and edges: profiles.py,
plan.py, build.py), the cut list (cutlist.py) and the agent tools (agent_tools.py).

FreeCAD is imported only when a frame is built, so the plugin also loads in the mock engine."""
import math

from . import cutlist, profiles


def register(groma):
    @groma.feature("beamFrame")
    def build_frame(ctx, f):
        from . import build
        build.f_beamFrame(ctx, f)

    @groma.route("catalog")
    def catalog(req):
        return {"kinds": profiles.catalog(), "materials": [list(m) for m in profiles.MATERIALS]}

    @groma.route("section", methods=("POST",))
    def section(req):
        """outline, size and weight of a profile for the dialog"""
        f = req.json()
        try:
            pr = profiles.resolve(f)
        except profiles.ProfileError as e:
            return {"error": str(e)}
        if "loops" not in pr:
            return {"name": pr["name"]}
        pts = [(-x if f.get("mirror") else x, y) for x, y in profiles.points(pr["loops"][0])]
        a = math.radians(float(f.get("angle") or 0))
        pts = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in pts]
        box = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
        rho = profiles.DENSITY.get(f.get("material") or "STEEL", 0.0)
        return {"name": pr["name"], "standard": pr["standard"], "path": profiles.svg_path(pr["loops"]), "box": [round(v, 3) for v in box],
                "kgPerM": round(profiles.area(pr["loops"]) * rho / 1000.0, 3)}

    @groma.route("cutlist", methods=("POST",))
    def cut_list(req):
        b = req.json()
        return cutlist.make(b.get("beams") or [], b.get("stock"), b.get("kerf"))

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)
