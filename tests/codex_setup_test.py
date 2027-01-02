"""Adding Groma to Codex's config.toml: other settings and comments survive, and nothing is written when they wouldn't.
The settings files of the other AI apps (JSON) keep their mode and links too.
No FreeCAD needed.
    python tests/codex_setup_test.py            # with CODEX=<path of a codex program>, also checks that it loads Groma"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
home = tempfile.mkdtemp()
os.environ["HOME"] = os.environ["USERPROFILE"] = home      # never this computer's own settings
os.environ["CODEX_HOME"] = os.path.join(home, ".codex")
os.environ["PATH"] = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if not shutil.which("gemini", path=d))
import agent  # noqa: E402
import codexconfig as cc  # noqa: E402

E = {"command": "C:\\Users\\Zoë\\Groma CAD\\python.exe", "args": ["C:\\new\\groma_mcp.py"]}


def api(path, post=False):
    return json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8791/api/agent/" + path, b"{}" if post else None), timeout=20))


def client(install=False, cid="codex"):
    r = api("install?client=" + cid, True) if install else api("clients")
    return next(c for c in r["clients"] if c["id"] == cid)


def groma(text):
    return tomllib.loads(text)["mcp_servers"]["groma"]


# an empty file, a file with other settings, and adding twice
assert groma(cc.merge("", E)) == dict(E, **cc.TIMEOUTS)
CONFIG = '''model = "gpt-5"   # my model

[mcp_servers.other]
command = "npx"
args = [
  "-y",   # yes
  "thing",
]

[mcp_servers.strata]
command = "old"
[mcp_servers.strata.env]
A = "1"

# my projects
[projects."C:\\\\work"]
trust_level = "trusted"
'''
one = cc.merge(CONFIG, E)
for keep in ('model = "gpt-5"   # my model', '  "-y",   # yes', '# my projects\n[projects.'):
    assert keep in one, one
assert "strata" not in one and cc.merge(one, E) == one, one

# what the user or Codex set on Groma stays; a stale path, an address and "enabled = false" do not
mine = '''[mcp_servers.groma]
url = "http://127.0.0.1:8765/mcp"
enabled = false
tool_timeout_sec = 900
disabled_tools = ["open_in_slicer"]

[mcp_servers.groma.env]
X = "y"

[mcp_servers.groma.tools.delete_feature]
approval_mode = "approve"

[tui]
theme = "x"
'''
g = groma(cc.merge(mine, dict(E, env={"GROMA_PORT": "8791"})))
assert g == {"command": E["command"], "args": E["args"], "env": {"X": "y", "GROMA_PORT": "8791"}, "startup_timeout_sec": 120,
             "tool_timeout_sec": 900, "disabled_tools": ["open_in_slicer"],
             "tools": {"delete_feature": {"approval_mode": "approve"}}}, g

# files it can't edit safely are refused
for bad in ("model = ", 'mcp_servers = { other = { command = "x" } }\n', '[mcp_servers]\ngroma = { command = "x" }\n'):
    try:
        cc.merge(bad, E)
    except ValueError:
        continue
    raise AssertionError("accepted: " + bad)

engine = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--mock"],
                          env=dict(os.environ, GROMA_PORT="8791", GROMA_DEV="1"), stdout=subprocess.DEVNULL)
atexit.register(engine.kill)
for _ in range(40):
    try:
        api("setup")
        break
    except OSError:
        time.sleep(0.25)

# through the engine: not installed, installed, added; line ends, a link, the file mode and the first backup are kept
assert not client()["installed"]
os.makedirs(os.environ["CODEX_HOME"])
assert client()["installed"] and not client()["added"]
f, real = cc.path(), os.path.join(home, "dotfiles.toml")
with open(real, "w", newline="") as fh:
    fh.write(CONFIG.replace("\n", "\r\n"))
if os.name != "nt":
    os.chmod(real, 0o600)
    os.symlink(real, f)
else:
    os.replace(real, f)
client(install=True)
client(install=True)
c = client()
assert c["added"] and not c["error"], c
raw = open(f, "rb").read()
assert raw.count(b"\n") == raw.count(b"\r\n")
assert open(f + ".groma-backup", newline="").read() == CONFIG.replace("\n", "\r\n")
if os.name != "nt":
    assert os.path.islink(f) and os.stat(real).st_mode & 0o777 == 0o600
with open(f, "w") as fh:
    fh.write("model = ")
client(install=True)
assert "mistake" in client()["error"] and open(f).read() == "model = "

# an app with a JSON file: a private file behind a link stays private and linked, and so does its backup
cursor, dots = os.path.join(home, ".cursor", "mcp.json"), os.path.join(home, "cursor.json")
os.makedirs(os.path.dirname(cursor))
KEYS = {"mcpServers": {"other": {"command": "npx", "env": {"KEY": "sécret"}}}, "mine": 1}
with open(dots if os.name != "nt" else cursor, "w", encoding="utf-8") as fh:
    json.dump(KEYS, fh, ensure_ascii=False)
if os.name != "nt":
    os.chmod(dots, 0o600)
    os.symlink(dots, cursor)
assert client(True, "cursor")["added"] and client(True, "cursor")["added"]
d = json.load(open(cursor, encoding="utf-8"))
assert d["mcpServers"].pop("groma")["args"][0].endswith("groma_mcp.py") and d == KEYS, d
assert json.load(open(cursor + ".groma-backup", encoding="utf-8")) == KEYS
if os.name != "nt":
    assert os.path.islink(cursor), "the link was replaced by a file"
    for p in (dots, cursor + ".groma-backup"):
        assert os.stat(p).st_mode & 0o777 == 0o600, (p, oct(os.stat(p).st_mode))

# Antigravity and Gemini CLI share ~/.gemini: each is found by its own files, and added to its own file
gem = os.path.join(home, ".gemini")
ag, gs = os.path.join(gem, "config", "mcp_config.json"), os.path.join(gem, "settings.json")
os.makedirs(gem)
assert not client(cid="antigravity")["installed"] and not client(cid="gemini")["installed"]
os.makedirs(os.path.join(gem, "antigravity-cli"))      # Antigravity alone, without its settings folder yet
assert client(cid="antigravity")["installed"] and not client(cid="gemini")["installed"]
assert client(True, "antigravity")["added"] and not os.path.exists(ag + ".groma-backup")
assert json.load(open(ag))["mcpServers"]["groma"]["args"][0].endswith("groma_mcp.py")
with open(gs, "w") as fh:       # what an earlier Add left for Gemini CLI, which isn't here
    json.dump({"mcpServers": {"groma": E}}, fh)
assert not client(cid="gemini")["installed"]
with open(ag, "w") as fh:       # other servers stay
    json.dump(KEYS, fh)
assert client(True, "antigravity")["added"]
d = json.load(open(ag))
assert d["mcpServers"].pop("groma") and d == KEYS and json.load(open(ag + ".groma-backup")) == KEYS, d
open(ag, "w").close()           # Antigravity makes this file empty
assert client(True, "antigravity")["added"] and not client(cid="antigravity")["error"]
old = os.path.join(gem, "antigravity", "mcp_config.json")      # versions before 2.0
os.makedirs(os.path.dirname(old))
open(old, "w").close()
assert client(True, "antigravity")["added"] and "groma" in json.load(open(old))["mcpServers"]
os.remove(gs)
with open(os.path.join(gem, "projects.json"), "w") as fh:      # Gemini CLI as well, without a settings file yet
    fh.write("{}")
assert client(cid="gemini")["installed"] and not client(cid="gemini")["added"]
assert client(True, "gemini")["added"] and not os.path.exists(gs + ".groma-backup")

# the copy-paste text is the same entry; the tool lists behind the approvals name real tools
text = next(x["text"] for x in api("setup")["clients"] if "Codex" in x["name"])
assert groma(text)["args"][0].endswith("groma_mcp.py") and groma(text)["env"]["GROMA_PORT"] == "8791"
tools = {t["name"]: t for t in api("tools")["tools"]}
assert agent.READ_TOOLS | agent.EDIT_TOOLS <= set(tools), (agent.READ_TOOLS | agent.EDIT_TOOLS) - set(tools)
assert tools["get_document"]["annotations"]["readOnlyHint"] and "annotations" not in tools["delete_feature"]
print("config ok")

# a real Codex starts the connector, which starts the engine, and lists the tools (no OpenAI account needed)
if os.environ.get("CODEX"):
    os.remove(f)
    client(install=True)
    p = subprocess.Popen([os.environ["CODEX"], "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    timer = threading.Timer(120, p.kill)
    timer.daemon = True
    timer.start()

    def ask(i, method, params):
        p.stdin.write(json.dumps({"id": i, "method": method, "params": params}) + "\n")
        p.stdin.flush()
        for line in p.stdout:
            m = json.loads(line)
            if m.get("id") == i:
                assert "result" in m, m
                return m["result"]
        raise AssertionError("Codex stopped before answering " + method)

    ask(1, "initialize", {"clientInfo": {"name": "groma-test", "version": "1"}})
    p.stdin.write('{"method": "initialized"}\n')
    r = ask(2, "mcpServerStatus/list", {})
    s = next(x for x in r["data"] if x["name"] == "groma")
    assert len(s["tools"]) == len(tools), s
    t = ask(3, "thread/start", {"cwd": home, "ephemeral": True})["thread"]["id"]
    r = ask(4, "mcpServer/tool/call", {"threadId": t, "server": "groma", "tool": "compute", "arguments": {"program": "x = 6*7\nx"}})
    assert "42" in json.dumps(r) and not r.get("isError"), r
    p.stdin.close()              # Codex stops by itself
    p.wait(20)
    print("codex lists %d tools and calls them" % len(s["tools"]))
print("all passed")
