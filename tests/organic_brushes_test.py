"""The agents' brushes (plugins/organic/engine/brushes.py) do what the window's do (ui/clay.js, ui/meshclay.js): the same touches
on the same points, in both. Needs numpy and node, no FreeCAD:  python tests/organic_brushes_test.py"""
import base64
import importlib.util
import json
import os
import subprocess
import sys
import types

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DIR = os.path.join(ROOT, "plugins", "organic", "engine")
pkg = types.ModuleType("organic_engine")
pkg.__path__ = [DIR]
sys.modules["organic_engine"] = pkg
for n in ("grid", "brushes"):
    spec = importlib.util.spec_from_file_location("organic_engine." + n, os.path.join(DIR, n + ".py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["organic_engine." + n] = m
    setattr(pkg, n, m)
    spec.loader.exec_module(m)
grid, brushes = pkg.grid, pkg.brushes
fails = 0


def check(name, ok, info=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "   %s" % (info,)))
    fails += not ok


b64 = lambda a, t: base64.b64encode(np.asarray(a, t).tobytes()).decode()


def sheet(nu, nv, size, wrap, ev):
    cells = [grid.cells_of(nu, wrap[0]), grid.cells_of(nv, wrap[1])]
    base = grid.interpolate(ev, cells, wrap)
    tu, _, n = grid.frames(base, cells, wrap)
    lock = np.zeros((nu, nv), bool)
    for ax, k in ((0, nu), (1, nv)):
        if not wrap[ax]:
            np.moveaxis(lock, ax, 0)[[0, -1]] = True
    return {"grid": [nu, nv], "wrap": wrap, "size": size, "dir": None, "key": "k", "plain": True, "loops": [],
            "points": b64(np.concatenate([base, tu, n]), "<f4"), "lock": "".join("01"[int(x)] for x in lock.ravel())}


def flat(a, b):
    a, b = np.meshgrid(np.asarray(a) / 40 * 100, np.asarray(b) / 24 * 60, indexing="ij")
    return np.stack([a, b, 0 * a], -1)


def tube(a, b):
    a, b = np.meshgrid(np.asarray(a) / 48 * 2 * np.pi, np.asarray(b) / 20 * 60, indexing="ij")
    return np.stack([20 * np.cos(a), 20 * np.sin(a), b], -1)


def ball(n=40, m=20, r=20):
    P = [[0, 0, r]] + [[r * np.sin(np.pi * j / m) * np.cos(2 * np.pi * i / n), r * np.sin(np.pi * j / m) * np.sin(2 * np.pi * i / n), r * np.cos(np.pi * j / m)]
                       for j in range(1, m) for i in range(n)] + [[0, 0, -r]]
    at, T = lambda j, i: 1 + (j - 1) * n + i % n, []
    for i in range(n):
        T += [[0, at(1, i), at(1, i + 1)], [len(P) - 1, at(m - 1, i + 1), at(m - 1, i)]]
        for j in range(1, m - 1):
            T += [[at(j, i), at(j + 1, i), at(j + 1, i + 1)], [at(j, i), at(j + 1, i + 1), at(j, i + 1)]]
    P = np.array(P)
    return {"mesh": True, "key": "ball", "box": [P.min(0).tolist(), P.max(0).tolist()], "points": b64(P, "<f4"), "tris": b64(T, "<u4"), "lock": b64(P[:, 2] < -15, "u1")}


JS = """
import { Body, Clay } from '%s/plugins/organic/ui/clay.js';
import { MeshClay } from '%s/plugins/organic/ui/meshclay.js';
let s = ''; for await (const x of process.stdin) s += x;
const { lay, c, r, n } = JSON.parse(s), out = {};
for (const brush of ['clay', 'inflate', 'crease', 'smooth', 'flatten', 'erase', 'grab']) {
  const k = lay.mesh ? new MeshClay(lay) : new Clay(lay), body = new Body([k]);
  for (let i = 0; i < 3; i++) body.dab('clay', c, r, 0.8, 1, n);
  if (brush === 'grab') { const h = body.hold(c, r, n); body.pull([[h, [3, 1, 2]]]); body.settle(h); }
  else for (let i = 0; i < 4; i++) body.dab(brush, c, r, 0.6, brush === 'inflate' ? -1 : 1, n);
  out[brush] = { p: [...k.p], saved: k.encode() };
}
console.log(JSON.stringify(out));
""" % ((ROOT,) * 2)
js = os.path.abspath(ROOT).replace(os.sep, "/")
JS = JS.replace(ROOT, ("file:///" + js.lstrip("/")))

for name, lay, c, n in (("a flat face", sheet(43, 27, [100, 60], [False, False], flat), [45, 32, 0], [0, 0, 1]),
                        ("a tube", sheet(48, 23, [125.7, 60], [True, False], tube), [20, 0, 28], [1, 0, 0]),
                        ("a figure of triangles", ball(), [20, 0, 1], [1, 0, 0])):
    c, n = [float(x) for x in c], [float(x) for x in n]
    r = 14.0
    got = subprocess.run(["node", "--input-type=module", "-e", JS], input=json.dumps({"lay": lay, "c": c, "r": r, "n": n}), capture_output=True, text=True)
    if got.returncode:
        raise SystemExit(got.stderr)
    for brush, js_out in json.loads(got.stdout).items():
        body = brushes.Body([brushes.Net(lay, None)], [])
        C, N = np.array(c), np.array(n)
        for _ in range(3):
            body.dab("clay", C, r, 0.8, 1, N)
        if brush == "grab":
            body.grab([(C, N, np.array([3.0, 1, 2]))], r)
        else:
            for _ in range(4):
                body.dab(brush, C, r, 0.6, -1 if brush == "inflate" else 1, N)
        want = np.array(js_out["p"]).reshape(-1, 3)
        moved, gap = np.abs(want - body.B).max(), np.abs(want - body.P).max()
        check("%s on %s is the window's" % (brush, name), gap < 0.04 * max(moved, 1), (gap, moved))
        again = brushes.Net(lay, js_out["saved"])          # a sculpt from the window goes on
        check("  and its saved sculpt is read", np.abs(again.P - want).max() < 1e-3, np.abs(again.P - want).max())
        back = brushes.Net(lay, body.patches()[0])
        check("  and written", np.abs(back.P - body.P).max() < 1e-3, np.abs(back.P - body.P).max())

q, adds = brushes.along([[0, 0, 0], [60, 0, 0]], 10)
check("touches along a path are close together", len(q) == 25 and 4 < adds < 4.5, (len(q), adds))
n, s = brushes.passes("clay", 6, 10, adds)
check("the depth asked for is reached", abs(n * s * 0.12 * 10 * adds - 6) < 1e-9 and 0 < s <= 1, (n, s))
print("\n%d failed" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
