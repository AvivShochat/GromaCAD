"""Design checks for people and AI agents: overlapping parts in a Part Studio, interfering instances in an
Assembly, broken or suspicious geometry. Every finding is a short flag:
{"severity": "error"|"warning"|"info", "code": ..., "message": ..., plus the parts/instances involved}.
Kept compact on purpose: an agent reads these instead of taking screenshots."""
import time

MAX_PAIRS = 2500          # pairwise overlap tests per check (40-80 parts)
TIME_BUDGET = 20.0        # seconds for the overlap tests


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


def overlaps(items, budget=TIME_BUDGET, meshes=None):
    """items: [(id, name, shape)] -> [flag] for every pair that shares volume.
    meshes: optional list; gets {"a", "b", "verts", "idx"} for each overlap (UI only, never in the flags)."""
    flags = []
    t0 = time.time()
    solids = [(i, n, s, s.BoundBox) for i, n, s in items if s is not None and not s.isNull() and s.Solids]
    pairs = 0
    skipped = False
    for x in range(len(solids)):
        for y in range(x + 1, len(solids)):
            ia, na, sa, ba = solids[x]
            ib, nb, sb, bb = solids[y]
            if not _bb_overlap(ba, bb):
                continue
            pairs += 1
            if pairs > MAX_PAIRS or time.time() - t0 > budget:
                skipped = True
                break
            try:
                com = sa.common(sb)
                vol = com.Volume if com.Solids else 0.0
            except Exception:
                continue
            small = min(sa.Volume, sb.Volume) or 1.0
            if vol > max(1e-3, 1e-6 * small):
                cb = com.BoundBox
                flags.append({"severity": "warning", "code": "overlap",
                              "message": "%s and %s overlap by %s mm³ (%.1f%% of the smaller)" % (na, nb, _vol_text(vol), 100 * vol / small),
                              "a": ia, "b": ib, "a_name": na, "b_name": nb, "volume_mm3": _r(vol),
                              "region_min": [_r(cb.XMin), _r(cb.YMin), _r(cb.ZMin)], "region_max": [_r(cb.XMax), _r(cb.YMax), _r(cb.ZMax)],
                              "depth_mm": _r(min(cb.XLength, cb.YLength, cb.ZLength))})
                if meshes is not None:
                    m = overlap_mesh(com)
                    if m:
                        meshes.append(dict(m, a=ia, b=ib))
        if skipped:
            break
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
        out.append({"severity": "warning", "code": "not_solid", "part": pid,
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
    for pid in studio.part_order:
        sh = studio.parts.get(pid)
        if sh is None:
            continue
        flags += shape_flags(pid, name(pid), sh)
        items.append((pid, name(pid), sh))
    if overlap:
        flags += overlaps(items, meshes=meshes)
    return flags


def check_bodies(bodies, meshes=None):
    """bodies: [(instance id, name, world shape)] -> overlap flags between instances."""
    return overlaps(bodies, meshes=meshes)


def summary(flags):
    n = {"error": 0, "warning": 0, "info": 0}
    for f in flags:
        n[f["severity"]] = n.get(f["severity"], 0) + 1
    if not flags:
        return "No problems found"
    return ", ".join("%d %s%s" % (v, k, "" if v == 1 else "s") for k, v in n.items() if v)
