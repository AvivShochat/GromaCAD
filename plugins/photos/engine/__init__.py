"""Photos plugin, engine side: the Photo feature (builder.py: picture, relief, cut-out), reading picture files (raster.py),
the address the window loads a picture from, and the add_photo agent tool (agent_tools.py).

FreeCAD is imported only when a feature is built, so the plugin also loads in the mock engine."""
import os
import re


def register(groma):
    def build(ctx, f):
        from . import builder
        builder.build(ctx, f)

    def mock(ctx, f):
        """The mock engine shows the picture, on flat faces; a relief needs the real one."""
        ref = (f.get("faces") or [None])[0]
        if not f.get("file"):
            raise groma.FeatureError("Select a picture to put on the part")
        if not ref:
            raise groma.FeatureError("Select the face to put the picture on")
        part = ctx.parts.get(ref["part"])
        if not part:
            raise groma.FeatureError("Missing reference: part was deleted")
        n, o = ref["n"], ref["c"]
        up = (0, 0, 1) if abs(n[2]) < 0.9 else (0, 1, 0)
        k = sum(a * b for a, b in zip(up, n))
        y = [a - b * k for a, b in zip(up, n)]
        s = sum(a * a for a in y) ** 0.5
        y = [a / s for a in y]
        x = [y[1] * n[2] - y[2] * n[1], y[2] * n[0] - y[0] * n[2], y[0] * n[1] - y[1] * n[0]]
        V = part["verts"]
        at = lambda ax: [sum((V[i + j] - o[j]) * ax[j] for j in range(3)) for i in range(0, len(V), 3)]
        w = float(f.get("width") or 40)
        ctx.add_picture(f["id"], ref["part"], {
            "map": "plane", "o": o, "x": x, "y": y, "n": n, "dx": float(f.get("x") or 0), "dy": float(f.get("y") or 0), "angle": float(f.get("angle") or 0),
            "part": ref["part"], "file": os.path.basename(f["file"]), "w": w, "h": w / float(f.get("aspect") or 1), "mirror": bool(f.get("mirror")),
            "oval": f.get("outline") == "oval", "opacity": 1, "lo": -0.02, "hi": 0.02, "room": [min(at(x)), max(at(x)), min(at(y)), max(at(y))], "shown": True})

    groma.feature("photo", build, mock=mock)

    def image(req):
        """The picture of a Photo feature, for the 3D view: GET /api/p/photos/image?file=<name in documents/_files>"""
        name = os.path.basename(req.arg("file") or "")
        path = os.path.join(groma.files_dir, name)
        if not re.fullmatch(r"[\w.\- ]+\.png", name) or not os.path.isfile(path):
            return {"error": "No such picture"}, 404
        with open(path, "rb") as fh:
            return groma.Response(fh.read(), "image/png")

    groma.route("image", image, methods=("GET",))

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)
