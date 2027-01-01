"""Work on finished models that can take long: measuring, design checks, exports, a plugin's drawings. Plain data in, plain
data out. It runs in the builder process (builder.py), so the engine keeps answering; without one the engine calls these
functions itself, holding its lock. The geometry of the checks is in analysis.py and motion.py."""
import base64
import hashlib
import json
import os

import FreeCAD

import agent
import analysis
import incontext
import plugins
import progress
import regen as engine


def matrix(m, col_major):
    if not m:
        return FreeCAD.Matrix()
    if col_major:      # three.js Matrix4.elements
        return FreeCAD.Matrix(m[0], m[4], m[8], m[12], m[1], m[5], m[9], m[13], m[2], m[6], m[10], m[14], 0, 0, 0, 1)
    return FreeCAD.Matrix(*[v for r in m[:3] for v in r], 0, 0, 0, 1)      # [[r0],[r1],[r2],[r3]]


def placed(shape, m, col_major):
    M = matrix(m, col_major)
    shape = shape.copy()
    shape.transformShape(M, True)
    return shape


_CHECK_STUDIOS = {}   # feature list -> rebuilt Studio, so checking again (or checking several instances) skips the rebuild


def built(features, rollback=None):
    key = json.dumps([features, rollback], sort_keys=True)
    st = _CHECK_STUDIOS.pop(key, None) or engine.Studio(features, rollback).run()
    _CHECK_STUDIOS[key] = st
    while len(_CHECK_STUDIOS) > 8:
        _CHECK_STUDIOS.pop(next(iter(_CHECK_STUDIOS)))
    return st


def measure(sel):
    r = lambda v: round(float(v), 4)
    shapes, out = [], {"items": []}
    for b in sel:
        st = engine.Studio(b["features"]).run()
        sh = st.parts.get(b["part"])
        if sh is None:
            raise agent.AgentError("%s has no geometry" % b["name"])
        if b.get("matrix"):
            sh = placed(sh, b["matrix"], False)
        shapes.append(sh)
        bb = sh.BoundBox
        d = {"name": b["name"], "volume_mm3": r(engine.part_volume(sh)), "area_mm2": r(engine.part_area(sh)),
             "bbox_min": [r(bb.XMin), r(bb.YMin), r(bb.ZMin)], "bbox_max": [r(bb.XMax), r(bb.YMax), r(bb.ZMax)],
             "size": [r(bb.XLength), r(bb.YLength), r(bb.ZLength)]}
        try:
            c = engine.part_center(sh)
            d["center_of_mass"] = [r(c.x), r(c.y), r(c.z)]
        except Exception:
            pass
        out["items"].append(d)
    if len(shapes) == 2:
        dist, pts, _ = shapes[0].distToShape(shapes[1])
        out["min_distance_mm"] = r(dist)
        if pts:
            out["closest_points"] = [[r(v) for v in pts[0][0]], [r(v) for v in pts[0][1]]]
        if dist < 1e-6:
            try:
                com = shapes[0].common(shapes[1])
                out["overlap_volume_mm3"] = r(engine.part_volume(com)) if com.Solids else 0.0
            except Exception:
                pass
            out["note"] = "Touching" if not out.get("overlap_volume_mm3") else "Overlapping"
    return out


def measure_refs(items):
    """Exact min distance between two picks of the Measure panel. Each item: {features, rollback, part,
    kind: face|edge|vertex|part, index, point (vertex, part coordinates), matrix (three.js, column-major),
    area / len (what the window shows, to be sure the index still names the same face or edge)}.
    -> {min, a, b} or {error}"""
    if len(items) != 2:
        return {"error": "Pick two things to measure between"}
    import Part
    shapes = []
    for it in items:
        st = built(it.get("features", []), it.get("rollback"))
        sh = st.parts.get(it.get("part"))
        if sh is None:
            return {"error": "The part is gone"}
        k = it.get("kind")
        if k == "face":
            i = int(it.get("index", -1))
            if not 0 <= i < len(sh.Faces):
                return {"error": "No such face"}
            s = sh.Faces[i]
            off = lambda a: abs(a - it["area"]) > 1e-3 * max(1.0, it["area"])
            if it.get("area") is not None and off(s.Area) and off(engine.part_area(s)):      # a rough first look shows the kernel's area
                return {"error": "The face changed"}
        elif k == "edge":
            i = int(it.get("index", -1))
            if not 0 <= i < len(sh.Edges):
                return {"error": "No such edge"}
            s = sh.Edges[i]
            if it.get("len") is not None and abs(s.Length - it["len"]) > 1e-3 * max(1.0, it["len"]):
                return {"error": "The edge changed"}
        elif k == "vertex":
            p = FreeCAD.Vector(*it["point"])
            near = min(sh.Vertexes, key=lambda v: (v.Point - p).Length, default=None)
            s = near if near is not None and (near.Point - p).Length < 1e-2 else Part.Vertex(p)
        else:
            s = sh
        if it.get("matrix"):
            s = placed(s, it["matrix"], True)
        shapes.append(s)
    d, pts, _ = shapes[0].distToShape(shapes[1])
    r = lambda v: [round(v.x, 6), round(v.y, 6), round(v.z, 6)]
    return {"min": round(d, 6), "a": r(pts[0][0]), "b": r(pts[0][1])} if pts else {"min": round(d, 6)}


