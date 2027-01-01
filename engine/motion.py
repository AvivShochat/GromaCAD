"""Collision check through motion: moves each joint (in a Part Design) or limited revolute / slider mate and joint of a
whole instance (in an assembly) through its range and finds where a moving part runs into another part, including
between the steps.

Only pairs whose relative pose changes are tested: a moving part against everything else. Parts that move together
(fastened to each other, or both still) keep their relative pose, and the ordinary overlap check covers them.

Each pair is followed along the motion by conservative advancement. At a pose we know the exact distance d between the
two parts (or a cheap lower bound from the gap between their boxes). Between two poses no point of a part travels further than
its path bound P: the largest move of a vertex of the part's tessellation hull, times the arc/chord ratio of the
rotation between the poses (exact for a turn about one axis; hull vertices bound every point because the move is
convex in the point). If d0 + d1 > P_a + P_b the parts cannot have met in between, however thin they are; otherwise the interval is
split in two. Where the distance is zero the shared volume tells a collision from parts that only touch (a pin turning
in its hole); touching intervals are split down to a small path length (the resolution) and checked there.

The kinematics are the Python twins in agent.py (solve_assembly, part_local), so any pose along the motion is exact.
The geometry runs in the overlap worker processes (analysis.run_jobs), one round of distance/volume requests at a time.
"""
import copy
import math
import os
import shutil
import tempfile
import time

import agent
import analysis
import progress

try:
    import numpy as np
    from scipy.spatial import ConvexHull
except Exception:          # without them the boxes and exact distances do it all
    np = None

TOUCH = 1e-4          # mm: closer than this counts as touching
SAFETY = 1.05         # margin on the path bound (joint chains move slightly unevenly along t)
MIN_STEPS = 8
DEG_PER_STEP = 10.0   # first samples: at most this much turn between two
BUDGET = 120.0        # seconds for all motions of one check


# ---------------------------------------------------------------- small rigid-matrix helpers (rows, 4x4 lists)
def _apply(M, p):
    return (M[0][0] * p[0] + M[0][1] * p[1] + M[0][2] * p[2] + M[0][3],
            M[1][0] * p[0] + M[1][1] * p[1] + M[1][2] * p[2] + M[1][3],
            M[2][0] * p[0] + M[2][1] * p[1] + M[2][2] * p[2] + M[2][3])


def _corners(bb):
    return [(x, y, z) for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]


def _aabb(M, cs):
    pts = [_apply(M, p) for p in cs]
    return ([min(p[k] for p in pts) for k in range(3)], [max(p[k] for p in pts) for k in range(3)])


def _gap(a, b):
    """distance between two boxes (0 when they meet): a lower bound on the distance between what they hold"""
    s = 0.0
    for k in range(3):
        g = max(0.0, b[0][k] - a[1][k], a[0][k] - b[1][k])
        s += g * g
    return math.sqrt(s)


def _path(M0, M1, cs):
    """longest path of any point of a body (corners cs, local) moving from pose M0 to M1"""
    chord = 0.0
    for p in cs:
        a, b = _apply(M0, p), _apply(M1, p)
        chord = max(chord, math.sqrt(sum((a[k] - b[k]) ** 2 for k in range(3))))
    if chord == 0.0:
        return 0.0
    # rotation between the poses: R1 R0^T, its angle from the trace
    tr = sum(M1[i][k] * M0[i][k] for i in range(3) for k in range(3))
    phi = math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0)))
    f = 1.0 if phi < 1e-6 else (phi / 2.0) / max(1e-9, math.sin(phi / 2.0))
    return chord * f


class _Hull:
    """The vertices of the convex hull of a shape's tessellation (local coordinates), for tight path bounds."""

    def __init__(self, shape):
        self.pts = None
        if np is None:
            return
        self.defl = 2.0 * min(0.05, max(1e-3, 0.002 * shape.BoundBox.DiagonalLength))   # doubled: not a hard bound
        v, _ = shape.tessellate(self.defl / 2.0)
        if len(v) < 4:
            return
        V = np.array([(q.x, q.y, q.z) for q in v], dtype=float)
        try:
            self.pts = V[ConvexHull(V).vertices]
        except Exception:
            self.pts = V


