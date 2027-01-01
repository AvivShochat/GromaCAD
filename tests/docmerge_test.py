"""Changes of the user and of an AI agent to one document, made at the same time (engine/docmerge.py). No FreeCAD.
    python tests/docmerge_test.py"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
from docmerge import History, changed_tab, merge  # noqa: E402

fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  got %r" % (got,)))


def doc(**tabs):
    return {"name": "D", "activeTab": "A", "tabs": [{"id": k, "name": k, "type": "partStudio", "features": [{"id": f, "depth": 1} for f in v]} for k, v in tabs.items()]}


def feats(d, t):
    return [f["id"] for f in next(x for x in d["tabs"] if x["id"] == t)["features"]]


def both(base, fa, fb):
    a, b = copy.deepcopy(base), copy.deepcopy(base)
    fa(a), fb(b)
    return merge(base, a, b)


base = doc(A=["f1", "f2"], B=["g1"])
F = lambda d, t, i: d["tabs"][t]["features"][i]      # noqa: E731
add = lambda t, f: lambda d: d["tabs"][t]["features"].append({"id": f, "depth": 1})      # noqa: E731

m = both(base, add(0, "mine"), add(1, "theirs"))
check("different tabs: both kept", (feats(m, "A"), feats(m, "B")), (["f1", "f2", "mine"], ["g1", "theirs"]))
m = both(base, add(0, "mine"), add(0, "theirs"))
check("both add to one Part Design", sorted(feats(m, "A")[2:]), ["mine", "theirs"])
check("  and the old ones stay in front", feats(m, "A")[:2], ["f1", "f2"])
m = both(base, lambda d: F(d, 0, 0).update(depth=5), lambda d: F(d, 0, 0).update(name="Plate"))
check("one feature, two fields", F(m, 0, 0), {"id": "f1", "depth": 5, "name": "Plate"})
m = both(base, lambda d: F(d, 0, 0).update(depth=5), lambda d: F(d, 0, 0).update(depth=9))
check("the same field: the first one wins", F(m, 0, 0)["depth"], 5)
m = both(base, lambda d: d["tabs"][0]["features"].pop(0), add(0, "new"))
check("deleted by one, added by the other", feats(m, "A"), ["f2", "new"])
m = both(base, lambda d: F(d, 0, 0).update(depth=5), lambda d: d["tabs"][0]["features"].pop(0))
check("changed by one, deleted by the other: gone", feats(m, "A"), ["f2"])
m = both(base, lambda d: d["tabs"][0]["features"].reverse(), add(0, "new"))
check("order changed by one, added by the other", feats(m, "A"), ["f2", "new", "f1"])
m = both(base, lambda d: d["tabs"].pop(1), lambda d: d["tabs"].append({"id": "C", "features": []}))
check("tab deleted, tab added", [t["id"] for t in m["tabs"]], ["A", "C"])
sk = {"tabs": [{"id": "A", "features": [{"id": "s", "sketch": {"points": {"p": [0, 0]}, "cons": [{"id": "k", "value": 1}]}}]}]}
m = both(sk, lambda d: F(d, 0, 0)["sketch"]["points"].update(q=[1, 1]), lambda d: F(d, 0, 0)["sketch"]["cons"][0].update(value=7))
check("a sketch comes from one side", F(m, 0, 0)["sketch"], {"points": {"p": [0, 0], "q": [1, 1]}, "cons": [{"id": "k", "value": 1}]})
m = both(base, lambda d: d.pop("activeTab"), lambda d: d.update(comments=[{"id": "c"}]))
check("keys removed and added", ("activeTab" in m, m["comments"]), (False, [{"id": "c"}]))
check("nothing changed", merge(base, copy.deepcopy(base), copy.deepcopy(base)), base)
b2 = copy.deepcopy(base)
add(1, "x")(b2)
check("which tab changed", changed_tab(base, b2)["id"], "B")
check("none", changed_tab(base, base), None)

h = History(versions=3)
for i in range(6):
    h.put("D", i, {"v": i})
check("history keeps the last ones", [h.get("D", i) for i in (2, 3, 5)], [None, {"v": 3}, {"v": 5}])
h.rename("D", "E")
check("and follows a new name", (h.get("D", 5), h.get("E", 5)), (None, {"v": 5}))

# who an agent is: its session, also for a call whose program can't be told (engine/caller.py)
import agentdesk      # noqa: E402
app = {"id": "app:claude", "name": "Claude", "app_pid": 7}
check("a session is one agent", agentdesk.get(app, "s1") is agentdesk.get({"id": None}, "s1"))
check("two sessions of one app are two", agentdesk.get(app, "s1") is agentdesk.get(app, "s2"), False)
print("\n%d failed" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
