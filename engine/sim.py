"""Strata simulation: structural (CalculiX + Gmsh, both bundled with FreeCAD) and fluid (OpenFOAM).

Structural is 3D-print aware: a printed part is modelled the way a slicer builds it, as a solid
skin (walls / top / bottom layers) around a weaker infill core. The skin is orthotropic: layers
are weaker and a bit softer along the build direction. The safety factor checks both the
material itself and the bond between layers, and reports which one governs.

Units: mm, N, MPa (N/mm^2), tonne/mm^3, s.
Jobs run in a background thread; the UI polls their progress and live data.
"""
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

# --------------------------------------------------------------------------- materials
# E, strengths: typical FDM datasheet values (XY = along the layers, Z = across layers).
MATERIALS = {
    "PLA":      dict(name="PLA", E=3500, nu=0.36, rho=1.24, Sxy=55, Sz=30, Ez=0.85, printed=True),
    "PETG":     dict(name="PETG", E=2100, nu=0.38, rho=1.27, Sxy=48, Sz=30, Ez=0.85, printed=True),
    "ABS":      dict(name="ABS", E=2000, nu=0.35, rho=1.04, Sxy=38, Sz=22, Ez=0.80, printed=True),
    "ASA":      dict(name="ASA", E=2000, nu=0.35, rho=1.07, Sxy=42, Sz=25, Ez=0.80, printed=True),
    "PA":       dict(name="Nylon (PA)", E=1600, nu=0.39, rho=1.10, Sxy=52, Sz=32, Ez=0.85, printed=True),
    "PLA-CF":   dict(name="PLA-CF", E=5500, nu=0.35, rho=1.29, Sxy=58, Sz=26, Ez=0.60, printed=True),
    "PETG-CF":  dict(name="PETG-CF", E=3800, nu=0.36, rho=1.30, Sxy=52, Sz=27, Ez=0.60, printed=True),
    "PA-CF":    dict(name="PA-CF", E=6000, nu=0.36, rho=1.20, Sxy=85, Sz=40, Ez=0.55, printed=True),
    "TPU":      dict(name="TPU 95A", E=26, nu=0.45, rho=1.21, Sxy=30, Sz=20, Ez=0.90, printed=True),
    "RESIN":    dict(name="SLA resin (standard)", E=2500, nu=0.38, rho=1.15, Sxy=50, Sz=48, Ez=1.0, printed=False),
    "AL6061":   dict(name="Aluminium 6061-T6", E=69000, nu=0.33, rho=2.70, Sxy=276, Sz=276, Ez=1.0, printed=False),
    "STEEL":    dict(name="Steel S235", E=210000, nu=0.30, rho=7.85, Sxy=235, Sz=235, Ez=1.0, printed=False),
    "SS304":    dict(name="Stainless 304", E=193000, nu=0.29, rho=8.00, Sxy=215, Sz=215, Ez=1.0, printed=False),
    "WOOD":     dict(name="Plywood", E=8000, nu=0.30, rho=0.60, Sxy=30, Sz=30, Ez=1.0, printed=False),
}
# stiffness of the infill core relative to solid, E* = E * f^n (Gibson-Ashby style exponents)
PATTERNS = {"gyroid": 1.55, "grid": 1.35, "rectilinear": 1.45, "triangles": 1.2, "cubic": 1.3,
            "honeycomb": 1.3, "lines": 1.7, "lightning": 2.4}

FLUIDS = {"air": dict(name="Air (20 °C)", nu=1.5e-5, rho=1.204), "water": dict(name="Water (20 °C)", nu=1.0e-6, rho=998.0)}


def catalog():
    return {"materials": [dict(v, id=k) for k, v in MATERIALS.items()], "patterns": list(PATTERNS), "fluids": [dict(v, id=k) for k, v in FLUIDS.items()]}


