"""What an agent (or a shared project) may reach: the url guard and the expert-OpenFOAM guard.

No FreeCAD needed. Run: python tests/agent_security_test.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))

import safeurl                      # noqa: E402
import sim                          # noqa: E402
from safeurl import UrlNotAllowed   # noqa: E402
from usererror import UserError     # noqa: E402

fails = []


def blocks(url):
    try:
        safeurl.check_url(url)
        return False
    except UrlNotAllowed:
        return True


# --- url guard: only the public internet, only http/https, no credentials ---
for url in ["http://127.0.0.1:8765/mcp", "http://localhost/x", "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.26:8765/", "http://192.168.1.5/", "http://172.16.9.9/", "http://[::1]/",
            "file:///etc/passwd", "ftp://host/f", "https://user:pw@host/x", "http://0.0.0.0/"]:
    if not blocks(url):
        fails.append("url guard should block %r" % url)

for url in ["http://93.184.216.34/model.stl", "https://8.8.8.8/x"]:      # public literal IPs
    if blocks(url):
        fails.append("url guard should allow public %r" % url)


# --- expert OpenFOAM guard: plain dictionary text only, no code/library/include/shell entries ---
def append(custom):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "system"), exist_ok=True)
    files = {"controlDict": "system/controlDict", "fvSolution": "system/fvSolution"}
    for v in files.values():
        open(os.path.join(d, v), "w").close()
    try:
        sim.append_expert(d, files, custom)
        return True
    except UserError:
        return False


if not append({"fvSolution": "relaxationFactors { fields { p 0.8; } }"}):
    fails.append("a plain relaxation-factors entry should be allowed")

for name, custom in {
    "codeStream": {"controlDict": "x #codeStream { code #{ os << 1; #}; };"},
    "calc": {"controlDict": 'a #calc "1 + 1";'},
    "include": {"controlDict": '#include "/somewhere/else"'},
    "libs": {"controlDict": 'libs ("somelib.so");'},
    "coded": {"controlDict": "functions { f { type coded; redirectType r; } }"},
}.items():
    if append(custom):
        fails.append("expert guard should block %s" % name)

if fails:
    print("FAIL:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("agent_security_test: all checks passed")
