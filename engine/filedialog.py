"""Native Open / Save file dialogs, shown by the engine for the app window (which runs in a Chrome --app window
and can't reach the real file system).

Windows: PowerShell + Windows Forms (always present; FreeCAD's Python may lack tkinter).
Linux:   zenity, then kdialog, then tkinter.
macOS:   osascript (choose file / choose file name).

Each function returns the chosen path, or None when the user cancels. DialogUnavailable means no way to show a
dialog was found (the UI then asks for a path as text).
"""
import os
import shutil
import subprocess
import sys

import hostos


class DialogUnavailable(Exception):
    pass


def _home_docs():
    d = os.path.join(os.path.expanduser("~"), "Documents")
    return d if os.path.isdir(d) else os.path.expanduser("~")


def _start_dir(initial):
    if initial and os.path.isdir(initial):
        return initial
    if initial and os.path.isdir(os.path.dirname(initial)):
        return os.path.dirname(initial)
    return _home_docs()


def _run(cmd, env=None):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       env=env, **hostos.no_window())
    return r.returncode, r.stdout.decode("utf-8", "replace").strip()


def _with_ext(path, ext):
    if path and ext and not path.lower().endswith(ext.lower()):
        path += ext
    return path


# ------------------------------------------------------------------ Windows
def _ps_quote(s):
    return "'" + (s or "").replace("'", "''") + "'"


def _win(kind, title, initial, name, ext, label):
    flt = "%s (*%s)|*%s|All files (*.*)|*.*" % (label, ext, ext)
    lines = [
        "Add-Type -AssemblyName System.Windows.Forms",
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
        "$o = New-Object System.Windows.Forms.Form -Property @{TopMost=$true; ShowInTaskbar=$false; "
        "StartPosition='CenterScreen'; Width=1; Height=1; Opacity=0}",
        "$o.Show(); $o.Activate()",
        "$d = New-Object System.Windows.Forms.%s" % ("OpenFileDialog" if kind == "open" else "SaveFileDialog"),
        "$d.Title = %s" % _ps_quote(title),
        "$d.Filter = %s" % _ps_quote(flt),
        "$d.InitialDirectory = %s" % _ps_quote(_start_dir(initial)),
    ]
    if kind == "save":
        lines += ["$d.FileName = %s" % _ps_quote(name or ""), "$d.DefaultExt = %s" % _ps_quote(ext.lstrip(".")),
                  "$d.AddExtension = $true", "$d.OverwritePrompt = $true"]
    lines += ["if ($d.ShowDialog($o) -eq 'OK') { Write-Output $d.FileName }", "$o.Close()"]
    ps = shutil.which("powershell") or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                                    "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    code, out = _run([ps, "-NoProfile", "-STA", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                      "-Command", "; ".join(lines)])
    if code != 0 and not out:
        raise DialogUnavailable("PowerShell couldn't show a file dialog")
    return out.splitlines()[-1] if out else None


# ------------------------------------------------------------------ macOS
def _as_quote(s):
    return '"' + (s or "").replace("\\", "\\\\").replace('"', '\\"') + '"'


def _mac(kind, title, initial, name, ext, label):
    loc = "default location (POSIX file %s)" % _as_quote(_start_dir(initial))
    if kind == "open":
        script = 'POSIX path of (choose file with prompt %s of type {"%s", "public.data"} %s)' % (
            _as_quote(title), ext.lstrip("."), loc)
    else:
        script = "POSIX path of (choose file name with prompt %s default name %s %s)" % (
            _as_quote(title), _as_quote(name or ("Untitled" + ext)), loc)
    # bring the dialog to the front: run it through System Events' frontmost app is unreliable; activate instead
    code, out = _run(["osascript", "-e", "tell application \"System Events\" to activate", "-e", script])
    if code != 0:
        if "-128" in out or not out:     # user cancelled
            return None
        raise DialogUnavailable(out)
    return out or None


# ------------------------------------------------------------------ Linux
def _linux(kind, title, initial, name, ext, label):
    start = _start_dir(initial)
    z = shutil.which("zenity")
    if z:
        cmd = [z, "--file-selection", "--title=" + title, "--file-filter=%s | *%s" % (label, ext), "--file-filter=All files | *"]
        if kind == "save":
            cmd += ["--save", "--confirm-overwrite", "--filename=" + os.path.join(start, name or "")]
        else:
            cmd += ["--filename=" + start + os.sep]
        code, out = _run(cmd)
        if code == 0 and out:
            return out.splitlines()[-1]
        if code in (0, 1):          # 1 = cancelled
            return None
    k = shutil.which("kdialog")
    if k:
        if kind == "save":
            cmd = [k, "--title", title, "--getsavefilename", os.path.join(start, name or ""), "*%s|%s" % (ext, label)]
        else:
            cmd = [k, "--title", title, "--getopenfilename", start, "*%s|%s" % (ext, label)]
        code, out = _run(cmd)
        if code == 0 and out:
            return out.splitlines()[-1]
        if code == 1:
            return None
    return _tk(kind, title, start, name, ext, label)


def _tk(kind, title, start, name, ext, label):
    """tkinter in a child process (Tk must own its main thread; the engine's HTTP threads can't host it)."""
    code = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog as fd\n"
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
        "kind, title, start, name, ext, label = sys.argv[1:7]\n"
        "ft = [(label, '*' + ext), ('All files', '*')]\n"
        "p = fd.askopenfilename(title=title, initialdir=start, filetypes=ft) if kind == 'open' else "
        "fd.asksaveasfilename(title=title, initialdir=start, initialfile=name, defaultextension=ext, filetypes=ft)\n"
        "sys.stdout.write(p or '')\n")
    for py in (sys.executable, shutil.which("python3"), shutil.which("python")):
        if not py:
            continue
        rc, out = _run([py, "-c", code, kind, title, start, name or "", ext, label])
        if rc == 0:
            return out or None
    raise DialogUnavailable("No file dialog program found (install zenity or kdialog)")


# ------------------------------------------------------------------ public
def _show(kind, title, initial, name, ext, label):
    if hostos.WINDOWS:
        return _win(kind, title, initial, name, ext, label)
    if hostos.MAC:
        return _mac(kind, title, initial, name, ext, label)
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        raise DialogUnavailable("No display to show a file dialog on")
    return _linux(kind, title, initial, name, ext, label)


def open_file(title="Open project file", initial=None, ext=".groma", label="GromaCAD project"):
    return _show("open", title, initial, None, ext, label)


def save_file(title="Save project file", initial=None, name="", ext=".groma", label="GromaCAD project"):
    p = _show("save", title, initial, name, ext, label)
    return _with_ext(p, ext) if p else None
