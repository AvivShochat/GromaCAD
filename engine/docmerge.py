"""Two changes to one document made at the same time, put together: the user edits one tab while an AI agent builds in
another, or both work in the same one. Both started from the same saved version (base), so what only one of them changed is
taken from that one. Where both changed the same value, `a` wins.

Lists of things with an id (tabs, features, instances, mates) are joined thing by thing. A sketch is one value: points and
constraints from two versions of it would not fit together. No FreeCAD: tests/docmerge_test.py."""
import json

WHOLE = {"sketch", "entities"}      # taken from one side as they are
NONE = object()


def merge(base, a, b, key=None):
    if a == b or b == base:
        return a
    if a == base:
        return b
    if key not in WHOLE:
        if isinstance(a, dict) and isinstance(b, dict):
            base = base if isinstance(base, dict) else {}
            out = {}
            for k in list(a) + [k for k in b if k not in a]:
                v = merge(base.get(k, NONE), a.get(k, NONE), b.get(k, NONE), k)
                if v is not NONE:
                    out[k] = v
            return out
        if _things(a) and _things(b) and (base is NONE or _things(base)):
            return _lists([] if base is NONE else base, a, b)
    return a


def _things(v):
    if not isinstance(v, list) or not all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in v):
        return False
    return len({x["id"] for x in v}) == len(v)


def _lists(base, a, b):
    was, ia, ib = ({x["id"]: x for x in v} for v in (base, a, b))
    gone = {i for i in was if i not in ia or i not in ib}            # deleted by either
    keep = lambda v: [x["id"] for x in v if x["id"] not in gone]      # noqa: E731
    both = [i for i in keep(a) if i in ib]
    # the order comes from the one that changed it, then what the other one added goes behind what it stood behind
    first, other = (a, b) if both != [i for i in keep(base) if i in ia and i in ib] else (b, a)
    order, prev = keep(first), None
    for i in keep(other):
        if i not in order:
            order.insert(order.index(prev) + 1 if prev in order else 0, i)
        prev = i
    return [merge(was.get(i, NONE), ia.get(i, NONE), ib.get(i, NONE)) if i in ia and i in ib else ia.get(i) or ib[i] for i in order]


def changed_tab(before, after):
    """the tab that differs between two versions of a document (the last one that does), or None"""
    was = {t.get("id"): t for t in before.get("tabs") or []}
    return next((t for t in reversed(after.get("tabs") or []) if was.get(t.get("id")) != t), None)


class History:
    """The last versions of each document as text, to know what two writers both started from."""
    def __init__(self, versions=40, size=12_000_000):
        self.versions, self.size, self.docs = versions, size, {}

    def put(self, name, rev, doc):
        h = self.docs.setdefault(name, {})
        h[rev] = doc if isinstance(doc, str) else json.dumps(doc)
        while len(h) > self.versions or (len(h) > 2 and sum(map(len, h.values())) > self.size):
            del h[min(h)]

    def get(self, name, rev):
        t = self.docs.get(name, {}).get(rev)
        return json.loads(t) if t is not None else None

    def rename(self, old, new):
        self.docs.pop(new, None)
        if old in self.docs:
            self.docs[new] = self.docs.pop(old)
