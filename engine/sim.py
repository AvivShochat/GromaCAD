"""Groma simulation: structural (CalculiX + Gmsh, both bundled with FreeCAD) and fluid (OpenFOAM).

Structural is 3D-print aware: a printed part is modelled the way a slicer builds it, as a solid
skin (walls / top / bottom layers) around a weaker infill core. The skin is orthotropic: layers
are weaker and a bit softer along the build direction. The safety factor checks both the
material itself and the bond between layers, and reports which one governs.

Units: mm, N, MPa (N/mm^2), tonne/mm^3, s.
Jobs run in a background thread; the UI polls their progress and live data.
"""
import json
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

import hostos
import openfoam_mac
from usererror import UserError

# Expert OpenFOAM settings (the "custom" fields) are raw dictionary text appended to the case files. OpenFOAM can
# load code and libraries and read other files straight from a dictionary (#codeStream, #calc, #include, libs ...),
# which would run when the solver parses the case. These entries carry no weight in a normal airflow study, so
# GromaCAD does not pass them through. This also guards shared .groma projects: opening one and running its
# simulation applies its expert settings without any agent, so the check lives here on the run path, not only
# where an agent sets them.
_UNSAFE_OPENFOAM = re.compile(r"#\s*[A-Za-z]\w*|\bcode[A-Za-z]*\b|\blibs\b|\bfunctionObjectLibs\b|\bsystem\b")


def append_expert(case, files, custom):
    """Append the user's expert OpenFOAM entries to the case files, after checking each is plain dictionary text.
    Raises UserError naming the field and the entry that was refused."""
    for key, txt in (custom or {}).items():
        if not (txt and str(txt).strip() and key in files):
            continue
        m = _UNSAFE_OPENFOAM.search(str(txt))
        if m:
            raise UserError("The expert OpenFOAM setting for %s contains %r, which GromaCAD does not allow because "
                            "it can run programs or read other files while the simulation sets up. Remove that entry."
                            % (key, m.group(0).strip()))
        with open(os.path.join(case, files[key]), "a", newline="\n") as fh:
            fh.write("\n// ---- entries added in Groma (expert settings)\n%s\n" % txt)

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
        self.proc = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env=env, bufsize=1, universal_newlines=True, errors="replace", **hostos.no_window())
        tail = []
        for line in self.proc.stdout:
            line = line.replace("\x00", "").rstrip()
            if not line or "nested virtualization" in line:
                continue
            tail.append(line)
            if len(tail) > 400:
                tail.pop(0)
            if on_line:
                on_line(line)
            if self.cancelled:
                self.proc.kill()
                raise Cancelled()
        code = self.proc.wait()
        self.proc = None
        if self.cancelled:
            raise Cancelled()
        if code != 0:
            fatal = next((i for i, l in enumerate(tail) if "FATAL" in l), None)
            msg = tail[fatal:fatal + 10] if fatal is not None else tail[-6:]
            who = os.path.basename(args[0]) if os.path.basename(args[0]).lower() not in ("wsl", "wsl.exe") else args[-1].split("&&")[-1].strip().split()[0]
            raise RuntimeError("%s failed (exit %s): %s" % (who, code, " | ".join(l.strip() for l in msg if l.strip())))
        return tail

    def cancel(self):
        self.cancelled = True
        if self.proc:
            try:
                self.proc.kill()
            except Exception:
                pass


def _log(level, msg, *a):
    try:
        import logs
        logs.log(level, msg, *a)
    except Exception:
        pass


def start(kind, fn, *args):
    job = Job(kind)

    def runner():
        _log("info", "%s job %s started (%d jobs running)", kind, job.id, sum(1 for j in list(JOBS.values()) if j.state == "running"))
        try:
            job.result = fn(job, *args)
            job.progress = 1.0
            job.stage = "Done"
            job.state = "done"
            job.say("Done")
            _log("info", "%s job %s done in %.1fs", kind, job.id, time.time() - job.t0)
        except Cancelled:
            job.state = "cancelled"
            job.stage = "Cancelled"
            _log("info", "%s job %s cancelled after %.1fs", kind, job.id, time.time() - job.t0)
        except Exception as e:
            if job.cancelled:     # the user pressed Cancel: a killed solver or mesher fails on its way out, that's expected
                job.state = "cancelled"
                job.stage = "Cancelled"
                _log("info", "%s job %s cancelled after %.1fs (%s: %s)", kind, job.id, time.time() - job.t0,
                     type(e).__name__, str(e)[:200])
                return
            if not isinstance(e, UserError):     # a UserError is the user's to fix: no traceback, no error report
                traceback.print_exc()
            job.state = "error"
            job.error = str(e)
            job.stage = "Failed"
            job.say("Error: %s" % e)
            _log("info" if isinstance(e, UserError) else "warn", "%s job %s %s after %.1fs: %s", kind, job.id,
                 "stopped (needs the user)" if isinstance(e, UserError) else "failed", time.time() - job.t0, str(e)[:400])
    threading.Thread(target=runner, name="%s-%s" % (kind, job.id), daemon=True).start()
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
    base = os.path.join(tempfile.gettempdir(), "groma-sim")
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
def material_of(mid, custom=None):
    """Material constants by id; 'custom' (or overrides) from the expert settings."""
    m = dict(MATERIALS.get(str(mid or "PLA").upper(), MATERIALS["PLA"]))
    if custom:
        for k in ("E", "nu", "rho", "Sxy", "Sz", "Ez"):
            if custom.get(k) not in (None, ""):
                m[k] = float(custom[k])
        if "printed" in custom:
            m["printed"] = bool(custom["printed"])
        m["name"] = custom.get("name") or (m["name"] + " (custom)")
    return m


def build_bodies(engine, req):
    """Bodies to analyse: [{name, shape, material id}]. From req['bodies'] (assembly instances placed in
    world space, each with its own material) or from the selected parts of one Part Design."""
    import FreeCAD
    out = []
    cache = {}
    if req.get("bodies"):
        for b in req["bodies"]:
            key = json.dumps(b.get("features", []), sort_keys=True)
            with engine_lock(req):
                if key not in cache:
                    cache[key] = engine.Studio(b.get("features", [])).run()
                shape = cache[key].parts.get(b.get("part"))
            if shape is None:
                continue
            shape = shape.copy()
            m = b.get("matrix")
            if m:      # three.js Matrix4.elements (column-major)
                shape.transformShape(FreeCAD.Matrix(m[0], m[4], m[8], m[12], m[1], m[5], m[9], m[13],
                                                    m[2], m[6], m[10], m[14], 0, 0, 0, 1), True)
            out.append({"id": b.get("id") or b.get("part"), "name": b.get("name") or b.get("part"), "shape": shape,
                        "material": b.get("material") or req.get("material")})
        return out
    with engine_lock(req):
        st = engine.Studio(req.get("features", [])).run()
    pm = req.get("partMaterials") or {}
    for pid in (req.get("parts") or list(st.parts.keys())):
        if pid in st.parts:
            out.append({"id": pid, "name": (req.get("partNames") or {}).get(pid) or st.part_default_names.get(pid, pid), "shape": st.parts[pid],
                        "material": pm.get(pid) or req.get("material")})
    return out


def structural(job, engine, req):
    import FreeCAD  # noqa: F401
    import Part
    gm, ccx = gmsh_exe(), ccx_exe()
    if not gm or not ccx:
        raise RuntimeError("Gmsh or CalculiX not found next to FreeCAD (%s)" % fc_bin())
    pr = req.get("print") or {}
    loads = req.get("loads") or []
    custom = req.get("customMaterial") or None
    if not any(l.get("type") == "fixed" for l in loads):
        raise UserError("Add at least one Fixed support")
    if not any(l.get("type") in ("force", "pressure", "gravity") for l in loads):
        raise UserError("Add a load (force, pressure or gravity)")

    # 1 ---- geometry: every body with its material; touching bodies are bonded where they touch
    job.step("Building geometry", 0.02)
    bodies = build_bodies(engine, req)
    if not bodies:
        raise UserError("No parts to simulate")
    for bd in bodies:
        if str(bd["material"]).upper() == "CUSTOM":
            bd["mat"] = material_of((custom or {}).get("base", "PLA"), custom or {})
        else:
            bd["mat"] = material_of(bd["material"])
        bd["skin"], bd["core"], bd["t"] = print_props(bd["mat"], pr)
        bd["solids"] = list(bd["shape"].Solids)
        if not bd["solids"]:
            raise UserError("%s has no solid volume" % bd["name"])
    allsolids = [x for bd in bodies for x in bd["solids"]]
    whole = allsolids[0] if len(allsolids) == 1 else Part.makeCompound(allsolids)
    bb = whole.BoundBox
    diag = math.sqrt(bb.XLength ** 2 + bb.YLength ** 2 + bb.ZLength ** 2)
    if len(bodies) > 1:
        job.say("%d bodies: %s" % (len(bodies), ", ".join("%s (%s)" % (bd["name"], bd["mat"]["name"]) for bd in bodies)))

    # print walls vs infill core, per printed body
    split = False
    any_print = any(bd["core"] is not None for bd in bodies)
    for bd in bodies:
        bd["cores"] = []
        if bd["core"] is None:
            continue
        job.step("Modelling print walls (%.2f mm) and %d%% %s infill" % (bd["t"], int(pr.get("infill", 15)), pr.get("pattern", "gyroid")), 0.05)
        for sol in bd["solids"]:
            c = None
            for join in (2, 0):
                try:
                    c = sol.makeOffsetShape(-bd["t"], 1e-4, join=join, fill=False)
                    if c.isValid() and c.Solids and 0 < c.Volume < sol.Volume * 0.999:
                        break
                    c = None
                except Exception:
                    c = None
            if c is not None:
                bd["cores"].extend(c.Solids)
    tools = allsolids[1:] + [c for bd in bodies for c in bd["cores"]]
    pieces = list(allsolids)
    if tools:
        try:
            frag, _ = allsolids[0].generalFuse(tools, 1e-6)
            if frag.Solids:
                pieces = list(frag.Solids)
        except Exception as e:
            job.say("Could not split the bodies cleanly (%s); bonding them as one" % e)
            pieces = list(whole.fuse(allsolids[1:]).removeSplitter().Solids) if len(allsolids) > 1 else allsolids
            for bd in bodies:
                bd["cores"] = []

    # label every piece: which body, wall or core
    def inside(shape, p):
        try:
            return shape.isInside(p, 1e-6, True)
        except Exception:
            return False
    groups = []        # [{props, printed, body}] ; group index per piece
    gkey = {}
    piece_group = []
    for pc in pieces:
        cpt = pc.CenterOfMass
        if not inside(pc, cpt):                       # odd shapes: use a point that is surely inside
            try:
                v = pc.Vertexes[0].Point
                cpt = v + (pc.CenterOfMass - v) * 0.01
            except Exception:
                pass
        bi = next((i for i, bd in enumerate(bodies) if any(inside(sl, cpt) for sl in bd["solids"])), 0)
        bd = bodies[bi]
        is_core = bool(bd["cores"]) and any(inside(c, cpt) for c in bd["cores"])
        if bd["core"] is not None and not bd["cores"]:
            # not split: averaged wall/infill properties
            if "avg" not in bd:
                vol = sum(x.Volume for x in bd["solids"])
                area = sum(x.Area for x in bd["solids"])
                wf = min(1.0, bd["t"] * area / max(vol, 1e-9))
                bd["avg"] = {k: (bd["skin"][k] * wf + bd["core"][k] * (1 - wf)) if k.startswith(("E", "G", "rho")) else bd["skin"][k] for k in bd["skin"]}
                job.say("%s: too thin or complex to separate walls from infill; using averaged print properties" % bd["name"])
            props, kind = bd["avg"], "print"
        else:
            props, kind = (bd["core"], "core") if is_core else (bd["skin"], "wall")
            split = split or is_core
        key = (bi, kind)
        if key not in gkey:
            gkey[key] = len(groups)
            groups.append({"props": props, "printed": bool(bd["mat"].get("printed") and pr.get("enabled")), "body": bi, "kind": kind})
        piece_group.append(gkey[key])
    model = pieces[0] if len(pieces) == 1 else Part.makeCompound(pieces)
    tmin = min([bd["t"] for bd in bodies if bd["t"] > 0] or [0])

    # 2 ---- mesh
    quality = req.get("mesh", "medium")
    size = diag / {"coarse": 14.0, "medium": 24.0, "fine": 40.0}.get(quality, 24.0)
    if split and tmin:
        size = min(size, max(tmin * 4.0, diag / 60.0))
    try:   # thin parts (blades, ribs): about two elements through the typical thickness
        thin = 2.0 * sum(x.Volume for x in allsolids) / max(sum(x.Area for x in allsolids), 1e-9)
        if thin * 3.0 < size:
            size = max(thin * 3.0, diag / 90.0)
    except Exception:
        pass
    if req.get("elementSize"):
        size = float(req["elementSize"])
    d = workdir("fea")
    job.live.update(folder=d, element_size=round(size, 3))
    model.exportBrep(os.path.join(d, "model.brep"))
    threads = max(1, (os.cpu_count() or 2) - 1)
    with open(os.path.join(d, "model.geo"), "w") as fh:
        fh.write('SetFactory("OpenCASCADE");\nMerge "model.brep";\nCoherence;\n'
                 "Mesh.MeshSizeMax = %g;\nMesh.MeshSizeMin = %g;\nMesh.MeshSizeFromCurvature = 12;\n"
                 "Mesh.ElementOrder = 2;\nMesh.SecondOrderLinear = 1;\nMesh.Optimize = 1;\n"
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

    # gmsh volume entity -> piece -> group, by centroid and volume
    acc = {}
    for ent, el in tets:
        P = [nodes[i] for i in el[:4]]
        v = abs(tet_volume(P))
        a = acc.setdefault(ent, [0.0, 0.0, 0.0, 0.0])
        a[3] += v
        for k in range(3):
            a[k] += v * (P[0][k] + P[1][k] + P[2][k] + P[3][k]) / 4.0
    pinfo = [([pc.CenterOfMass.x, pc.CenterOfMass.y, pc.CenterOfMass.z], pc.Volume) for pc in pieces]
    ent_group = {}
    free = set(range(len(pieces)))
    for ent, a in sorted(acc.items(), key=lambda kv: -kv[1][3]):
        c = [a[k] / max(a[3], 1e-12) for k in range(3)]
        cand = free or set(range(len(pieces)))
        j = min(cand, key=lambda i: vlen(vsub(pinfo[i][0], c)) / max(diag, 1e-9) + abs(pinfo[i][1] - a[3]) / max(pinfo[i][1], a[3], 1e-9))
        free.discard(j)
        ent_group[ent] = piece_group[j]
    job.live.update(volumes=len(acc), bodies=len(bodies))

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
            raise UserError("%s: its faces could not be found on the mesh (were they changed?)" % (L.get("name") or typ))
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
                acc_f = cload.setdefault(k, [0.0, 0.0, 0.0])
                for c in range(3):
                    acc_f[c] += F[c] / 3.0
    if not fixed_nodes:
        raise UserError("Fixed support has no nodes")

    # 4 ---- CalculiX input
    job.step("Writing solver input", 0.5)
    ax = build_frame(pr.get("buildDir", "z") if pr else "z")
    write_inp_groups(os.path.join(d, "job.inp"), nodes, tets, ent_group, groups, ax, fixed_nodes, cload, grav)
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
    res = post_groups(nodes, tets, ent_group, groups, U, S, ax, [bd["name"] for bd in bodies])
    mats = list(dict.fromkeys(bd["mat"]["name"] for bd in bodies))
    res["summary"].update(material=", ".join(mats), printed=any_print, wall=round(tmin, 3) if any_print else None,
                          split=split, nodes=len(nodes), elements=len(tets), elementSize=round(size, 3), bodies=len(bodies),
                          time=round(time.time() - job.t0, 1))
    job.live.update({k: v for k, v in res["summary"].items() if k != "parts"})
    return res


def write_inp_groups(path, nodes, tets, ent_group, groups, ax, fixed, cload, grav):
    x, y, _ = ax
    with open(path, "w") as fh:
        w = fh.write
        w("** Groma structural analysis\n*NODE, NSET=NALL\n")
        for i, p in nodes.items():
            w("%d,%.9g,%.9g,%.9g\n" % (i, p[0], p[1], p[2]))
        els = {}
        for k, (ent, conn) in enumerate(tets, 1):
            els.setdefault(ent_group.get(ent, 0), []).append((k, conn))
        for gi, lst in els.items():
            w("*ELEMENT, TYPE=C3D10, ELSET=EG%d\n" % gi)
            for k, conn in lst:
                w("%d,%s\n" % (k, ",".join(str(c) for c in conn)))
        w("*ELSET, ELSET=EALL\n")
        for gi in els:
            w("EG%d\n" % gi)
        w("*ORIENTATION, NAME=BUILD, SYSTEM=RECTANGULAR\n%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n" % tuple(x + y))
        for gi in els:
            props = groups[gi]["props"]
            w("*MATERIAL, NAME=MG%d\n*ELASTIC, TYPE=ENGINEERING CONSTANTS\n" % gi)
            w("%.6g,%.6g,%.6g,%.6g,%.6g,%.6g,%.6g,%.6g\n%.6g\n" % (props["E1"], props["E2"], props["E3"], props["nu12"], props["nu13"],
                                                             props["nu23"], props["G12"], props["G13"], props["G23"]))
            w("*DENSITY\n%.6g\n" % (props["rho"] * 1e-9))
            w("*SOLID SECTION, ELSET=EG%d, MATERIAL=MG%d, ORIENTATION=BUILD\n" % (gi, gi))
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
            g, dv = grav
            w("*DLOAD\nEALL,GRAV,%.9g,%.9g,%.9g,%.9g\n" % (g, dv[0], dv[1], dv[2]))
        w("*NODE FILE\nU\n*EL FILE\nS\n*NODE PRINT, NSET=NFIX, TOTALS=ONLY\nRF\n*END STEP\n")


def post_groups(nodes, tets, ent_group, groups, U, S, ax, body_names):
    node_groups = {}
    for ent, c in tets:
        gi = ent_group.get(ent, 0)
        for n in c:
            node_groups.setdefault(n, set()).add(gi)
    faces = boundary_faces(tets)
    used = {}
    verts, disp = [], []
    for f in faces:
        for nid in f:
            if nid not in used:
                used[nid] = len(used)
    order = sorted(used, key=lambda k: used[k])
    vm, fos, mode, um, body = [], [], [], [], []
    for nid in order:
        p = nodes[nid]
        verts.extend(p)
        u = (U.get(nid) or [0, 0, 0])[:3]
        disp.extend(u)
        um.append(vlen(u))
        s = S.get(nid) or [0] * 6
        vm.append(von_mises(s))
        gs = node_groups.get(nid) or {0}
        # a node on the outside belongs to the wall when it touches both; at a joint, the weaker side counts
        walls = [g for g in gs if groups[g]["kind"] != "core"] or list(gs)
        best = (1e9, 0, walls[0])
        for g in walls:
            G = groups[g]
            printed = G["printed"] or G["props"]["E3"] < G["props"]["E1"]
            f, m = safety(s, G["props"], ax, printed)
            if f < best[0]:
                best = (f, m, g)
        fos.append(min(best[0], 1e3))
        mode.append(best[1])
        body.append(groups[best[2]]["body"])
    tris = []
    for f in faces:
        a, b, c, ab, bc, ca = (used[n] for n in f)
        tris.extend([a, ab, ca, ab, b, bc, ca, bc, c, ab, bc, ca])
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
    if len(body_names) > 1:
        per = []
        for bi, nm in enumerate(body_names):
            idx = [i for i in range(len(body)) if body[i] == bi]
            if not idx:
                continue
            j = min(idx, key=lambda i: fos[i])
            per.append({"name": nm, "minFos": round(fos[j], 3), "minFosAt": pt(j), "maxStress": round(max(vm[i] for i in idx), 3),
                        "maxDisp": round(max(um[i] for i in idx), 5), "fosMode": "layer adhesion" if mode[j] == 1 else "material strength"})
        summary["parts"] = per
        summary["weakest"] = min(per, key=lambda x: x["minFos"])["name"] if per else None
    out = {"kind": "structural", "verts": r(verts, 4), "tris": tris, "disp": r(disp, 6),
           "fields": {"stress": r(vm, 4), "disp": r(um, 6), "fos": r(fos, 3), "mode": mode}, "summary": summary}
    if len(body_names) > 1:
        out["fields"]["body"] = body
        out["bodies"] = body_names
    return out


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
        w("** Groma structural analysis\n*NODE, NSET=NALL\n")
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
def mock_parts(engine, req):
    """Preview engine: tessellated parts, assembly bodies placed in world space."""
    if req.get("bodies"):
        out = []
        for b in req["bodies"]:
            with engine_lock(req):
                res = engine.regenerate(b.get("features", []), None)
            p = next((x for x in res["parts"] if x["id"] == b.get("part")), None)
            if p is None:
                continue
            m = b.get("matrix") or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
            v = p["verts"]
            nv = []
            for i in range(0, len(v), 3):
                x, y, z = v[i:i + 3]
                nv += [m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13], m[2] * x + m[6] * y + m[10] * z + m[14]]
            out.append(dict(p, verts=nv))
        return out
    with engine_lock(req):
        res = engine.regenerate(req.get("features", []), None)
    return [p for p in res["parts"] if not req.get("parts") or p["id"] in req["parts"]]