def _hull_path(M0, M1, H, defl):
    """_path over the hull vertices H (numpy). A surface point is within defl of the tessellation, and that offset
    moves by at most |R1 - R0| defl = 2 sin(phi/2) defl, which is added to the chord."""
    A0, A1 = np.array(M0, dtype=float), np.array(M1, dtype=float)
    D = H @ (A1[:3, :3] - A0[:3, :3]).T + (A1[:3, 3] - A0[:3, 3])
    chord = float(np.sqrt((D * D).sum(axis=1)).max())
    tr = float((A1[:3, :3] * A0[:3, :3]).sum())
    phi = math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0)))
    chord += 2.0 * math.sin(phi / 2.0) * defl
    if chord == 0.0:
        return 0.0
    f = 1.0 if phi < 1e-6 else (phi / 2.0) / max(1e-9, math.sin(phi / 2.0))
    return chord * f


def _rel(A, B):
    return agent.m_mul(agent.m_inv(A), B)


def _same(A, B, eps=1e-6):
    return all(abs(A[r][c] - B[r][c]) <= (eps if c == 3 else eps * 1e-2) for r in range(3) for c in range(4))


# ---------------------------------------------------------------- what can move
def _fixed_studio(st):
    """the joints of a Part Design with their limits and home values worked out once (numbers, no expressions)"""
    js = []
    for j in agent.live_joints(st):
        lo, hi = agent.joint_limits(j, st)
        jj = dict(j, min=lo, max=hi, value=agent.joint_value(j, st))
        js.append(jj)
    return {"id": st.get("id"), "joints": js, "features": []}


def _driver_range(kind_unit, lo, hi, home):
    if lo is not None and hi is not None and hi > lo:
        return lo, hi, True
    if kind_unit == "deg":
        return home, home + 360.0, False     # a free turn: once round
    return None, None, False                 # a free slide has no range


def studio_drivers(st):
    out = []
    for j in agent.live_joints(st):
        unit = "mm" if j["type"] == "slider" else "deg"
        lo, hi = agent.joint_limits(j, st)
        a, b, lim = _driver_range(unit, lo, hi, agent.joint_value(j, st))
        out.append({"key": "J|%s" % j["id"], "label": j.get("name") or j["id"], "unit": unit, "from": a, "to": b, "limited": lim})
    return out


def _limited(m, k):
    d = agent.dof_get(m, k)
    return d.get("min") not in (None, "") and d.get("max") not in (None, "")


def asm_drivers(doc, asm):
    """the same list as the Animate panel (ui/js/motion.js drivers)"""
    out = []
    # in a closed loop one motion drives the others: the limited ones, or else the first that turns
    linked = agent.solve_assembly(asm, doc).linked
    lm = [(m, d) for m in asm.get("mates", []) if m["id"] in linked and not m.get("suppressed") for d in agent.mate_dofs(m)]
    limited = any(_limited(m, d[0]) for m, d in lm)
    first = next(((m["id"], d[0]) for m, d in lm if d[1] == "a"), None)
    for m in asm.get("mates", []):
        if m.get("suppressed"):
            continue
        dofs = agent.mate_dofs(m)
        for k, kind, lab in dofs:
            if m["id"] in linked and not (_limited(m, k) if limited else (m["id"], k) == first):
                continue          # follows the motion that drives its closed loop
            if agent.driving_relation(asm, m["id"], k):
                continue          # follows its driver through a gear / rack relation
            unit = "deg" if kind == "a" else "mm"
            d = agent.dof_get(m, k)
            lo = d.get("min") if d.get("min") not in (None, "") else None
            hi = d.get("max") if d.get("max") not in (None, "") else None
            a, b, lim = _driver_range(unit, None if lo is None else float(lo), None if hi is None else float(hi), agent.dof_value(m, k))
            label = m.get("name") or m["id"]
            if len(dofs) > 1:
                label = "%s · %s" % (label, lab)
            out.append({"key": agent.dof_key(m, k), "label": label, "unit": unit, "from": a, "to": b, "limited": lim})
    for inst in asm.get("instances", []):
        if not inst.get("whole") or inst.get("suppressed"):
            continue
        st = agent.studio_by_id(doc, inst["studio"])
        for j in agent.live_joints(st):
            if (inst.get("locked") or {}).get(j["id"]):
                continue
            unit = "mm" if j["type"] == "slider" else "deg"
            lo, hi = agent.joint_limits(j, st)
            a, b, lim = _driver_range(unit, lo, hi, agent.joint_value(j, st, inst.get("joints")))
            out.append({"key": "J|%s|%s" % (inst["id"], j["id"]), "label": "%s · %s" % (j.get("name") or j["id"], inst["name"]),
                        "unit": unit, "from": a, "to": b, "limited": lim})
    return out


