"""Make double-clicking a .groma project file open GromaCAD (per user, no admin rights).

Windows: Groma.vbs writes HKCU\\Software\\Classes\\.groma -> GromaCAD.Project (open = wscript Groma.vbs "%1") at
         every launch, next to its shortcuts; register_windows() here does the same from Python (used by tests and
         install.ps1-less setups).
Linux:   a shared-mime-info package ($XDG_DATA_HOME/mime/packages/gromacad.xml: *.groma ->
         application/vnd.gromacad.project+zip), MimeType= and %f in the app-menu entry
         ($XDG_DATA_HOME/applications/gromacad.desktop), and GromaCAD as the default app for that type
         ($XDG_CONFIG_HOME/mimeapps.list via xdg-mime).
macOS:   comes from the .app bundle's Info.plist (see docs/MAC_FILE_ASSOCIATION.md); nothing to do here.

The launcher started with a path hands it to the running engine (POST /api/project/launch), which the window
opens. Run as a script: `python fileassoc.py register [--root DIR]` / `status`.
"""
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hostos  # noqa: E402

MIME = "application/vnd.gromacad.project+zip"
RESULTS_MIME = "application/vnd.gromacad.results+zip"
PROG_ID = "GromaCAD.Project"
DESKTOP = "gromacad.desktop"


def _root():
    return os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def _run(cmd, env=None):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           env=env, timeout=30, **hostos.no_window())
        return r.returncode, r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


# ------------------------------------------------------------------ Linux
MIME_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="%s">
    <comment>GromaCAD project</comment>
    <sub-class-of type="application/zip"/>
    <generic-icon name="application-x-gromacad"/>
    <glob pattern="*.groma" weight="80"/>
  </mime-type>
  <mime-type type="%s">
    <comment>GromaCAD simulation results</comment>
    <sub-class-of type="application/zip"/>
    <glob pattern="*.gromaresults" weight="80"/>
  </mime-type>
</mime-info>
""" % (MIME, RESULTS_MIME)


def desktop_entry(root):
    launcher = os.path.join(root, "scripts", "gromacad")
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=GromaCAD",
        "Comment=Parametric CAD with simulation and an AI interface",
        'Exec="%s" %%f' % launcher,
        "Icon=%s" % os.path.join(root, "ui", "groma.png"),
        "Terminal=false",
        "Categories=Graphics;Engineering;3DGraphics;",
        "MimeType=%s;" % MIME,
        "StartupWMClass=GromaCAD",
        ""])


def register_linux(root=None, set_default=True):
    """Install the mime type and app-menu entry under $XDG_DATA_HOME and make GromaCAD the default for .groma.
    Returns a report dict. Only the current user's folders are touched."""
    root = os.path.abspath(root or _root())
    data = _data_home()
    mime_dir = os.path.join(data, "mime")
    pkgs = os.path.join(mime_dir, "packages")
    apps = os.path.join(data, "applications")
    os.makedirs(pkgs, exist_ok=True)
    os.makedirs(apps, exist_ok=True)
    with open(os.path.join(pkgs, "gromacad.xml"), "w", encoding="utf-8") as fh:
        fh.write(MIME_XML)
    icon = os.path.join(root, "ui", "groma.png")
    if os.path.isfile(icon):          # the file manager's icon for .groma files
        idir = os.path.join(data, "icons", "hicolor", "256x256", "mimetypes")
        os.makedirs(idir, exist_ok=True)
        shutil.copyfile(icon, os.path.join(idir, "application-x-gromacad.png"))
    with open(os.path.join(apps, DESKTOP), "w", encoding="utf-8") as fh:
        fh.write(desktop_entry(root))
    report = {"mime_package": os.path.join(pkgs, "gromacad.xml"), "desktop": os.path.join(apps, DESKTOP), "steps": {}}
    if shutil.which("update-mime-database"):
        report["steps"]["update-mime-database"] = _run(["update-mime-database", mime_dir])[0]
    if shutil.which("update-desktop-database"):
        report["steps"]["update-desktop-database"] = _run(["update-desktop-database", apps])[0]
    if set_default and shutil.which("xdg-mime"):
        report["steps"]["xdg-mime default"] = _run(["xdg-mime", "default", DESKTOP, MIME])[0]
    return report


# ------------------------------------------------------------------ Windows
def register_windows(root=None):
    """HKCU\\Software\\Classes: .groma -> GromaCAD.Project, opened by Groma.vbs with the file's path."""
    import winreg
    root = os.path.abspath(root or _root())
    wscript = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "wscript.exe")
    cmd = '"%s" "%s" "%%1"' % (wscript, os.path.join(root, "Groma.vbs"))
    base = r"Software\Classes"

    def put(path, value, name=""):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + "\\" + path) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    put(".groma", PROG_ID)
    put(".groma", MIME, "Content Type")
    put(".groma\\OpenWithProgids", "", PROG_ID)
    put(PROG_ID, "GromaCAD project")
    put(PROG_ID + "\\DefaultIcon", os.path.join(root, "ui", "groma.ico") + ",0")
    put(PROG_ID + "\\shell\\open\\command", cmd)
    try:      # tell Explorer the associations changed (SHCNE_ASSOCCHANGED)
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    except Exception:
        pass
    return {"command": cmd}


# ------------------------------------------------------------------ once per install
def _marker():
    return os.path.join(hostos.config_dir(), "file-association.json")


def ensure(root=None):
    """Register once per install folder (the engine calls this at start in an installed copy). Returns the report,
    or None when already done for this folder."""
    root = os.path.abspath(root or _root())
    try:
        with open(_marker(), "r", encoding="utf-8") as fh:
            if json.load(fh).get("root") == root:
                return None
    except Exception:
        pass
    if hostos.WINDOWS:
        rep = register_windows(root)
    elif hostos.LINUX:
        rep = register_linux(root)
    else:
        return None       # macOS: the app bundle declares it
    os.makedirs(os.path.dirname(_marker()), exist_ok=True)
    with open(_marker(), "w", encoding="utf-8") as fh:
        json.dump({"root": root}, fh)
    return rep


def status():
    out = {"platform": sys.platform, "marker": None}
    try:
        with open(_marker(), "r", encoding="utf-8") as fh:
            out["marker"] = json.load(fh)
    except Exception:
        pass
    if hostos.LINUX and shutil.which("xdg-mime"):
        out["default_app"] = _run(["xdg-mime", "query", "default", MIME])[1]
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    root = None
    if "--root" in args:
        root = args[args.index("--root") + 1]
    if args and args[0] == "register":
        print(json.dumps(register_windows(root) if hostos.WINDOWS else register_linux(root) if hostos.LINUX else
                         {"skipped": "macOS: the app bundle declares the file type"}, indent=1))
    elif args and args[0] == "ensure":
        print(json.dumps(ensure(root), indent=1))
    else:
        print(json.dumps(status(), indent=1))