def structural_mock(job, engine, req):
    job.step("Preview engine: approximate result (install FreeCAD for real analysis)", 0.1)
    parts = mock_parts(engine, req)
    if not parts:
        raise UserError("No parts to simulate")
    loads = req.get("loads") or []
    if not any(l.get("type") == "fixed" for l in loads):
        raise UserError("Add at least one Fixed support")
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


# =========================================================================== fluid (OpenFOAM)
_FOAM_CACHE = {"t": 0, "v": None}


def find_openfoam():
    if time.time() - _FOAM_CACHE["t"] < 120 and _FOAM_CACHE["v"]:
        return _FOAM_CACHE["v"]
    v = _find_openfoam()
    _FOAM_CACHE.update(t=time.time(), v=v)
    return v


def _find_openfoam():
    """Where OpenFOAM is: {'kind': 'native', 'root', 'bin', 'version'} for the ESI Windows build,
    {'kind': 'wsl', 'bashrc'} for an install inside WSL, {'kind': 'bash', 'bashrc'} for one on this Linux, or
    {'kind': 'macapp', 'launcher'} for OpenFOAM.app. None if not found."""
    import glob
    if os.environ.get("GROMA_OPENFOAM_HIDE") == "1":       # tests: behave as if OpenFOAM weren't installed
        return None
    if os.environ.get("GROMA_OPENFOAM"):
        root = os.environ["GROMA_OPENFOAM"]
        bins = glob.glob(os.path.join(root, "platforms", "*", "bin", "simpleFoam*"))
        if bins:
            return {"kind": "native", "root": root, "bin": os.path.dirname(bins[0]), "version": os.path.basename(root)}
    if not hostos.WINDOWS:
        return find_posix_openfoam() or (openfoam_mac.find() if hostos.MAC else None)
    pats = [r"%USERPROFILE%\OpenFOAM\msys64\home\ofuser\OpenFOAM\OpenFOAM-v*",
            r"%ProgramFiles%\ESI-OpenCFD\OpenFOAM\v*\msys64\home\ofuser\OpenFOAM\OpenFOAM-v*",
            r"%ProgramFiles%\ESI-OpenCFD\OpenFOAM\v*", r"%ProgramFiles%\OpenFOAM\v*", r"C:\OpenFOAM\v*", r"%LOCALAPPDATA%\ESI-OpenCFD\OpenFOAM\v*",
            r"%ProgramFiles%\ESI-OpenCFD\OpenFOAM-v*", r"C:\msys64\opt\OpenFOAM*", r"%ProgramFiles%\blueCFD-Core-*\OpenFOAM-*"]
    for pat in pats:
        for root in sorted(glob.glob(os.path.expandvars(pat)), reverse=True):
            bins = glob.glob(os.path.join(root, "platforms", "*", "bin", "simpleFoam*"))
            if bins:
                inst = {"kind": "native", "root": root, "bin": os.path.dirname(bins[0]), "version": os.path.basename(root)}
                if native_runs(inst):
                    return inst
    return find_wsl_openfoam()


FOAM_BASHRCS = ["/usr/lib/openfoam/openfoam*/etc/bashrc", "/opt/openfoam*/etc/bashrc", "~/OpenFOAM/OpenFOAM-*/etc/bashrc",
                 "/opt/OpenFOAM/OpenFOAM-*/etc/bashrc"]


def _foam_version_key(p):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p)]


def find_posix_openfoam():
    """OpenFOAM installed on this Linux (or macOS) computer, used through its etc/bashrc like the WSL install:
    {'kind': 'bash', 'bashrc', 'version'}. GROMA_OPENFOAM_BASHRC names one directly (tests, unusual installs)."""
    import glob as _glob
    if os.environ.get("GROMA_OPENFOAM_BASHRC"):
        cands = [os.environ["GROMA_OPENFOAM_BASHRC"]]
    else:
        cands = sorted({p for pat in FOAM_BASHRCS for p in _glob.glob(os.path.expanduser(pat))}, key=_foam_version_key, reverse=True)
    for p in cands:
        if os.path.isfile(p) and shutil.which("bash"):
            return {"kind": "bash", "bashrc": p, "version": os.path.basename(os.path.dirname(os.path.dirname(p)))}
    return None


def foam_bash_command(bashrc, case, app, args=()):
    """The bash command that runs one OpenFOAM program on a case (WSL and Linux alike). WM_MPLIB=dummy: serial
    runs need no MPI installed."""
    import shlex
    return "source %s WM_MPLIB=dummy >/dev/null 2>&1; cd %s && %s" % (
        shlex.quote(bashrc), shlex.quote(case), " ".join(shlex.quote(str(x)) for x in [app] + list(args)))


def find_wsl_openfoam():
    """OpenFOAM inside WSL: first in the distribution Groma's setup installed it into, then in the default one."""
    if os.name == "nt" and shutil.which("wsl"):
        remembered = foam_distro()
        for distro in ([remembered] if remembered else []) + [None]:
            try:
                r = subprocess.run(wsl_cmd(distro) + ["-e", "bash", "-lc", "ls -d /usr/lib/openfoam/openfoam*/etc/bashrc /opt/openfoam*/etc/bashrc "
                                   "$HOME/OpenFOAM/OpenFOAM-*/etc/bashrc 2>/dev/null | sort -V -r | head -1"],
                                   capture_output=True, timeout=25, creationflags=0x08000000)
                line = r.stdout.decode("utf-8", "ignore").replace("\x00", "").strip()
                if line.endswith("bashrc"):
                    out = {"kind": "wsl", "bashrc": line, "version": line.split("/")[-3]}
                    if distro:
                        out["distro"] = distro
                    return out
            except Exception:
                pass
    return None


def wsl_cmd(distro=None, root=False):
    return ["wsl"] + (["-d", distro] if distro else []) + (["-u", "root"] if root else [])


# --------------------------------------------------------------------------- OpenFOAM setup (Simulation window button)
# One click installs OpenFOAM in WSL: WSL + Ubuntu first if the PC has no Linux distribution (Windows asks
# for permission, and the first time it may need a restart), then OpenFOAM from the openfoam.com apt repository.
SETUP = {"job": None}


def _foam_pref():
    return os.path.join(hostos.data_dir(), "openfoam-wsl-distro.txt")


def foam_distro():
    try:
        with open(_foam_pref(), encoding="utf-8") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def _remember_distro(name):
    try:
        os.makedirs(os.path.dirname(_foam_pref()), exist_ok=True)
        with open(_foam_pref(), "w", encoding="utf-8") as fh:
            fh.write(name or "")
    except OSError:
        pass


def _wsl_text(args, timeout=30):
    r = subprocess.run(["wsl"] + args, capture_output=True, timeout=timeout, creationflags=0x08000000,
                       env=dict(os.environ, WSL_UTF8="1"))
    out = (r.stdout + r.stderr)
    txt = out.decode("utf-16-le", "ignore") if out[1:2] == b"\x00" else out.decode("utf-8", "ignore")
    return r.returncode, txt.replace("\x00", "")


def wsl_info():
    """{'wsl': bool, 'distros': [{'name', 'default', 'version'}]}; wsl False when WSL isn't usable on this PC."""
    if os.name != "nt" or not shutil.which("wsl"):
        return {"wsl": False, "distros": []}
    try:
        code, txt = _wsl_text(["-l", "-v"])
    except Exception:
        return {"wsl": False, "distros": []}
    distros = []
    for line in txt.splitlines():
        parts = line.replace("*", " * ").split()
        if not parts or parts[0] == "NAME" or "nested virtualization" in line:
            continue
        default = parts[0] == "*"
        parts = parts[1:] if default else parts
        if len(parts) >= 3 and parts[-1].isdigit():
            distros.append({"name": " ".join(parts[:-2]), "default": default, "version": int(parts[-1])})
    return {"wsl": code == 0 or bool(distros), "distros": [d for d in distros if not d["name"].lower().startswith("docker-desktop")]}


def _debian_like(distro):
    try:
        code, txt = _wsl_text(["-d", distro, "-u", "root", "-e", "cat", "/etc/os-release"], timeout=60)
    except Exception:
        return False
    return code == 0 and bool(re.search(r"^(ID|ID_LIKE)=.*\b(ubuntu|debian)\b", txt, re.M))


def _setup_target(info):
    """The WSL distribution to put OpenFOAM in: the default one if it is Ubuntu/Debian, else one named Ubuntu."""
    ds = info["distros"]
    for d in sorted(ds, key=lambda d: (not d["default"], not d["name"].lower().startswith("ubuntu"))):
        if (d["default"] or d["name"].lower().startswith("ubuntu")) and _debian_like(d["name"]):
            return d["name"]
    return None


def openfoam_status():
    """What the Simulation window shows next to the fluid settings."""
    inst = find_openfoam()
    j = SETUP["job"]
    st = {"found": bool(inst), "kind": inst and inst["kind"], "version": inst and inst.get("version"),
          "distro": inst and inst.get("distro"), "blocked": sorted(set(BLOCKED.values())),
          "setup": j.status() if j is not None else None, "platform": os.name}
    if not inst and os.name == "nt":
        info = wsl_info()
        st["wsl"] = info
        ubuntu = [d["name"] for d in info["distros"] if d["default"] or d["name"].lower().startswith("ubuntu")]
        st["plan"] = "openfoam" if ubuntu else "wsl"
    elif not inst and hostos.MAC:
        arch, macos = openfoam_mac.machine()
        build = openfoam_mac.pick(arch, macos)
        st["plan"] = "macapp" if build else "unsupported"
        st["os"] = "macOS " + macos
        if build:
            st["download_mb"] = round(build["bytes"] / 1e6)
        else:
            st["why"] = openfoam_mac.unsupported_message(arch, macos)
    elif not inst:
        st["plan"] = "apt" if posix_setup_command(False) else "manual"
        st["os"] = _os_release().get("PRETTY_NAME")
    return st


def _os_release():
    out = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for line in fh:
                k, _, v = line.strip().partition("=")
                out[k] = v.strip('"')
    except OSError:
        pass
    return out


def posix_setup_command(simulate):
    """How the Set up OpenFOAM button installs it on this Linux: the openfoam.com apt repository on Ubuntu / Debian,
    as root through pkexec (the desktop asks for the password). None where that doesn't apply (other Linux, macOS)."""
    if hostos.WINDOWS or hostos.MAC:
        return None
    rel = _os_release()
    family = (rel.get("ID", "") + " " + rel.get("ID_LIKE", "")).lower()
    if not any(x in family.split() for x in ("ubuntu", "debian")) or not shutil.which("apt-get"):
        return None
    if not shutil.which("pkexec") or not shutil.which("bash"):
        return None
    return ["pkexec", "bash", "-c", FOAM_INSTALL % ("-s" if simulate else "")]


def openfoam_missing_message():
    """What to tell the user when an airflow run needs OpenFOAM and it isn't installed, for this computer's system."""
    if hostos.WINDOWS:
        return ("OpenFOAM isn't installed. Press Set up OpenFOAM in the simulation panel "
                "(or install it from openfoam.com), then run again.")
    if hostos.MAC:
        if not openfoam_mac.pick():
            return openfoam_mac.unsupported_message()
        return "OpenFOAM isn't installed. Press Set up OpenFOAM in the simulation panel, then run again."
    if posix_setup_command(False):
        return ("OpenFOAM isn't installed. Press Set up OpenFOAM in the simulation panel "
                "(or install it from openfoam.com), then run again.")
    return "OpenFOAM isn't installed. Install it from openfoam.com with your package manager, then run again."


FOAM_INSTALL = r"""
set -e
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -y -o DPkg::Lock::Timeout=600 -o Dpkg::Use-Pty=0"
if ! command -v curl >/dev/null 2>&1; then echo "Getting curl"; $APT update; $APT install curl ca-certificates; fi
if ! grep -rqs dl.openfoam.com /etc/apt/sources.list /etc/apt/sources.list.d/; then
  echo "Adding the openfoam.com package repository"
  curl -fsSL https://dl.openfoam.com/add-debian-repo.sh | bash
fi
echo "Reading the package lists"
$APT update
PKG=$(apt-cache search --names-only '^openfoam[0-9]+$' | awk '{print $1}' | sort -V | tail -1)
if [ -z "$PKG" ]; then echo "GROMA: no OpenFOAM package for this Linux version"; exit 3; fi
echo "GROMA-PKG $PKG"
$APT %s install "$PKG"
"""


def setup_openfoam():
    j = SETUP["job"]
    if j is not None and j.state == "running":
        return j
    SETUP["job"] = start("openfoam-setup", _setup_openfoam)
    return SETUP["job"]


def _setup_openfoam(job):
    if os.name != "nt":
        return _setup_openfoam_posix(job)
    job.step("Checking Windows Subsystem for Linux", 0.02)
    info = wsl_info()
    target = _setup_target(info)
    if not target:
        job.step("Installing WSL and Ubuntu. Windows asks for permission; downloading about 500 MB", 0.05)
        ps = ("$p = Start-Process wsl.exe -ArgumentList '--install','-d','Ubuntu','--no-launch' -Verb RunAs -Wait -PassThru; "
              "exit $p.ExitCode")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, creationflags=0x08000000)
        err = (r.stdout + r.stderr).decode("utf-8", "ignore")
        if r.returncode != 0 and ("canceled by the user" in err or "cancelled by the user" in err or "operation was canceled" in err.lower()):
            raise UserError("Windows didn't get permission to install WSL. Press Set up OpenFOAM again and choose Yes.")
        job.say("wsl --install finished (exit %s)" % r.returncode)
        info = wsl_info()
        if not any(d["name"].lower().startswith("ubuntu") for d in info["distros"]) and shutil.which("ubuntu.exe"):
            job.step("Registering Ubuntu", 0.2)
            subprocess.run(["ubuntu.exe", "install", "--root"], capture_output=True, timeout=900, creationflags=0x08000000)
            info = wsl_info()
        target = _setup_target(info)
        if not target:
            job.live.update(restart=True)
            return {"restart": True, "message": "WSL is installed. Restart Windows to finish it, then press Set up OpenFOAM again."}
    job.live.update(distro=target)
    job.step("Installing OpenFOAM in %s (about 400 MB; 5 to 15 minutes)" % target, 0.25)
    simulate = os.environ.get("GROMA_OPENFOAM_SETUP_SIMULATE") == "1"      # tests: apt only pretends to install
    seen = {"n": 0}

    def on_line(line):
        if line.startswith("GROMA-PKG "):
            job.live.update(package=line.split()[1])
            job.step("Installing %s" % line.split()[1], 0.35)
        elif line.startswith(("Get:", "Unpacking", "Setting up", "Inst ", "Conf ")):
            seen["n"] += 1
            job.progress = max(job.progress, min(0.95, 0.35 + 0.6 * (1 - math.exp(-seen["n"] / 120.0))))
        job.say(line[:300])
    try:
        job.run_proc(wsl_cmd(target, root=True) + ["-e", "bash", "-c", FOAM_INSTALL % ("-s" if simulate else "")],
                     tempfile.gettempdir(), on_line)
    except RuntimeError as e:
        why = str(e).split("):", 1)[-1].strip()
        if "no OpenFOAM package" in why:
            raise UserError("openfoam.com has no OpenFOAM package for the Linux version in %s yet." % target)
        raise RuntimeError("Installing OpenFOAM in %s failed: %s" % (target, why))
    job.step("Checking the installation", 0.97)
    _remember_distro(target)
    _FOAM_CACHE.update(t=0, v=None)
    inst = find_openfoam()
    if simulate:
        return {"ok": True, "simulated": True, "distro": target, "version": inst and inst.get("version")}
    if not inst:
        raise RuntimeError("OpenFOAM was installed but Groma can't find it in %s. See the log for details." % target)
    return {"ok": True, "distro": target, "version": inst.get("version"), "kind": inst["kind"]}


def _setup_openfoam_posix(job):
    if hostos.MAC:
        inst = openfoam_mac.install(job)
        _FOAM_CACHE.update(t=0, v=None)
        return {"ok": True, "version": inst["version"], "kind": inst["kind"]}
    simulate = os.environ.get("GROMA_OPENFOAM_SETUP_SIMULATE") == "1"      # tests: apt only pretends to install
    cmd = posix_setup_command(simulate)
    if not cmd:
        raise UserError("Install OpenFOAM from openfoam.com for your Linux (or use its Docker image), then run again.")
    job.step("Installing OpenFOAM from openfoam.com (about 400 MB; 5 to 15 minutes). Enter your password when asked", 0.1)
    seen = {"n": 0}

    def on_line(line):
        if line.startswith("GROMA-PKG "):
            job.live.update(package=line.split()[1])
            job.step("Installing %s" % line.split()[1], 0.35)
        elif line.startswith(("Get:", "Unpacking", "Setting up", "Inst ", "Conf ")):
            seen["n"] += 1
            job.progress = max(job.progress, min(0.95, 0.35 + 0.6 * (1 - math.exp(-seen["n"] / 120.0))))
        job.say(line[:300])
    try:
        job.run_proc(cmd, tempfile.gettempdir(), on_line)
    except RuntimeError as e:
        why = str(e).split("):", 1)[-1].strip()
        if "exit 126" in str(e) or "exit 127" in str(e) or "code 126" in str(e) or "code 127" in str(e):
            raise UserError("Installing OpenFOAM needs your password: press Set up OpenFOAM again and enter it.")
        if "no OpenFOAM package" in why:
            raise UserError("openfoam.com has no OpenFOAM package for this Linux version yet.")
        raise RuntimeError("Installing OpenFOAM failed: %s" % why)
    job.step("Checking the installation", 0.97)
    _FOAM_CACHE.update(t=0, v=None)
    inst = find_openfoam()
    if simulate:
        return {"ok": True, "simulated": True, "version": inst and inst.get("version")}
    if not inst:
        raise RuntimeError("OpenFOAM was installed but Groma can't find it. See the log for details.")
    return {"ok": True, "version": inst.get("version"), "kind": inst["kind"]}


_NATIVE_OK = {}
BLOCKED = {}


def _native_note():
    return os.path.join(tempfile.gettempdir(), "groma-sim", "native-openfoam-unusable.txt")


def mark_native_unusable(inst, why):
    """Remember (across engine restarts) that this Windows build can't do a full run here."""
    _NATIVE_OK[inst["bin"]] = False
    BLOCKED[inst["bin"]] = why
    try:
        os.makedirs(os.path.dirname(_native_note()), exist_ok=True)
        with open(_native_note(), "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\n" % (inst["bin"], why))
    except OSError:
        pass


