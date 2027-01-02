"""The guide AI agents get from get_guide and the instructions they get when they connect: every tool and every section of
docs/llms-guide.md is in a topic, docs/llms-full.txt is up to date, and the instructions are short enough not to be cut off.
No server needed.
    python tests/guide_test.py"""
import ast
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import agent  # noqa: E402
import guide  # noqa: E402
import plugins  # noqa: E402

plugins.ENGINE_INFO.update(mock=True)
plugins.load_all(ROOT)
fails = []


def check(ok, what):
    if not ok:
        fails.append(what)


tools = {t["name"]: t for t in agent.tool_list()}
named = {t for _, _, names in guide.TOPICS.values() for t in names}
for t in sorted(set(tools) - named):
    check(False, "the tool %s is in no topic of engine/guide.py" % t)
for t in sorted(named - set(tools)):
    check(False, "engine/guide.py names %s, which is not a tool" % t)

have = guide.sections()
used = [h for _, hs, _ in guide.TOPICS.values() for h in hs] + guide.START + guide.ELSEWHERE
for h in have:
    check(h in used, "the section %r of docs/llms-guide.md is in no topic of engine/guide.py" % h)
for h in used:
    check(h in have, "engine/guide.py names a section that docs/llms-guide.md does not have: %r" % h)

for name in guide.TOPICS:
    r = agent.call(None, "get_guide", {"topic": name})
    check(r["tools"] and len(r["guide"]) > 200, "the topic %s is empty" % name)
    check(len(r["guide"]) < 16000, "the topic %s is too long to read in one go (%d characters)" % (name, len(r["guide"])))
start = agent.call(None, "get_guide", {})
check(set(start["topics"]) == set(guide.TOPICS) and "Good habits" in start["guide"], "get_guide without a topic")
check(len(agent.call(None, "get_guide", {"topic": ["drawings", "parts"]})["topics"]) == 2, "get_guide with two topics")
try:
    agent.call(None, "get_guide", {"topic": "cooking"})
    check(False, "an unknown topic is accepted")
except agent.AgentError as e:
    check("drawings" in str(e), "an unknown topic doesn't name the topics")
check((tools["get_guide"].get("annotations") or {}).get("readOnlyHint"), "get_guide is not marked read-only")

# Some apps cut the instructions and a tool's description off after 2048 characters
with open(os.path.join(ROOT, "engine", "server.py"), encoding="utf-8") as f:
    node = next(n for n in ast.parse(f.read()).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MCP_INSTRUCTIONS")
text = ast.literal_eval(node.value)
check(len(text) <= 2000, "MCP_INSTRUCTIONS has %d characters, at most 2000" % len(text))
check("get_guide" in text[:300], "MCP_INSTRUCTIONS should name get_guide at the start")
for w in re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", text):
    check(w in tools or w in ("show_user", "part_studio"), "MCP_INSTRUCTIONS names %s, which is not a tool" % w)
for t in tools.values():
    check(len(t["description"]) <= 2000, "the description of %s has %d characters, at most 2000" % (t["name"], len(t["description"])))

r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "gen_llms.py"), "--check"], capture_output=True, text=True)
check(r.returncode == 0, "docs/llms-full.txt is out of date: run python scripts/gen_llms.py")

print("%d tools, %d topics, instructions of %d characters" % (len(tools), len(guide.TOPICS), len(text)))
print("\n".join("FAIL " + f for f in fails) if fails else "all passed")
sys.exit(bool(fails))
