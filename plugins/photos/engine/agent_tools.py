"""Agent tool of the Photos plugin: add_photo."""
import base64
import os

from groma_sdk import FACES, PART, AgentError, Session, next_name, uid

LIMIT = 60 * 1024 * 1024


def _data(host, a):
    # A file on this computer is read through the host, which keeps it to a path outside GromaCAD's own folders;
    # a url is fetched through the host, which only allows the public internet (no local / private addresses).
    if a.get("path"):
        p, data = host.read_agent_file(a["path"], limit=LIMIT)
        return data, os.path.basename(p)
    if a.get("url"):
        data = host.fetch_url(a["url"], timeout=60, limit=LIMIT)
        return data, a.get("filename") or os.path.basename(str(a["url"]).split("?")[0]) or "picture"
    if a.get("data_base64"):
        return base64.b64decode(a["data_base64"]), a.get("filename") or "picture"
    raise AgentError("Give path, url or data_base64")


def add_photo(host, a):
    s = Session(host, a)
    refs = s.face_refs(a.get("part"), a["face"])
    data, fname = _data(host, a)
    if len(data) > LIMIT:
        raise AgentError("That picture is over 60 MB")
    from . import raster            # needs numpy, which the mock engine may not have
    png = raster.to_png(data, fname)
    stored = host.store_import(os.path.splitext(fname)[0] + ".png", png)
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    look = a.get("look") or "relief"
    sharp = look == "cut"
    f = {"id": uid("F"), "type": "photo", "name": a.get("name") or next_name(s.studio, "Photo"), "file": stored["file"], "label": fname,
         "aspect": w / h, "faces": refs, "style": a.get("style") or "wrap", "look": look, "op": "remove" if a.get("engrave") else "add",
         "width": float(a.get("width") or 40), "x": float(a.get("x") or 0), "y": float(a.get("y") or 0), "angle": float(a.get("angle") or 0),
         "mirror": bool(a.get("mirror")), "depth": float(a.get("depth") or 1), "base": float(a.get("lowest") or 0.2), "invert": bool(a.get("invert")),
         "contrast": True, "smooth": float(a.get("smooth") or 0), "detail": int(a.get("detail") or 0), "outline": "oval" if a.get("oval") else "full",
         "threshold": float(a.get("threshold") or 50), "colours": bool(a.get("show_colours"))}
    if sharp and f["base"] >= f["depth"]:
        f["base"] = f["depth"] / 2
    if isinstance(a.get("at"), (list, tuple)):
        f["at"] = [float(x) for x in a["at"]]
    out = s.add_feature(f)
    if isinstance(out, dict):
        out["picture_size"] = [f["width"], round(f["width"] * h / w, 3)]
    return out


N = {"type": "number"}
TOOLS = [(
    "add_photo",
    "Put a picture (photo, logo) on a face of a part. look: 'relief' (default: shades become heights, for 3D printing), 'cut' (a sharp "
    "shape from the dark part, for logos and line art) or 'picture' (only shown on the surface, the shape stays as it is). engrave "
    "sinks it in instead of raising it. Bright is high (or deep) in a relief; invert swaps that, e.g. for a lithophane, where dark must "
    "be thick. style 'wrap' (default) rolls it around a cylinder or cone, 'project' puts it straight onto any face, also several at once. "
    "Width is in mm, the height follows the picture; x, y move it from the middle of the face, angle turns it. Transparent parts of a PNG "
    "stay empty. The file: path (on this computer), url, or data_base64 + filename. Check the result with screenshot.",
    {"path": {"type": "string"}, "url": {"type": "string"}, "data_base64": {"type": "string"}, "filename": {"type": "string"}, "part": PART, "face": FACES,
     "look": {"type": "string", "enum": ["relief", "cut", "picture"]}, "engrave": {"type": "boolean"}, "style": {"type": "string", "enum": ["wrap", "project"]},
     "width": N, "x": N, "y": N, "angle": N, "mirror": {"type": "boolean"}, "depth": {"type": "number", "description": "Full height or depth, mm (default 1)"},
     "lowest": {"type": "number", "description": "Relief: height or depth of the lowest shade, mm (default 0.2)"}, "invert": {"type": "boolean"},
     "smooth": {"type": "number", "description": "Smooth out details smaller than this, mm"},
     "detail": {"type": "integer", "description": "Relief: points along the longer side, 0 = automatic, up to 320"},
     "oval": {"type": "boolean", "description": "Cut the picture to an oval"}, "threshold": {"type": "number", "description": "Cut: what counts as dark, 0..100 (default 50)"},
     "show_colours": {"type": "boolean", "description": "Also show the picture's colours on a relief"},
     "at": {"type": "array", "items": N, "description": "A point [x,y,z] on a curved face to put it at"}, "name": {"type": "string"}},
    ["face"], add_photo)]