# --------------------------------------------------------------------------- jobs
JOBS = {}


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, kind):
        self.id = "J" + uuid.uuid4().hex[:8]
        self.kind = kind
        self.state = "running"
        self.stage = "Starting"
        self.progress = 0.0
        self.log = []
        self.live = {}
        self.series = {}      # name -> [[x, y], ...] for live charts (residuals...)
        self.result = None
        self.error = None
        self.proc = None
        self.cancelled = False
        self.t0 = time.time()
        JOBS[self.id] = self

    def step(self, stage, progress=None):
        if self.cancelled:
            raise Cancelled()
        self.stage = stage
        if progress is not None:
            self.progress = max(self.progress, min(1.0, progress))
        self.say(stage)

    def say(self, line):
        self.log.append("%6.1fs  %s" % (time.time() - self.t0, line))
        if len(self.log) > 400:
            del self.log[:100]

    def status(self, full=False):
        out = {"id": self.id, "kind": self.kind, "state": self.state, "stage": self.stage, "progress": round(self.progress, 3),
               "elapsed": round(time.time() - self.t0, 1), "log": self.log[-14:], "live": self.live,
               "series": self.series, "error": self.error}
        if full and self.state == "done":
            out["result"] = self.result
        return out

    def run_proc(self, args, cwd, on_line=None, env=None):
        """Run an external program, streaming its output into the job (and to on_line)."""
        flags = 0x08000000 if os.name == "nt" else 0
        self.proc = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=flags, env=env, bufsize=1, universal_newlines=True, errors="replace")
        tail = []
        for line in self.proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            tail.append(line)
            if len(tail) > 60:
                tail.pop(0)
            if on_line:
                on_line(line)
            if self.cancelled:
                self.proc.kill()
                raise Cancelled()
        code = self.proc.wait()
        self.proc = None
        if code != 0:
            raise RuntimeError("%s failed (exit %s): %s" % (os.path.basename(args[0]), code, " | ".join(tail[-6:])))
        return tail

    def cancel(self):
        self.cancelled = True
        if self.proc:
            try:
                self.proc.kill()
            except Exception:
                pass


def start(kind, fn, *args):
    job = Job(kind)

    def runner():
        try:
            job.result = fn(job, *args)
            job.progress = 1.0
            job.stage = "Done"
            job.state = "done"
            job.say("Done")
        except Cancelled:
            job.state = "cancelled"
            job.stage = "Cancelled"
        except Exception as e:
            traceback.print_exc()
            job.state = "error"
            job.error = str(e)
            job.stage = "Failed"
            job.say("Error: %s" % e)
    threading.Thread(target=runner, daemon=True).start()
    return job


# --------------------------------------------------------------------------- tools
def fc_bin():
    return os.path.dirname(sys.executable)


def find_tool(names):
    for d in (fc_bin(), os.path.join(fc_bin(), "..", "bin")):
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return os.path.abspath(p)
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def gmsh_exe():
    return find_tool(["gmsh.exe", "gmsh"])


def ccx_exe():
    return find_tool(["ccx.exe", "ccx", "ccx_2.22", "ccx_2.21"])


def workdir(tag):
    base = os.path.join(tempfile.gettempdir(), "strata-sim")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix=tag + "-", dir=base)
    return d


# --------------------------------------------------------------------------- small linear algebra
def vsub(a, b): return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
def vadd(a, b): return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
def vdot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def vcross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def vlen(a): return math.sqrt(vdot(a, a))
def vscale(a, s): return [a[0] * s, a[1] * s, a[2] * s]


def unit(a):
    L = vlen(a)
    return [a[0] / L, a[1] / L, a[2] / L] if L > 1e-12 else [0.0, 0.0, 0.0]


AXES = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1],
        "+x": [1, 0, 0], "+y": [0, 1, 0], "+z": [0, 0, 1]}


def build_frame(build):
    """Local material axes: 1, 2 in the layer plane, 3 = build direction."""
    z = unit(AXES.get(str(build).lower(), [0, 0, 1]))
    ref = [1, 0, 0] if abs(z[0]) < 0.9 else [0, 1, 0]
    x = unit(vsub(ref, vscale(z, vdot(ref, z))))
    y = vcross(z, x)
    return x, y, z