def native_runs(inst):
    """The Windows build only counts if its programs start (Smart App Control blocks unsigned ones)."""
    key = inst["bin"]
    if key not in _NATIVE_OK and shutil.which("wsl"):
        try:
            with open(_native_note(), encoding="utf-8") as fh:
                for line in fh:
                    b, _, why = line.rstrip("\n").partition("\t")
                    if b == key:
                        _NATIVE_OK[key] = False
                        BLOCKED[key] = why
        except OSError:
            pass
    if key not in _NATIVE_OK:
        class J:
            cancelled = False
            proc = None
        f = Foam(J(), inst, tempfile.gettempdir())
        try:
            _NATIVE_OK[key] = True
            for app in ("blockMesh", "snappyHexMesh", "simpleFoam"):   # Smart App Control may block some and not others
                r = subprocess.run([os.path.join(inst["bin"], hostos.exe_name(app)), "-help"], capture_output=True, env=f.env, timeout=30,
                                   **hostos.no_window())
                if r.returncode != 0:
                    _NATIVE_OK[key] = False
                    if r.returncode & 0xFFFFFFFF == 0xC0E90002:
                        BLOCKED[key] = "Windows Smart App Control blocks the OpenFOAM Windows programs on this PC"
                    break
        except Exception as e:
            _NATIVE_OK[key] = False
            BLOCKED[key] = str(e)
    return _NATIVE_OK[key]


def wsl_path(p):
    p = os.path.abspath(p)
    return "/mnt/%s%s" % (p[0].lower(), p[2:].replace("\\", "/"))


class Foam:
    """Runs OpenFOAM utilities: the native Windows build, WSL, an install on this Linux, or OpenFOAM.app on a Mac."""

    def __init__(self, job, inst, case):
        self.job, self.inst, self.case = job, inst, case
        self.env = None
        if inst["kind"] == "native":
            root = inst["root"]
            plat = os.path.dirname(inst["bin"])
            lib = os.path.join(plat, "lib")
            # serial runs: the dummy Pstream avoids needing Microsoft MPI installed
            pst = os.path.join(lib, "dummy") if os.path.isdir(os.path.join(lib, "dummy")) else os.path.join(lib, "mpi")
            libs = [lib, pst] + [d for d in glob_dirs(lib) if os.path.basename(d) not in ("mpi", "dummy", "msmpi", "sys-mpi")]
            third = [d for d in glob(os.path.join(os.path.dirname(root), "ThirdParty-*", "platforms", "*", "lib"))]
            msys = root.split(os.sep + "home" + os.sep)[0] if (os.sep + "msys64" + os.sep) in root else None
            rt = [os.path.join(msys, "mingw64", "bin")] if msys else []
            # Microsoft MPI runtime: a system install, or msmpi.dll unpacked next to OpenFOAM (no admin needed)
            mpi = [p for p in (os.path.join(os.path.expandvars("%USERPROFILE%"), "OpenFOAM", "msmpi"),
                               os.path.join(os.path.dirname(msys) if msys else root, "msmpi"),
                               os.path.expandvars(r"%ProgramFiles%\Microsoft MPI\Bin")) if os.path.isdir(p)]
            extra = [inst["bin"]] + libs + third + mpi + [d for d in rt if os.path.isdir(d)]
            self.env = dict(os.environ, WM_PROJECT_DIR=root, WM_PROJECT="OpenFOAM", WM_PROJECT_VERSION=inst.get("version", ""),
                            FOAM_ETC=os.path.join(root, "etc"), FOAM_SIGFPE="false",
                            PATH=os.pathsep.join(extra + [os.environ.get("PATH", "")]))

    def run(self, app, args=(), on_line=None):
        if self.inst["kind"] == "native":
            exe = os.path.join(self.inst["bin"], app + ".exe")
            if not os.path.exists(exe):
                exe = os.path.join(self.inst["bin"], app)
            try:
                return self.job.run_proc([exe, "-case", self.case] + list(args), self.case, on_line, env=self.env)
            except OSError as e:
                if getattr(e, "winerror", None) in (4551, 1260, 225) or "Application Control" in str(e):
                    raise FoamBlocked("%s: %s" % (app, e))
                raise
            except RuntimeError as e:
                if "3236495362" in str(e) or "0xC0E90002" in str(e).upper() or "-1058471934" in str(e):
                    raise FoamBlocked("%s: %s" % (app, e))
                raise
        if self.inst["kind"] == "macapp":
            return openfoam_mac.run(self.job, self.inst, self.case, app, args, on_line)
        if self.inst["kind"] == "bash":            # OpenFOAM installed on this Linux / macOS computer
            return self.job.run_proc(["bash", "-lc", foam_bash_command(self.inst["bashrc"], self.case, app, args)], self.case, on_line)
        # WM_MPLIB=dummy: serial runs need no MPI installed
        cmd = "source %s WM_MPLIB=dummy >/dev/null 2>&1; cd '%s' && %s %s" % (self.inst["bashrc"], wsl_path(self.case), app, " ".join(args))
        return self.job.run_proc(wsl_cmd(self.inst.get("distro")) + ["-e", "bash", "-lc", cmd], self.case, on_line)


def glob(p):
    import glob as g
    return g.glob(p)


def glob_dirs(base, sub=None):
    out = []
    if not os.path.isdir(base):
        return out
    for root, dirs, files in os.walk(base):
        if root.count(os.sep) - base.count(os.sep) > 3:
            dirs[:] = []
        if sub is None or os.path.basename(root) == sub:
            out.append(root)
    return out


HDR = """FoamFile
{
    version 2.0;
    format ascii;
    class %s;
    object %s;
}
"""


def foam_file(case, rel, cls, body):
    path = os.path.join(case, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="\n") as fh:
        fh.write(HDR % (cls, os.path.basename(rel)) + body)


def vec(v):
    return "(%.9g %.9g %.9g)" % tuple(v)


FLUID_DEFAULTS = {
    "medium": "air", "speed": 10, "direction": "x", "ground": False, "quality": "medium",
    # expert settings (all optional)
    "angle_of_attack": 0.0,      # deg, tilts the flow toward the lift direction
    "yaw": 0.0,                  # deg, tilts the flow sideways
    "turbulence": "kOmegaSST",   # kOmegaSST | kEpsilon | realizableKE | laminar
    "intensity": 1.0,            # turbulence intensity at the inlet, %
    "iterations": None,          # default from quality
    "convergence": 1e-4,         # stop when the pressure residual drops below this
    "upstream": 3.0, "downstream": 8.0, "sides": 2.5,   # tunnel size in part lengths
    "surface_level": None,       # [min, max] refinement levels at the part (default from quality)
    "wake": True,                # refine the wake region
    "layers": 0,                 # boundary-layer cells on the part
    "rho": None, "nu": None,     # custom fluid (kg/m3, m2/s)
    "ref_area": None,            # mm2, for Cd/Cl (default: frontal area estimate)
    "ref_length": None,          # mm, for moment coefficients
    "rotation": None,            # {rpm, axis: 'x'|'y'|'z'|[x,y,z], origin: [mm], radius: mm, length: mm}
    "time": "steady",            # steady (simpleFoam) | transient (pimpleFoam: vortex shedding, start-up flows)
    "end_time": None,            # s, transient (default: the air passes the part about 15 times)
    "max_courant": 1.0,          # transient time-step limit
    "flow_detail": "medium",     # how finely the 3D flow is kept for viewing: low | medium | high
    "custom": None,              # expert: raw OpenFOAM entries appended to {controlDict, fvSchemes, fvSolution, snappyHexMeshDict, transportProperties}
}

FLOW_GRID = {"low": 90000, "medium": 260000, "high": 700000}


def fluid_settings(fl):
    out = dict(FLUID_DEFAULTS)
    out.update({k: v for k, v in (fl or {}).items() if v is not None})
    return out


def rot_toward(d, other, deg):
    a = math.radians(deg)
    return unit([d[i] * math.cos(a) + other[i] * math.sin(a) for i in range(3)])


def fluid_case(case, stl_name, bb, fl, iters, thick=None, area=None, prop_stl=None):
    """Write a wind-tunnel case. bb: part bounding box in metres [x0,y0,z0,x1,y1,z1]."""
    fl = fluid_settings(fl)
    medium = dict(FLUIDS.get(fl["medium"], FLUIDS["air"]))
    if fl.get("rho"):
        medium["rho"] = float(fl["rho"])
    if fl.get("nu"):
        medium["nu"] = float(fl["nu"])
    U = float(fl["speed"])
    d0 = unit(AXES.get(str(fl["direction"]).lower(), [1, 0, 0]))
    ax = max(range(3), key=lambda i: abs(d0[i]))
    sgn = 1 if d0[ax] > 0 else -1
    lift_dir = [0, 0, 1] if ax != 2 else [1, 0, 0]
    side_dir = vcross(d0, lift_dir)
    d = d0
    if fl["angle_of_attack"]:
        d = rot_toward(d, lift_dir, float(fl["angle_of_attack"]))
    if fl["yaw"]:
        d = rot_toward(d, side_dir, float(fl["yaw"]))
    lift_dir = unit(vcross(side_dir, d))       # lift and side stay perpendicular to the actual flow
    side_dir = unit(vcross(d, lift_dir))
    size = [bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]]
    L = max(size)
    ground = bool(fl["ground"]) and ax != 2
    up_k, down_k, side_k = float(fl["upstream"]), float(fl["downstream"]), float(fl["sides"])
    lo, hi = [0.0] * 3, [0.0] * 3
    for i in range(3):
        if i == ax:
            lo[i] = bb[i] - (up_k if sgn > 0 else down_k) * L
            hi[i] = bb[i + 3] + (down_k if sgn > 0 else up_k) * L
        else:
            lo[i] = bb[i] - side_k * L
            hi[i] = bb[i + 3] + side_k * L
    if ground:
        lo[2] = bb[2]
        hi[2] = bb[5] + (side_k + 0.5) * L
    q = {"coarse": 1.0, "medium": 1.4, "fine": 2.0}.get(fl["quality"], 1.4)
    h = L / (3.0 * q)                    # background cell size
    n = [max(4, int(round((hi[i] - lo[i]) / h))) for i in range(3)]
    lvl = tuple(int(v) for v in fl["surface_level"]) if fl.get("surface_level") else \
        {"coarse": (2, 3), "medium": (3, 4), "fine": (4, 5)}.get(fl["quality"], (3, 4))
    wake_lvl = max(1, lvl[0] - 1)
    if not fl.get("surface_level") and thick and area:
        # thin parts (tubes, blades, sheets) need cells several times smaller than their thickness,
        # within a budget of cells on the surface so big parts don't explode the mesh
        per, budget = {"coarse": (4, 12000), "medium": (6, 35000), "fine": (10, 110000)}.get(fl["quality"], (6, 35000))
        cs = max(thick / per, math.sqrt(area / budget))
        need = int(math.ceil(math.log2(max(h / cs, 1.0))))
        need = min(max(need, lvl[0]), 8)
        lvl = (need, need + 1 if need < 8 else need)
        # the wake box: cells about L/40 (coarse L/25, fine L/60), capped by a cell budget
        per_w, budget_w = {"coarse": (25, 40000), "medium": (40, 110000), "fine": (60, 300000)}.get(fl["quality"], (40, 110000))
        wake_lvl = max(1, min(int(round(math.log2(max(h / (L / per_w), 1.0)))), lvl[0] - 1))
        wvol = (L * 0.8 + L) * (L * 0.8 + size[(ax + 1) % 3]) * (L * 0.8 + size[(ax + 2) % 3]) + 2.5 * L * L * L
        while wake_lvl > 1 and wvol / (h / 2 ** wake_lvl) ** 3 > budget_w:
            wake_lvl -= 1

    # rotating zone (MRF) for propellers, fans and rotors
    rot = fl.get("rotation") or None
    if rot and float(rot.get("rpm") or 0) == 0:
        rot = None
    rinfo = None
    if rot:
        raxis = rot.get("axis", "z")
        raxis = unit(AXES.get(str(raxis).lower(), [0, 0, 1]) if isinstance(raxis, str) else [float(v) for v in raxis])
        cen_m = [(bb[i] + bb[i + 3]) / 2 for i in range(3)]
        org = [float(v) / 1000.0 for v in rot["origin"]] if rot.get("origin") else cen_m
        # radius: farthest part extent from the axis, plus margin
        corners = [[bb[0 + 3 * (k & 1)], bb[1 + 3 * ((k >> 1) & 1)], bb[2 + 3 * ((k >> 2) & 1)]] for k in range(8)]
        def rdist(p):
            v = [p[i] - org[i] for i in range(3)]
            t = vdot(v, raxis)
            return math.sqrt(max(vdot(v, v) - t * t, 0.0)), t
        R_auto = max(rdist(c)[0] for c in corners) * 1.08
        R = float(rot["radius"]) / 1000.0 if rot.get("radius") else R_auto
        ts = [rdist(c)[1] for c in corners]
        half = float(rot["length"]) / 2000.0 if rot.get("length") else (max(ts) - min(ts)) / 2 * 1.3 + 0.05 * R
        mid = (max(ts) + min(ts)) / 2 if not rot.get("length") else 0.0
        p1 = [org[i] + raxis[i] * (mid - half) for i in range(3)]
        p2 = [org[i] + raxis[i] * (mid + half) for i in range(3)]
        omega = float(rot["rpm"]) * 2 * math.pi / 60.0
        rinfo = {"axis": raxis, "origin": org, "omega": omega, "radius": R, "rpm": float(rot["rpm"]), "part_radius": (float(rot["part_radius"]) / 1000.0) if rot.get("part_radius") else R_auto / 1.08}
        L = max(L, 2 * R)

    names = {}
    for i in range(3):
        names[(i, 0)] = names[(i, 1)] = "sides"
    names[(ax, 0 if sgn > 0 else 1)] = "inlet"
    names[(ax, 1 if sgn > 0 else 0)] = "outlet"
    if ground:
        names[(2, 0)] = "ground"
    V = [[lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]], [hi[0], hi[1], lo[2]], [lo[0], hi[1], lo[2]],
         [lo[0], lo[1], hi[2]], [hi[0], lo[1], hi[2]], [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]]]
    faces = {(0, 0): (0, 4, 7, 3), (0, 1): (1, 2, 6, 5), (1, 0): (0, 1, 5, 4), (1, 1): (3, 7, 6, 2), (2, 0): (0, 3, 2, 1), (2, 1): (4, 5, 6, 7)}
    patches = {}
    for k, nm in names.items():
        patches.setdefault(nm, []).append(faces[k])
    ptype = {"inlet": "patch", "outlet": "patch", "sides": "patch", "ground": "wall"}
    bnd = "".join("    %s\n    {\n        type %s;\n        faces\n        (\n%s        );\n    }\n" % (
        nm, ptype[nm], "".join("            (%d %d %d %d)\n" % f for f in fs)) for nm, fs in patches.items())
    foam_file(case, "system/blockMeshDict", "dictionary",
              "scale 1;\nvertices\n(\n%s);\nblocks\n(\n    hex (0 1 2 3 4 5 6 7) (%d %d %d) simpleGrading (1 1 1)\n);\nboundary\n(\n%s);\n"
              % ("".join("    %s\n" % vec(v) for v in V), n[0], n[1], n[2], bnd))
    cen = [(bb[i] + bb[i + 3]) / 2 for i in range(3)]
    inside = list(cen)                    # a point in the fluid, upstream of the part (and outside any rotor)
    reach = max(1.5 * max(size), (rinfo["radius"] * 1.5) if rinfo else 0)
    inside[ax] = (bb[ax] - reach) if sgn > 0 else (bb[ax + 3] + reach)
    inside[ax] = min(max(inside[ax], lo[ax] + 0.1 * h), hi[ax] - 0.1 * h)
    inside = [v + 1.234e-4 * max(size) for v in inside]
    Ls = max(size)
    wlo = [bb[i] - 0.4 * Ls for i in range(3)]
    whi = [bb[i + 3] + 0.4 * Ls for i in range(3)]
    if sgn > 0:
        whi[ax] = bb[ax + 3] + 2.5 * Ls
    else:
        wlo[ax] = bb[ax] - 2.5 * Ls
    if ground:
        wlo[2] = lo[2]
    geom = '    part { type triSurfaceMesh; file "%s"; }\n' % stl_name
    surfs = "part { level (%d %d); patchInfo { type wall; } }" % lvl
    if prop_stl:      # the spinning part on its own patch, so only it spins and its forces are reported apart
        geom += '    prop { type triSurfaceMesh; file "%s"; }\n' % prop_stl
        surfs += " prop { level (%d %d); patchInfo { type wall; } }" % lvl
    regions = ""
    if fl["wake"]:
        geom += "    wake { type searchableBox; min %s; max %s; }\n" % (vec(wlo), vec(whi))
        regions += "wake { mode inside; levels ((1E15 %d)); } " % wake_lvl
    if rinfo:
        geom += "    rotor { type searchableCylinder; point1 %s; point2 %s; radius %.9g; }\n" % (vec(p1), vec(p2), rinfo["radius"])
        surfs += " rotor { level (%d %d); faceZone rotor; cellZone rotor; cellZoneInside inside; }" % (max(1, lvl[0] - 1), max(1, lvl[0] - 1))
        regions += "rotor { mode inside; levels ((1E15 %d)); } " % max(1, lvl[0] - 1)
    nl = int(fl.get("layers") or 0)
    foam_file(case, "system/snappyHexMeshDict", "dictionary", """castellatedMesh true;
snap true;
addLayers %s;
geometry
{
%s}
castellatedMeshControls
{
    maxLocalCells 3000000;
    maxGlobalCells 8000000;
    minRefinementCells 10;
    maxLoadUnbalance 0.10;
    nCellsBetweenLevels 3;
    features ();
    refinementSurfaces { %s }
    resolveFeatureAngle 30;
    refinementRegions { %s}
    locationInMesh %s;
    allowFreeStandingZoneFaces true;
}
snapControls
{
    nSmoothPatch 3;
    tolerance 2.0;
    nSolveIter 50;
    nRelaxIter 5;
    nFeatureSnapIter 10;
    implicitFeatureSnap true;
    explicitFeatureSnap false;
    multiRegionFeatureSnap false;
}
addLayersControls
{
    relativeSizes true; layers { "(part|prop)" { nSurfaceLayers %d; } } expansionRatio 1.2; finalLayerThickness 0.4; minThickness 0.1;
    nGrow 0; featureAngle 120; nRelaxIter 3; nSmoothSurfaceNormals 1; nSmoothNormals 3; nSmoothThickness 10;
    maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio 0.3; minMedialAxisAngle 90; nBufferCellsNoExtrude 0; nLayerIter 50;
}
meshQualityControls
{
    maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness 4; maxConcave 80; minVol 1e-30; minTetQuality 1e-30;
    minArea -1; minTwist 0.02; minDeterminant 0.001; minFaceWeight 0.05; minVolRatio 0.01; minTriangleTwist -1;
    nSmoothScale 4; errorReduction 0.75;
}
mergeTolerance 1e-6;
""" % ("true" if nl > 0 else "false", geom, surfs, regions, vec(inside), nl))

    Uv = vscale(d, U)
    nu = medium["nu"]
    Uref = max(U, (abs(rinfo["omega"]) * rinfo["radius"] * 0.2) if rinfo else 0.0, 0.5)
    I, ls = max(float(fl["intensity"]), 0.01) / 100.0, 0.07 * L
    k = 1.5 * (Uref * I) ** 2
    om = math.sqrt(k) / (0.09 ** 0.25 * ls)
    eps = 0.09 ** 0.75 * k ** 1.5 / ls
    model = str(fl["turbulence"])
    laminar = model == "laminar"
    gnd_U = "        ground { type fixedValue; value uniform %s; }\n" % vec(Uv) if ground else ""
    gnd = lambda s_: "        ground { %s }\n" % s_ if ground else ""
    common = "        sides { type slip; }\n"
    foam_file(case, "0/U", "volVectorField", "dimensions [0 1 -1 0 0 0 0];\ninternalField uniform %s;\nboundaryField\n{\n"
              "        inlet { type fixedValue; value uniform %s; }\n        outlet { type inletOutlet; inletValue uniform (0 0 0); value uniform %s; }\n"
              "%s        \"(part|prop)\" { type noSlip; }\n%s}\n" % (vec(Uv), vec(Uv), vec(Uv), common, gnd_U))
    foam_file(case, "0/p", "volScalarField", "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform 0;\nboundaryField\n{\n"
              "        inlet { type zeroGradient; }\n        outlet { type fixedValue; value uniform 0; }\n        sides { type slip; }\n"
              "        \"(part|prop)\" { type zeroGradient; }\n%s}\n" % gnd("type zeroGradient;"))
    for fname, val, wall, dims in (("k", k, "kqRWallFunction", "[0 2 -2 0 0 0 0]"), ("omega", om, "omegaWallFunction", "[0 0 -1 0 0 0 0]"),
                                   ("epsilon", eps, "epsilonWallFunction", "[0 2 -3 0 0 0 0]")):
        foam_file(case, "0/" + fname, "volScalarField", "dimensions %s;\ninternalField uniform %.6g;\nboundaryField\n{\n"
                  "        inlet { type fixedValue; value uniform %.6g; }\n        outlet { type inletOutlet; inletValue uniform %.6g; value uniform %.6g; }\n"
                  "        sides { type slip; }\n        \"(part|prop)\" { type %s; value uniform %.6g; }\n%s}\n"
                  % (dims, val, val, val, val, wall, val, gnd("type %s; value uniform %.6g;" % (wall, val))))
    nutw = "nutUSpaldingWallFunction" if model == "kOmegaSST" else "nutkWallFunction"
    foam_file(case, "0/nut", "volScalarField", "dimensions [0 2 -1 0 0 0 0];\ninternalField uniform 0;\nboundaryField\n{\n"
              "        inlet { type calculated; value uniform 0; }\n        outlet { type calculated; value uniform 0; }\n        sides { type calculated; value uniform 0; }\n"
              "        \"(part|prop)\" { type %s; value uniform 0; }\n%s}\n" % (nutw, gnd("type %s; value uniform 0;" % nutw)))
    foam_file(case, "constant/transportProperties", "dictionary", "transportModel Newtonian;\nnu %.6g;\n" % nu)
    if laminar:
        foam_file(case, "constant/turbulenceProperties", "dictionary", "simulationType laminar;\n")
        foam_file(case, "constant/momentumTransport", "dictionary", "simulationType laminar;\n")
    else:
        foam_file(case, "constant/turbulenceProperties", "dictionary", "simulationType RAS;\nRAS { RASModel %s; turbulence on; printCoeffs off; }\n" % model)
        foam_file(case, "constant/momentumTransport", "dictionary", "simulationType RAS;\nRAS { model %s; turbulence on; printCoeffs off; }\n" % model)
    if rinfo:
        foam_file(case, "constant/MRFProperties", "dictionary",
                  "MRF1\n{\n    cellZone rotor;\n    active yes;\n    nonRotatingPatches (%s);\n    origin %s;\n    axis %s;\n    omega %.9g;\n}\n"
                  % ("part" if prop_stl else "", vec(rinfo["origin"]), vec(rinfo["axis"]), rinfo["omega"]))
    cut_n = side_dir
    cofr = rinfo["origin"] if rinfo else cen
    transient = fl.get("time") == "transient"
    Lpart = max(size)
    if transient:
        end_time = float(fl.get("end_time") or 15.0 * Lpart / max(U, 0.1))
        dt0 = 0.2 * h / max(Uref, 0.1) / (2 ** lvl[1])
        timing = ("application pimpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime %.6g;\ndeltaT %.6g;\n"
                  "adjustTimeStep yes;\nmaxCo %.4g;\nmaxDeltaT %.6g;\nwriteControl adjustableRunTime;\nwriteInterval %.6g;\npurgeWrite 1;\n"
                  % (end_time, dt0, float(fl.get("max_courant") or 1.0), end_time / 50.0, end_time))
    else:
        end_time = iters
        timing = ("application simpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime %d;\ndeltaT 1;\n"
                  "writeControl timeStep;\nwriteInterval %d;\npurgeWrite 1;\n" % (iters, iters))
    wall_fos = "" if laminar else """    yPlus
    {
        type yPlus;
        libs (fieldFunctionObjects);
        writeControl writeTime;
        log false;
    }
"""
    pats = "part prop" if prop_stl else "part"
    split_fos = ""
    if prop_stl:      # forces on the spinning part and on the rest, separately
        for nm, pt in (("forcesProp", "prop"), ("forcesBody", "part")):
            split_fos += """    %s
    {
        type forces;
        libs (forces);
        writeControl timeStep;
        writeInterval 1;
        log false;
        patches (%s);
        rho rhoInf;
        rhoInf %.6g;
        CofR %s;
    }
""" % (nm, pt, medium["rho"], vec(rinfo["origin"] if (nm == "forcesProp" and rinfo) else cen))
    foam_file(case, "system/controlDict", "dictionary", timing + """writeFormat ascii;
writePrecision 7;
timeFormat general;
runTimeModifiable false;
functions
{
    forces
    {
        type forces;
        libs (forces);
        writeControl timeStep;
        writeInterval 1;
        log true;
        patches (%s);
        rho rhoInf;
        rhoInf %.6g;
        CofR %s;
    }
    wallShearStress
    {
        type wallShearStress;
        libs (fieldFunctionObjects);
        patches (%s);
        writeControl writeTime;
        log false;
    }
%s    surfaces
    {
        type surfaces;
        libs (sampling);
        writeControl onEnd;
        surfaceFormat vtk;
        formatOptions { vtk { legacy true; format ascii; } }
        fields (p U wallShearStress%s);
        interpolationScheme cellPoint;
        surfaces
        {
            partSurface { type patch; patches (%s); interpolate true; }
            slice { type cuttingPlane; point %s; normal %s; interpolate true; }
        }
    }
}
""" % (pats, medium["rho"], vec(cofr), pats, split_fos + wall_fos, "" if laminar else " yPlus", pats, vec(cen), vec(cut_n)))
    foam_file(case, "system/fvSchemes", "dictionary", ("ddtSchemes { default Euler; }\n" if transient else "ddtSchemes { default steadyState; }\n") + """
gradSchemes { default Gauss linear; grad(U) cellLimited Gauss linear 1; }
divSchemes
{
    default none;
    div(phi,U) %sGauss linearUpwindV grad(U);
    div(phi,k) %sGauss upwind;
    div(phi,omega) %sGauss upwind;
    div(phi,epsilon) %sGauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited corrected 0.5; }
wallDist { method meshWave; }
""" % (("",) * 4 if transient else ("bounded ",) * 4))
    conv = float(fl["convergence"])
    if transient:
        foam_file(case, "system/fvSolution", "dictionary", """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-6; relTol 0.05; }
    pFinal { $p; relTol 0; }
    "(U|k|omega|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; }
    "(U|k|omega|epsilon)Final" { $U; relTol 0; }
}
PIMPLE
{
    nOuterCorrectors 2;
    nCorrectors 2;
    nNonOrthogonalCorrectors 0;
    momentumPredictor yes;
}
relaxationFactors { equations { ".*" 1; } }
""")
    else:
        foam_file(case, "system/fvSolution", "dictionary", """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.05; }
    "(U|k|omega|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }
}
SIMPLE
{
    nNonOrthogonalCorrectors 0;
    consistent yes;
    residualControl { p %.3g; U %.3g; "(k|omega|epsilon)" %.3g; }
}
relaxationFactors { equations { U %s; ".*" 0.7; } fields { p 0.9; } }
""" % (conv, conv / 10, conv / 10, "0.7" if rinfo else "0.9"))
    # expert: raw OpenFOAM entries appended to the generated files (later entries win)
    files = {"controlDict": "system/controlDict", "fvSchemes": "system/fvSchemes", "fvSolution": "system/fvSolution",
             "snappyHexMeshDict": "system/snappyHexMeshDict", "transportProperties": "constant/transportProperties",
             "blockMeshDict": "system/blockMeshDict"}
    append_expert(case, files, fl.get("custom"))
    open(os.path.join(case, "case.foam"), "w").close()         # lets ParaView open the case directly
    return {"U": U, "d": d, "lift": lift_dir, "side": side_dir, "rho": medium["rho"], "L": L, "ax": ax, "rot": rinfo,
            "transient": transient, "end_time": end_time, "bb": bb, "nu": nu, "detail": fl.get("flow_detail", "medium"),
            "ref_area": fl.get("ref_area"), "ref_length": fl.get("ref_length"), "cofr": cofr,
            "levels": [lvl[0], lvl[1], h / 2 ** lvl[0] * 1000.0, wake_lvl], "thick": thick}