def write_shape(shape, fmt, path, name="Part"):
    if fmt == "step":
        shape.exportStep(path)
    else:
        import MeshPart
        import gridmesh
        fast = gridmesh.solid_mesh(shape)       # a photo relief: its fine face would take the mesher a minute
        if fast and fmt != "3mf":
            return gridmesh.stl(*fast, path)
        if fast:
            V, T = fast
        else:
            mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.05, AngularDeflection=gridmesh.angle(shape))
            if fmt != "3mf":
                mesh.write(path)
                return
            V, T = mesh.Topology
        import threemf
        with open(path, "wb") as fh:
            fh.write(threemf.threemf_bytes(V, T, name))


def check_studio(features, rollback=None, part_names=None, feature_names=None, overlap=True, meshes=None):
    st = built(features, rollback)
    flags = analysis.check_studio(st, part_names, overlap, meshes)
    fn = feature_names or {}
    for f in flags:
        if f.get("feature") in fn:
            f["message"] = f["message"].replace("Feature %s" % f["feature"], fn[f["feature"]])
            f["feature_name"] = fn[f["feature"]]
    return flags


def check_bodies(bodies, col_major=True, meshes=None):
    """bodies: [{id, name, features, part, matrix}] -> overlap flags between them"""
    cache, items, poses = {}, [], {}
    for b in bodies:
        key = json.dumps(b.get("features", []), sort_keys=True)
        if key not in cache:
            cache[key] = built(b.get("features", []))
        sh = cache[key].parts.get(b.get("part"))
        if sh is None:
            continue
        if not any(f.get("type") in ("derived", "import") for f in incontext.all_features(b.get("features", []))):    # those read files too
            poses[b.get("id")] = (hashlib.sha1((key + "|" + str(b.get("part"))).encode()).hexdigest(), matrix(b.get("matrix"), col_major))
        if b.get("matrix"):
            sh = placed(sh, b["matrix"], col_major)
        items.append((b.get("id"), b.get("name") or b.get("id"), sh))
    return analysis.check_bodies(items, meshes, poses)


# ---- collisions through motion (engine/motion.py): joints and limited mates moved through their ranges
def _motions(motions, drivers):
    """the window's Animate set-up [{label, drivers: [{key, from, to}]}] -> motions for motion.check_all"""
    if not motions:
        return None
    byk = {d["key"]: d for d in drivers}
    out = []
    for m in motions:
        ds = [dict(byk[d["key"]], **{k: float(d[k]) for k in ("from", "to") if d.get(k) is not None}) for d in m.get("drivers", []) if d.get("key") in byk]
        if not ds:
            continue
        if len(ds) == 1:
            d = ds[0]
            out.append({"key": d["key"], "label": m.get("label") or d["label"], "unit": d["unit"], "from": d["from"], "to": d["to"], "drivers": ds})
        else:
            out.append({"key": "anim", "label": m.get("label") or "the animation", "unit": "%", "from": 0.0, "to": 100.0, "drivers": ds})
    return out


def check_motion(bodies, doc, asm, motions=None, meshes=None, budget=None):
    """bodies: [{id, name, features, part}] (placement comes from the motion); doc: {"tabs": [...]} holding at least the
    Part Designs of whole instances (with their joints); asm: {instances, mates}. -> (flags, stats)"""
    import motion
    cache, items = {}, []
    for b in bodies:
        key = json.dumps(b.get("features", []), sort_keys=True)
        if key not in cache:
            cache[key] = built(b.get("features", []))
        sh = cache[key].parts.get(b.get("part"))
        if sh is not None:
            items.append((b.get("id"), b.get("name") or b.get("id"), sh))
    ids = [i[0] for i in items]
    drivers = motion.asm_drivers(doc, asm)
    return motion.check_all(items, drivers, lambda ds: motion.asm_pose(doc, asm, ids, ds), _motions(motions, drivers),
                            budget or motion.BUDGET, analysis.pose_job, meshes)