# --------------------------------------------------------------------------- print model
def print_props(mat, pr):
    """Wall (skin) and core material constants for a printed part."""
    E, nu = mat["E"], mat["nu"]
    E3 = E * mat.get("Ez", 1.0)
    skin = dict(E1=E, E2=E, E3=E3, nu12=nu, nu13=nu * E3 / E if E3 < E else nu, nu23=nu * E3 / E if E3 < E else nu,
                G12=E / (2 * (1 + nu)), G13=E3 / (2 * (1 + nu)), G23=E3 / (2 * (1 + nu)),
                Sxy=mat["Sxy"], Sz=mat["Sz"], rho=mat["rho"])
    if not (pr and pr.get("enabled") and mat.get("printed")):
        return skin, None, 0.0
    f = max(0.0, min(1.0, float(pr.get("infill", 15)) / 100.0))
    t = max(float(pr.get("walls", 2)) * float(pr.get("lineWidth", 0.42)),
            float(pr.get("shells", 4)) * float(pr.get("layerHeight", 0.2)))
    if f >= 0.999:
        return skin, None, 0.0
    n = PATTERNS.get(pr.get("pattern", "gyroid"), 1.5)
    k = max(f ** n, 1e-4)
    ks = max(f ** 1.5, 1e-4)
    Ec = E * k
    core = dict(E1=Ec, E2=Ec, E3=Ec * mat.get("Ez", 1.0), nu12=0.3, nu13=0.3, nu23=0.3,
                G12=Ec / 2.6, G13=Ec * mat.get("Ez", 1.0) / 2.6, G23=Ec * mat.get("Ez", 1.0) / 2.6,
                Sxy=mat["Sxy"] * ks, Sz=mat["Sz"] * ks, rho=mat["rho"] * max(f, 0.02))
    return skin, core, t


