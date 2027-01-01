"""Converts imported meshes for engine/meshjobs.py in a separate FreeCAD Python, so the engine stays free meanwhile, and
tells how it goes. Reads JSON lines on stdin: {"path", "scale", "tol", "most", "find", "dir", "broken"}; the result goes to
the folder of converted meshes on disk, where the engine finds it (regen.load_mesh_faces). Answers with lines "@@" + JSON:
  {"stage", ...figures}   what it does now: read, simplify, repair, find, build, write
  {"mesh": n, "tris"}     dir/mesh<n>.bin: what it works on (counts of points and triangles, points, triangles)
  {"kinds": n, ...}       dir/kinds.bin: one byte per triangle of that mesh, 0 still a triangle, 1 flat, 2 round
  {"done": true} or {"error": text}"""
import json
import os
import sys
import time

for p in json.loads(os.environ.get("GROMA_SYSPATH", "[]")):
    if p not in sys.path:
        sys.path.append(p)
    if hasattr(os, "add_dll_directory") and os.path.isdir(p) and os.path.isfile(os.path.join(p, "FreeCAD.pyd")):
        try:
            os.add_dll_directory(p)
        except OSError:
            pass

import hostos  # noqa: E402

hostos.give_way()        # the window and the engine come first

import FreeCAD  # noqa: E402,F401
import numpy as np  # noqa: E402
import meshfaces  # noqa: E402
import regen  # noqa: E402

regen.DOC_DIR = os.environ["GROMA_WORKER_DOCS"]
EVERY = 0.25             # seconds between two looks


def answer(**obj):
    sys.stdout.write("@@" + json.dumps(obj) + "\n")
    sys.stdout.flush()


class Live(meshfaces.Watch):
    def __init__(self, folder):
        self.dir, self.n, self.looks, self.last, self.at = folder, 0, 0, 0.0, []
        self.now = {}

    def save(self, name, *arrays):
        """In one go: the engine may be reading the one before."""
        to = os.path.join(self.dir, name)
        with open(to + ".new", "wb") as fh:
            for a in arrays:
                fh.write(a.tobytes())
        for _ in range(20):
            try:
                os.replace(to + ".new", to)
                return True
            except PermissionError:      # Windows: it is being read right now
                time.sleep(0.02)
        return False

    def due(self):
        t = time.time()
        if t - self.last < EVERY:
            return False
        self.last = t
        return True

    def stage(self, name, **figures):
        self.now = dict(figures, stage=name)
        answer(**self.now)

    def pieces(self, P, tris):
        if not tris:
            return
        T = np.concatenate(tris)
        self.n += 1
        self.at = np.cumsum([0] + [len(t) for t in tris])
        self.kinds = np.zeros(len(T), np.uint8)
        A = P[T]
        self.area = np.linalg.norm(np.cross(A[:, 1] - A[:, 0], A[:, 2] - A[:, 0]), axis=1) / 2
        self.total = max(float(self.area.sum()), 1e-30)
        self.counts = [(0, 0)] * len(tris)
        self.save("mesh%d.bin" % self.n, np.array([len(P), len(T)], np.uint32), P.astype(np.float32), T.astype(np.uint32))
        answer(mesh=self.n, tris=len(T))

    def show(self, piece, kinds, flat, round_, **figures):
        self.kinds[self.at[piece]:self.at[piece + 1]] = kinds
        self.counts[piece] = (flat, round_)
        if self.save("kinds.bin", self.kinds):
            self.looks += 1
        a = np.bincount(self.kinds, self.area, 3) / self.total
        self.now = dict(figures, flat=sum(c[0] for c in self.counts), round=sum(c[1] for c in self.counts),
                        flatArea=round(float(a[1]), 4), roundArea=round(float(a[2]), 4))
        if len(self.counts) > 1:
            self.now.update(piece=piece + 1, pieces=len(self.counts))
        answer(kinds=self.looks, **self.now)

    def finding(self, piece, find):
        if not self.due():
            return
        plane = np.array([s.kind == "plane" for s in find.surfs] + [False])
        reg = find.region
        big = (reg < 0) & ((find.ntri > 8) | (find.farea > 0.002 * find.farea.sum()))      # many triangles in one plane, or a large one
        kind = np.where(big | ((reg >= 0) & plane[reg]), 1, np.where(reg >= 0, 2, 0))
        on = np.unique(reg[reg >= 0])
        flat = int(big.sum() + plane[on].sum())
        self.show(piece, kind[find.fid], flat, int(len(on) - plane[on].sum()), stage="find", turn=find.turn)

    def building(self, piece, body, good, of):
        plane = np.array([s.kind == "plane" for s in body.surfs])
        kind = np.where(body.keep, 0, np.where(plane, 1, 2))
        self.show(piece, kind[body.reg], int((kind == 1).sum()), int((kind == 2).sum()), stage="build", good=good, of=of)

    def working(self, what, i, n):
        if self.due():
            answer(**dict(self.now, **({} if self.now.get("stage") == "build" else {"stage": "write"}), step=what, i=i, n=n))


def convert(job):
    watch = Live(job["dir"])
    path, find = job["path"], job["find"]
    key = regen.mesh_import_key(path, job["scale"], job["tol"], job["most"], find)
    regen._import_cache.clear()
    regen._MESH.clear()
    if job.get("broken"):       # the search took this process down with it
        why = "This mesh could not be converted: the geometry kernel stopped while working on it"
        got = why
        if job["broken"] == 1 and find:
            out, notes = regen.load_mesh_triangles(path, job["most"], watch)
            out = [(nm, sh.copy(), fc) for nm, sh, fc in out]
            for _, sh, _ in out:
                if job["scale"] != 1.0:
                    sh.scale(job["scale"])
            got = out, list(notes) + ["The search for faces broke off on this mesh, so it stays triangles"], [["mesh"] * len(b[1].Faces) for b in out]
        regen._write_mesh_faces(regen._mesh_faces_file(key), got)
    elif find:
        regen.load_mesh_faces(path, job["scale"], job["tol"], job["most"], watch)
    else:
        regen.load_mesh_triangles(path, job["most"], watch)


answer(ready=True)
for line in sys.stdin:
    if not line.strip():
        continue
    job = json.loads(line)
    if os.environ.get("GROMA_MESH_WORKER_BREAK") and job["find"] and not job.get("broken"):      # tests: a kernel crash
        os._exit(3)
    try:
        convert(job)
        answer(done=True)
    except Exception as e:
        answer(error=str(e) or type(e).__name__, user=isinstance(e, regen.FeatureError))