def read_vtk_legacy(path):
    """Points, triangles and point/cell fields from a legacy ASCII VTK polydata file."""
    with open(path, "r", errors="replace") as fh:
        tok = fh.read().split()
    i, pts, polys, fields = 0, [], [], {}
    npts = ncells = 0
    mode = None
    while i < len(tok):
        t = tok[i]
        if t == "POINTS":
            npts = int(tok[i + 1]); i += 3
            pts = [float(x) for x in tok[i:i + 3 * npts]]; i += 3 * npts; continue
        if t == "POLYGONS":
            nc = int(tok[i + 1]); i += 3
            for _ in range(nc):
                k = int(tok[i]); ids = [int(x) for x in tok[i + 1:i + 1 + k]]; i += 1 + k
                for j in range(1, k - 1):
                    polys.append((ids[0], ids[j], ids[j + 1]))
            ncells = nc
            continue
        if t in ("POINT_DATA", "CELL_DATA"):
            mode = t; i += 2; continue
        if t == "FIELD":
            nf = int(tok[i + 2]); i += 3
            for _ in range(nf):
                name, ncomp, ntup = tok[i], int(tok[i + 1]), int(tok[i + 2]); i += 4
                vals = [float(x) for x in tok[i:i + ncomp * ntup]]; i += ncomp * ntup
                fields[(mode, name)] = (ncomp, vals)
            continue
        if t in ("SCALARS", "VECTORS"):
            name = tok[i + 1]; ncomp = 1 if t == "SCALARS" else 3
            i += 3
            if t == "SCALARS" and i < len(tok) and not _isnum(tok[i]) and tok[i] != "LOOKUP_TABLE":
                ncomp = int(tok[i]); i += 1
            if tok[i] == "LOOKUP_TABLE":
                i += 2
            cnt = (npts if mode == "POINT_DATA" else ncells) * ncomp
            fields[(mode, name)] = (ncomp, [float(x) for x in tok[i:i + cnt]]); i += cnt
            continue
        i += 1
    return pts, polys, fields