# --------------------------------------------------------------------------- structural (real engine)
def structural(job, engine, req):
    import FreeCAD  # noqa: F401
    import Part
    gm, ccx = gmsh_exe(), ccx_exe()
    if not gm or not ccx:
        raise RuntimeError("Gmsh or CalculiX not found next to FreeCAD (%s)" % fc_bin())
    mat = MATERIALS.get(req.get("material") or "PLA", MATERIALS["PLA"])
    pr = req.get("print") or {}
    loads = req.get("loads") or []
    if not any(l.get("type") == "fixed" for l in loads):
        raise RuntimeError("Add at least one Fixed support")
    if not any(l.get("type") in ("force", "pressure", "gravity") for l in loads):
        raise RuntimeError("Add a load (force, pressure or gravity)")

    # 1 ---- geometry
    job.step("Building geometry", 0.02)
    with engine_lock(req):
        st = engine.Studio(req.get("features", [])).run()
    want = req.get("parts") or list(st.parts.keys())
    shapes = [st.parts[p] for p in want if p in st.parts]
    if not shapes:
        raise RuntimeError("No parts to simulate")
    solid = shapes[0]
    if len(shapes) > 1:
        solid = shapes[0].fuse(shapes[1:]).removeSplitter()   # parts that touch are bonded
    solids = solid.Solids
    if not solids:
        raise RuntimeError("The part has no solid volume")
    bb = solid.BoundBox
    diag = math.sqrt(bb.XLength ** 2 + bb.YLength ** 2 + bb.ZLength ** 2)
    skin, core_props, t = print_props(mat, pr)
    model = solid
    split = False
    if core_props is not None:
        job.step("Modelling print walls (%.2f mm) and %d%% %s infill" % (t, int(pr.get("infill", 15)), pr.get("pattern", "gyroid")), 0.05)
        cores = []
        for s in solids:
            c = None
            for join in (2, 0):
                try:
                    c = s.makeOffsetShape(-t, 1e-4, join=join, fill=False)
                    if c.isValid() and c.Solids and 0 < c.Volume < s.Volume * 0.999:
                        break
                    c = None
                except Exception:
                    c = None
            if c is not None:
                cores.extend(c.Solids)
        if cores:
            try:
                pieces, _ = solid.generalFuse(cores)
                if len(pieces.Solids) >= 2:
                    model = pieces
                    split = True
            except Exception as e:
                job.say("Wall split failed (%s); using averaged print properties" % e)
        if not split:
            job.say("Part too thin or complex to separate walls from infill; using averaged print properties")
            wf = min(1.0, t * solid.Area / max(solid.Volume, 1e-9))
            skin = {k: (skin[k] * wf + core_props[k] * (1 - wf)) if k.startswith(("E", "G", "rho")) else skin[k] for k in skin}
    core_vols = [c.Volume for c in cores] if split else []

    # 2 ---- mesh
    quality = req.get("mesh", "medium")
    size = diag / {"coarse": 14.0, "medium": 24.0, "fine": 40.0}.get(quality, 24.0)
    if split:
        size = min(size, max(t * 4.0, diag / 60.0))
    d = workdir("fea")
    job.live.update(folder=d, element_size=round(size, 3))
    model.exportBrep(os.path.join(d, "model.brep"))
    threads = max(1, (os.cpu_count() or 2) - 1)
    with open(os.path.join(d, "model.geo"), "w") as fh:
        fh.write('SetFactory("OpenCASCADE");\nMerge "model.brep";\nCoherence;\n'
                 "Mesh.MeshSizeMax = %g;\nMesh.MeshSizeMin = %g;\nMesh.MeshSizeFromCurvature = 12;\n"
                 "Mesh.ElementOrder = 2;\nMesh.SecondOrderLinear = 0;\nMesh.Optimize = 1;\n"
                 "Mesh.Algorithm = 6;\nMesh.Algorithm3D = 1;\nGeneral.NumThreads = %d;\nMesh.MshFileVersion = 2.2;\n"
                 % (size, size / 20.0, threads))
    job.step("Meshing (element size %.2f mm)" % size, 0.1)

    def gline(line):
        m = re.search(r"Meshing (\d)D", line)
        if m:
            job.progress = max(job.progress, {"1": 0.12, "2": 0.16, "3": 0.25}[m.group(1)])
            job.stage = "Meshing %sD" % m.group(1)
        m = re.search(r"(\d+) nodes (\d+) elements", line)
        if m:
            job.live.update(nodes=int(m.group(1)), elements=int(m.group(2)))
        if "Optimizing" in line:
            job.stage = "Optimizing mesh"
            job.progress = max(job.progress, 0.35)
    job.run_proc([gm, "model.geo", "-3", "-format", "msh22", "-o", "model.msh"], d, gline)
    job.step("Reading mesh", 0.4)
    mesh = read_msh(os.path.join(d, "model.msh"))
    tets = mesh["tets"]
    if not tets:
        raise RuntimeError("Meshing produced no volume elements")
    nodes = mesh["nodes"]
    job.live.update(nodes=len(nodes), elements=len(tets), dof=3 * len(nodes))

    # wall vs core volumes
    core_entities = set()
    if split:
        vol_by_ent = {}
        for ent, el in tets:
            vol_by_ent[ent] = vol_by_ent.get(ent, 0.0) + abs(tet_volume([nodes[i] for i in el[:4]]))
        core_entities = classify_core_entities(core_vols, vol_by_ent)
        job.live.update(core_volumes=len(core_entities))

    # 3 ---- loads -> nodes
    job.step("Applying supports and loads", 0.45)
    surf = surface_entities(mesh)
    inner_of = opposite_corners(tets, nodes)
    fixed_nodes = set()
    cload = {}
    grav = None
    for L in loads:
        typ = L.get("type")
        if typ == "gravity":
            g = unit(AXES.get(str(L.get("direction", "-z")).lower(), L.get("vector") or [0, 0, -1]))
            grav = (float(L.get("value", 1.0)) * 9810.0, g)
            continue
        ents = match_faces(surf, L.get("faces") or [], diag)
        if not ents:
            raise RuntimeError("%s: its faces could not be found on the mesh (were they changed?)" % (L.get("name") or typ))
        tris = [tr for e in ents for tr in surf[e]["tris"]]
        if typ == "fixed":
            for tr in tris:
                fixed_nodes.update(tr)
            continue
        area = sum(tri_area([nodes[i] for i in tr[:3]]) for tr in tris)
        val = float(L.get("value", 0))
        for tr in tris:
            P = [nodes[i] for i in tr[:3]]
            A = tri_area(P)
            n = unit(vcross(vsub(P[1], P[0]), vsub(P[2], P[0])))
            n = outward(n, P, inner_of.get(tuple(sorted(tr[:3]))))
            if typ == "pressure":
                F = vscale(n, -val * A)                       # pushes into the face
            else:
                dirv = load_direction(L, n)
                F = vscale(dirv, val * A / max(area, 1e-12))  # total force spread by area
            for k in tr[3:6]:                                 # quadratic triangle: all load on mid-side nodes
                acc = cload.setdefault(k, [0.0, 0.0, 0.0])
                for c in range(3):
                    acc[c] += F[c] / 3.0
    if not fixed_nodes:
        raise RuntimeError("Fixed support has no nodes")

    # 4 ---- CalculiX input
    job.step("Writing solver input", 0.5)
    ax = build_frame(pr.get("buildDir", "z") if pr else "z")
    write_inp(os.path.join(d, "job.inp"), nodes, tets, core_entities, skin, core_props, ax, fixed_nodes, cload, grav)
    job.step("Solving (CalculiX, %d unknowns)" % (3 * len(nodes)), 0.55)
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), CCX_NPROC_EQUATION_SOLVER=str(threads))

    def cline(line):
        low = line.lower()
        if "factoring" in low or "decomposition" in low:
            job.stage = "Solving: factorizing stiffness matrix"
            job.progress = max(job.progress, 0.65)
        elif "solving the system" in low or "solution" in low:
            job.progress = max(job.progress, 0.8)
        elif "stress" in low or "result" in low:
            job.stage = "Solving: computing stresses"
            job.progress = max(job.progress, 0.88)
    job.run_proc([ccx, "-i", "job"], d, cline, env=env)
    job.step("Reading results", 0.92)
    U, S = read_frd(os.path.join(d, "job.frd"))
    if not U:
        raise RuntimeError("CalculiX produced no results (see %s)" % d)
    res = post(nodes, tets, core_entities, U, S, skin, core_props, ax)
    res["summary"].update(material=mat["name"], printed=bool(core_props is not None), wall=round(t, 3) if core_props else None,
                          split=split, nodes=len(nodes), elements=len(tets), elementSize=round(size, 3),
                          time=round(time.time() - job.t0, 1))
    job.live.update(res["summary"])
    return res


