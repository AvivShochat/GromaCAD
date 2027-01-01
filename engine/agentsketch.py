"""AI agent tools for what goes into a sketch from a file: a DXF drawing, and pictures to trace.
agent.py loads this at its end."""
import base64
import math
import os
import struct
import urllib.request

from agent import PLANE, AgentError, Session, SketchBuilder, next_name, tool, uid
from usererror import UserError

FILE = {"path": {"type": "string", "description": "A file on this computer"}, "url": {"type": "string"}, "data_base64": {"type": "string"},
        "filename": {"type": "string"}}
N = {"type": "number"}
PX = {"type": "array", "items": N, "description": "[across, down] in pixels from the picture's top left corner"}


def file_data(a, limit_mb, kind):
    """-> (bytes, file name)"""
    limit = limit_mb << 20
    if a.get("path"):
        p = os.path.expanduser(os.path.expandvars(a["path"]))
        if not os.path.isfile(p):
            raise AgentError("No file at %s" % p)
        with open(p, "rb") as fh:
            data, name = fh.read(limit + 1), os.path.basename(p)
    elif a.get("url"):
        if not str(a["url"]).lower().startswith(("http://", "https://")):
            raise AgentError("The url must start with http:// or https://")
        req = urllib.request.Request(a["url"], headers={"User-Agent": "GromaCAD"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(limit + 1)
        except OSError as e:
            raise AgentError("The %s could not be downloaded: %s" % (kind, e))
        name = a.get("filename") or os.path.basename(a["url"].split("?")[0]) or kind
    elif a.get("data_base64"):
        try:
            data, name = base64.b64decode(a["data_base64"]), a.get("filename") or kind
        except ValueError:
            raise AgentError("data_base64 is not valid base64")
    else:
        raise AgentError("Give path, url or data_base64")
    if len(data) > limit:
        raise AgentError("That %s is over %d MB" % (kind, limit_mb))
    return data, name


def the_sketch(s, a):
    """The sketch a call is about: an existing one, or a new one on 'plane' -> (feature, is it new)"""
    if a.get("sketch"):
        f = s.find_feature(a["sketch"])
        if f["type"] != "sketch":
            raise AgentError("%r is not a sketch" % a["sketch"])
        return f, False
    if not a.get("plane"):
        raise AgentError("Give sketch (an existing one), or plane for a new one")
    plane, _ = s.plane_ref(a["plane"])
    return {"id": uid("F"), "type": "sketch", "name": a.get("name") or next_name(s.studio, "Sketch"), "plane": plane,
            "sketch": SketchBuilder().result(), "visible": True}, True


# ------------------------------------------------------------------ DXF
def _layers(d, want):
    if want is None:
        return None
    names = [q["name"] for q in d.layers]
    out = []
    for w in [want] if isinstance(want, str) else want:
        hit = [i for i, n in enumerate(names) if n == w] or [i for i, n in enumerate(names) if n.lower() == str(w).lower()]
        if not hit:
            raise AgentError("No layer %r in this drawing. Layers: %s" % (w, ", ".join(names)))
        out += hit
    return out


@tool("import_dxf", "Bring a DXF drawing into a sketch as real sketch geometry: lines, arcs, circles, ellipses and splines that can be dimensioned, "
      "trimmed and extruded. Blocks are resolved; texts, dimensions and hatches are left out (left_out says how many). Give the file as path, "
      "url, or data_base64 + filename, and either sketch (adds to it) or plane (a new sketch). look_only: true only reads the file and lists its "
      "layers, units and size: call that first for a drawing you don't know. The answer gives the regions to extrude and the loose ends, where an "
      "outline is not closed: raise join a little to close small gaps. The geometry has no dimensions yet. DWG must be saved as DXF first.",
      dict(FILE, sketch={"type": "string"}, plane=PLANE, name={"type": "string", "description": "Name of the new sketch"},
           look_only={"type": "boolean"},
           layers={"type": "array", "items": {"type": "string"}, "description": "Layer names. Default: those switched on in the drawing"},
           units={"type": "string", "enum": ["mm", "cm", "m", "in", "ft"], "description": "What one unit in the file is. Default: what the file says, else mm"},
           placement={"type": "string", "enum": ["file", "center", "corner"], "description": "What goes to x, y: the file's own origin, the middle of the "
                      "drawing, or its lower left corner. Default: file, or center when the drawing lies far from its origin"},
           x=N, y=N, angle=dict(N, description="Turn, degrees"),
           join=dict(N, description="Ends closer than this many mm become one point (default 0.01)"),
           level={"type": "boolean", "description": "Horizontal and Vertical constraints on level lines (default true)"},
           dashed={"type": "string", "enum": ["construction", "line", "leave out"], "description": "Dashed and centre lines (default construction)"}))
def t_import_dxf(host, a):
    import dxf
    data, fname = file_data(a, dxf.MAX_MB, "drawing")
    try:
        _, d = dxf.keep(data)
        about = d.about()
        info = {"file": fname, "units": about["units"] or "not given in the file (mm assumed)", "left_out": about["left_out"],
                "layers": [{"name": q["name"], "lines": q["count"], "on": q["shown"]} for q in about["layers"]]}
        if about["damaged"]:
            info["damaged"] = about["damaged"]
        if a.get("look_only"):
            return dict(info, size_in_file_units=about["size"], dashed=about["dashed"])
        s = Session(host, a)
        f, new = the_sketch(s, a)
        opts = {"layers": _layers(d, a.get("layers")), "units": a.get("units"), "place": a.get("placement"), "x": a.get("x") or 0, "y": a.get("y") or 0,
                "angle": a.get("angle") or 0, "join": a.get("join") or 0.01, "level": a.get("level") is not False, "dashed": a.get("dashed") or "construction"}
        got = d.sketch(**opts)
    except UserError as e:
        raise AgentError(str(e))
    if not got["count"]:
        raise AgentError("There is nothing to import on those layers. Layers: %s" % ", ".join("%s (%d)" % (q["name"], q["count"]) for q in about["layers"]))
    sk, add = f["sketch"], got["sketch"]
    if len(sk["curves"]) + len(add["curves"]) > dxf.MAX_SKETCH:
        raise AgentError("The sketch would have more than %d curves. Use a new sketch, or fewer layers" % dxf.MAX_SKETCH)
    f["sketch"] = dict(sk, points={**sk["points"], **add["points"]}, curves=sk["curves"] + add["curves"], cons=sk["cons"] + add["cons"])
    out = put(s, f, new, sk)
    _, regs = s.sketch_regions(f["id"])
    out["region_count"] = len(regs)
    out["regions"] = [{k: v for k, v in r.items() if k != "_r"} for r in regs[:60]]
    out.update(info, imported=got["count"], size=[round(v, 3) for v in got["size"]], loose_ends=len(got["loose"]))
    if got["loose"]:
        out["loose_ends_at"] = [[round(v, 3) for v in p] for p in got["loose"][:20]]
    return out


def put(s, f, new, old):
    """Save a new or changed sketch -> the usual summary"""
    if new:
        return s.add_feature(f)
    res = s.result(refresh=True)
    if f["id"] in res.get("errors", {}):
        f["sketch"] = old
        raise AgentError("Sketch failed: " + res["errors"][f["id"]])
    s.save()
    return s.summary(feature=f)


# ------------------------------------------------------------------ pictures to trace
def jpeg(data):
    """A JPEG without what it says about its owner and place -> (bytes, width, height as shown). Nothing is compressed again."""
    out, i, w, h, way = [b"\xff\xd8"], 2, 0, 0, 1
    while i + 4 <= len(data) and data[i] == 0xFF:
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        n = struct.unpack(">H", data[i + 2:i + 4])[0]
        seg = data[i:i + 2 + n]
        if n < 2 or len(seg) < 2 + n:
            break
        if m == 0xDA:            # the picture itself: the rest of the file
            if not w or not h:
                break
            if way != 1:         # only which way up it is
                out.insert(1, b"\xff\xe1\x00\x22Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01" + struct.pack(">H", way) + b"\0\0\0\0\0\0")
            end = data.rfind(b"\xff\xd9")
            return b"".join(out) + (data[i:end + 2] if end > i else data[i:] + b"\xff\xd9"), *((h, w) if way >= 5 else (w, h))
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC) and n >= 7:
            h, w = struct.unpack(">HH", seg[5:9])
        if m == 0xE1 and seg[4:10] == b"Exif\0\0":
            way = _way_up(seg[10:]) or way
        if not (0xE0 < m <= 0xEF or m == 0xFE) or (m == 0xE2 and seg[4:16] == b"ICC_PROFILE\0") or (m == 0xEE and seg[4:9] == b"Adobe"):
            out.append(seg)
        i += 2 + n
    raise AgentError("This JPEG is damaged")


def _way_up(t):
    try:
        e = {b"II": "<", b"MM": ">"}[t[:2]]
        at = struct.unpack(e + "I", t[4:8])[0]
        for k in range(min(struct.unpack(e + "H", t[at:at + 2])[0], 200)):
            tag, _, _, v = struct.unpack(e + "HHIH", t[at + 2 + 12 * k:at + 12 + 12 * k])
            if tag == 0x112:
                return v if 1 <= v <= 8 else None
    except (KeyError, struct.error):
        pass
    return None


def png(data):
    """A PNG without its texts -> (bytes, width, height)"""
    out, i, size = [data[:8]], 8, None
    while i + 12 <= len(data):
        n, kind = struct.unpack(">I", data[i:i + 4])[0], data[i + 4:i + 8]
        if i + 12 + n > len(data):
            break
        if kind == b"IHDR" and n == 13:
            size = struct.unpack(">II", data[i + 8:i + 16])
        if kind not in (b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"):
            out.append(data[i:i + 12 + n])
        i += 12 + n
        if kind == b"IEND" and size and min(size) > 0:
            return b"".join(out), *size
    raise AgentError("This PNG is damaged")


def _pixel(p, q, size):
    """A pixel of the picture -> where it lies from its middle, in the sketch's directions"""
    w, h = p["w"], p["w"] / p["aspect"]
    u, v = (float(q[0]) / size[0] - 0.5) * w, (0.5 - float(q[1]) / size[1]) * h
    c, s = math.cos(math.radians(p["angle"])), math.sin(math.radians(p["angle"]))
    return u * c - v * s, u * s + v * c


@tool("trace_picture", "Put a picture (photo, scan, drawing) behind a sketch to trace it, or change or remove one. It is only a guide: it makes no geometry "
      "and is shown while the sketch is open. Give sketch, or plane for a new empty sketch, and the file (PNG or JPG) as path, url, or data_base64 "
      "+ filename. Real size: width in mm, or known_length, two pixels whose real distance you know. x, y is where the middle of the picture goes, or "
      "the pixel in 'pixel' (e.g. the centre of a hole at 0, 0). Without a file it changes the picture already there (picture: its id, when the "
      "sketch has several). The answer lists the sketch's pictures with the sketch coordinates of their corners and mm per pixel, so that a point "
      "seen in the picture can be turned into sketch coordinates for create_sketch-like entities. To see it: run_window_command 'edit' with "
      "{'feature': sketch}, then screenshot.",
      dict(FILE, sketch={"type": "string"}, plane=PLANE, name={"type": "string", "description": "Name of the new sketch"},
           picture={"type": "string", "description": "Id of the picture to change"}, width=dict(N, description="mm"),
           known_length={"type": "object", "properties": {"from": PX, "to": PX, "mm": N}, "required": ["from", "to", "mm"]},
           x=N, y=N, pixel=PX, angle=dict(N, description="Turn, degrees counter-clockwise"),
           opacity=dict(N, description="0.05 (faint) to 1 (default 0.6)"), hidden={"type": "boolean"}, remove={"type": "boolean"}))
def t_trace_picture(host, a):
    s = Session(host, a)
    f, new = the_sketch(s, a)
    old = f["sketch"]
    pics = [dict(p) for p in old.get("pictures") or []]
    if a.get("path") or a.get("url") or a.get("data_base64"):
        if a.get("remove") or a.get("picture"):
            raise AgentError("Give a file to add a picture, or picture to change one, not both")
        data, fname = file_data(a, 60, "picture")
        if data[:3] == b"\xff\xd8\xff":
            (data, w, h), ext = jpeg(data), ".jpg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            (data, w, h), ext = png(data), ".png"
        else:
            raise AgentError("Only PNG and JPG pictures can be used here. Save it as one of those first")
        stored = host.store_import(os.path.splitext(fname)[0] + ext, data)
        p = {"id": uid("i"), "file": stored["file"], "label": fname, "aspect": w / h, "px": [w, h], "x": 0.0, "y": 0.0, "w": 100.0, "angle": 0.0, "opacity": 0.6}
        pics.append(p)
    else:
        if not pics:
            raise AgentError("This sketch has no picture yet. Give a file: path, url or data_base64")
        hit = [p for p in pics if a["picture"] in (p["id"], p.get("label"))] if a.get("picture") else pics
        if len(hit) != 1:
            raise AgentError("Which picture? " + ", ".join("%s (%s)" % (p["id"], p.get("label")) for p in pics))
        p = hit[0]
        if a.get("remove"):
            pics.remove(p)
    if not a.get("remove"):
        _change(p, a)
    f["sketch"] = dict(old, pictures=pics)
    if not pics:
        del f["sketch"]["pictures"]
    out = put(s, f, new, old)
    out["pictures"] = [_about(p) for p in pics]
    return out


def _change(p, a):
    size = p.get("px") or [1000 * p["aspect"], 1000]
    for k in ("known_length", "pixel"):
        if a.get(k) and not p.get("px"):
            raise AgentError("The size of this picture in pixels is not known. Use width, x and y")
    at = a.get("pixel")
    if a.get("angle") is not None:
        p["angle"] = math.remainder(float(a["angle"]), 360)
    keep = [p["x"], p["y"]]
    if a.get("width") is not None:
        p["w"] = float(a["width"])
    elif a.get("known_length"):
        k = a["known_length"]
        d = math.hypot(float(k["to"][0]) - float(k["from"][0]), float(k["to"][1]) - float(k["from"][1]))
        if not d > 0:
            raise AgentError("known_length needs two different pixels")
        p["w"] = float(k["mm"]) / d * size[0]
    if not 0 < p["w"] < 1e6:
        raise AgentError("The picture's width must be more than 0 and below 1 km, not %g mm" % p["w"])
    off = _pixel(p, at, size) if at else (0.0, 0.0)
    for i, k in enumerate("xy"):
        v = a.get(k)
        p[k] = float(v if v is not None else 0) - off[i] if at or v is not None else keep[i]
    if a.get("opacity") is not None:
        p["opacity"] = min(1.0, max(0.05, float(a["opacity"])))
    if a.get("hidden") is not None:
        p.pop("hidden", None)
        if a["hidden"]:
            p["hidden"] = True
    if not all(math.isfinite(p[k]) for k in ("x", "y", "w", "angle")):
        raise AgentError("x, y and angle must be ordinary numbers")


def _about(p):
    size = p.get("px")
    w, h = size or (1, 1)
    corner = lambda q: [round(p["x"] + _pixel(p, q, (w, h))[0], 4), round(p["y"] + _pixel(p, q, (w, h))[1], 4)]
    return dict({"id": p["id"], "label": p.get("label"), "width": round(p["w"], 4), "height": round(p["w"] / p["aspect"], 4), "angle": p["angle"],
                 "opacity": p["opacity"], "middle": [p["x"], p["y"]], "top_left": corner((0, 0)), "top_right": corner((w, 0)), "bottom_left": corner((0, h))},
                **({"pixels": size, "mm_per_pixel": p["w"] / w} if size else {}), **({"hidden": True} if p.get("hidden") else {}))