def check_motion_studio(features, rollback, studio, part_names=None, motions=None, meshes=None, budget=None):
    """the parts of one Part Design moved by its joints; studio: {features (as saved), joints}"""
    import motion
    st = built(features, rollback)
    pn = part_names or {}
    items = [(pid, pn.get(pid) or st.part_default_names.get(pid, pid), st.parts[pid]) for pid in st.part_order if st.parts.get(pid) is not None]
    ids = [i[0] for i in items]
    drivers = motion.studio_drivers(studio)
    return motion.check_all(items, drivers, lambda ds: motion.studio_pose(studio, ids, ds), _motions(motions, drivers),
                            budget or motion.BUDGET, analysis.pose_job, meshes)


def export_part(features, pid, fmt, path, name="Part"):
    """One part as a STEP, STL or 3MF file at path. False: there is no such part"""
    shape = engine.build_part_shape(features, pid)
    if shape is None:
        return False
    write_shape(shape, fmt, path, name)
    return True


def export_parts(items, folder):
    """items: [{features, part, name (a file name), matrix}] as STL files in folder -> their paths"""
    files, cache = [], {}
    for it in progress.each(items, "part"):
        key = json.dumps(it.get("features", []), sort_keys=True)
        if key not in cache:          # each Part Design once, however many instances use it
            cache[key] = engine.Studio(it.get("features", [])).run()
        shape = cache[key].parts.get(it.get("part"))
        if shape is None:
            continue
        if it.get("matrix"):
            shape = placed(shape, it["matrix"], True)
        files.append(os.path.join(folder, it["name"] + ".stl"))
        write_shape(shape, "stl", files[-1])
    return files


def check(req):
    """/api/check: {features, rollback, partNames, featureNames} or {bodies}, meshes: also the overlaps as meshes to draw"""
    meshes = [] if req.get("meshes") else None
    if req.get("bodies") is not None:
        flags = check_bodies(req["bodies"], True, meshes)
    else:
        flags = check_studio(req.get("features", []), req.get("rollback"), req.get("partNames"), req.get("featureNames"), meshes=meshes)
    out = {"flags": flags, "summary": analysis.summary(flags)}
    if meshes is not None:
        out["overlaps"] = meshes
    return out


def check_surface(req):
    """/api/check/surface, and the agents' check_surfaces: {features, rollback, part, what: thickness | draft | smoothness, min (mm or
    deg), direction, picture} -> the findings of surfacecheck.py, with picture also a mesh to colour"""
    import surfacecheck
    shape = built(req.get("features", []), req.get("rollback")).parts.get(req.get("part"))
    if shape is None:
        raise agent.AgentError("The part is gone")
    what, least, picture = req.get("what"), req.get("min"), bool(req.get("picture"))
    if what == "draft":
        return surfacecheck.draft(shape, req.get("direction") or (0, 0, 1), 1.0 if least is None else float(least))
    if what == "smoothness":
        return surfacecheck.smoothness(shape, picture)
    return surfacecheck.thickness(shape, 0.8 if least is None else float(least), picture)


def check_moving(req):
    """/api/check/motion: the same through the motion of joints and mates"""
    meshes = [] if req.get("meshes") else None
    if req.get("bodies") is not None:
        flags, stats = check_motion(req["bodies"], {"tabs": req.get("studios") or []}, req.get("asm") or {}, req.get("motions"), meshes)
    else:
        flags, stats = check_motion_studio(req.get("features", []), req.get("rollback"), req.get("studio") or {}, req.get("partNames"),
                                           req.get("motions"), meshes)
    out = {"flags": flags, "stats": stats}
    if meshes is not None:
        out["overlaps"] = meshes
    return out


def plain(features):
    """features as a document saves them (sketches as constraint models) -> as the rebuild reads them, with the parts they
    are fitted to (incontext.py)"""
    return incontext.expand(engine.sketches_to_entities(features), engine.sketches_to_entities)


class ModelHost:
    """What agent.asm_bodies needs of its host to list and place the parts of an assembly."""
    def regen(self, features, rollback):
        return engine.regenerate(plain(features), rollback)


class ModelShapes:
    """The "geometry" service of the plugins: rebuilt Part Designs and placed shapes (the Drawings plugin's views), and
    the host of agent.py's assembly helpers. Plugins are updated on their own: what is here stays."""
    host = ModelHost()

    def studio(self, features):
        return built(plain(features))

    def place(self, shape, m):
        return placed(shape, m, False)

    def locked(self, fn):
        return fn()


def plugin_route(pid, sub, method, query, body):
    """A plugin's route that works on geometry (groma.route(..., geometry=True)). body: the JSON it was sent"""
    if plugins.service("geometry") is None:
        plugins.provide_core("geometry", ModelShapes())
    req = plugins.Request(None, method, sub, query)
    req._body = body
    out = plugins.route(pid, sub)["fn"](req)
    if isinstance(out, plugins.Response):
        return {"status": out.status, "type": out.content_type, "headers": dict(out.headers), "file": base64.b64encode(out.body).decode()}
    return {"json": out[0], "status": out[1]} if isinstance(out, tuple) else {"json": out, "status": 200}