def engine_lock(req):
    return req.get("_lock") or _NullLock()


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def classify_core_entities(core_vols, vol_by_ent):
    """Gmsh volume entities that are infill core, matched by volume to the offset cores."""
    out = set()
    ents = dict(vol_by_ent)
    for cv in core_vols:
        if not ents:
            break
        e = min(ents, key=lambda k: abs(ents[k] - cv))
        if abs(ents[e] - cv) < 0.05 * cv + 1e-6:
            out.add(e)
            ents.pop(e)
    return out


def tet_volume(P):
    a, b, c = vsub(P[1], P[0]), vsub(P[2], P[0]), vsub(P[3], P[0])
    return vdot(a, vcross(b, c)) / 6.0


def tri_area(P):
    return 0.5 * vlen(vcross(vsub(P[1], P[0]), vsub(P[2], P[0])))


def opposite_corners(tets, nodes):
    """For every tet face (sorted corner ids) the coordinates of the tet's 4th corner (inside the part)."""
    out = {}
    for _, c in tets:
        q = c[:4]
        for k in range(4):
            f = tuple(sorted(q[:k] + q[k + 1:]))
            out[f] = nodes[q[k]]
    return out


def outward(n, P, inner):
    if inner is None:
        return n
    return n if vdot(n, vsub(P[0], inner)) >= 0 else vscale(n, -1)


def load_direction(L, n):
    d = L.get("direction", "normal")
    if d in (None, "normal"):
        return vscale(n, -1)                    # push onto the face
    if d == "-normal":
        return n                                # pull away from the face
    if isinstance(d, (list, tuple)):
        return unit(d)
    return unit(AXES.get(str(d).lower(), [0, 0, -1]))


# --------------------------------------------------------------------------- mesh io
def read_msh(path):
    """Gmsh MSH 2.2 ASCII: nodes, quadratic tets (type 11) and triangles (type 9) with entity tags."""
    nodes, tets, tris = {}, [], []
    with open(path, "r") as fh:
        it = iter(fh)
        for line in it:
            s = line.strip()
            if s == "$Nodes":
                n = int(next(it))
                for _ in range(n):
                    p = next(it).split()
                    nodes[int(p[0])] = [float(p[1]), float(p[2]), float(p[3])]
            elif s == "$Elements":
                n = int(next(it))
                for _ in range(n):
                    p = next(it).split()
                    typ, ntag = int(p[1]), int(p[2])
                    ent = int(p[4]) if ntag >= 2 else int(p[3])
                    conn = [int(x) for x in p[3 + ntag:]]
                    if typ == 11:
                        # gmsh tet10 -> abaqus/ccx C3D10: swap the last two mid-side nodes
                        tets.append((ent, conn[:8] + [conn[9], conn[8]]))
                    elif typ == 9:
                        tris.append((ent, conn))
    return {"nodes": nodes, "tets": tets, "tris": tris}