def _isnum(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def point_field(pts, polys, fields, name, ncomp_want):
    n = len(pts) // 3
    f = fields.get(("POINT_DATA", name))
    if f:
        ncomp, vals = f
    else:
        f = fields.get(("CELL_DATA", name))
        if not f:
            return None
        ncomp, cv = f
        # cell data per source polygon; our polygons were split into triangles, so only map 1:1 when all were triangles
        return None if len(cv) // ncomp != len(polys) else _cell_to_point(n, polys, ncomp, cv)
    return ncomp, vals


def _cell_to_point(n, polys, ncomp, cv):
    acc = [0.0] * (n * ncomp); cnt = [0] * n
    for c, tri in enumerate(polys):
        for v in tri:
            cnt[v] += 1
            for k in range(ncomp):
                acc[v * ncomp + k] += cv[c * ncomp + k]
    return ncomp, [acc[i] / max(cnt[i // ncomp], 1) for i in range(len(acc))]


class FoamBlocked(RuntimeError):
    pass


def fluid(job, engine, req):
    """Airflow run. If Windows blocks the native OpenFOAM programs mid-run, switch to WSL and start over."""
    try:
        return _fluid(job, engine, req, None)
    except FoamBlocked as e:
        inst = find_openfoam()
        if inst and inst.get("kind") == "native":
            _NATIVE_OK[inst["bin"]] = False
            BLOCKED[inst["bin"]] = str(e)
        _FOAM_CACHE.update(t=0, v=None)
        inst = find_openfoam()
        if not inst or inst.get("kind") == "native":
            raise UserError("Windows blocked the OpenFOAM programs (%s) and no WSL install of OpenFOAM was found" % e)
        job.say("Windows blocked the native OpenFOAM programs; running with OpenFOAM in WSL instead")
        job.series.pop("residuals", None)
        return _fluid(job, engine, req, inst)


def _fluid(job, engine, req, inst=None):
    import MeshPart
    inst = inst or find_openfoam()
    if not inst:
        raise UserError(openfoam_missing_message())
    fl = req.get("fluid") or {}
    job.step("Building geometry", 0.02)
    bodies = build_bodies(engine, req)
    shapes = [b["shape"] for b in bodies]
    if not shapes:
        raise UserError("No parts to simulate")
    solid = shapes[0] if len(shapes) == 1 else shapes[0].fuse(shapes[1:]).removeSplitter()
    internal = fl.get("internal") or None
    # a chosen spinning part (propeller on an aircraft): its own surface, and a rotating zone fitted to it
    rot = dict(fl.get("rotation") or {})
    rotor_shape, static_shape = None, None
    if rot.get("rpm") and rot.get("part") and not internal:
        hit = [b for b in bodies if b.get("id") == rot["part"]]
        if not hit:
            raise UserError("The spinning part is no longer in this simulation. Pick it again under It spins.")
        rotor_shape = hit[0]["shape"]
        rest = [b["shape"] for b in bodies if b is not hit[0]]
        if rest:
            static_shape = rest[0] if len(rest) == 1 else rest[0].fuse(rest[1:]).removeSplitter()
        fit = fit_rotor_zone(rotor_shape, rot)
        rot.update(fit)
        fl = dict(fl, rotation=rot)
        job.say("Spinning part: %s at %g rpm about (%.3g, %.3g, %.3g) through (%.1f, %.1f, %.1f) mm; spinning zone radius %.1f mm, length %.1f mm"
                % ((hit[0]["name"], float(rot["rpm"])) + tuple(rot["axis"]) + tuple(fit["hub"]) + (fit["radius"], fit["length"])))
        if static_shape is not None:
            near = zone_overlap(static_shape, fit)
            if near:
                job.say("Note: other parts reach into the spinning zone (%s). They are kept still, but the flow there is approximate." % near)
    case = workdir("cfd")
    os.makedirs(os.path.join(case, "constant", "triSurface"), exist_ok=True)
    if internal:
        return _fluid_inside(job, req, fl, solid, case, inst)
    m = solid.copy()
    m.scale(0.001)                                   # OpenFOAM works in metres

    def stl(shape, name):
        sh = shape.copy()
        sh.scale(0.001)
        me = MeshPart.meshFromShape(Shape=sh, LinearDeflection=max(m.BoundBox.DiagonalLength / 800.0, 1e-5), AngularDeflection=0.25)
        me.write(os.path.join(case, "constant", "triSurface", name))
    prop_stl = None
    if rotor_shape is not None and static_shape is not None:
        stl(static_shape, "part.stl")
        stl(rotor_shape, "prop.stl")
        prop_stl = "prop.stl"
    else:
        stl(solid, "part.stl")
    bbm = m.BoundBox
    bb = [bbm.XMin, bbm.YMin, bbm.ZMin, bbm.XMax, bbm.YMax, bbm.ZMax]
    iters = int(fl.get("iterations") or {"coarse": 300, "medium": 500, "fine": 900}.get(fl.get("quality", "medium"), 500))
    if (fl.get("rotation") or {}).get("rpm") and not fl.get("iterations"):
        iters = int(iters * 1.6)          # rotating zones converge more slowly
    try:
        thick_m = 4.0 * m.Volume / max(m.Area, 1e-18) if m.Volume > 0 else None   # tube: its diameter; plate: twice its thickness
        area_m2 = m.Area
    except Exception:
        thick_m = area_m2 = None
    info = fluid_case(case, "part.stl", bb, fl, iters, thick_m, area_m2, prop_stl)
    info["split"] = bool(prop_stl)
    if info.get("levels"):
        job.say("Mesh refinement at the part: level %d-%d (cells about %.2f mm), wake level %d" % tuple(info["levels"]))
    if info.get("rot"):
        job.say("Rotating zone: %.0f rpm about %s, radius %.1f mm" % (info["rot"]["rpm"], info["rot"]["axis"], info["rot"]["radius"] * 1000))
    job.live.update(folder=case, openfoam=inst.get("version"), engine=inst["kind"])
    foam = Foam(job, inst, case)

    job.step("Background mesh (blockMesh)", 0.05)
    foam.run("blockMesh")
    job.step("Fitting the mesh to the part (snappyHexMesh)", 0.08)

    def snappy(line):
        if "Refinement phase" in line or "Surface refinement iteration" in line:
            job.progress = min(job.progress + 0.01, 0.2)
        m2 = re.search(r"Snapped mesh : cells:(\d+)", line) or re.search(r"Mesh .*cells:(\d+)", line)
        if m2:
            job.live["cells"] = int(m2.group(1))
        if "Morph iteration" in line or "Snapping" in line:
            job.stage = "Snapping mesh to the part"
            job.progress = max(job.progress, 0.22)
    foam.run("snappyHexMesh", ["-overwrite"], snappy)
    transient = info.get("transient")
    app = "pimpleFoam" if transient else "simpleFoam"
    endt = float(info.get("end_time") or iters)
    job.step(("Solving flow over time (pimpleFoam, %.3g s of flow)" % endt) if transient else ("Solving flow (simpleFoam, up to %d iterations)" % iters), 0.27)
    job.series["residuals"] = {}
    job.series["forces"] = {"drag": [], "lift": []}
    state = {"it": 0, "t": 0.0}

    def solver(line):
        if 'Could not load "' in line:
            state["libfail"] = True
        m2 = re.match(r"^Time = ([0-9.eE+-]+)s?\s*$", line.strip())
        if m2:
            try:
                tv = float(m2.group(1))
            except ValueError:
                return
            state["it"] += 1
            state["t"] = tv
            job.live["iteration"] = state["it"]
            if transient:
                job.live["flow_time"] = round(tv, 6)
            job.progress = max(job.progress, 0.27 + 0.66 * min(1.0, tv / endt))
            return
        m2 = re.search(r"Solving for (\w+), Initial residual = ([0-9.eE+-]+)", line)
        if m2 and state["it"]:
            name = m2.group(1)
            if name in ("Uy", "Uz"):
                return
            name = "U" if name == "Ux" else name
            sr = job.series["residuals"].setdefault(name, [])
            if not sr or sr[-1][0] != state["it"]:
                sr.append([state["it"], float(m2.group(2))])
                if len(sr) > 400:
                    del sr[::2]
            return
        if "Sum of forces" in line or "Sum of moments" in line:
            state["forces"] = "forces" in line
            return
        m2 = re.search(r"Total\s*:\s*\(([^)]+)\)", line)
        if m2 and state["it"] and state.get("forces"):
            F = [float(x) for x in m2.group(1).split()]
            if len(F) == 3:
                x = round(state["t"], 6) if transient else state["it"]
                job.live["drag"] = vdot(F, info["d"])
                for key, dvec in (("drag", info["d"]), ("lift", info["lift"])):
                    ser = job.series["forces"][key]
                    if not ser or ser[-1][0] != x:
                        ser.append([x, round(vdot(F, dvec), 6)])
                        if len(ser) > 400:
                            del ser[::2]
        if "SIMPLE solution converged" in line:
            job.say("Converged at iteration %d" % state["it"])
    foam.run(app, [], solver)
    post = foam
    if state.get("libfail") and inst["kind"] == "native":
        # Smart App Control (or a partial install) can stop the Windows build loading its force / field
        # libraries: the solve is fine, but forces, wall shear, y+ and the 3D flow would be missing.
        # Finish those with OpenFOAM in WSL, and use WSL for the next runs (full force history).
        winst = find_wsl_openfoam()
        if winst:
            mark_native_unusable(inst, "the Windows OpenFOAM build could not load its force and field libraries")
        _FOAM_CACHE.update(t=0, v=None)
        if winst:
            job.say("The Windows OpenFOAM build could not load its force/field libraries; finishing the results with OpenFOAM in WSL (next runs use WSL)")
            post = Foam(job, winst, case)
            job.step("Forces, wall shear and y+ (OpenFOAM in WSL)", 0.93)
            post.run(app, ["-postProcess", "-latestTime"], solver)
        else:
            job.say("The Windows OpenFOAM build could not load its force/field libraries, so forces and the 3D flow are missing. Installing OpenFOAM in WSL fixes this.")
    job.step("Collecting the 3D flow for viewing", 0.94)
    flow = None
    try:
        post.run("postProcess", ["-func", "writeCellCentres", "-latestTime"])
        post.run("postProcess", ["-func", "writeCellVolumes", "-latestTime"])
        flow = flow_grid(case, info, FLOW_GRID.get(info.get("detail") or "medium", FLOW_GRID["medium"]))
        if flow:
            job.say("3D flow kept on a %d x %d x %d grid (%.2f mm spacing)%s" % (tuple(flow["dims"]) + (flow["h"],) + (
                (", %.2f mm close to the part" % flow["fine"]["h"]) if flow.get("fine") else "",)))
    except FoamBlocked:
        raise
    except Exception as e:
        traceback.print_exc()
        job.say("Could not keep the 3D flow for viewing (%s); surface results only" % e)
    job.step("Reading results", 0.97)
    out = fluid_results(job, case, info, solid)
    try:
        remap_surface(out, solid)
    except Exception:
        traceback.print_exc()
    if flow:
        out["flow"] = flow
    return out


def _fluid_inside(job, req, fl, solid, case, inst):
    """Flow inside a part (pipe, duct, manifold): fluid volume from the picked openings, then simpleFoam/pimpleFoam."""
    ins = fl.get("internal") or {}
    job.step("Finding the air inside the part", 0.03)
    fluid, openings = fluid_volume(solid, ins.get("inlets"), ins.get("outlets"))
    groups = fluid_regions(fluid, openings)
    if not groups["inlet"] or not groups["outlet"]:
        raise UserError("Could not match the inlet and outlet to the fluid volume. Pick the end faces again.")
    job.say("Fluid volume: %.0f mm3, %d inlet and %d outlet face(s)" % (fluid.Volume, len(groups["inlet"]), len(groups["outlet"])))
    write_region_stl(os.path.join(case, "constant", "triSurface", "fluid.stl"), groups, fluid)
    iters = int(fl.get("iterations") or {"coarse": 300, "medium": 500, "fine": 900}.get(fl.get("quality", "medium"), 500))
    info = internal_case(case, fluid, groups, fl, iters, bool(fl.get("turbulence")))
    job.say("Inlet %.4g m/s (%.4g L/min), passage %.2f mm across, Reynolds number %.0f: %s flow (%s)" % (
        info["U"], info["Q"] * 60000, info["Dh"] * 1000, info["Re"],
        "laminar" if info["Re"] < 2300 else "turbulent", info["model"]))
    job.live.update(folder=case, openfoam=inst.get("version"), engine=inst["kind"])
    foam = Foam(job, inst, case)
    job.step("Background mesh (blockMesh)", 0.05)
    foam.run("blockMesh")
    job.step("Meshing the inside of the part (snappyHexMesh)", 0.08)

    def snappy(line):
        m2 = re.search(r"Snapped mesh : cells:(\d+)", line) or re.search(r"Mesh .*cells:(\d+)", line)
        if m2:
            job.live["cells"] = int(m2.group(1))
        if "Morph iteration" in line or "Snapping" in line:
            job.stage = "Snapping mesh to the walls"
            job.progress = max(job.progress, 0.22)
    foam.run("snappyHexMesh", ["-overwrite"], snappy)
    transient = info["transient"]
    app = "pimpleFoam" if transient else "simpleFoam"
    endt = float(info["end_time"])
    job.step(("Solving flow over time (pimpleFoam, %.3g s of flow)" % endt) if transient else ("Solving flow (simpleFoam, up to %d iterations)" % iters), 0.27)
    job.series["residuals"] = {}
    job.series["flow"] = {"pressure_drop": [], "flow_rate": []}
    state = {"it": 0, "t": 0.0, "dp_hist": []}
    rho = info["rho"]

    def solver(line):
        if 'Could not load "' in line:
            state["libfail"] = True
        m2 = re.match(r"^Time = ([0-9.eE+-]+)s?\s*$", line.strip())
        if m2:
            try:
                tv = float(m2.group(1))
            except ValueError:
                return
            state["it"] += 1
            state["t"] = tv
            job.live["iteration"] = state["it"]
            if transient:
                job.live["flow_time"] = round(tv, 6)
            job.progress = max(job.progress, 0.27 + 0.66 * min(1.0, tv / endt))
            return
        m2 = re.search(r"Solving for (\w+), Initial residual = ([0-9.eE+-]+)", line)
        if m2 and state["it"]:
            name = m2.group(1)
            if name in ("Uy", "Uz"):
                return
            name = "U" if name == "Ux" else name
            sr = job.series["residuals"].setdefault(name, [])
            if not sr or sr[-1][0] != state["it"]:
                sr.append([state["it"], float(m2.group(2))])
                if len(sr) > 400:
                    del sr[::2]
            return
        m2 = re.search(r"(areaAverage|sum)\((inlet|outlet)\) of (p|phi) = ([-+0-9.eE]+)", line)
        if m2 and state["it"]:
            v = float(m2.group(4))
            key = {"p": "p_", "phi": "q_"}[m2.group(3)] + ("in" if m2.group(2) == "inlet" else "out")
            state[key] = v
            if key == "q_out" and state.get("p_in") is not None and state.get("p_out") is not None:
                x = round(state["t"], 6) if transient else state["it"]
                dp = (state["p_in"] - state["p_out"]) * rho
                ql = abs(v) * 60000
                job.live["pressure_drop"] = round(dp, 4)
                job.live["flow_rate_lpm"] = round(ql, 5)
                hs = state["dp_hist"]
                if not hs or hs[-1][0] != x:
                    hs.append([x, round(dp, 5), round(ql, 6)])
                    if len(hs) > 600:
                        del hs[::2]
                    for k_, val in (("pressure_drop", dp), ("flow_rate", ql)):
                        ser = job.series["flow"][k_]
                        ser.append([x, round(val, 6)])
                        if len(ser) > 400:
                            del ser[::2]
            return
        if "SIMPLE solution converged" in line:
            job.say("Converged at iteration %d" % state["it"])
    foam.run(app, [], solver)
    post = foam
    if state.get("libfail") and inst["kind"] == "native":
        winst = find_wsl_openfoam()
        if winst:
            mark_native_unusable(inst, "the Windows OpenFOAM build could not load its force and field libraries")
        _FOAM_CACHE.update(t=0, v=None)
        if winst:
            job.say("The Windows OpenFOAM build could not load its field libraries; finishing the results with OpenFOAM in WSL (next runs use WSL)")
            post = Foam(job, winst, case)
            job.step("Pressure drop, flow rate and wall shear (OpenFOAM in WSL)", 0.93)
            post.run(app, ["-postProcess", "-latestTime"], solver)
    job.step("Collecting the 3D flow for viewing", 0.94)
    flow = None
    try:
        post.run("postProcess", ["-func", "writeCellCentres", "-latestTime"])
        post.run("postProcess", ["-func", "writeCellVolumes", "-latestTime"])
        flow = flow_grid(case, info, FLOW_GRID.get(info.get("detail") or "medium", FLOW_GRID["medium"]))
        if flow:
            job.say("3D flow kept on a %d x %d x %d grid (%.2f mm spacing)" % (tuple(flow["dims"]) + (flow["h"],)))
    except FoamBlocked:
        raise
    except Exception as e:
        traceback.print_exc()
        job.say("Could not keep the 3D flow for viewing (%s); surface results only" % e)
    job.step("Reading results", 0.97)
    out = internal_results(job, case, info, state)
    try:
        remap_surface(out, fluid)
    except Exception:
        traceback.print_exc()
    if flow:
        out["flow"] = flow
    s_ = out["summary"]
    if s_.get("pressure_drop") is not None:
        job.say("Pressure drop %.4g Pa at %.4g L/min" % (s_["pressure_drop"], s_.get("flow_rate_lpm") or info["Q"] * 60000))
    return out


def fit_rotor_zone(rotor, rot):
    """Rotating zone around just the spinning part: axis from the picked mate connector (or x/y/z),
    radius = the part's reach from the axis + 8 %, length = its extent along the axis + margins."""
    import MeshPart
    ax = rot.get("axis", "z")
    ax = unit(AXES.get(str(ax).lower(), [0, 0, 1]) if isinstance(ax, str) else [float(v) for v in ax])
    org = [float(v) for v in rot["origin"]] if rot.get("origin") else None
    me = MeshPart.meshFromShape(Shape=rotor, LinearDeflection=max(rotor.BoundBox.DiagonalLength / 300.0, 0.01), AngularDeflection=0.3)
    pts = [[p.x, p.y, p.z] for p in me.Topology[0]]
    if org is None:
        c = rotor.BoundBox.Center
        org = [c.x, c.y, c.z]
    rs, ts = [], []
    for p in pts:
        v = vsub(p, org)
        t = vdot(v, ax)
        ts.append(t)
        rs.append(math.sqrt(max(vdot(v, v) - t * t, 0.0)))
    Rp = max(rs) if rs else 10.0
    R = float(rot["radius"]) if rot.get("radius") else Rp * 1.08
    t0, t1 = (min(ts), max(ts)) if ts else (-R * 0.2, R * 0.2)
    margin = 0.06 * R
    length = float(rot["length"]) if rot.get("length") else (t1 - t0) + 2 * margin
    mid = (t0 + t1) / 2 if not rot.get("length") else 0.0
    hub = [org[k] + ax[k] * mid for k in range(3)]
    return {"axis": ax, "origin": hub, "radius": R, "length": length, "hub": org, "part_radius": Rp}


def zone_overlap(static, fit):
    """Does the still geometry reach into the spinning cylinder? Returns a short description or ''."""
    import Part
    import FreeCAD
    try:
        ax = FreeCAD.Vector(*fit["axis"])
        base = FreeCAD.Vector(*fit["origin"]) - ax * (fit["length"] / 2)
        cyl = Part.makeCylinder(fit["radius"], fit["length"], base, ax)
        common = static.common(cyl)
        if common.Volume > 1e-3:
            return "%.0f mm3 of it" % common.Volume
    except Exception:
        return ""
    return ""


def remap_surface(out, solid, k=4):
    """Show the surface results on the part's own smooth shape instead of the CFD mesh surface
    (snapped to the part, but jagged where cells are coarse): each display vertex takes an
    inverse-distance average of the nearest CFD surface points."""
    import MeshPart
    import numpy as np
    if not out.get("verts") or not out.get("fields"):
        return
    src = np.array(out["verts"], dtype=np.float64).reshape(-1, 3)
    if len(src) < k:
        return
    diag = solid.BoundBox.DiagonalLength
    mesh = MeshPart.meshFromShape(Shape=solid, LinearDeflection=max(diag / 1500.0, 0.005), AngularDeflection=0.2)
    pts, faces = mesh.Topology
    P = np.array([[p.x, p.y, p.z] for p in pts], dtype=np.float64)
    if len(P) == 0:
        return
    vals = {name: np.array(v, dtype=np.float64) for name, v in out["fields"].items() if len(v) == len(src)}
    idx = np.zeros((len(P), k), dtype=np.int64)
    dist = np.zeros((len(P), k))
    s2 = (src ** 2).sum(1)
    chunk = max(64, int(4e6 // len(src)))
    for a in range(0, len(P), chunk):
        q = P[a:a + chunk]
        d2 = (q ** 2).sum(1)[:, None] + s2[None, :] - 2 * q @ src.T
        nn = np.argpartition(d2, k - 1, axis=1)[:, :k]
        idx[a:a + chunk] = nn
        dist[a:a + chunk] = np.sqrt(np.maximum(np.take_along_axis(d2, nn, 1), 0))
    w = 1.0 / np.maximum(dist, 1e-6 * diag) ** 2
    w /= w.sum(1, keepdims=True)
    fields = {}
    for name, v in vals.items():
        nv = (v[idx] * w).sum(1)
        fields[name] = [round(float(x), 5) for x in nv]
    out["verts"] = [round(float(x), 4) for x in P.reshape(-1)]
    out["tris"] = [int(i) for f in faces for i in f]
    out["fields"] = fields


def latest_time_dir(case):
    best, bt = None, -1.0
    for d in os.listdir(case):
        try:
            t = float(d)
        except ValueError:
            continue
        if t > bt and os.path.isdir(os.path.join(case, d)):
            best, bt = d, t
    return os.path.join(case, best) if best else None


def read_internal_field(path, ncomp):
    """internalField of an ASCII OpenFOAM field file -> numpy array (n, ncomp) (or a single uniform value)."""
    import numpy as np
    with open(path, "r", errors="replace") as fh:
        txt = fh.read()
    i = txt.find("internalField")
    if i < 0:
        return None
    m = re.match(r"internalField\s+uniform\s+(\([^)]*\)|[-+0-9.eE]+)", txt[i:])
    if m:
        v = np.array([float(x) for x in m.group(1).strip("()").split()])
        return ("uniform", v)
    m = re.match(r"internalField\s+nonuniform\s+List<\w+>\s*(\d+)\s*\(", txt[i:])
    if not m:
        return None
    n = int(m.group(1))
    start = i + m.end()
    end = txt.find("\n)", start)
    body = txt[start:end].replace("(", " ").replace(")", " ")
    arr = np.array(body.split(), dtype=np.float64)
    return arr.reshape(n, ncomp) if ncomp > 1 else arr.reshape(n, 1)


def flow_grid(case, info, target):
    """Resample the solved cell fields onto a regular grid around the part, for streamlines, slices,
    arrows and iso-surfaces in the window. Cells bigger than a grid step fill every grid point they cover;
    grid points inside the part (no cells) are NaN."""
    import base64
    import numpy as np
    td = latest_time_dir(case)
    if not td:
        return None
    need = {"C": 3, "V": 1, "U": 3, "p": 1}
    data = {}
    for name, nc in need.items():
        path = os.path.join(td, name)
        if not os.path.exists(path):
            if name == "V":
                continue
            return None
        data[name] = read_internal_field(path, nc)
    for opt in ("k", "nut", "wallShearStress"):
        path = os.path.join(td, opt)
        if opt in ("k", "nut") and os.path.exists(path):
            data[opt] = read_internal_field(path, 1)
    C = data["C"]
    if not isinstance(C, np.ndarray):
        return None
    n = C.shape[0]

    def full(v, nc):
        if isinstance(v, tuple):
            return np.tile(v[1].reshape(1, -1)[:, :nc], (n, 1))
        return v
    U = full(data["U"], 3)
    P = full(data["p"], 1)[:, 0] * info["rho"]
    K = full(data["k"], 1)[:, 0] if "k" in data else None
    V = full(data["V"], 1)[:, 0] if "V" in data else None
    size = np.cbrt(V) if V is not None else np.full(n, 1e-9)
    bb = info["bb"]
    L = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
    if info.get("rot"):
        L = max(L, 2 * info["rot"]["radius"])
    d = info["d"]
    internal = bool(info.get("internal"))
    if internal:
        pad = 0.02 * L + 2 * float(info.get("cs") or 0)
        lo = np.array(bb[:3]) - pad
        hi = np.array(bb[3:]) + pad
    else:
        lo = np.array(bb[:3]) - 0.6 * L
        hi = np.array(bb[3:]) + 0.6 * L
    for k in range(3):                         # more room downstream for the wake
        if internal:
            break
        if d[k] > 0.3:
            hi[k] += 1.8 * L * d[k]
        elif d[k] < -0.3:
            lo[k] += 1.8 * L * d[k]
    vals = [U[:, 0], U[:, 1], U[:, 2], P] + ([K] if K is not None else [])
    tris = None
    stl = os.path.join(case, "constant", "triSurface", "fluid.stl" if internal else "part.stl")
    if os.path.exists(stl):
        try:
            tris = read_stl(stl)
            prop = os.path.join(case, "constant", "triSurface", "prop.stl")
            if not internal and os.path.exists(prop):
                tris = np.concatenate([tris, read_stl(prop)])
        except Exception:
            traceback.print_exc()
    enc = lambda a: base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode()

    def pack(grid, o, h, dims):
        fields = {"U": enc(grid[0:3].T.reshape(-1)), "p": enc(grid[3])}
        if K is not None:
            fields["k"] = enc(grid[4])
        return {"origin": [round(float(v) * 1000, 4) for v in (o + h / 2)], "h": round(h * 1000, 5), "dims": [int(v) for v in dims],
                "fields": fields}
    out = pack(*resample_cells(C, size, vals, lo, hi, target, tris, invert=internal))
    if internal:
        out.update({"order": "x,y,z (z fastest)", "Uinf": info["U"], "dir": [float(v) for v in info["d"]], "rho": info["rho"],
                    "part_bb": [round(float(v) * 1000, 4) for v in info["bb"]], "internal": True, "openings": info.get("openings")})
        return out
    # a finer grid close to the part, so thin parts (tubes, blades) show their flow in detail
    thick = float(info.get("thick") or 0) or 0.1 * L
    m_ = max(0.12 * L, 3.0 * thick)
    ilo = np.maximum(np.array(bb[:3]) - m_, lo)
    ihi = np.minimum(np.array(bb[3:]) + m_, hi)
    for k in range(3):
        if d[k] > 0.3:
            ihi[k] = min(hi[k], ihi[k] + 0.5 * L * d[k])
        elif d[k] < -0.3:
            ilo[k] = max(lo[k], ilo[k] + 0.5 * L * d[k])
    h_out = out["h"] / 1000.0
    h_in = float(np.cbrt((ihi - ilo).prod() / (target * 1.6)))
    if h_in < 0.6 * h_out:
        out["fine"] = pack(*resample_cells(C, size, vals, ilo, ihi, int(target * 1.6), tris))
    out.update({"order": "x,y,z (z fastest)", "Uinf": info["U"], "dir": [float(v) for v in info["d"]],
                "rho": info["rho"], "part_bb": [round(float(v) * 1000, 4) for v in info["bb"]]})
    return out


def resample_cells(C, size, vals, lo, hi, target, tris, invert=False):
    """Average cell values onto a regular grid over [lo, hi] (about `target` points). Cells bigger than a grid
    step fill every grid point they cover; points no cell reached are filled from their neighbours; points
    inside the part are NaN. Returns (grid (nfields, N), o, h, dims)."""
    import numpy as np
    ext = hi - lo
    h = float(np.cbrt(ext.prod() / target))
    dims = np.maximum(np.ceil(ext / h).astype(int), 2)
    N = int(dims.prod())
    o = lo
    i0 = np.ceil((C - size[:, None] / 2 - o) / h - 0.5).astype(int)
    i1 = np.floor((C + size[:, None] / 2 - o) / h - 0.5).astype(int)
    near = np.floor((C - o) / h).astype(int)
    small = i1 < i0
    i0 = np.where(small, near, i0)
    i1 = np.where(small, near, i1)
    span = (i1 - i0 + 1).max(axis=1)
    keep = np.all((i1 >= 0) & (i0 < dims), axis=1) & (span <= 12)     # bigger cells: filled from neighbours below
    i0, i1 = np.clip(i0[keep], 0, dims - 1), np.clip(i1[keep], 0, dims - 1)
    kv = [v[keep] for v in vals]
    ks = size[keep]
    span = np.clip((i1 - i0 + 1).max(axis=1), 1, 12)
    acc = np.zeros((len(vals), N))
    cnt = np.zeros(N)
    vsize = np.zeros(N)                         # size of the cells filling each voxel (for smoothing)
    for m in np.unique(span):
        sel = np.where(span == m)[0]
        a0, a1 = i0[sel], i1[sel]
        for dx in range(m):
            for dy in range(m):
                for dz in range(m):
                    ix = a0 + np.array([dx, dy, dz])
                    ok = np.all(ix <= a1, axis=1)
                    if not ok.any():
                        continue
                    flat = (ix[ok, 0] * dims[1] + ix[ok, 1]) * dims[2] + ix[ok, 2]
                    cnt += np.bincount(flat, minlength=N)
                    vsize += np.bincount(flat, weights=ks[sel][ok], minlength=N)
                    for q, v in enumerate(kv):
                        acc[q] += np.bincount(flat, weights=v[sel][ok], minlength=N)
    with np.errstate(invalid="ignore", divide="ignore"):
        grid = acc / cnt
    solidmask = np.zeros(N, bool)
    if tris is not None:
        try:
            solidmask = inside_mask(tris, o, h, dims).reshape(-1)
            if invert:                           # flow inside: everything outside the fluid volume is "solid"
                solidmask = ~solidmask
        except Exception:
            traceback.print_exc()
    valid = (cnt > 0) & ~solidmask
    grid[:, ~valid] = np.nan
    rel = vsize / np.maximum(cnt, 1) / h
    rel[~valid] = 6.0                           # filled-in points come from big cells: smooth them most
    grid, valid = fill_flow_gaps(grid, valid, ~solidmask, dims, passes=60)
    grid = smooth_flow_grid(grid, valid, rel, dims)
    return grid, o, h, dims


def read_stl(path):
    """Triangles of an STL file (ASCII or binary) -> numpy (n, 3, 3)."""
    import numpy as np
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:5].lower() == b"solid" and b"facet" in data[:400]:
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        return np.array(nums, dtype=np.float64).reshape(-1, 3, 3)
    n = int(np.frombuffer(data[80:84], dtype="<u4")[0])
    rec = np.frombuffer(data[84:84 + 50 * n], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    return rec["v"].astype(np.float64)


def inside_mask(tris, o, h, dims):
    """Which voxel centres (o + (i + 0.5) h) are inside the closed surface: count ray crossings along X."""
    import numpy as np
    nx, ny, nz = (int(v) for v in dims)
    # nudge the rays off the voxel centres so they don't run exactly through mesh edges
    ys = o[1] + (np.arange(ny) + 0.5 + 0.0137) * h
    zs = o[2] + (np.arange(nz) + 0.5 + 0.0291) * h
    hits = [[] for _ in range(ny * nz)]
    A, B, C = tris[:, 0], tris[:, 1], tris[:, 2]
    ymin, ymax = tris[:, :, 1].min(1), tris[:, :, 1].max(1)
    zmin, zmax = tris[:, :, 2].min(1), tris[:, :, 2].max(1)
    j0 = np.searchsorted(ys, ymin)
    j1 = np.searchsorted(ys, ymax, side="right")
    k0 = np.searchsorted(zs, zmin)
    k1 = np.searchsorted(zs, zmax, side="right")
    for t in np.where((j1 > j0) & (k1 > k0))[0]:
        jj, kk = np.meshgrid(np.arange(j0[t], j1[t]), np.arange(k0[t], k1[t]), indexing="ij")
        py, pz = ys[jj], zs[kk]
        a, b, c = A[t], B[t], C[t]
        det = (b[1] - a[1]) * (c[2] - a[2]) - (c[1] - a[1]) * (b[2] - a[2])
        if abs(det) < 1e-30:
            continue
        l1 = ((py - a[1]) * (c[2] - a[2]) - (c[1] - a[1]) * (pz - a[2])) / det
        l2 = ((b[1] - a[1]) * (pz - a[2]) - (py - a[1]) * (b[2] - a[2])) / det
        ok = (l1 >= 0) & (l2 >= 0) & (l1 + l2 <= 1)
        if not ok.any():
            continue
        xs = a[0] + l1[ok] * (b[0] - a[0]) + l2[ok] * (c[0] - a[0])
        for jy, kz, x in zip(jj[ok], kk[ok], xs):
            hits[jy * nz + kz].append(x)
    xc = o[0] + (np.arange(nx) + 0.5) * h
    mask = np.zeros((nx, ny, nz), bool)
    for r, xs in enumerate(hits):
        if len(xs) >= 2:
            cnt = np.searchsorted(np.sort(xs), xc)
            mask[:, r // nz, r % nz] = (cnt % 2) == 1
    return mask


def fill_flow_gaps(grid, valid, fluid, dims, passes=6):
    """Grid points in the fluid that no cell landed on (cut cells near the part are smaller than their box):
    fill from their filled neighbours, a layer at a time."""
    import numpy as np
    F = grid.shape[0]
    g = np.where(valid[None], grid, 0.0).reshape(F, *dims)
    v = valid.reshape(dims).copy()
    fl = fluid.reshape(dims)
    for _ in range(passes):
        todo = fl & ~v
        if not todo.any():
            break
        acc = np.zeros_like(g)
        cnt = np.zeros(dims)
        for ax in range(3):
            for sh in (1, -1):
                vs = np.roll(v, sh, axis=ax)
                gs = np.roll(g, sh, axis=ax + 1)
                edge = [slice(None)] * 3
                edge[ax] = 0 if sh == 1 else -1      # no wrap-around
                vs[tuple(edge)] = False
                acc += gs * vs[None]
                cnt += vs
        new = todo & (cnt > 0)
        g = np.where(new[None], acc / np.maximum(cnt, 1)[None], g)
        v = v | new
    out = g.reshape(F, -1)
    vv = v.reshape(-1)
    out[:, ~vv] = np.nan
    return out, vv


def smooth_flow_grid(grid, valid, rel, dims):
    """Big mesh cells fill many voxels with one value, which looks blocky. Blur those regions with a
    masked box filter, more passes where the cells are bigger; fine cells near the part stay sharp."""
    import numpy as np
    passes = int(min(6, np.ceil(rel[valid].max() if valid.any() else 0) - 1))
    if passes < 1:
        return grid
    F = grid.shape[0]
    g = np.where(valid[None, :], grid, 0.0).reshape(F, *dims)
    w = valid.astype(float).reshape(dims)
    relg = rel.reshape(dims)
    for k in range(passes):
        gs, ws = g * w, w.copy()
        for ax in range(3):
            def box(a, axis):
                pad = [(0, 0)] * a.ndim
                pad[axis] = (1, 1)
                b = np.pad(a, pad)
                sl = lambda s0: tuple(slice(s0, s0 + a.shape[axis]) if i == axis else slice(None) for i in range(a.ndim))
                return b[sl(0)] + b[sl(1)] + b[sl(2)]
            gs, ws = box(gs, ax + 1), box(ws, ax)
        upd = (relg > k + 1.2) & (w > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            blurred = gs / np.maximum(ws, 1e-12)
        g = np.where(upd[None], blurred, g)
    out = g.reshape(F, -1)
    out[:, ~valid] = np.nan
    return out


def fluid_results(job, case, info, solid):
    import glob
    vtks = glob.glob(os.path.join(case, "postProcessing", "surfaces", "*", "*.vtk"))
    part_files = [f for f in vtks if os.path.basename(f).startswith("partSurface")]
    slice_files = [f for f in vtks if os.path.basename(f).startswith("slice")]
    last = lambda fs: max(fs, key=lambda f: float(os.path.basename(os.path.dirname(f)) or 0)) if fs else None
    rho = info["rho"]
    out = {"kind": "fluid", "verts": [], "tris": [], "disp": None, "fields": {}, "slice": None}
    # every field written on the part (one file per field, or all in one file, depending on the version)
    lastdir = os.path.dirname(last(part_files)) if part_files else None
    qinf = 0.5 * info["U"] ** 2
    for pf in sorted(f for f in part_files if os.path.dirname(f) == lastdir):
        pts, polys, fields = read_vtk_legacy(pf)
        if not out["verts"]:
            out["verts"] = [round(v * 1000.0, 4) for v in pts]
            out["tris"] = [i for t in polys for i in t]
        elif len(pts) != len(out["verts"]):
            continue
        p = point_field(pts, polys, fields, "p", 1)
        if p and "pressure" not in out["fields"]:
            out["fields"]["pressure"] = [round(v * rho, 3) for v in p[1]]
            if qinf > 0:
                out["fields"]["cp"] = [round(v / qinf, 4) for v in p[1]]
        w = point_field(pts, polys, fields, "wallShearStress", 3)
        if w and "shear" not in out["fields"]:
            vv = w[1]
            out["fields"]["shear"] = [round(math.sqrt(vv[3 * i] ** 2 + vv[3 * i + 1] ** 2 + vv[3 * i + 2] ** 2) * rho, 5) for i in range(len(vv) // 3)]
        y = point_field(pts, polys, fields, "yPlus", 1)
        if y and "yplus" not in out["fields"]:
            out["fields"]["yplus"] = [round(v, 3) for v in y[1]]
    sf = last([f for f in slice_files if "_U" in os.path.basename(f) or os.path.basename(f) == "slice.vtk"])
    if sf:
        pts, polys, fields = read_vtk_legacy(sf)
        u = point_field(pts, polys, fields, "U", 3)
        if u:
            sp = [math.sqrt(u[1][3 * i] ** 2 + u[1][3 * i + 1] ** 2 + u[1][3 * i + 2] ** 2) for i in range(len(u[1]) // 3)]
            out["slice"] = {"verts": [round(v * 1000.0, 4) for v in pts], "tris": [i for t in polys for i in t], "fields": {"speed": [round(v, 4) for v in sp]}}
    F = M = None
    hist = None
    for path in sorted(glob.glob(os.path.join(case, "postProcessing", "forces", "*", "*.dat"))):
        base = os.path.basename(path)
        if "force" in base or "moment" in base:
            with open(path) as fh:
                rows = [l for l in fh if l.strip() and not l.startswith("#")]
            if rows:
                nums = [float(x) for x in re.findall(r"[-+0-9.eE]+", rows[-1])]
                if "moment" in base:
                    M = nums[1:4]
                else:
                    F = nums[1:4]
                    step = max(1, len(rows) // 600)
                    hist = []
                    for r_ in rows[::step]:
                        nn = [float(x) for x in re.findall(r"[-+0-9.eE]+", r_)]
                        if len(nn) >= 4:
                            hist.append((nn[0], nn[1:4]))
    if F is None:
        F = [0.0, 0.0, 0.0]
    if M is None:
        M = [0.0, 0.0, 0.0]
    d, lift, side = info["d"], info["lift"], info["side"]
    bbx = solid.BoundBox
    dims = [bbx.XLength, bbx.YLength, bbx.ZLength]
    area = 1.0
    for i in range(3):
        if i != info["ax"]:
            area *= dims[i]
    area_mm2 = float(info["ref_area"]) if info.get("ref_area") else area * 0.85   # frontal area estimate (bounding box)
    area_m2 = area_mm2 * 1e-6
    qinf = 0.5 * rho * info["U"] ** 2
    drag = vdot(F, d)
    out["summary"] = {"drag": round(drag, 5), "lift": round(vdot(F, lift), 5), "side": round(vdot(F, side), 5),
                      "cd": round(drag / (qinf * area_m2), 4) if qinf > 0 else None,
                      "cl": round(vdot(F, lift) / (qinf * area_m2), 4) if qinf > 0 else None, "area": round(area_mm2, 2),
                      "force": [round(v, 5) for v in F], "moment": [round(v, 6) for v in M], "moment_center_mm": [round(v * 1000, 3) for v in info["cofr"]],
                      "speed": info["U"], "cells": job.live.get("cells"), "iterations": job.live.get("iteration"),
                      "time": round(time.time() - job.t0, 1), "maxPressure": max(out["fields"].get("pressure") or [0]),
                      "minPressure": min(out["fields"].get("pressure") or [0])}
    if hist:
        out["history"] = {"x": [round(h_[0], 6) for h_ in hist], "drag": [round(vdot(h_[1], info["d"]), 6) for h_ in hist],
                          "lift": [round(vdot(h_[1], info["lift"]), 6) for h_ in hist], "unit": "s" if info.get("transient") else "iteration"}
        if info.get("transient") and len(hist) > 20:
            # mean forces over the second half, and the dominant lift frequency (vortex shedding)
            half = hist[len(hist) // 2:]
            ts = [h_[0] for h_ in half]
            ls = [vdot(h_[1], info["lift"]) for h_ in half]
            out["summary_extra"] = {"meanDrag": round(sum(vdot(h_[1], info["d"]) for h_ in half) / len(half), 5),
                                    "meanLift": round(sum(ls) / len(ls), 5), "liftAmplitude": round((max(ls) - min(ls)) / 2, 5)}
            mean = sum(ls) / len(ls)
            crossings = [ts[i] for i in range(1, len(ls)) if (ls[i - 1] - mean) < 0 <= (ls[i] - mean)]
            if len(crossings) >= 3:
                f = (len(crossings) - 1) / (crossings[-1] - crossings[0])
                out["summary_extra"]["sheddingHz"] = round(f, 4)
                Lc = min((info["bb"][k + 3] - info["bb"][k]) for k in range(3) if abs(info["d"][k]) < 0.9) if info["U"] > 0 else 0
                if info["U"] > 0 and Lc > 0:
                    out["summary_extra"]["strouhal"] = round(f * Lc / info["U"], 4)
    split = {}
    for nm in ("forcesProp", "forcesBody"):
        Fs = Ms = None
        for path in sorted(glob.glob(os.path.join(case, "postProcessing", nm, "*", "*.dat"))):
            base = os.path.basename(path)
            with open(path) as fh:
                rows = [l for l in fh if l.strip() and not l.startswith("#")]
            if rows and ("force" in base or "moment" in base):
                nums = [float(x) for x in re.findall(r"[-+0-9.eE]+", rows[-1])]
                if "moment" in base:
                    Ms = nums[1:4]
                else:
                    Fs = nums[1:4]
        if Fs is not None:
            split[nm] = (Fs, Ms or [0.0, 0.0, 0.0])
    if "forcesBody" in split:     # the still parts (airframe) on their own
        Fb = split["forcesBody"][0]
        out["summary"]["airframe"] = {"drag": round(vdot(Fb, d), 5), "lift": round(vdot(Fb, lift), 5), "side": round(vdot(Fb, side), 5),
                                      "force": [round(v, 5) for v in Fb]}
    rot = info.get("rot")
    if rot:   # propeller / fan / rotor performance
        if "forcesProp" in split:
            F, M = split["forcesProp"]
        ax_ = rot["axis"]
        w = rot["omega"]
        torque = -vdot(M, ax_) * (1 if w >= 0 else -1)         # torque the motor has to supply, N·m
        power = torque * abs(w)
        thrust = -vdot(F, d) if info["U"] > 0 else abs(vdot(F, ax_))
        D = 2 * rot["part_radius"]
        n = abs(rot["rpm"]) / 60.0
        A = math.pi * (D / 2) ** 2
        rs = {"rpm": rot["rpm"], "thrust": round(thrust, 5), "axial_force": round(vdot(F, ax_), 5), "torque": round(torque, 6),
              "power": round(power, 4), "diameter_mm": round(D * 1000, 2)}
        if n > 0:
            rs["ct"] = round(thrust / (rho * n * n * D ** 4), 5)
            rs["cp"] = round(power / (rho * n ** 3 * D ** 5), 5)
            rs["advance_ratio"] = round(info["U"] / (n * D), 4)
        if power > 0 and info["U"] > 0:
            rs["efficiency"] = round(thrust * info["U"] / power, 4)
        if power > 0 and thrust > 0:
            rs["figure_of_merit"] = round(thrust ** 1.5 / (power * math.sqrt(2 * rho * A)), 4)
        out["summary"]["rotor"] = rs
    out["summary"].update(out.pop("summary_extra", None) or {})
    if info.get("transient"):
        out["summary"]["flowTime"] = info.get("end_time")
    if not out["verts"]:
        raise RuntimeError("OpenFOAM finished but wrote no surface results (see %s)" % case)
    out["case"] = case
    return out


# --------------------------------------------------------------------------- flow inside (pipes, ducts, manifolds)
def find_shape_face(shape, ref):
    """The face of `shape` a UI face reference (centre c, normal n, mm) points at."""
    c, n = ref.get("c"), ref.get("n")
    if c is None:
        return None
    diag = shape.BoundBox.DiagonalLength
    best, bd = None, 1e18
    for f in shape.Faces:
        try:
            fc = f.CenterOfMass
            d = vlen(vsub([fc.x, fc.y, fc.z], c))
            if n is not None and f.Surface.TypeId == "Part::GeomPlane":
                u0, v0, u1, v1 = f.ParameterRange
                nn = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
                if abs(vdot([nn.x, nn.y, nn.z], unit(n))) < 0.7:
                    d += diag
        except Exception:
            continue
        if d < bd:
            bd, best = d, f
    return best if best is not None and bd < diag * 0.05 + 1e-6 else None


def outward_normal(solid, face):
    """Unit normal of a planar face pointing out of `solid`."""
    import FreeCAD
    u0, v0, u1, v1 = face.ParameterRange
    nn = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    if face.Orientation == "Reversed":
        nn = nn * -1
    c = face.CenterOfMass
    eps = max(solid.BoundBox.DiagonalLength * 1e-4, 1e-4)
    if solid.isInside(c + nn * eps, eps * 0.1, False):
        nn = nn * -1
    return [nn.x, nn.y, nn.z]


def fluid_volume(solid, inlet_refs, outlet_refs):
    """The air inside a part, with its openings. Two cases, like other CFD tools:
    - the picked faces are rings (the ends of a hollow tube or duct): close each hole with a lid and take
      the space enclosed by the part and the lids (flow volume extraction);
    - the picked faces are plain faces: the part itself is the fluid volume someone modelled.
    Returns (fluid solid, [(role, lid face), ...]) in mm."""
    import Part
    picked = []
    for role, refs in (("inlet", inlet_refs), ("outlet", outlet_refs)):
        for r in refs or []:
            f = find_shape_face(solid, r)
            if f is None:
                raise UserError("Could not find the %s face you picked on the part. Pick it again." % role)
            picked.append((role, f))
    if not any(r == "inlet" for r, _ in picked) or not any(r == "outlet" for r, _ in picked):
        raise UserError("Flow inside needs at least one inlet face and one outlet face.")
    hollow = [len(f.Wires) > 1 for _, f in picked]
    if not any(hollow):
        return solid, picked
    if not all(hollow):
        raise UserError("Pick either the ring-shaped end faces of a hollow part, or the faces of a solid that is the fluid itself, not a mix.")
    lids = []
    for role, f in picked:
        outer = f.OuterWire
        for w in f.Wires:
            if w.isSame(outer):
                continue
            try:
                lids.append((role, Part.Face(w)))
            except Exception:
                raise UserError("The opening in the %s face is not flat, so Groma cannot close it with a lid." % role)
    bb = solid.BoundBox
    m = bb.DiagonalLength * 0.1
    box = Part.makeBox(bb.XLength + 2 * m, bb.YLength + 2 * m, bb.ZLength + 2 * m)
    box.translate(bb.Center.sub(box.BoundBox.Center))
    void = box.cut(solid)
    pieces = void.generalFuse([f for _, f in lids])[0]
    bx = box.BoundBox
    tol = m * 0.5
    inner = [s for s in pieces.Solids
             if s.BoundBox.XMin > bx.XMin + tol and s.BoundBox.YMin > bx.YMin + tol and s.BoundBox.ZMin > bx.ZMin + tol
             and s.BoundBox.XMax < bx.XMax - tol and s.BoundBox.YMax < bx.YMax - tol and s.BoundBox.ZMax < bx.ZMax - tol]
    if not inner:
        raise UserError("The openings you picked don't close off the inside of the part. Pick every opening as an inlet or outlet.")
    fluid = inner[0] if len(inner) == 1 else inner[0].fuse(inner[1:]).removeSplitter()
    if len(inner) > 1:
        # several closed pockets: keep the ones touching a lid
        keep = [s for s in inner if any(s.distToShape(l)[0] < 1e-6 * bb.DiagonalLength + 1e-6 for _, l in lids)]
        fluid = keep[0] if len(keep) == 1 else (keep[0].fuse(keep[1:]).removeSplitter() if keep else fluid)
    return fluid, lids


def fluid_regions(fluid, openings):
    """Split the fluid volume's faces into inlet / outlet / walls (openings: [(role, face)])."""
    diag = fluid.BoundBox.DiagonalLength
    groups = {"inlet": [], "outlet": [], "walls": []}
    for f in fluid.Faces:
        role = "walls"
        if f.Surface.TypeId == "Part::GeomPlane":
            fc = f.CenterOfMass
            for r, o in openings:
                oc = o.CenterOfMass
                if (fc - oc).Length < diag * 1e-3 and abs(f.Area - o.Area) < 0.02 * o.Area + 1e-9:
                    role = r
                    break
        groups[role].append(f)
    return groups


def write_region_stl(path, groups, fluid, scale=0.001):
    """ASCII STL with one solid per region (snappyHexMesh turns each into a patch). The fluid is meshed as one
    closed surface (so the regions share their seams), then each triangle goes to the region of its face."""
    import MeshPart
    diag = fluid.BoundBox.DiagonalLength
    mesh = MeshPart.meshFromShape(Shape=fluid, LinearDeflection=max(diag / 800.0, 1e-3), AngularDeflection=0.2, Segments=True)
    pts = mesh.Topology[0]
    facets = mesh.Topology[1]
    role_of = {}
    for name, faces in groups.items():
        for f in faces:
            for k, g in enumerate(fluid.Faces):
                if g.isSame(f):
                    role_of[k] = name
    seg_role = {}
    nseg = mesh.countSegments()
    for k in range(nseg):
        seg_role[k] = role_of.get(k, "walls") if nseg == len(fluid.Faces) else "walls"
    tri_role = ["walls"] * len(facets)
    for k in range(nseg):
        for t in mesh.getSegment(k):
            tri_role[t] = seg_role[k]
    if nseg != len(fluid.Faces):
        # no per-face segments: give triangles to the nearest inlet/outlet face by centre
        for t, tri in enumerate(facets):
            c = [sum(pts[v][q] for v in tri) / 3.0 for q in range(3)]
            for name in ("inlet", "outlet"):
                for f in groups[name]:
                    import FreeCAD
                    if f.distToShape(Part_vertex(FreeCAD.Vector(*c)))[0] < diag * 1e-4:
                        tri_role[t] = name
    with open(path, "w", newline="\n") as fh:
        for name in groups:
            fh.write("solid %s\n" % name)
            for t, tri in enumerate(facets):
                if tri_role[t] != name:
                    continue
                a, b, c = (pts[v] for v in tri)
                fh.write(" facet normal 0 0 0\n  outer loop\n")
                for q in (a, b, c):
                    fh.write("   vertex %.9g %.9g %.9g\n" % (q[0] * scale, q[1] * scale, q[2] * scale))
                fh.write("  endloop\n endfacet\n")
            fh.write("endsolid %s\n" % name)


def Part_vertex(v):
    import Part
    return Part.Vertex(v)


def internal_case(case, fluid, groups, fl, iters, turb_given):
    """Write a flow-inside case. fluid: the fluid solid (mm)."""
    fl = fluid_settings(fl)
    ins = fl.get("internal") or {}
    medium = dict(FLUIDS.get(fl["medium"], FLUIDS["air"]))
    if fl.get("rho"):
        medium["rho"] = float(fl["rho"])
    if fl.get("nu"):
        medium["nu"] = float(fl["nu"])
    rho, nu = medium["rho"], medium["nu"]
    V = fluid.Volume * 1e-9                      # m3
    A = fluid.Area * 1e-6                        # m2
    Dv = 4 * V / max(A, 1e-18)                   # passage size from the whole volume (sets the cell size)
    A_in = sum(f.Area for f in groups["inlet"]) * 1e-6
    A_out = sum(f.Area for f in groups["outlet"]) * 1e-6
    P_in = sum(f.Length for f in groups["inlet"]) * 1e-3
    Dh = 4 * A_in / P_in if P_in > 0 else Dv     # hydraulic diameter at the inlet (pipe: its bore)
    if ins.get("inlet") == "flow_rate" and ins.get("flow_rate"):
        Q = float(ins["flow_rate"]) / 60000.0    # L/min -> m3/s
        U = Q / max(A_in, 1e-18)
    else:
        U = float(ins.get("speed") or fl.get("speed") or 1.0)
        Q = U * A_in
    Re = U * Dh / nu
    model = str(fl["turbulence"])
    if not turb_given:
        model = "laminar" if Re < 2300 else "kOmegaSST"
    laminar = model == "laminar"
    # cells: about 12 across the passage (coarse 8, fine 18), within a cell budget
    per, budget = {"coarse": (8, 60000), "medium": (12, 180000), "fine": (18, 500000)}.get(fl["quality"], (12, 180000))
    cs = max(min(Dh, Dv) / per, (V / budget) ** (1 / 3.0))
    h0 = 2 * cs
    bb = fluid.BoundBox
    lo = [bb.XMin * 1e-3 - 2 * h0, bb.YMin * 1e-3 - 2 * h0, bb.ZMin * 1e-3 - 2 * h0]
    hi = [bb.XMax * 1e-3 + 2 * h0, bb.YMax * 1e-3 + 2 * h0, bb.ZMax * 1e-3 + 2 * h0]
    n = [max(3, int(math.ceil((hi[i] - lo[i]) / h0))) for i in range(3)]
    Vx = [[lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]], [hi[0], hi[1], lo[2]], [lo[0], hi[1], lo[2]],
          [lo[0], lo[1], hi[2]], [hi[0], lo[1], hi[2]], [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]]]
    foam_file(case, "system/blockMeshDict", "dictionary",
              "scale 1;\nvertices\n(\n%s);\nblocks\n(\n    hex (0 1 2 3 4 5 6 7) (%d %d %d) simpleGrading (1 1 1)\n);\n"
              "boundary\n(\n    box { type patch; faces ((0 4 7 3) (1 2 6 5) (0 1 5 4) (3 7 6 2) (0 3 2 1) (4 5 6 7)); }\n);\n"
              % ("".join("    %s\n" % vec(v) for v in Vx), n[0], n[1], n[2]))
    # a point inside the fluid: just inside the first inlet
    f0 = groups["inlet"][0]
    nout = outward_normal(fluid, f0)
    c0 = f0.CenterOfMass
    inside = None
    for k in (2.0, 1.0, 0.5, 4.0):
        p = [c0.x - nout[0] * cs * 1000 * k, c0.y - nout[1] * cs * 1000 * k, c0.z - nout[2] * cs * 1000 * k]
        import FreeCAD
        if fluid.isInside(FreeCAD.Vector(*p), 1e-6, False):
            inside = [v * 1e-3 + 1.37e-7 for v in p]
            break
    if inside is None:
        raise UserError("The passage at the inlet is too thin to mesh. Use a finer quality.")
    lvl = int(fl["surface_level"][0]) if fl.get("surface_level") else 1
    nl = int(fl.get("layers") or 0)
    pinfo = "inlet { level (%d %d); patchInfo { type patch; } } outlet { level (%d %d); patchInfo { type patch; } } walls { level (%d %d); patchInfo { type wall; } }" % ((lvl,) * 6)
    foam_file(case, "system/snappyHexMeshDict", "dictionary", """castellatedMesh true;
snap true;
addLayers %s;
geometry
{
    fluid.stl { type triSurfaceMesh; name fluid; regions { inlet { name inlet; } outlet { name outlet; } walls { name walls; } } }
}
castellatedMeshControls
{
    maxLocalCells 3000000;
    maxGlobalCells 8000000;
    minRefinementCells 10;
    maxLoadUnbalance 0.10;
    nCellsBetweenLevels 3;
    features ();
    refinementSurfaces { fluid { level (%d %d); regions { %s } } }
    resolveFeatureAngle 30;
    refinementRegions { fluid { mode inside; levels ((1E15 %d)); } }
    locationInMesh %s;
    allowFreeStandingZoneFaces true;
}
snapControls
{
    nSmoothPatch 3;
    tolerance 2.0;
    nSolveIter 50;
    nRelaxIter 5;
    nFeatureSnapIter 10;
    implicitFeatureSnap true;
    explicitFeatureSnap false;
    multiRegionFeatureSnap false;
}
addLayersControls
{
    relativeSizes true; layers { walls { nSurfaceLayers %d; } } expansionRatio 1.2; finalLayerThickness 0.4; minThickness 0.1;
    nGrow 0; featureAngle 120; nRelaxIter 3; nSmoothSurfaceNormals 1; nSmoothNormals 3; nSmoothThickness 10;
    maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio 0.3; minMedialAxisAngle 90; nBufferCellsNoExtrude 0; nLayerIter 50;
}
meshQualityControls
{
    maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness 4; maxConcave 80; minVol 1e-30; minTetQuality 1e-30;
    minArea -1; minTwist 0.02; minDeterminant 0.001; minFaceWeight 0.05; minVolRatio 0.01; minTriangleTwist -1;
    nSmoothScale 4; errorReduction 0.75;
}
mergeTolerance 1e-6;
""" % ("true" if nl > 0 else "false", lvl, lvl, pinfo, lvl, vec(inside), nl))
    p_out = float(ins.get("outlet_pressure") or 0.0) / rho      # kinematic
    I = max(float(fl["intensity"]), 0.01) / 100.0
    I = I if fl.get("intensity") != FLUID_DEFAULTS["intensity"] else 0.05
    ls = 0.07 * Dh
    k = 1.5 * (max(U, 0.01) * I) ** 2
    om = math.sqrt(k) / (0.09 ** 0.25 * ls)
    eps = 0.09 ** 0.75 * k ** 1.5 / ls
    foam_file(case, "0/U", "volVectorField", "dimensions [0 1 -1 0 0 0 0];\ninternalField uniform (0 0 0);\nboundaryField\n{\n"
              "    inlet { type flowRateInletVelocity; volumetricFlowRate constant %.9g; extrapolateProfile false; value uniform (0 0 0); }\n"
              "    outlet { type inletOutlet; inletValue uniform (0 0 0); value uniform (0 0 0); }\n"
              "    walls { type noSlip; }\n}\n" % Q)
    foam_file(case, "0/p", "volScalarField", "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform %.9g;\nboundaryField\n{\n"
              "    inlet { type zeroGradient; }\n    outlet { type fixedValue; value uniform %.9g; }\n    walls { type zeroGradient; }\n}\n" % (p_out, p_out))
    for fname, val, wall, dims in (("k", k, "kqRWallFunction", "[0 2 -2 0 0 0 0]"), ("omega", om, "omegaWallFunction", "[0 0 -1 0 0 0 0]"),
                                   ("epsilon", eps, "epsilonWallFunction", "[0 2 -3 0 0 0 0]")):
        foam_file(case, "0/" + fname, "volScalarField", "dimensions %s;\ninternalField uniform %.6g;\nboundaryField\n{\n"
                  "    inlet { type fixedValue; value uniform %.6g; }\n    outlet { type inletOutlet; inletValue uniform %.6g; value uniform %.6g; }\n"
                  "    walls { type %s; value uniform %.6g; }\n}\n" % (dims, val, val, val, val, wall, val))
    nutw = "nutUSpaldingWallFunction" if model == "kOmegaSST" else "nutkWallFunction"
    foam_file(case, "0/nut", "volScalarField", "dimensions [0 2 -1 0 0 0 0];\ninternalField uniform 0;\nboundaryField\n{\n"
              "    inlet { type calculated; value uniform 0; }\n    outlet { type calculated; value uniform 0; }\n"
              "    walls { type %s; value uniform 0; }\n}\n" % nutw)
    foam_file(case, "constant/transportProperties", "dictionary", "transportModel Newtonian;\nnu %.6g;\n" % nu)
    if laminar:
        foam_file(case, "constant/turbulenceProperties", "dictionary", "simulationType laminar;\n")
        foam_file(case, "constant/momentumTransport", "dictionary", "simulationType laminar;\n")
    else:
        foam_file(case, "constant/turbulenceProperties", "dictionary", "simulationType RAS;\nRAS { RASModel %s; turbulence on; printCoeffs off; }\n" % model)
        foam_file(case, "constant/momentumTransport", "dictionary", "simulationType RAS;\nRAS { model %s; turbulence on; printCoeffs off; }\n" % model)
    transient = fl.get("time") == "transient"
    Lpath = bb.DiagonalLength * 1e-3
    if transient:
        end_time = float(fl.get("end_time") or 5.0 * Lpath / max(U, 1e-3))
        dt0 = 0.2 * cs / max(U, 1e-3)
        timing = ("application pimpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime %.6g;\ndeltaT %.6g;\n"
                  "adjustTimeStep yes;\nmaxCo %.4g;\nmaxDeltaT %.6g;\nwriteControl adjustableRunTime;\nwriteInterval %.6g;\npurgeWrite 1;\n"
                  % (end_time, dt0, float(fl.get("max_courant") or 1.0), end_time / 50.0, end_time))
    else:
        end_time = iters
        timing = ("application simpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime %d;\ndeltaT 1;\n"
                  "writeControl timeStep;\nwriteInterval %d;\npurgeWrite 1;\n" % (iters, iters))
    sfv = lambda name, patch, op, fields: """    %s
    {
        type surfaceFieldValue;
        libs (fieldFunctionObjects);
        regionType patch;
        name %s;
        operation %s;
        fields (%s);
        writeFields false;
        writeControl timeStep;
        writeInterval 1;
        log true;
    }
""" % (name, patch, op, fields)
    yplus = "" if laminar else "    yPlus { type yPlus; libs (fieldFunctionObjects); writeControl writeTime; log false; }\n"
    foam_file(case, "system/controlDict", "dictionary", timing + """writeFormat ascii;
writePrecision 7;
timeFormat general;
runTimeModifiable false;
functions
{
%s%s%s%s    wallShearStress { type wallShearStress; libs (fieldFunctionObjects); patches (walls); writeControl writeTime; log false; }
%s    surfaces
    {
        type surfaces;
        libs (sampling);
        writeControl onEnd;
        surfaceFormat vtk;
        formatOptions { vtk { legacy true; format ascii; } }
        fields (p U wallShearStress%s);
        interpolationScheme cellPoint;
        surfaces
        {
            partSurface { type patch; patches (walls inlet outlet); interpolate true; }
        }
    }
}
""" % (sfv("inletP", "inlet", "areaAverage", "p"), sfv("outletP", "outlet", "areaAverage", "p"),
       sfv("inletQ", "inlet", "sum", "phi"), sfv("outletQ", "outlet", "sum", "phi"), yplus, "" if laminar else " yPlus"))
    foam_file(case, "system/fvSchemes", "dictionary", ("ddtSchemes { default Euler; }\n" if transient else "ddtSchemes { default steadyState; }\n") + """
gradSchemes { default Gauss linear; grad(U) cellLimited Gauss linear 1; }
divSchemes
{
    default none;
    div(phi,U) %sGauss linearUpwindV grad(U);
    div(phi,k) %sGauss upwind;
    div(phi,omega) %sGauss upwind;
    div(phi,epsilon) %sGauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited corrected 0.5; }
wallDist { method meshWave; }
""" % (("",) * 4 if transient else ("bounded ",) * 4))
    conv = float(fl["convergence"])
    if transient:
        foam_file(case, "system/fvSolution", "dictionary", """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-6; relTol 0.05; }
    pFinal { $p; relTol 0; }
    "(U|k|omega|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; }
    "(U|k|omega|epsilon)Final" { $U; relTol 0; }
}
PIMPLE { nOuterCorrectors 2; nCorrectors 2; nNonOrthogonalCorrectors 0; momentumPredictor yes; }
relaxationFactors { equations { ".*" 1; } }
""")
    else:
        foam_file(case, "system/fvSolution", "dictionary", """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.05; }
    "(U|k|omega|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }
}
SIMPLE
{
    nNonOrthogonalCorrectors 0;
    consistent yes;
    residualControl { p %.3g; U %.3g; "(k|omega|epsilon)" %.3g; }
}
relaxationFactors { equations { U 0.9; ".*" 0.7; } fields { p 0.9; } }
""" % (conv, conv / 10, conv / 10))
    files = {"controlDict": "system/controlDict", "fvSchemes": "system/fvSchemes", "fvSolution": "system/fvSolution",
             "snappyHexMeshDict": "system/snappyHexMeshDict", "transportProperties": "constant/transportProperties",
             "blockMeshDict": "system/blockMeshDict"}
    append_expert(case, files, fl.get("custom"))
    open(os.path.join(case, "case.foam"), "w").close()
    d_in = [-v for v in outward_normal(fluid, groups["inlet"][0])]
    bbm = [bb.XMin * 1e-3, bb.YMin * 1e-3, bb.ZMin * 1e-3, bb.XMax * 1e-3, bb.YMax * 1e-3, bb.ZMax * 1e-3]
    openings = []
    for role in ("inlet", "outlet"):
        for f in groups[role]:
            c = f.CenterOfMass
            nrm = outward_normal(fluid, f)
            openings.append({"role": role, "c": [round(c.x, 4), round(c.y, 4), round(c.z, 4)],
                             "n": [round(-v if role == "inlet" else v, 5) for v in nrm],
                             "r": round(math.sqrt(f.Area / math.pi) * 1.2, 4), "area": round(f.Area, 4)})
    return {"internal": True, "U": U, "Q": Q, "d": d_in, "lift": [0, 0, 1], "side": [0, 1, 0], "rho": rho, "nu": nu, "L": Lpath,
            "ax": 0, "rot": None, "transient": transient, "end_time": end_time, "bb": bbm, "detail": fl.get("flow_detail", "medium"),
            "Dh": Dh, "Re": Re, "model": model, "A_in": A_in, "A_out": A_out, "p_out": p_out * rho, "cs": cs, "openings": openings,
            "thick": Dh, "cofr": [(bbm[i] + bbm[i + 3]) / 2 for i in range(3)], "ref_area": None, "ref_length": None}


def internal_results(job, case, info, state):
    """Flow-inside results: pressure drop, flow rate, speeds; surface fields on the walls and openings."""
    import glob
    vtks = glob.glob(os.path.join(case, "postProcessing", "surfaces", "*", "*.vtk"))
    part_files = [f for f in vtks if os.path.basename(f).startswith("partSurface")]
    rho = info["rho"]
    out = {"kind": "fluid", "verts": [], "tris": [], "disp": None, "fields": {}, "slice": None, "internal": True}
    lastdir = max((os.path.dirname(f) for f in part_files), key=lambda d_: float(os.path.basename(d_) or 0)) if part_files else None
    q = 0.5 * info["U"] ** 2
    for pf in sorted(f for f in part_files if os.path.dirname(f) == lastdir):
        pts, polys, fields = read_vtk_legacy(pf)
        if not out["verts"]:
            out["verts"] = [round(v * 1000.0, 4) for v in pts]
            out["tris"] = [i for t in polys for i in t]
        elif len(pts) != len(out["verts"]):
            continue
        p = point_field(pts, polys, fields, "p", 1)
        if p and "pressure" not in out["fields"]:
            out["fields"]["pressure"] = [round(v * rho, 3) for v in p[1]]
            if q > 0:
                out["fields"]["cp"] = [round((v - info["p_out"] / rho) / q, 4) for v in p[1]]
        u = point_field(pts, polys, fields, "U", 3)
        if u and "speed" not in out["fields"]:
            vv = u[1]
            out["fields"]["speed"] = [round(math.sqrt(vv[3 * i] ** 2 + vv[3 * i + 1] ** 2 + vv[3 * i + 2] ** 2), 4) for i in range(len(vv) // 3)]
        w = point_field(pts, polys, fields, "wallShearStress", 3)
        if w and "shear" not in out["fields"]:
            vv = w[1]
            out["fields"]["shear"] = [round(math.sqrt(vv[3 * i] ** 2 + vv[3 * i + 1] ** 2 + vv[3 * i + 2] ** 2) * rho, 5) for i in range(len(vv) // 3)]
        y = point_field(pts, polys, fields, "yPlus", 1)
        if y and "yplus" not in out["fields"]:
            out["fields"]["yplus"] = [round(v, 3) for v in y[1]]

    def last_value(name):
        for path in sorted(glob.glob(os.path.join(case, "postProcessing", name, "*", "*.dat"))):
            with open(path) as fh:
                rows = [l for l in fh if l.strip() and not l.startswith("#")]
            if rows:
                nums = re.findall(r"[-+0-9.eE]+", rows[-1])
                if len(nums) >= 2:
                    return float(nums[1]), rows
        return None, []
    pin, rows_in = last_value("inletP")
    pout, rows_out = last_value("outletP")
    qin, _ = last_value("inletQ")
    qout, _ = last_value("outletQ")
    pin = state.get("p_in") if pin is None else pin
    pout = state.get("p_out") if pout is None else pout
    qout = state.get("q_out") if qout is None else qout
    s = {"internal": True, "speed": round(info["U"], 5), "cells": job.live.get("cells"), "iterations": job.live.get("iteration"),
         "time": round(time.time() - job.t0, 1), "hydraulic_diameter_mm": round(info["Dh"] * 1000, 3), "reynolds": round(info["Re"], 1),
         "flow_regime": "laminar" if info["Re"] < 2300 else ("transitional" if info["Re"] < 4000 else "turbulent"),
         "turbulence_model": info["model"], "inlet_area_mm2": round(info["A_in"] * 1e6, 3), "outlet_area_mm2": round(info["A_out"] * 1e6, 3),
         "set_flow_rate_lpm": round(info["Q"] * 60000, 5)}
    if pin is not None and pout is not None:
        dp = (pin - pout) * rho
        s.update({"pressure_drop": round(dp, 4), "inlet_pressure": round(pin * rho, 4), "outlet_pressure": round(pout * rho, 4)})
        s["loss_coefficient"] = round(dp / (0.5 * rho * info["U"] ** 2), 4) if info["U"] > 0 else None
        s["pumping_power"] = round(dp * info["Q"], 6)
    if qout is not None:
        s["flow_rate_lpm"] = round(abs(qout) * 60000, 5)
        s["outlet_speed"] = round(abs(qout) / max(info["A_out"], 1e-18), 5)
    if qin is not None and qout is not None and abs(qin) > 0:
        s["mass_balance_error"] = round(abs(abs(qout) - abs(qin)) / abs(qin), 5)
    if out["fields"].get("speed"):
        s["max_wall_speed"] = max(out["fields"]["speed"])
    if out["fields"].get("pressure"):
        s["maxPressure"] = max(out["fields"]["pressure"])
        s["minPressure"] = min(out["fields"]["pressure"])
    if info.get("transient"):
        s["flowTime"] = info.get("end_time")
    hist = state.get("dp_hist") or []
    if hist:
        out["history"] = {"x": [h_[0] for h_ in hist], "drag": [h_[1] for h_ in hist], "lift": [h_[2] for h_ in hist],
                          "unit": "s" if info.get("transient") else "iteration", "labels": ["pressure drop (Pa)", "flow rate (L/min)"]}
    out["summary"] = s
    out["openings"] = info.get("openings")
    if not out["verts"]:
        raise RuntimeError("OpenFOAM finished but wrote no surface results (see %s)" % case)
    out["case"] = case
    return out


def mock_flow_grid(lo, hi, d, U, rho):
    """Preview engine: potential flow around an ellipsoid the size of the part, with a wake."""
    import base64
    import struct
    L = max(hi[k] - lo[k] for k in range(3)) or 1.0
    glo = [lo[k] - 0.6 * L + min(0.0, 1.8 * L * d[k]) for k in range(3)]
    ghi = [hi[k] + 0.6 * L + max(0.0, 1.8 * L * d[k]) for k in range(3)]
    h = (((ghi[0] - glo[0]) * (ghi[1] - glo[1]) * (ghi[2] - glo[2])) / 30000.0) ** (1 / 3.0)
    dims = [max(2, int(math.ceil((ghi[k] - glo[k]) / h))) for k in range(3)]
    cen = [(lo[k] + hi[k]) / 2 for k in range(3)]
    ax = [max((hi[k] - lo[k]) / 2, 1e-6) for k in range(3)]
    Uv, Pv = [], []
    for i in range(dims[0]):
        for j in range(dims[1]):
            for k in range(dims[2]):
                pnt = [glo[0] + (i + 0.5) * h, glo[1] + (j + 0.5) * h, glo[2] + (k + 0.5) * h]
                rel = [(pnt[m] - cen[m]) / ax[m] for m in range(3)]
                r2 = sum(v * v for v in rel)
                if r2 < 1.0:
                    Uv += [float("nan")] * 3
                    Pv.append(float("nan"))
                    continue
                r = math.sqrt(r2)
                ud = vdot(rel, d) / r
                # sphere potential flow: u = U d + U/(2 r^3) (3 (d.r) r - d)  (r in radii)
                f = 0.5 / (r ** 3)
                u = [U * (d[m] + f * (3 * ud * rel[m] / r - d[m])) for m in range(3)]
                if ud > 0:   # wake behind the body
                    side2 = r2 - (ud * r) ** 2
                    w = math.exp(-side2 * 1.5) * min(1.0, ud * r) * 0.75
                    u = [u[m] * (1 - w) for m in range(3)]
                sp2 = sum(v * v for v in u)
                Uv += u
                Pv.append(0.5 * rho * (U * U - sp2))
    pack = lambda a: base64.b64encode(struct.pack("<%df" % len(a), *a)).decode()
    return {"origin": [glo[k] + h / 2 for k in range(3)], "h": h, "dims": dims, "order": "x,y,z (z fastest)",
            "fields": {"U": pack(Uv), "p": pack(Pv)}, "Uinf": U, "dir": d, "rho": rho, "approximate": True,
            "part_bb": list(lo) + list(hi)}


def internal_mock(job, fl, parts):
    """Preview of flow inside: a straight-pipe estimate (Darcy-Weisbach) and a pressure falling from inlet to outlet."""
    ins = fl.get("internal") or {}
    if not ins.get("inlets") or not ins.get("outlets"):
        raise UserError("Flow inside needs at least one inlet face and one outlet face.")
    medium = FLUIDS.get(fl.get("medium", "air"), FLUIDS["air"])
    rho, nu = medium["rho"], medium["nu"]
    verts, tris = [], []
    for p in parts:
        base = len(verts) // 3
        verts.extend(p["verts"]); tris.extend(i + base for i in p["idx"])
    c_in, c_out = ins["inlets"][0]["c"], ins["outlets"][0]["c"]
    Lp = max(vlen(vsub(c_out, c_in)), 1e-6) / 1000.0
    xs = [verts[3 * i:3 * i + 3] for i in range(len(verts) // 3)]
    lo = [min(p[k] for p in xs) for k in range(3)]
    hi = [max(p[k] for p in xs) for k in range(3)]
    D = max(sorted(hi[k] - lo[k] for k in range(3))[0] * 0.6, 1e-3) / 1000.0
    A = math.pi * D * D / 4
    if ins.get("inlet") == "flow_rate" and ins.get("flow_rate"):
        Q = float(ins["flow_rate"]) / 60000.0
        U = Q / A
    else:
        U = float(ins.get("speed") or 1.0)
        Q = U * A
    Re = U * D / nu
    f = 64 / max(Re, 1e-9) if Re < 2300 else 0.316 / Re ** 0.25
    dp = f * Lp / D * 0.5 * rho * U * U
    dirv = unit(vsub(c_out, c_in))
    span = max(vdot(vsub(c_out, c_in), dirv), 1e-9)
    pres = [round(dp * (1 - min(1, max(0, vdot(vsub(p, c_in), dirv) / span))), 4) for p in xs]
    time.sleep(0.5)
    job.step("Preview result ready", 0.95)
    s = {"internal": True, "speed": round(U, 5), "pressure_drop": round(dp, 4), "flow_rate_lpm": round(Q * 60000, 5),
         "set_flow_rate_lpm": round(Q * 60000, 5), "reynolds": round(Re, 1), "hydraulic_diameter_mm": round(D * 1000, 3),
         "flow_regime": "laminar" if Re < 2300 else "turbulent", "loss_coefficient": round(dp / (0.5 * rho * U * U), 4) if U else None,
         "outlet_speed": round(U, 5), "approximate": True, "time": 0.5, "maxPressure": max(pres), "minPressure": min(pres)}
    hist = {"x": list(range(1, 101)), "drag": [round(dp * (1 - 0.6 * math.exp(-i / 12.0)), 5) for i in range(1, 101)],
            "lift": [round(Q * 60000, 5)] * 100, "unit": "iteration", "labels": ["pressure drop (Pa)", "flow rate (L/min)"]}
    return {"kind": "fluid", "internal": True, "verts": verts, "tris": tris, "disp": None, "fields": {"pressure": pres},
            "slice": None, "summary": s, "history": hist, "approximate": True,
            "note": "Preview: a straight-pipe estimate. Install OpenFOAM for a real simulation of the flow inside."}


def fluid_mock(job, engine, req):
    """Preview without OpenFOAM: potential-flow-like pressure picture on the part and a synthetic slice."""
    fl = req.get("fluid") or {}
    job.step("Preview engine: approximate flow picture (install OpenFOAM for real results)", 0.1)
    parts = mock_parts(engine, req)
    if not parts:
        raise UserError("No parts to simulate")
    if fl.get("internal"):
        return internal_mock(job, fl, parts)
    d = unit(AXES.get(str(fl.get("direction", "x")).lower(), [1, 0, 0]))
    U = float(fl.get("speed", 10))
    rho = FLUIDS.get(fl.get("medium", "air"), FLUIDS["air"])["rho"]
    q = 0.5 * rho * U * U
    verts, tris, pres = [], [], []
    for p in parts:
        base = len(verts) // 3
        verts.extend(p["verts"]); tris.extend(i + base for i in p["idx"])
    n = len(verts) // 3
    normals = [[0.0, 0.0, 0.0] for _ in range(n)]
    for t in range(0, len(tris), 3):
        a, b, c = tris[t:t + 3]
        P = [verts[3 * a:3 * a + 3], verts[3 * b:3 * b + 3], verts[3 * c:3 * c + 3]]
        nn = vcross(vsub(P[1], P[0]), vsub(P[2], P[0]))
        for v in (a, b, c):
            normals[v] = vadd(normals[v], nn)
    for i in range(n):
        cp = -vdot(unit(normals[i]), d)
        pres.append(q * (cp if cp > 0 else -0.6 * (1 - cp * cp)))
    xs = [verts[3 * i:3 * i + 3] for i in range(n)]
    lo = [min(p[k] for p in xs) for k in range(3)]
    hi = [max(p[k] for p in xs) for k in range(3)]
    L = max(hi[k] - lo[k] for k in range(3))
    cen = [(lo[k] + hi[k]) / 2 for k in range(3)]
    ax = max(range(3), key=lambda k: abs(d[k]))
    up = 2 if ax != 2 else 0
    side = [k for k in range(3) if k not in (ax, up)][0]
    sv, st, ss = [], [], []
    N = 40
    for i in range(N + 1):
        for j in range(N + 1):
            pnt = list(cen)
            pnt[ax] = cen[ax] + (i / N - 0.4) * 4 * L
            pnt[up] = cen[up] + (j / N - 0.5) * 2.5 * L
            sv.extend(pnt)
            r = math.hypot((pnt[ax] - cen[ax]) / (0.5 * (hi[ax] - lo[ax]) + 1e-9), (pnt[up] - cen[up]) / (0.5 * (hi[up] - lo[up]) + 1e-9))
            wake = 1.0 - 0.7 * math.exp(-((pnt[up] - cen[up]) / (0.5 * (hi[up] - lo[up]) + 1e-9)) ** 2) if pnt[ax] > cen[ax] else 1.0
            ss.append(U * max(0.0, min(1.4, (1 + 0.4 / max(r * r, 0.3)) * wake)) if r > 1 else 0.0)
    for i in range(N):
        for j in range(N):
            a = i * (N + 1) + j
            st.extend([a, a + N + 1, a + 1, a + 1, a + N + 1, a + N + 2])
    time.sleep(0.6)
    area = 1.0
    for k in range(3):
        if k != ax:
            area *= (hi[k] - lo[k])
    drag = 0.9 * q * area * 0.85e-6
    job.step("Preview result ready", 0.95)
    flow = mock_flow_grid(lo, hi, d, U, rho)
    hist = {"x": list(range(1, 101)), "drag": [round(drag * (1 + 0.5 * math.exp(-i / 15.0) * math.cos(i / 3.0)), 6) for i in range(1, 101)],
            "lift": [round(0.1 * drag * math.exp(-i / 20.0) * math.sin(i / 2.0), 6) for i in range(1, 101)], "unit": "iteration"}
    return {"kind": "fluid", "verts": verts, "tris": tris, "disp": None,
            "fields": {"pressure": pres, "cp": [v / q for v in pres] if q else pres, "shear": [abs(v) * 0.002 for v in pres]},
            "flow": flow, "history": hist,
            "slice": {"verts": sv, "tris": st, "fields": {"speed": ss}},
            "summary": {"drag": round(drag, 5), "lift": 0.0, "side": 0.0, "cd": 0.9, "area": round(area * 0.85, 2), "speed": U,
                        "cells": None, "time": round(time.time() - job.t0, 1), "approximate": True,
                        "maxPressure": max(pres), "minPressure": min(pres)}}


# --------------------------------------------------------------------------- diagnostics (GROMA_DEV only)
def pe_imports(path):
    """DLL names imported by a Windows PE file."""
    import struct
    d = open(path, "rb").read()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec = struct.unpack_from("<H", d, pe + 6)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", d, opt)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    imp_rva = struct.unpack_from("<I", d, dd + 8)[0]
    secs = []
    so = opt + struct.unpack_from("<H", d, pe + 20)[0]
    for i in range(nsec):
        va, vs, rawsz, rawp = struct.unpack_from("<IIII", d, so + 40 * i + 8)[0], 0, 0, 0
        vsize, va, rawsz, rawp = struct.unpack_from("<IIII", d, so + 40 * i + 8)
        secs.append((va, max(vsize, rawsz), rawp))

    def off(rva):
        for va, sz, rp in secs:
            if va <= rva < va + sz:
                return rva - va + rp
        return None
    out = []
    p = off(imp_rva)
    while p is not None:
        name_rva = struct.unpack_from("<I", d, p + 12)[0]
        if not name_rva:
            break
        q = off(name_rva)
        out.append(d[q:d.index(b"\0", q)].decode())
        p += 20
    return out


def dev_kill(q):
    name = q.get("name", "")
    if not re.match(r"^[\w.-]+\.exe$" if hostos.WINDOWS else r"^[\w.-]+$", name):
        return "bad name"
    return hostos.kill_image(name)


def dev_foam(q):
    """Run one OpenFOAM utility with Groma's environment (diagnostics)."""
    inst = find_openfoam()
    case = q.get("case") or workdir("dev")

    class J:
        cancelled = False
        proc = None
    f = Foam(J(), inst, case)
    env = dict(f.env or os.environ)
    for kv in (q.get("env") or "").split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            env[k] = v
    exe = os.path.join(inst["bin"], hostos.exe_name(q.get("app", "blockMesh")))
    r = subprocess.run([exe] + (q.get("args") or "").split(), cwd=case, capture_output=True, env=env, timeout=60, **hostos.no_window())
    return {"code": r.returncode, "hex": hex(r.returncode & 0xFFFFFFFF), "out": (r.stdout + r.stderr).decode("utf-8", "ignore")[-3000:],
            "path": env.get("PATH", "")[:600]}


def dev_wsl(q):
    """Run a root shell script inside WSL as a background job (diagnostics / setup). Returns the job id."""
    script = q.get("script", "")

    def fn(job, *_):
        job.step("WSL: running", 0.1)
        lines = []
        job.run_proc(["wsl", "-u", "root", "-e", "bash", "-lc", script], tempfile.gettempdir(), lambda l: (lines.append(l), job.say(l[:300])))
        return {"tail": lines[-40:]}
    return start("dev", fn).id


def dev_copy(q):
    src, dst = os.path.expandvars(q.get("src", "")), os.path.expandvars(q.get("dst", ""))
    os.makedirs(dst, exist_ok=True)
    out = []
    for f in os.listdir(src):
        shutil.copy2(os.path.join(src, f), os.path.join(dst, f))
        out.append(f)
    return out


def dev_copytree(q):
    """Copy a folder tree (skipping big mesh/time data unless all=1) for inspection."""
    src, dst = os.path.expandvars(q.get("src", "")), os.path.expandvars(q.get("dst", ""))
    big = q.get("all") == "1"
    n = 0
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if not big and (rel.startswith("processor") or "polyMesh" in rel):
            continue
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            fp = os.path.join(root, f)
            if big or os.path.getsize(fp) < 3_000_000:
                shutil.copy2(fp, os.path.join(dst, rel, f))
                n += 1
    return n


def dev_imports(q):
    path = os.path.expandvars(q.get("path", ""))
    res = {}
    seen = set()
    todo = [path]
    folder = os.path.dirname(path)
    missing = set()
    while todo and len(seen) < 200:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        try:
            imps = pe_imports(f)
        except Exception as e:
            res[os.path.basename(f)] = repr(e)
            continue
        res[os.path.basename(f)] = imps
        for n in imps:
            cand = os.path.join(folder, n)
            if os.path.exists(cand):
                todo.append(cand)
            elif not os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", n)) and not n.lower().startswith("api-ms-"):
                missing.add(n)
    return {"missing": sorted(missing), "checked": len(seen)}


def dev_jobs(q):
    return [dict(j.status(), log=[l.replace("\x00", "") for l in j.log[-25:]]) for j in list(JOBS.values())[-int(q.get("n", 3)):]]


def dev_exit(q):
    """Stop this engine process (dev engines on a test port)."""
    def stop():
        try:
            import logs
            logs.stopped("stopped over /api/dev/call?fn=exit")
        except Exception:
            pass
        os._exit(0)
    threading.Timer(0.5, stop).start()
    return "stopping"


def dev_tess(q):
    """Time tessellation strategies on a document's parts (diagnostics)."""
    import json as _j
    import MeshPart
    import regen
    root = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "documents", q.get("doc", "") + ".json"), encoding="utf-8") as fh:
        d = _j.load(fh)
    feats = [dict(f, entities=regen.sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f
             for f in d["tabs"][0]["features"]]
    extra = q.get("extra")
    if extra:
        feats.append(_j.loads(extra))
    st = regen.Studio(feats).run()
    out = {"errors": st.errors, "parts": []}
    for pid in st.part_order:
        shape = st.parts[pid]
        diag = max(shape.BoundBox.DiagonalLength, 1.0)
        tol = max(0.01, diag * 0.0015)
        info = {"faces": len(shape.Faces), "tol": tol, "surf": [f.Surface.TypeId for f in shape.Faces]}
        try:
            info["knots"] = [(len(f.Surface.getUKnots()), len(f.Surface.getVKnots()), f.Surface.UDegree, f.Surface.VDegree) for f in shape.Faces if "BSpline" in f.Surface.TypeId]
        except Exception as e:
            info["knots"] = str(e)
        t0 = time.time(); n = sum(len(f.tessellate(tol)[1]) for f in shape.Faces); info["face_tess"] = (n, round(time.time() - t0, 3))
        for ang in (0.5, 0.3):
            t0 = time.time(); m = MeshPart.meshFromShape(Shape=shape, LinearDeflection=tol, AngularDeflection=ang, Relative=False)
            info["meshpart_%s" % ang] = (m.CountFacets, round(time.time() - t0, 3))
        out["parts"].append(info)
    return out


def dev_takeover(q):
    """Replace the engine on a port (default 8765) with a fresh one running the current code:
    stop the process listening there, then start a normal engine. Used to restart the user's engine
    when the old one cannot restart itself."""
    port = int(q.get("port", 8765))
    pids = hostos.listening_pids(port)
    if str(os.getpid()) in pids:
        return "refusing to stop myself"
    for pid in pids:
        hostos.kill_pid(pid)
    time.sleep(1.0)
    root = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, GROMA_PORT=str(port), GROMA_ROOT=root, GROMA_RESTARTED="1")
    env.pop("GROMA_DEV", None)
    logp = os.path.join(root, "engine-%d.log" % (int(time.time()) % 100000))
    log = open(logp, "a")
    p = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py"), "--idle-exit"], env=env, cwd=root,
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         close_fds=True, **hostos.detached())
    return {"stopped": sorted(pids), "started": p.pid, "log": logp}

