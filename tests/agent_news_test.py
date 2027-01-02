"""What an AI agent that comes back after an update is told (engine/agentnews.py). No server needed.
    python tests/agent_news_test.py"""
import os
import re
import sys
import tempfile
import time

os.environ["GROMA_MOCK"] = "1"
sys.argv = [sys.argv[0]]
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import agent  # noqa: E402
import agentdesk  # noqa: E402
import agentnews as news  # noqa: E402
import permissions  # noqa: E402
import plugins  # noqa: E402
import server  # noqa: E402

TMP = tempfile.mkdtemp()
server.hostos.config_dir = lambda: TMP          # never the real settings
fails = []


def check(what, ok):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


# ---- the texts
with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
    top = re.search(r"^## v(\d+\.\d+)", f.read(), re.M).group(1)
check("NEWS in engine/agentnews.py has an entry for %s, the newest version in CHANGELOG.md ([] if agents need to know nothing)" % top, top in news.NEWS)
plugins.ENGINE_INFO.update(mock=True)
plugins.load_all(ROOT)
words = {t["name"] for t in agent.tool_list()} | {k for t in agent.tool_list() for k in t["inputSchema"]["properties"]}
words |= {v for t in agent.tool_list() for p in t["inputSchema"]["properties"].values() for v in p.get("enum", []) if isinstance(v, str)}
for v, lines in news.NEWS.items():
    check("%s: short enough" % v, sum(map(len, lines)) <= 900)
    for w in re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", " ".join(lines)):
        check("%s names %s, which exists" % (v, w), w in words)

# ---- who is told
saved, news.NEWS = news.NEWS, {"0.41": ["c_line"], "0.40": [], "0.39": ["b_line"], "0.38": ["a_line"]}
permissions.add_app({"id": "old", "name": "Old app"})
r = news.first_call("old", "v0.39-dev")
check("an app allowed before this was kept: told", r and "a_line" in r and "b_line" in r and "0.39" in r)
check("the newest first", r and r.index("b_line") < r.index("a_line"))
check("its other conversations too, in the first days", "b_line" in (news.first_call("old", "v0.39-dev") or ""))
check("a new app: nothing", news.first_call("new", "v0.39-dev") is None and news.first_call("new", "v0.39-dev") is None)
permissions.add_app({"id": "new", "name": "New app"})
check("nor once the user allowed it", news.first_call("new", "v0.39-dev") is None)
check("an update with nothing for agents: nothing", news.first_call("new", "v0.40") is None)
r = news.first_call("new", "v0.41-dev")
check("the next update: only what is new since", r and "c_line" in r and "b_line" not in r)
r = news.first_call("old", "v0.41-dev")
check("two updates in a few days: both", r and "c_line" in r and "b_line" in r)
d = news._load()
d["old"]["until"] = time.time() - 1
news._save(d)
check("after some days: nothing", news.first_call("old", "v0.41-dev") is None)
check("back to an older version: nothing", news.first_call("old", "v0.39-dev") is None)
check("a development copy tells and remembers nothing", news.first_call("dev", None) is None and "dev" not in news._load())
with open(news._path(), "w") as f:
    f.write("[broken")
check("a broken file is no problem", news.first_call("x", "v0.41-dev") is None)
news.NEWS = {"0.%d" % i: ["word " * 60] for i in range(38, 60)}
check("many versions behind: still short", len(news.text((0, 37), (0, 59))) < 2000)
news.NEWS = saved

# ---- in the answer of a real call
server.APP_BUILD = "v0.39-dev"
permissions.add_app({"id": "back", "name": "An app"})


def call(app, session, tool):
    server._CALL.who = {"id": app, "name": app, "session": session}
    return server.agent_call(tool, {})


ok, r = call("back", "s1", "list_materials")
check("the first answer has it", ok and "get_guide" in r.get("whats_new", "") and "new_agent" in r)
ok, r = call("back", "s1", "list_materials")
check("the second doesn't", ok and "whats_new" not in r)
ok, r = call("back", "s2", "get_guide")
check("an agent that starts with the guide hears it too", ok and "whats_new" in r and "new_agent" not in r)
ok, r = call("back", "s3", "no_such_tool")
check("also when its first call fails", not ok and "was updated" in r)
ok, r = call("fresh", "s4", "list_materials")
check("a new agent is only told to read the guide", ok and "new_agent" in r and "whats_new" not in r)

print("%d failed" % len(fails))
sys.exit(bool(fails))