def surface_entities(mesh):
    nodes = mesh["nodes"]
    out = {}
    for ent, conn in mesh["tris"]:
        e = out.setdefault(ent, {"tris": [], "A": 0.0, "c": [0.0, 0.0, 0.0], "n": [0.0, 0.0, 0.0]})
        e["tris"].append(conn)
        P = [nodes[i] for i in conn[:3]]
        cr = vcross(vsub(P[1], P[0]), vsub(P[2], P[0]))
        A = 0.5 * vlen(cr)
        cc = vscale(vadd(vadd(P[0], P[1]), P[2]), 1 / 3.0)
        e["A"] += A
        e["c"] = vadd(e["c"], vscale(cc, A))
        e["n"] = vadd(e["n"], vscale(cr, 0.5))
    for e in out.values():
        e["c"] = vscale(e["c"], 1.0 / max(e["A"], 1e-12))
        e["nu"] = unit(e["n"])
    return out


def match_faces(surf, refs, diag):
    """Mesh surface entities for the face references picked in the UI (centre + normal signatures)."""
    found = []
    for r in refs:
        c, n = r.get("c"), r.get("n")
        if c is None:
            continue
        best, bd = None, 1e18
        for ent, e in surf.items():
            d = vlen(vsub(e["c"], c))
            if n is not None and vlen(e["n"]) > 1e-9:
                # planar faces: area-weighted normal is meaningful; curved faces: centre only
                if e.get("planar_hint", True) and abs(vdot(e["nu"], unit(n))) < 0.5 and vlen(e["n"]) > 0.9 * e["A"]:
                    d += diag
            if d < bd:
                bd, best = d, ent
        if best is not None and bd < diag * 0.05 + 1e-6 and best not in found:
            found.append(best)
    return found


def write_inp(path, nodes, tets, core_ents, skin, core, ax, fixed, cload, grav):
    x, y, _ = ax
    with open(path, "w") as fh:
        w = fh.write
        w("** Strata structural analysis\n*NODE, NSET=NALL\n")
        for i, p in nodes.items():
            w("%d,%.9g,%.9g,%.9g\n" % (i, p[0], p[1], p[2]))
        groups = {"EWALL": [], "ECORE": []}
        for k, (ent, conn) in enumerate(tets, 1):
            groups["ECORE" if ent in core_ents else "EWALL"].append((k, conn))
        for name, els in groups.items():
            if not els:
                continue
            w("*ELEMENT, TYPE=C3D10, ELSET=%s\n" % name)
            for k, conn in els:
                w("%d,%s\n" % (k, ",".join(str(c) for c in conn)))
        w("*ELSET, ELSET=EALL\n")
        for name, els in groups.items():
            if els:
                w("%s\n" % name)
        w("*ORIENTATION, NAME=BUILD, SYSTEM=RECTANGULAR\n%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n" % tuple(x + y))
        for name, props in (("EWALL", skin), ("ECORE", core)):
            if props is None or not groups[name]:
                continue
            m = "M" + name[1:]
            w("*MATERIAL, NAME=%s\n*ELASTIC, TYPE=ENGINEERING CONSTANTS\n" % m)
            w("%.6g,%.6g,%.6g,%.6g,%.6g,%.6g,%.6g,%.6g\n%.6g\n" % (props["E1"], props["E2"], props["E3"], props["nu12"], props["nu13"],
                                                             props["nu23"], props["G12"], props["G13"], props["G23"]))
            w("*DENSITY\n%.6g\n" % (props["rho"] * 1e-9))
            w("*SOLID SECTION, ELSET=%s, MATERIAL=%s, ORIENTATION=BUILD\n" % (name, m))
        w("*NSET, NSET=NFIX\n")
        fl = sorted(fixed)
        for i in range(0, len(fl), 12):
            w(",".join(str(v) for v in fl[i:i + 12]) + "\n")
        w("*BOUNDARY\nNFIX,1,3\n")
        w("*STEP\n*STATIC\n")
        if cload:
            w("*CLOAD\n")
            for nid, F in cload.items():
                for c in range(3):
                    if abs(F[c]) > 1e-14:
                        w("%d,%d,%.9g\n" % (nid, c + 1, F[c]))
        if grav:
            g, d = grav
            w("*DLOAD\nEALL,GRAV,%.9g,%.9g,%.9g,%.9g\n" % (g, d[0], d[1], d[2]))
        w("*NODE FILE\nU\n*EL FILE\nS\n*NODE PRINT, NSET=NFIX, TOTALS=ONLY\nRF\n*END STEP\n")