def asm_pose(doc, asm, ids, drivers):
    """t (0..1) -> {body id: world matrix} with every driver at from + (to - from) * t"""
    tabs = []
    for inst in asm.get("instances", []):
        if inst.get("whole"):
            st = agent.studio_by_id(doc, inst["studio"])
            if st is not None and not any(t["id"] == inst["studio"] for t in tabs):
                tabs.append(dict(_fixed_studio(st), id=inst["studio"]))
    fdoc = {"tabs": tabs}

    copy_ = lambda a: dict(a, mates=[dict(m) for m in a.get("mates", [])],
                           instances=[dict(i, joints=dict(i.get("joints") or {})) for i in a.get("instances", [])])
    at = lambda t: [(d["key"], d["from"] + (d["to"] - d["from"]) * t) for d in drivers]
    rest = copy_(asm)
    loops = bool(agent.solve_assembly(rest, fdoc).loops)
    solved = {}          # closed loops: every pose is reached from the nearest one known, so the mechanism never jumps

    def pose(t):
        a2 = copy_(rest)
        if loops:
            if not solved:
                agent.pose_drivers(a2, fdoc, at(0.0))
                solved[0.0] = copy_(a2)
            near = min(solved, key=lambda q: abs(q - t))
            a2 = copy_(solved[near])
            mats, blocked = agent.pose_drivers(a2, fdoc, at(t))
            solved[t] = a2
            if blocked:
                pose.blocked = True
        else:
            mats = agent.pose_drivers(a2, fdoc, at(t))[0]
        return {i: mats[i] for i in ids}
    pose.blocked = False
    return pose


def studio_pose(st, ids, drivers):
    fst = _fixed_studio(st)
    eye = agent.m_trans([0, 0, 0])

    def pose(t):
        vals = {}
        for d in drivers:
            vals[d["key"].split("|")[1]] = d["from"] + (d["to"] - d["from"]) * t
        out = {}
        for i in ids:
            out[i] = agent.part_local(fst, i, vals) or eye
        return out
    return pose


# ---------------------------------------------------------------- the check
def _fmt(v, unit):
    if unit == "deg":
        return "%s°" % ("%.1f" % v).rstrip("0").rstrip(".")
    if unit == "%":
        return "%d%%" % round(v)
    return "%s mm" % ("%.2f" % v).rstrip("0").rstrip(".")


class _Pair:
    __slots__ = ("a", "b", "res", "thr", "ev", "todo", "hits")

    def __init__(self, a, b, res, thr):
        self.a, self.b, self.res, self.thr = a, b, res, thr
        self.ev = {}       # t -> [lower bound, exact distance or None, volume or None, overlap box or None]
        self.todo = []     # intervals (t0, t1) still to settle


