"""AI agents can do everything the user can: every toolbar button, shortcut and menu entry has an agent tool in
tests/agent_parity.json (or a reason why only the user does it), and those tools exist and take calls without asking each time.
No server needed.
    python tests/agent_parity_test.py"""
import glob
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import agent  # noqa: E402

fails = []


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def block(src, start):
    """the {...} or [...] that begins after `start`"""
    i = min(x for x in (src.find("{", src.index(start)), src.find("[", src.index(start))) if x >= 0)
    d = 0
    for j in range(i, len(src)):
        d += src[j] in "{["
        d -= src[j] in "}]"
        if d == 0:
            return src[i:j + 1]


have = json.loads(read("tests", "agent_parity.json"))
tools = {t["name"] for t in agent.tool_list()}
for m in glob.glob(os.path.join(ROOT, "plugins", "*", "plugin.json")):      # their tools load with the engine
    with open(m, encoding="utf-8") as f:
        tools |= set(json.load(f).get("provides", {}).get("agent_tools", []))

ui = sorted(glob.glob(os.path.join(ROOT, "ui", "js", "*.js")) + glob.glob(os.path.join(ROOT, "plugins", "*", "ui", "*.js")))
ui = [os.path.relpath(f, ROOT) for f in ui if os.path.basename(f) != "agentview.js"]

commands, menus = {}, {}
ID = r"'([a-z][A-Za-z]*(?:\.[A-Za-z0-9]+)?)'"
for m in re.finditer(r"\[\s*" + ID + r"\s*,\s*'", block(read("ui", "js", "toolbar.js"), "export const TOOLSETS")):
    commands[m.group(1)] = "ui/js/toolbar.js"
for m in re.finditer(r":\s*" + ID, block(read("ui", "js", "shortcuts.js"), "export const KEYMAP")):
    commands.setdefault(m.group(1), "ui/js/shortcuts.js")
for f in ui:
    s = read(f)
    if f.startswith("plugins"):
        for m in re.finditer(r"\[\s*'([a-z]+\.[A-Za-z0-9]+)'\s*,\s*'", s):
            commands.setdefault(m.group(1), f)
        for m in re.finditer(r"addAction\(\s*'([^']+)'", s):
            commands.setdefault(m.group(1), f)
    # menu entries: { label: ..., action: ... } in one line; the texts of the label up to a ${...}
    for m in re.finditer(r"label: ((?:`[^`]*`|'[^']*'|[^,'`{}]|\([^()]*\))+),(?=[^{}\n]*\baction:)", s):
        for q in re.findall(r"`([^`]*)`|'([^']*)'", re.sub(r"===\s*'[^']*'", "", m.group(1))):
            text = re.split(r"\$\{|\"", q[0] or q[1])[0].strip()
            if re.search(r"[A-Za-z]{2}", text) and not text.startswith("\\"):
                menus.setdefault(text, f)

for what, found, listed in (("command", commands, have["commands"]), ("menu entry", menus, have["menus"])):
    for k, f in sorted(found.items()):
        if k not in listed:
            fails.append("%s %r (%s) has no agent tool: add the tool, and a line to tests/agent_parity.json" % (what, k, f))
    for k in listed:
        if k not in found and not k.startswith("sk."):
            fails.append("%s %r is in tests/agent_parity.json but no longer in the app" % (what, k))
        v = listed[k]
        if isinstance(v, dict):
            if not v.get("user"):
                fails.append("%r: say why only the user does this" % k)
            continue
        for t in [v] if isinstance(v, str) else v:
            if t not in tools:
                fails.append("%s %r: there is no agent tool %r" % (what, k, t))

# a tool is either read-only, an ordinary edit, or deliberately left to the AI app's own question
ASKS = set(have.get("asks_first", []))
plain = {t["name"] for t in agent.tool_list() if not (t.get("annotations") or {})}
for t in sorted(plain - ASKS):
    fails.append("agent tool %r has no annotations: add it to EDIT_TOOLS or READ_TOOLS in engine/agent.py, or to asks_first in tests/agent_parity.json when it deletes, writes files, downloads or starts programs" % t)
for t in sorted(ASKS - plain):
    fails.append("%r is in asks_first but has annotations or is gone" % t)

print("%d commands, %d menu entries, %d agent tools" % (len(commands), len(menus), len(tools)))
print("\n".join("FAIL " + f for f in fails) or "all passed")
sys.exit(1 if fails else 0)