def read_frd(path):
    """Nodal displacement and stress blocks from a CalculiX .frd (ASCII)."""
    U, S = {}, {}
    cur = None
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            if line.startswith(" -4"):
                name = line[3:].split()[0]
                cur = U if name == "DISP" else S if name == "STRESS" else None
                continue
            if cur is None:
                continue
            if line.startswith(" -3"):
                cur = None
                continue
            if line.startswith(" -1"):
                nid = int(line[3:13])
                vals, pos = [], 13
                while pos + 12 <= len(line.rstrip("\n")) + 0:
                    seg = line[pos:pos + 12]
                    if not seg.strip():
                        break
                    vals.append(float(seg))
                    pos += 12
                cur[nid] = vals
    return U, S


# --------------------------------------------------------------------------- post-processing
def von_mises(s):
    sxx, syy, szz, sxy, syz, szx = s[:6]
    return math.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2) + 3 * (sxy ** 2 + syz ** 2 + szx ** 2))


def rotate_stress(s, ax):
    sxx, syy, szz, sxy, syz, szx = s[:6]
    T = [[sxx, sxy, szx], [sxy, syy, syz], [szx, syz, szz]]
    R = ax
    out = [[0.0] * 3 for _ in range(3)]
    for i in range(3):
        for j in range(3):
            out[i][j] = sum(R[i][k] * T[k][l] * R[j][l] for k in range(3) for l in range(3))
    return out


def safety(s, props, ax, printed):
    """(factor, mode): mode 0 = material (von Mises), 1 = layer adhesion (tension/shear across layers)."""
    vm = von_mises(s)
    f_mat = props["Sxy"] / vm if vm > 1e-9 else 1e9
    if not printed:
        return f_mat, 0
    L = rotate_stress(s, ax)
    s33 = max(L[2][2], 0.0)
    tau = math.sqrt(L[0][2] ** 2 + L[1][2] ** 2)
    Sz, Tz = props["Sz"], props["Sz"] * 0.8
    q = (s33 / Sz) ** 2 + (tau / Tz) ** 2
    f_layer = 1.0 / math.sqrt(q) if q > 1e-18 else 1e9
    return (f_layer, 1) if f_layer < f_mat else (f_mat, 0)


def boundary_faces(tets):
    """Outer faces of the tet mesh as quadratic triangles (corner, corner, corner, mid, mid, mid)."""
    # C3D10 numbering: corners 0-3, mids 4:(0,1) 5:(1,2) 6:(2,0) 7:(0,3) 8:(1,3) 9:(2,3)
    faces = ((0, 2, 1, 6, 5, 4), (0, 1, 3, 4, 8, 7), (1, 2, 3, 5, 9, 8), (2, 0, 3, 6, 7, 9))
    seen = {}
    for ent, c in tets:
        for f in faces:
            key = tuple(sorted((c[f[0]], c[f[1]], c[f[2]])))
            if key in seen:
                seen[key] = None
            else:
                seen[key] = [c[i] for i in f]
    return [v for v in seen.values() if v is not None]


