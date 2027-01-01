"""Design checks for people and AI agents: overlapping parts in a Part Design, interfering instances in an
Assembly, broken or suspicious geometry. Every finding is a short flag:
{"severity": "error"|"warning"|"info", "code": ..., "message": ..., plus the parts/instances involved}.
Kept compact on purpose: an agent reads these instead of taking screenshots."""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import progress

import hostos

MAX_PAIRS = 2500          # pairwise overlap tests per check (40-80 parts)
TIME_BUDGET = 90.0        # seconds for the overlap tests (they run in parallel worker processes)
WORKERS = max(1, min(8, (os.cpu_count() or 2) - 2))


def _bb_overlap(a, b, tol=1e-6):
    return (a.XMin <= b.XMax + tol and b.XMin <= a.XMax + tol and a.YMin <= b.YMax + tol and b.YMin <= a.YMax + tol
            and a.ZMin <= b.ZMax + tol and b.ZMin <= a.ZMax + tol)


def _r(v, n=3):
    return round(float(v), n)


def _vol_text(v):
    """1000 -> '1000', 299.4 -> '299', 0.0123 -> '0.0123' (never '1e+03')."""
    return "%.0f" % v if v >= 100 else "%.3g" % v


def overlap_mesh(com):
    """The shared volume of two parts as a small triangle mesh, for drawing it red in the viewport."""
    try:
        bb = com.BoundBox
        tol = max(0.005, bb.DiagonalLength / 250.0)
        pts, tris = com.tessellate(tol)
        if len(tris) > 60000:
            pts, tris = com.tessellate(tol * 4)
        return {"verts": [_r(c, 4) for p in pts for c in (p.x, p.y, p.z)], "idx": [i for t in tris for i in t]}
    except Exception:
        return None


def _touch(sa, sb):
    """True when the two shapes touch or overlap (their distance is zero)."""
    try:
        return sa.distToShape(sb)[0] < 1e-6
    except Exception:
        return True


SLIVER = 1e-3        # mm: an overlap thinner than this everywhere is faces that touch


def common_result(sa, sb, mesh=True):
    """The overlap test for one pair: {"vol", "box": [6] or None, "mesh"}. Runs here or in overlap_worker.py.
    Both shapes are first cut down to where their bounding boxes meet: any overlap is in there, and a wing loft
    against a small servo goes from seconds to a few hundredths of a second.
    Cutting can go wrong: a revolved part cut across its seam can come out as a piece that no longer intersects
    anything (a turntable against a pin on the seam gave 0 instead of 38 mm³). So an empty answer from the cut
    pieces is only trusted when the two shapes do not touch at all; otherwise each whole shape is intersected with
    the other's cut piece (one of the two is enough: the bad cut comes from one shape)."""
    com = None
    try:
        import FreeCAD
        import Part
        box = sa.BoundBox.intersected(sb.BoundBox)
        box.enlarge(0.01)
        cut = Part.makeBox(box.XLength, box.YLength, box.ZLength, FreeCAD.Vector(box.XMin, box.YMin, box.ZMin))
        ca, cb_ = sa.common(cut), sb.common(cut)
        com = ca.common(cb_) if ca.Solids and cb_.Solids else None
        if com is None or not com.Solids or com.Volume <= 1e-3:
            if not _touch(sa, sb):
                return {"vol": 0.0, "box": None, "mesh": None}
            com = None
            for x, y in ((sa, cb_), (ca, sb)):
                if not x.Solids or not y.Solids:
                    continue
                c = x.common(y)
                if c.Solids and c.Volume > 1e-3:
                    com = c
                    break
            if com is None:
                return {"vol": 0.0, "box": None, "mesh": None}
    except Exception:
        com = None
    if com is None:
        com = sa.common(sb)
    vol = com.Volume if com.Solids else 0.0
    out = {"vol": vol, "box": None, "mesh": None}
    if vol > 1e-3:
        cb = com.BoundBox
        if min(cb.XLength, cb.YLength, cb.ZLength) < SLIVER:
            # a film between faces that only touch (round-off of the boolean), not a real overlap
            return {"vol": 0.0, "box": None, "mesh": None}
        import regen
        out["vol"] = regen.part_volume(com)
        out["box"] = [cb.XMin, cb.YMin, cb.ZMin, cb.XMax, cb.YMax, cb.ZMax]
        if mesh:
            out["mesh"] = overlap_mesh(com)
    return out