def check_motion(bodies, pose, motion, deadline, local=None, meshes=None, max_steps=None):
    """bodies: [(id, name, local shape)]; pose(t) -> {id: world matrix} for t in 0..1;
    motion: {"label", "unit", "from", "to", "key"} (for the messages). Returns (flags, stats)."""
    t_start = time.time()
    shapes = {i: s for i, n, s in bodies if s is not None and not s.isNull() and s.Solids}
    names = {i: n for i, n, s in bodies}
    ids = list(shapes)
    stats = {"motion": motion.get("label"), "pairs": 0, "evaluations": 0, "complete": True}
    if len(ids) < 2:
        return [], stats
    span = abs(motion["to"] - motion["from"])
    n0 = MIN_STEPS
    if motion.get("unit") == "deg":
        n0 = max(n0, int(math.ceil(span / DEG_PER_STEP)))
    n0 = min(n0, max_steps or 72)
    ts = [k / float(n0) for k in range(n0 + 1)]
    cache = {}

    def P(t):
        if t not in cache:
            cache[t] = pose(t)
        return cache[t]

    for t in ts:
        P(t)
    moving = [i for i in ids if any(not _same(P(t)[i], P(0.0)[i]) for t in ts)]
    if not moving:
        return [], stats
    cs = {i: _corners(shapes[i].BoundBox) for i in ids}
    diag = {i: shapes[i].BoundBox.DiagonalLength for i in ids}
    vols = {}
    boxes = {}

    def box(i, t):
        k = (i, t)
        if k not in boxes:
            boxes[k] = _aabb(P(t)[i], cs[i])
        return boxes[k]

    paths = {}
    hulls = {}

    def path(i, t0, t1):
        k = (i, t0, t1)
        if k not in paths:
            h = hulls.get(i)
            paths[k] = (_hull_path(P(t0)[i], P(t1)[i], h.pts, h.defl) if h is not None
                        else _path(P(t0)[i], P(t1)[i], cs[i]))
        return paths[k]

    # swept boxes over the first samples, grown by the longest step
    swept = {}
    for i in ids:
        lo, hi = [1e30] * 3, [-1e30] * 3
        for t in ts:
            b = box(i, t)
            lo = [min(lo[k], b[0][k]) for k in range(3)]
            hi = [max(hi[k], b[1][k]) for k in range(3)]
        grow = max(path(i, ts[k], ts[k + 1]) for k in range(n0))
        swept[i] = ([v - grow for v in lo], [v + grow for v in hi])
    mset = set(moving)
    pairs = []
    for x in range(len(ids)):
        for y in range(x + 1, len(ids)):
            a, b = ids[x], ids[y]
            if a not in mset and b not in mset:
                continue
            r0 = _rel(P(0.0)[a], P(0.0)[b])
            if all(_same(_rel(P(t)[a], P(t)[b]), r0) for t in ts):
                continue          # they move together
            if _gap(swept[a], swept[b]) > 0:
                continue
            for i in (a, b):
                if i not in vols:
                    try:
                        vols[i] = shapes[i].Volume
                    except Exception:
                        vols[i] = 0.0
            small = min(vols[a], vols[b]) or 1.0
            p = _Pair(a, b, max(0.05, 0.01 * min(diag[a], diag[b])), max(1e-3, 1e-6 * small))
            p.todo = [(ts[k], ts[k + 1]) for k in range(n0)]
            pairs.append(p)
    stats["pairs"] = len(pairs)
    if not pairs:
        return [], stats
    # hull vertices of the parts in play: path bounds much tighter than box corners (a disc's corners sit 41% out)
    for i in {q for p in pairs for q in (p.a, p.b)}:
        try:
            h = _Hull(shapes[i])
            if h.pts is not None:
                hulls[i] = h
        except Exception:
            pass
    paths.clear()

    tmp = tempfile.mkdtemp(prefix="groma-motion-")
    try:
        paths_ = {}
        for i in {q for p in pairs for q in (p.a, p.b)}:
            paths_[i] = os.path.join(tmp, "%d.brep" % len(paths_))
            shapes[i].exportBrep(paths_[i])
        loaded = {v: shapes[k] for k, v in paths_.items()}
        lfn = (lambda req: local(req, loaded.__getitem__)) if local else None

        def ev(p, t):
            e = p.ev.get(t)
            if e is None:
                e = p.ev[t] = [_gap(box(p.a, t), box(p.b, t)), None, None, None]
            return e

        while any(p.todo for p in pairs):
            if time.time() > deadline:
                stats["complete"] = False
                break
            jobs, want = [], set()
            left = sum(t1 - t0 for p in pairs for t0, t1 in p.todo) / len(pairs)       # of the range, still to settle
            progress.report(round(1000 * (motion.get("nth", 0) + 1 - min(1.0, left))), 1000 * motion.get("of", 1), "%" + str(motion.get("label")))
            for p in pairs:
                keep = []
                for t0, t1 in p.todo:
                    e0, e1 = ev(p, t0), ev(p, t1)
                    reach = SAFETY * (path(p.a, t0, t1) + path(p.b, t0, t1))
                    lb0 = e0[1] if e0[1] is not None else e0[0]
                    lb1 = e1[1] if e1[1] is not None else e1[0]
                    if lb0 + lb1 > reach + TOUCH:
                        continue                                  # cannot have met in between
                    need = False
                    for t, e in ((t0, e0), (t1, e1)):
                        op = "dist" if e[1] is None else ("common" if e[1] <= TOUCH and e[2] is None else None)
                        if op:
                            need = True
                            if (id(p), t, op) not in want:
                                want.add((id(p), t, op))
                                jobs.append(((id(p), t, op), {"op": op, "a": paths_[p.a], "b": paths_[p.b],
                                                              "ma": P(t)[p.a], "mb": P(t)[p.b], "mesh": False}))
                    if need:
                        keep.append((t0, t1))
                        continue
                    h0 = (e0[2] or 0) > p.thr
                    h1 = (e1[2] or 0) > p.thr
                    if h0 and h1:
                        continue                                  # colliding the whole way
                    if reach <= p.res:
                        continue                                  # fine enough
                    # split into as many pieces as the distances say are needed (two when they touch), so one
                    # round hands the workers many poses at once instead of halving again and again
                    k = 2
                    if not (h0 or h1) and lb0 + lb1 > TOUCH:
                        k = max(2, min(8, int(math.ceil(reach / (lb0 + lb1)))))
                    k = max(2, min(k, int(math.ceil(reach / p.res))))
                    cuts = [t0 + (t1 - t0) * q / k for q in range(k)] + [t1]
                    keep += [(cuts[q], cuts[q + 1]) for q in range(k)]
                p.todo = keep
            if not jobs:
                continue
            stats["evaluations"] += len(jobs)
            t_round = time.time()
            res = analysis.run_jobs(jobs, deadline, lfn)
            if os.environ.get("GROMA_MOTION_DEBUG"):
                print("motion round: %d jobs (%s) in %.2f s" % (len(jobs), ",".join(sorted({j[0][2] for j in jobs})), time.time() - t_round))
            byid = {id(p): p for p in pairs}
            for (pid, t, op), _ in jobs:
                r = res.get((pid, t, op))
                p = byid[pid]
                e = ev(p, t)
                if r is None:
                    continue                                       # out of time: the loop notices
                if "error" in r:
                    # a failed distance counts as touching, a failed volume as no overlap (never loops forever)
                    stats["errors"] = stats.get("errors", 0) + 1
                    if op == "dist":
                        e[1] = 0.0
                    else:
                        e[2] = 0.0
                    continue
                if op == "dist":
                    e[1] = max(0.0, float(r["d"]))
                else:
                    e[2] = float(r.get("vol") or 0.0)
                    e[3] = r.get("box")

        if os.environ.get("GROMA_MOTION_DEBUG"):
            for p in pairs:
                print("pair %s / %s: %d poses" % (names[p.a], names[p.b], len(p.ev)))
        # ---- report
        flags = []
        u = motion.get("unit") or "deg"
        val = lambda t: motion["from"] + (motion["to"] - motion["from"]) * t
        worst_jobs = []
        found = []
        for p in pairs:
            ts_ = sorted(p.ev)
            hit = [t for t in ts_ if (p.ev[t][2] or 0) > p.thr]
            if not hit:
                continue
            runs, cur = [], None
            hs = set(hit)
            for t in ts_:
                if t in hs:
                    cur = [t, t] if cur is None else [cur[0], t]
                elif cur is not None:
                    runs.append(cur)
                    cur = None
            if cur is not None:
                runs.append(cur)
            tw = max(hit, key=lambda t: p.ev[t][2])
            found.append((p, runs, tw))
            if meshes is not None:
                worst_jobs.append((id(p), {"op": "common", "a": paths_[p.a], "b": paths_[p.b], "ma": P(tw)[p.a], "mb": P(tw)[p.b], "mesh": True}))
        wres = analysis.run_jobs(worst_jobs, max(deadline, time.time() + 30), lfn) if worst_jobs else {}
        for p, runs, tw in found:
            e = p.ev[tw]
            vol = e[2]
            small = min(vols[p.a], vols[p.b]) or 1.0
            whole = len(runs) == 1 and runs[0][0] == 0.0 and runs[0][1] == 1.0
            ranges = [[round(val(r[0]), 3), round(val(r[1]), 3)] for r in runs]
            where = ("through the whole motion" if whole else
                     ", ".join(_fmt(a, u) if a == b else "%s to %s" % (_fmt(a, u), _fmt(b, u)) for a, b in ranges))
            msg = "%s and %s collide while %s moves: %s (up to %s mm³ at %s)" % (
                names[p.a], names[p.b], motion.get("label"), where, analysis._vol_text(vol), _fmt(val(tw), u))
            f = {"severity": "warning", "code": "motion_collision", "message": msg, "a": p.a, "b": p.b,
                 "a_name": names[p.a], "b_name": names[p.b], "motion": motion.get("label"), "motion_key": motion.get("key"),
                 "unit": u, "ranges": ranges, "worst": round(val(tw), 3), "worst_t": round(tw, 5), "volume_mm3": round(vol, 3),
                 "share_pct": round(100 * vol / small, 1), "whole_range": whole}
            b = e[3]
            wr = wres.get(id(p))
            if wr and wr.get("box"):
                b = wr["box"]
            if b:
                f["region_min"] = [round(v, 3) for v in b[:3]]
                f["region_max"] = [round(v, 3) for v in b[3:]]
                f["depth_mm"] = round(min(b[3] - b[0], b[4] - b[1], b[5] - b[2]), 3)
            flags.append(f)
            if meshes is not None and wr and wr.get("mesh"):
                meshes.append(dict(wr["mesh"], a=p.a, b=p.b, motion_key=motion.get("key"), t=tw))
        stats["seconds"] = round(time.time() - t_start, 2)
        return flags, stats
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_all(bodies, drivers, pose_for, motions=None, budget=BUDGET, local=None, meshes=None):
    """Every driver through its range on its own (or the given motions, e.g. the Animate panel's set-up).
    drivers: from asm_drivers / studio_drivers; pose_for(list of drivers) -> pose(t). Returns (flags, stats list)."""
    deadline = time.time() + budget
    flags, stats = [], []
    if motions is None:
        motions = []
        for d in drivers:
            if d["from"] is None:
                flags.append({"severity": "info", "code": "motion_unbounded", "message": "%s has no limits, so it was not moved "
                              "through a range (give it a minimum and maximum)" % d["label"], "motion_key": d["key"]})
                continue
            motions.append({"key": d["key"], "label": d["label"], "unit": d["unit"], "from": d["from"], "to": d["to"], "drivers": [d]})
    for k, m in enumerate(motions):
        left = deadline - time.time()
        if left <= 0:
            flags.append({"severity": "info", "code": "motion_incomplete", "message": "Ran out of time before checking %s" % m["label"]})
            continue
        # share what is left between the motions still to check
        dl = time.time() + left / max(1, len(motions) - k) if k < len(motions) - 1 else deadline
        pose = pose_for(m["drivers"])
        f, s = check_motion(bodies, pose, dict(m, nth=k, of=len(motions)), dl, local=local, meshes=meshes)
        flags += f
        if getattr(pose, "blocked", False):
            flags.append({"severity": "info", "code": "motion_blocked", "motion_key": m.get("key"), "message": "%s cannot go through its "
                          "whole range: the closed loop of mates stops it on the way (narrow its limits)" % m["label"]})
        stats.append(s)
        if s.get("errors"):
            flags.append({"severity": "info", "code": "motion_errors", "message": "%d geometry tests failed while checking %s: "
                          "collisions may be missing" % (s["errors"], m["label"])})
        if not s.get("complete", True):
            flags.append({"severity": "info", "code": "motion_incomplete",
                          "message": "Ran out of time while checking %s: collisions may be missing" % m["label"]})
    analysis.reset_workers()
    return flags, stats