def post(nodes, tets, core_ents, U, S, skin, core, ax):
    printed = core is not None or skin["E3"] < skin["E1"]
    core_nodes = set()
    wall_nodes = set()
    for ent, c in tets:
        (core_nodes if ent in core_ents else wall_nodes).update(c)
    faces = boundary_faces(tets)
    used = {}
    verts, disp = [], []
    for f in faces:
        for nid in f:
            if nid not in used:
                used[nid] = len(used)
    order = sorted(used, key=lambda k: used[k])
    vm, fos, mode, um = [], [], [], []
    for nid in order:
        p = nodes[nid]
        verts.extend(p)
        u = (U.get(nid) or [0, 0, 0])[:3]
        disp.extend(u)
        um.append(vlen(u))
        s = S.get(nid) or [0] * 6
        vm.append(von_mises(s))
        props = core if (core is not None and nid in core_nodes and nid not in wall_nodes) else skin
        f, m = safety(s, props, ax, printed)
        fos.append(min(f, 1e3))
        mode.append(m)
    tris = []
    for f in faces:
        a, b, c, ab, bc, ca = (used[n] for n in f)
        tris.extend([a, ab, ca, ab, b, bc, ca, bc, c, ab, bc, ca])
    # whole-model maxima (inside too)
    all_vm = max((von_mises(s) for s in S.values()), default=0.0)
    i_fos = min(range(len(fos)), key=lambda i: fos[i]) if fos else 0
    i_vm = max(range(len(vm)), key=lambda i: vm[i]) if vm else 0
    i_u = max(range(len(um)), key=lambda i: um[i]) if um else 0
    pt = lambda i: [round(v, 3) for v in verts[3 * i:3 * i + 3]]
    r = lambda arr, nd: [round(v, nd) for v in arr]
    summary = {
        "maxStress": round(max(vm, default=0.0), 3), "maxStressAt": pt(i_vm), "maxStressInside": round(all_vm, 3),
        "maxDisp": round(max(um, default=0.0), 5), "maxDispAt": pt(i_u),
        "minFos": round(fos[i_fos], 3) if fos else None, "minFosAt": pt(i_fos),
        "fosMode": "layer adhesion" if mode and mode[i_fos] == 1 else "material strength",
    }
    return {"kind": "structural", "verts": r(verts, 4), "tris": tris, "disp": r(disp, 6),
            "fields": {"stress": r(vm, 4), "disp": r(um, 6), "fos": r(fos, 3), "mode": mode}, "summary": summary}


# --------------------------------------------------------------------------- mock (no FreeCAD): plausible preview fields
def structural_mock(job, engine, req):
    job.step("Preview engine: approximate result (install FreeCAD for real analysis)", 0.1)
    with engine_lock(req):
        res = engine.regenerate(req.get("features", []), None)
    parts = [p for p in res["parts"] if not req.get("parts") or p["id"] in req["parts"]]
    if not parts:
        raise RuntimeError("No parts to simulate")
    loads = req.get("loads") or []
    if not any(l.get("type") == "fixed" for l in loads):
        raise RuntimeError("Add at least one Fixed support")
    fixed = [f["c"] for l in loads if l.get("type") == "fixed" for f in (l.get("faces") or [])]
    loaded = [f["c"] for l in loads if l.get("type") in ("force", "pressure") for f in (l.get("faces") or [])]
    total = sum(abs(float(l.get("value", 0))) for l in loads if l.get("type") in ("force", "pressure", "gravity"))
    mat = MATERIALS.get(req.get("material") or "PLA", MATERIALS["PLA"])
    verts, tris = [], []
    for p in parts:
        base = len(verts) // 3
        verts.extend(p["verts"])
        tris.extend(i + base for i in p["idx"])
    n = len(verts) // 3
    P = [verts[3 * i:3 * i + 3] for i in range(n)]
    span = max(max(vlen(vsub(q, f)) for f in fixed) for q in P) if fixed else 1
    vm, um, disp, fos = [], [], [], []
    for q in P:
        d = min(vlen(vsub(q, f)) for f in fixed) / max(span, 1e-9)
        s = total * 2.0 * (1 - d) ** 2 + 0.05 * total
        u = total / mat["E"] * 40 * d * d
        dir_ = unit(vsub(loaded[0], fixed[0])) if loaded else [0, 0, -1]
        down = [0, 0, -1] if abs(dir_[2]) < 0.9 else [1, 0, 0]
        vm.append(s); um.append(u); disp.extend(vscale(down, u)); fos.append(min(mat["Sxy"] / max(s, 1e-9), 1e3))
        job.progress = 0.5
    time.sleep(0.6)
    job.step("Preview result ready", 0.95)
    i_f = min(range(n), key=lambda i: fos[i])
    summary = {"maxStress": round(max(vm), 3), "maxStressAt": P[vm.index(max(vm))], "maxStressInside": round(max(vm), 3),
               "maxDisp": round(max(um), 5), "maxDispAt": P[um.index(max(um))], "minFos": round(fos[i_f], 3), "minFosAt": P[i_f],
               "fosMode": "material strength", "material": mat["name"], "printed": False, "approximate": True,
               "nodes": n, "elements": len(tris) // 3, "time": round(time.time() - job.t0, 1)}
    return {"kind": "structural", "verts": verts, "tris": tris, "disp": disp,
            "fields": {"stress": vm, "disp": um, "fos": fos, "mode": [0] * n}, "summary": summary}