# ---- results of earlier checks, per pair of shapes. A shape is known by its size and place, so a re-check after
# an edit only tests the pairs whose parts changed or moved.
_PAIR_CACHE = {}
_PAIR_CACHE_MAX = 20000


def _fingerprint(s):
    bb = s.BoundBox
    return (round(s.Volume, 4), round(s.Area, 4), len(s.Faces), len(s.Edges),
            round(bb.XMin, 4), round(bb.YMin, 4), round(bb.ZMin, 4), round(bb.XMax, 4), round(bb.YMax, 4), round(bb.ZMax, 4))


def _cost(s):
    """Rough cost of a shape in a boolean: freeform (loft, sweep, imported) faces are far slower than planes."""
    try:
        return sum(1 if f.Surface.TypeId in ("Part::GeomPlane", "Part::GeomCylinder") else 12 for f in s.Faces) or 1
    except Exception:
        return len(s.Faces) or 1


# ---- worker processes: OpenCASCADE booleans hold the Python lock, so pairs run in separate FreeCAD Pythons.
class _Worker:
    def __init__(self):
        env = dict(os.environ, STRATA_SYSPATH=json.dumps([p for p in sys.path if p]))
        self.p = subprocess.Popen([sys.executable, "-u", os.path.join(os.path.dirname(os.path.abspath(__file__)), "overlap_worker.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                  text=True, encoding="utf-8", bufsize=1, **hostos.no_window())

    def alive(self):
        return self.p.poll() is None

    def ask(self, job):
        self.p.stdin.write(json.dumps(job) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("overlap worker stopped")
            if line.startswith("@@"):
                return json.loads(line[2:])

    def kill(self):
        try:
            self.p.kill()
        except Exception:
            pass


_POOL = []
_POOL_LOCK = threading.Lock()


def _wait(workers, threads, results, total, deadline, text):
    """Until the workers are done, saying how many jobs are; Stop ends the workers."""
    last = max(1.0, deadline - time.time()) + 30 + time.time()
    try:
        for w, t in zip(workers, threads):
            while t.is_alive() and time.time() < last:
                t.join(0.1)
                if text:
                    progress.report(len(results), total, text)
                else:
                    progress.report(0, 0)
            if t.is_alive():          # a job that never finishes: stop that worker
                w.kill()
                t.join(5)
    except progress.Stopped:
        for w in workers:
            w.kill()
        raise


def _run_parallel(shapes, jobs, deadline):
    """shapes: {key: shape}; jobs: [(job id, key a, key b)] -> {job id: result}. Hands out no jobs after the deadline."""
    results = {}
    tmp = tempfile.mkdtemp(prefix="strata-overlap-")
    try:
        paths = {}
        for k, s in shapes.items():
            paths[k] = os.path.join(tmp, "%d.brep" % len(paths))
            s.exportBrep(paths[k])
        q = queue.Queue()
        for j in jobs:
            q.put(j)
        with _POOL_LOCK:
            _POOL[:] = [w for w in _POOL if w.alive()]
            while len(_POOL) < min(WORKERS, len(jobs)):
                _POOL.append(_Worker())
            workers = _POOL[:min(WORKERS, len(jobs))]

            def run(w):
                try:
                    w.ask({"reset": True})
                    while time.time() < deadline:
                        try:
                            jid, ka, kb = q.get_nowait()
                        except queue.Empty:
                            break
                        r = w.ask({"a": paths[ka], "b": paths[kb]})
                        if "error" not in r:
                            results[jid] = r
                    w.ask({"reset": True})     # free the shapes
                except Exception:
                    w.kill()

            threads = [threading.Thread(target=run, args=(w,), daemon=True) for w in workers]
            for t in threads:
                t.start()
            _wait(workers, threads, results, len(jobs), deadline, "pair of parts that are close")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return results


def run_jobs(jobs, deadline, local=None):
    """jobs: [(job id, request for overlap_worker.py)] -> {job id: answer}, spread over the worker processes.
    Workers keep the shapes they loaded until reset_workers(), so a check made of many rounds loads each file once.
    local(request) answers a request in this process; it is used when there are no workers (or only a job or two)."""
    results = {}
    if not jobs:
        return results
    if local is not None and (WORKERS <= 1 or len(jobs) <= 2):
        for jid, req in jobs:
            if time.time() > deadline:
                break
            try:
                results[jid] = local(req)
            except Exception as e:
                results[jid] = {"error": str(e)}
        return results
    q = queue.Queue()
    for j in jobs:
        q.put(j)
    with _POOL_LOCK:
        _POOL[:] = [w for w in _POOL if w.alive()]
        n = min(WORKERS, len(jobs))
        while len(_POOL) < n:
            _POOL.append(_Worker())
        workers = _POOL[:n]

        def run(w):
            try:
                while time.time() < deadline:
                    try:
                        jid, req = q.get_nowait()
                    except queue.Empty:
                        break
                    results[jid] = w.ask(req)
            except Exception:
                w.kill()

        threads = [threading.Thread(target=run, args=(w,), daemon=True) for w in workers]
        for t in threads:
            t.start()
        _wait(workers, threads, results, len(jobs), deadline, None)
    if local is not None:          # a worker that died: finish its jobs here
        for jid, req in jobs:
            if jid not in results and time.time() < deadline:
                try:
                    results[jid] = local(req)
                except Exception as e:
                    results[jid] = {"error": str(e)}
    return results


def reset_workers():
    with _POOL_LOCK:
        for w in _POOL:
            try:
                if w.alive():
                    w.ask({"reset": True})
            except Exception:
                w.kill()


def placed(shape, m):
    """A shape moved by a rigid 4x4 matrix (rows), sharing its geometry."""
    import FreeCAD
    if not m:
        return shape
    return shape.transformed(FreeCAD.Matrix(*[float(v) for r in m for v in r]), False)


def pose_job(req, load):
    """A motion-check request {"op": "dist"|"common", "a", "b", "ma", "mb", "mesh"} -> answer. load(key) gives the shape."""
    sa, sb = placed(load(req["a"]), req.get("ma")), placed(load(req["b"]), req.get("mb"))
    if req["op"] == "dist":
        return {"d": sa.distToShape(sb)[0]}
    return common_result(sa, sb, mesh=bool(req.get("mesh")))


def _moved(r, m):
    """An overlap result carried along by the rigid FreeCAD.Matrix m."""
    if not r.get("box"):
        return r
    A = m.A
    at = lambda x, y, z: [A[k] * x + A[k + 1] * y + A[k + 2] * z + A[k + 3] for k in (0, 4, 8)]
    mesh = r.get("mesh")
    b = r["box"]
    if mesh:
        v = mesh["verts"]
        mesh = dict(mesh, verts=[_r(c, 4) for i in range(0, len(v), 3) for c in at(v[i], v[i + 1], v[i + 2])])
    turned = any(abs(a - (1.0 if k in (0, 5, 10) else 0.0)) > 1e-9 for k, a in enumerate(A[:12]) if k % 4 != 3)
    if turned and mesh and mesh["verts"]:      # tighter than the turned box
        p = [mesh["verts"][k::3] for k in range(3)]
    else:
        p = list(zip(*[at(x, y, z) for x in (b[0], b[3]) for y in (b[1], b[4]) for z in (b[2], b[5])]))
    return dict(r, box=[min(c) for c in p] + [max(c) for c in p], mesh=mesh)


def _pose_key(pa, pb):
    """Names a pair by its two models and how one sits relative to the other, wherever the pair is in the assembly.
    pa, pb: (model, FreeCAD.Matrix) of rigidly placed parts."""
    rel = pa[1].inverse().multiply(pb[1])
    return pa[0], pb[0], tuple(round(v, 6) + 0.0 for v in rel.A[:12])


def overlaps(items, budget=TIME_BUDGET, meshes=None, poses=None):
    """items: [(id, name, shape)] -> [flag] for every pair that shares volume.
    meshes: optional list; gets {"a", "b", "verts", "idx"} for each overlap (UI only, never in the flags).
    poses: {id: (model, FreeCAD.Matrix)} for instances of an assembly: which model it is and where it was put. Pairs of
    the same two models in the same relative position (a bolt in each hole) are tested once."""
    flags = []
    deadline = time.time() + budget
    poses = poses or {}
    solids = [(i, n, s, s.BoundBox) for i, n, s in items if s is not None and not s.isNull() and s.Solids]
    pairs = []
    skipped = False
    for x in range(len(solids)):
        for y in range(x + 1, len(solids)):
            if _bb_overlap(solids[x][3], solids[y][3]):
                if len(pairs) >= MAX_PAIRS:
                    skipped = True
                    break
                pairs.append((x, y))
        if skipped:
            break
    fps, vols = {}, {}
    model_vol = {}
    pose = {x: poses.get(solids[x][0]) for p in pairs for x in p}
    for x in pose:
        try:
            if pose[x]:
                model = pose[x][0]
                if model not in model_vol:
                    model_vol[model] = solids[x][2].Volume
                vols[x] = model_vol[model]
            else:
                fps[x], vols[x] = _fingerprint(solids[x][2]), solids[x][2].Volume
        except Exception:
            fps[x], vols[x] = None, 0.0

    def key_of(x, y):
        """(cache key, the matrix its result is relative to), or (None, None)"""
        if pose[x] and pose[y]:
            return _pose_key(pose[x], pose[y]), pose[x][1]
        if fps.get(x) is None or fps.get(y) is None:
            return None, None
        return (fps[x], fps[y]), None

    results, todo, first, same = {}, [], {}, []
    keys_of = {p: key_of(*p) for p in pairs}
    for p in pairs:
        key, at = keys_of[p]
        if key is not None and key in _PAIR_CACHE:
            r, r_at = _PAIR_CACHE[key]
            results[p] = _moved(r, at.multiply(r_at.inverse())) if at is not None else r
        elif key is not None and key in first:
            same.append(p)              # like a pair that is about to be tested
        else:
            first[key] = p
            todo.append(p)
    if len(todo) >= 3 and WORKERS > 1:
        try:
            keys = {k for p in todo for k in p}
            cost = {k: _cost(solids[k][2]) for k in keys}
            todo.sort(key=lambda p: -cost[p[0]] * cost[p[1]])     # slowest pairs first, so none is left to run alone at the end
            results.update(_run_parallel({k: solids[k][2] for k in keys}, [((x, y), x, y) for x, y in todo], deadline))
            todo = [p for p in todo if p not in results]
        except Exception:
            pass     # no worker processes: test the pairs here instead
    for x, y in progress.each(todo, "pair of parts that are close"):
        if time.time() > deadline:
            break
        try:
            results[(x, y)] = common_result(solids[x][2], solids[y][2])
        except Exception:
            results[(x, y)] = {"vol": 0.0, "box": None, "mesh": None, "failed": True}
    for p in same:
        key, at = keys_of[p]
        r = results.get(first[key])
        if r is not None:
            results[p] = _moved(r, at.multiply(keys_of[first[key]][1].inverse())) if at is not None else r
    if any(p not in results for p in pairs):
        skipped = True
    if len(_PAIR_CACHE) > _PAIR_CACHE_MAX:
        _PAIR_CACHE.clear()
    for x, y in pairs:
        r = results.get((x, y))
        if r is None or r.get("failed"):
            continue
        key, at = keys_of[(x, y)]
        if key is not None and key not in _PAIR_CACHE:
            _PAIR_CACHE[key] = (r, at)
        ia, na = solids[x][0], solids[x][1]
        ib, nb = solids[y][0], solids[y][1]
        vol = r["vol"]
        small = min(vols[x], vols[y]) or 1.0
        if vol > max(1e-3, 1e-6 * small) and r.get("box"):
            b = r["box"]
            flags.append({"severity": "warning", "code": "overlap",
                          "message": "%s and %s overlap by %s mm³ (%.1f%% of the smaller)" % (na, nb, _vol_text(vol), 100 * vol / small),
                          "a": ia, "b": ib, "a_name": na, "b_name": nb, "volume_mm3": _r(vol),
                          "region_min": [_r(b[0]), _r(b[1]), _r(b[2])], "region_max": [_r(b[3]), _r(b[4]), _r(b[5])],
                          "depth_mm": _r(min(b[3] - b[0], b[4] - b[1], b[5] - b[2]))})
            if meshes is not None and r.get("mesh"):
                meshes.append(dict(r["mesh"], a=ia, b=ib))
    if skipped:
        flags.append({"severity": "info", "code": "overlap_incomplete",
                      "message": "Too many parts to test every pair; overlap check stopped early"})
    return flags


def shape_flags(pid, name, sh):
    out = []
    if sh is None or sh.isNull():
        return [{"severity": "error", "code": "empty", "message": "%s has no geometry" % name, "part": pid}]
    try:
        if not sh.isValid():
            out.append({"severity": "warning", "code": "invalid", "part": pid,
                        "message": "%s has invalid geometry (later features on it may fail)" % name})
    except Exception:
        pass
    if not sh.Solids:
        out.append({"severity": "info", "code": "not_solid", "part": pid,
                     "message": "%s is a surface, not a solid (it has no volume)" % name})
    elif len(sh.Solids) > 1:
        out.append({"severity": "info", "code": "multiple_bodies", "part": pid,
                    "message": "%s is made of %d separate bodies" % (name, len(sh.Solids))})
    try:
        if sh.Solids and sh.Volume < 1e-3:
            out.append({"severity": "warning", "code": "tiny", "part": pid, "message": "%s is almost empty (%.2g mm³)" % (name, sh.Volume)})
        short = sum(1 for e in sh.Edges if e.Length < 0.01) if len(sh.Edges) < 20000 else 0
        if short:
            out.append({"severity": "info", "code": "short_edges", "part": pid,
                        "message": "%s has %d edges shorter than 0.01 mm (fillets and chamfers there may fail)" % (name, short)})
    except Exception:
        pass
    return out


def check_studio(studio, part_names=None, overlap=True, meshes=None):
    """studio: a regen.Studio that has run."""
    part_names = part_names or {}
    name = lambda pid: part_names.get(pid) or studio.part_default_names.get(pid, pid)
    flags = []
    for fid, msg in studio.errors.items():
        flags.append({"severity": "error", "code": "feature_error", "feature": fid, "message": "Feature %s failed: %s" % (fid, msg)})
    for fid, msg in getattr(studio, "notes", {}).items():
        flags.append({"severity": "info", "code": "feature_note", "feature": fid, "message": "Feature %s: %s" % (fid, msg)})
    items = []
    for pid in progress.each(studio.part_order, "part"):
        sh = studio.parts.get(pid)
        if sh is None:
            continue
        flags += shape_flags(pid, name(pid), sh)
        items.append((pid, name(pid), sh))
    if overlap:
        flags += overlaps(items, meshes=meshes)
    return flags


def check_bodies(bodies, meshes=None, poses=None):
    """bodies: [(instance id, name, world shape)] -> overlap flags between instances. poses: see overlaps()."""
    return overlaps(bodies, meshes=meshes, poses=poses)


def summary(flags):
    n = {"error": 0, "warning": 0, "info": 0}
    for f in flags:
        n[f["severity"]] = n.get(f["severity"], 0) + 1
    if not flags:
        return "No problems found"
    return ", ".join("%d %s%s" % (v, k, "" if v == 1 else "s") for k, v in n.items() if v)
