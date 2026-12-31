"""CI only: make a separate Windows test copy of GromaCAD next to an installed one.

    python .github/scripts/test_copy.py <folder> <launcher name>

Copies the program files into <folder> and writes a launcher made from Groma.vbs that has its own port and keeps designs,
settings and the window profile inside the folder. It makes no shortcuts, does not take over .groma files, and there is no
update.json, so it never updates itself. The caller adds the FreeCAD runtime as <folder>/freecad."""
import os, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts", "packaging"))
from make_package import app_files

PORT = "8799"
dest, name = sys.argv[1:]
for n in app_files():
    if n == "Groma.vbs":
        continue
    p = os.path.join(dest, n)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    shutil.copy2(os.path.join(ROOT, n), p)
for d in ("documents", os.path.join("data", "Roaming"), os.path.join("data", "Local")):
    os.makedirs(os.path.join(dest, d), exist_ok=True)

s = open(os.path.join(ROOT, "Groma.vbs"), encoding="utf-8").read().replace("\r\n", "\n")


def swap(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old)
    s = s.replace(old, new)


def cut(start, end, new=""):
    global s
    a = s.index(start)
    b = s.index(end, a)
    s = s[:a] + new + s[b:]


swap('url = "http://127.0.0.1:8765/"', 'url = "http://127.0.0.1:%s/"\n'
     'If Not fso.FileExists(root & "\\freecad\\bin\\python.exe") Then\n'
     '  MsgBox "Unpack the whole zip file first: right-click it and choose Extract All. Then open this file in the unpacked folder.", vbExclamation, "%s"\n'
     '  WScript.Quit 1\nEnd If' % (PORT, name))
cut("' Shortcuts and the .groma file type (refreshed", "Dim openPath")
cut("  ' Packaged installs: scripts\\update.ps1", "  fc = FindFreeCAD()")
run = '  sh.Run "cmd /c " & Q(Q(fc'
a = s.index(run)
b = s.index("\n", a) + 1
s = s[:a] + '''  Dim roam, loc
  roam = sh.Environment("Process")("APPDATA")
  loc = sh.Environment("Process")("LOCALAPPDATA")
  sh.Environment("Process")("GROMA_PORT") = "%s"
  sh.Environment("Process")("APPDATA") = root & "\\data\\Roaming"       ' its own settings
  sh.Environment("Process")("LOCALAPPDATA") = root & "\\data\\Local"
''' % PORT + s[a:b] + '''  sh.Environment("Process")("APPDATA") = roam
  sh.Environment("Process")("LOCALAPPDATA") = loc
''' + s[b:]
cut('profile = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")', 'browser = ""', 'profile = root & "\\data\\window"\n')
assert "8765" not in s and "update.ps1" not in s
open(os.path.join(dest, name + ".vbs"), "w", encoding="utf-8", newline="\r\n").write(s)
