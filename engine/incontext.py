"""Parts that are fitted to their neighbours in an assembly ("edit in place").

A feature can refer to a face, edge or vertex of another part of an assembly. Such a reference looks like any other one
({kind, part, c, n}, in the coordinates of the Part Design being edited), only its part is "<fit id>^<instance>" (or
"<fit id>^<instance>/<part>" for an instance that holds a whole Part Design). The fit is kept with the Part Design:

    tab["fits"] = [{id, asm, inst, poses: {instance: [12 numbers]}, parts: {instance: {studio, part, name}}}]

asm and inst say in which assembly, and as which instance of it, the part was edited. poses says where every other part was
then, seen from the edited part (rows of a 3x4 matrix). They stay as they are when the assembly moves, so moving a mechanism
never changes the shape of a part; only "Update positions" takes the new ones. The shape of a neighbour is not copied: it is
built from its own Part Design each time, so a change to it is followed.

The engine keeps no documents, so whoever sends features to it puts the neighbours in first (expand; the window does the
same in ui/js/fits.js): a feature gets __around {part id: {h, part, m}}, and the first feature that needs a neighbour's
Part Design gets its features in __src {h: [...]}, h being a hash of them. What a feature is built from is then all in it,
and the caches of regen.py and savedmodels.py work as for any other. Needs no FreeCAD; twin of ui/js/fits.js."""
import hashlib
import json
import threading

SEP = "^"
DEPTH = 5            # how many Part Designs may be fitted to one another in a row
_now = threading.local()


def is_around(pid):
    return isinstance(pid, str) and SEP in pid


def split(pid):
    """(fit id, instance or instance/part)"""
    a, _, b = pid.partition(SEP)
    return a, b


def use_doc(doc):
    """the document whose Part Designs this thread works on: expand looks the fits up in it"""
    _now.doc = doc


def refs(x):
    """every reference to a neighbour in a feature, as the dicts themselves (a sketch's curves are not looked at)"""
    if isinstance(x, dict):
        if is_around(x.get("part")):
            yield x
        for k, v in x.items():
            if k not in ("sketch", "entities") and isinstance(v, (dict, list)):
                yield from refs(v)
    elif isinstance(x, list):
        for v in x:
            if isinstance(v, (dict, list)):
                yield from refs(v)


def used_edges(f):
    """the curves of a sketch that were projected from a neighbour's edges"""
    return [c for c in (f.get("sketch") or {}).get("curves", []) if is_around((c.get("src") or {}).get("part"))] if f.get("type") == "sketch" else []


def used_ids(f):
    """the neighbours a feature refers to, in any way"""
    return {r["part"] for r in refs(f)} | {c["src"]["part"] for c in used_edges(f)}


def find_fit(doc, fid):
    for t in (doc or {}).get("tabs", []):
        for x in t.get("fits") or []:
            if x.get("id") == fid:
                return x
    return None


def _plain_studio(doc, sid):
    base = str(sid).split("@")[0]
    return next((t for t in doc.get("tabs", []) if t.get("id") == base and t.get("features") is not None), None)


STUDIO = _plain_studio        # agent.py puts studio_by_id here, which also knows Library items and configurations


def source(doc, pid):
    """{studio, part, name, m} of a neighbour: what its instance shows now, where it was when the part was fitted"""
    fid, key = split(pid)
    fit = find_fit(doc, fid)
    m = ((fit or {}).get("poses") or {}).get(key)
    if m is None:
        return None
    kept = (fit.get("parts") or {}).get(key) or {}
    asm = next((t for t in doc["tabs"] if t.get("id") == fit.get("asm")), None) or {}
    iid, _, sub = key.partition("/")
    i = next((x for x in asm.get("instances") or [] if x.get("id") == iid), None)
    if i is not None:
        kept = {"studio": i.get("studio"), "part": sub or i.get("part"), "name": i.get("name")}
    return dict(kept, m=m) if kept.get("studio") else None


def reads_documents(f):
    """does this feature (or a part it is fitted to) read another document, so no result of it can be kept?"""
    return f.get("type") == "derived" or any(a.get("live") for a in (f.get("__around") or {}).values())


def all_features(features):
    """the features and those of every Part Design they are fitted to"""
    for f in features or []:
        if not isinstance(f, dict):
            continue
        yield f
        for src in (f.get("__src") or {}).values():
            yield from all_features(src)


def expand(features, entities=None, doc=None, depth=0):
    """The features as the engine wants them. entities(features): turns stored sketches into plain curves."""
    doc = doc if doc is not None else getattr(_now, "doc", None)
    out, sent = [], {}
    for f in features:
        ids = {r["part"] for r in refs(f)} if isinstance(f, dict) and "__around" not in f else ()
        if not ids:
            out.append(f)
            continue
        around, src = {}, {}
        for pid in sorted(ids):
            s = source(doc, pid) if doc else None
            st = STUDIO(doc, s["studio"]) if s else None
            if st is None or depth >= DEPTH:
                around[pid] = {"lost": (s or {}).get("name") or "A part"}
                continue
            sid = s["studio"]
            if sid not in sent:
                rb = st.get("rollback")
                feats = st.get("features", []) if rb is None else st.get("features", [])[:int(rb)]
                feats = expand(entities(feats) if entities else feats, entities, doc, depth + 1)
                h = hashlib.sha1(json.dumps(feats, sort_keys=True, default=str).encode()).hexdigest()
                sent[sid] = (h, any(reads_documents(x) for x in feats))
                src[h] = feats
            h, live = sent[sid]
            around[pid] = dict({"h": h, "part": s["part"], "m": s["m"]}, **({"live": True} if live else {}))
        out.append(dict(f, __around=around, **({"__src": src} if src else {})))
    return out


def depends_on(doc, sid, target, seen=None):
    """is the Part Design sid fitted to target, directly or through others? (then target can't be fitted to sid)"""
    seen = set() if seen is None else seen
    base = str(sid).split("@")[0]
    if base == str(target).split("@")[0]:
        return True
    if base in seen:
        return False
    seen.add(base)
    st = STUDIO(doc, base)
    for f in (st or {}).get("features", []):
        for pid in used_ids(f):
            s = source(doc, pid)
            if s and depends_on(doc, s["studio"], target, seen):
                return True
    return False


# ---- 3x4 matrices as 12 numbers, row by row
def rows(M):
    """a 4x4 matrix (list of rows) rounded the way it is stored"""
    return [round(float(M[i][j]), 6 if j == 3 else 9) + 0.0 for i in range(3) for j in range(4)]


def point(m, p):
    return [m[4 * i] * p[0] + m[4 * i + 1] * p[1] + m[4 * i + 2] * p[2] + m[4 * i + 3] for i in range(3)]


def turn(m, d):
    return [m[4 * i] * d[0] + m[4 * i + 1] * d[1] + m[4 * i + 2] * d[2] for i in range(3)]


def inverse(m):
    r = [m[0], m[4], m[8], 0, m[1], m[5], m[9], 0, m[2], m[6], m[10], 0]
    t = turn(r, [m[3], m[7], m[11]])
    r[3], r[7], r[11] = -t[0], -t[1], -t[2]
    return r


def times(a, b):
    out = [0.0] * 12
    for i in range(3):
        for j in range(4):
            out[4 * i + j] = sum(a[4 * i + k] * b[4 * k + j] for k in range(3)) + (a[4 * i + 3] if j == 3 else 0.0)
    return out


def moved(a, b):
    """do two poses differ by more than rounding?"""
    return any(abs(x - y) > (1e-4 if i % 4 == 3 else 1e-6) for i, (x, y) in enumerate(zip(a, b)))


_POINTS, _DIRS = ("c", "center", "axisPt", "a", "b", "m"), ("n", "axis")


def moved_record(r, m):
    """a face or edge record of a rebuilt part, put where the part sits"""
    out = dict(r)
    for k in _POINTS:
        if isinstance(r.get(k), list) and len(r[k]) == 3:
            out[k] = [round(x, 4) for x in point(m, r[k])]
    for k in _DIRS:
        if isinstance(r.get(k), list) and len(r[k]) == 3:
            out[k] = [round(x, 6) for x in turn(m, r[k])]
    if isinstance(r.get("p"), list):
        p = r["p"]
        out["p"] = [round(x, 4) for i in range(0, len(p), 3) for x in point(m, p[i:i + 3])]
    return out


def retarget(f, pid, m):
    """move a feature's references to one neighbour by m (it sits somewhere else now)"""
    for r in refs(f):
        if r["part"] != pid:
            continue
        for k in ("c", "p"):
            if isinstance(r.get(k), list):
                r[k] = [round(x, 4) for x in point(m, r[k])]
        if isinstance(r.get("n"), list):
            r["n"] = [round(x, 6) for x in turn(m, r["n"])]


# ---- keeping the references on their face or edge when the neighbour changes (twin of ui/js/fits.js)
def _dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _unit(a):
    n = _dot(a, a) ** 0.5 or 1.0
    return [x / n for x in a]


def _reach(part):
    b = part.get("bbox") or [0, 0, 0, 0, 0, 0]
    return max(5.0, _dist(b[:3], b[3:]))


def edge_sign(e):
    """what an edge is recognised by, in its part's own coordinates"""
    t = e.get("kind") or "curve"
    if t == "circle":
        return {"t": "arc" if e.get("arc") else t, "c": e["center"], "r": e["r"], "d": e["axis"]}
    if t == "line" and e.get("a") and e.get("b"):
        return {"t": t, "c": e["c"], "d": _unit([y - x for x, y in zip(e["a"], e["b"])])}
    return {"t": "curve", "c": e["c"]}


def find_edge(part, s):
    """the edge a signature means now: the nearest one of its kind that runs the same way"""
    best, bd = None, _reach(part)
    for e in part.get("edges") or []:
        q = edge_sign(e)
        if q["t"] != s["t"] or (s.get("d") and abs(_dot(q["d"], s["d"])) < 0.99):
            continue
        d = _dist(q["c"], s["c"]) + abs((q.get("r") or 0) - (s.get("r") or 0))
        if d <= bd:
            best, bd = e, d
    return best


def follow_ref(r, part, m):
    """Put a feature's reference back on the face, edge or corner it means. part: the neighbour as it is built now; m: where
    it sits. True when the reference changed."""
    k, inv = r.get("kind"), inverse(m)
    key = "p" if k == "vertex" else "c"
    if not isinstance(r.get(key), list):
        return False
    at, best, bd = point(inv, r[key]), None, _reach(part)
    if k == "face":
        n = turn(inv, r["n"]) if r.get("n") else None
        for f in part.get("faces") or []:
            if (n and _dot(f["n"], n) < 0.98) or (r.get("planar") is not None and bool(r["planar"]) != bool(f.get("planar"))):
                continue
            d = _dist(f["c"], at)
            if d < bd:
                best, bd = f["c"], d
    elif k == "vertex":
        for e in part.get("edges") or []:
            for q in (e["p"][:3], e["p"][-3:]):
                if _dist(q, at) < bd:
                    best, bd = q, _dist(q, at)
    else:
        for e in part.get("edges") or []:
            if _dist(e["c"], at) < bd:
                best, bd = e["c"], _dist(e["c"], at)
    if best is None or bd < 2e-3:
        return False
    r[key] = [round(x, 4) for x in point(m, best)]
    return True


def flat_edge(e, m, frame):
    """an edge of a neighbour at m, projected into a sketch: {line: [a, b]} | {circle: [c, r]} | {arc: [a, b, mid, c]} |
    {pts: [...]}, or None for a circle that is not parallel to the sketch"""
    o, x, y, n = frame["o"], frame["x"], frame["y"], frame["n"]

    def to2(p):
        q = [a - b for a, b in zip(point(m, p), o)]
        return [_dot(q, x), _dot(q, y)]
    t = edge_sign(e)["t"]
    if t == "line":
        return {"line": [to2(e["a"]), to2(e["b"])]}
    if t in ("circle", "arc"):
        if abs(_dot(_unit(turn(m, e["axis"])), n)) < 0.999:
            return None
        return {"circle": [to2(e["center"]), e["r"]]} if t == "circle" else {"arc": [to2(e["a"]), to2(e["b"]), to2(e["m"]), to2(e["center"])]}
    return {"pts": [to2(e["p"][i:i + 3]) for i in range(0, len(e["p"]), 3)]}


def follow_curve(sk, c, part, m, frame):
    """Put a curve that was projected from a neighbour's edge where that edge is now. Returns the ids of what moved."""
    e = find_edge(part, c["src"]["s"])
    g = flat_edge(e, m, frame) if e else None
    if not g:
        return set()
    c["src"]["s"] = edge_sign(e)
    P, out = sk["points"], set()

    def put(pid, q):
        p = P.get(pid)
        if p is not None and pid != "O" and _dist([p["x"], p["y"]], q) > 1e-4:
            p["x"], p["y"] = q
            out.add(pid)

    def put2(i, j, a, b):
        p, q = [[P[k]["x"], P[k]["y"]] for k in (i, j)]
        if _dist(p, a) + _dist(q, b) > _dist(p, b) + _dist(q, a) + 1e-9:
            a, b = b, a
        put(i, a)
        put(j, b)
    if c["type"] == "line" and "line" in g:
        put2(c["p1"], c["p2"], *g["line"])
    elif c["type"] == "line" and "pts" in g and c["src"].get("i") is not None and c["src"].get("of") == len(g["pts"]):
        put(c["p1"], g["pts"][c["src"]["i"]])
        put(c["p2"], g["pts"][c["src"]["i"] + 1])
    elif c["type"] == "circle" and "circle" in g:
        put(c["c"], g["circle"][0])
        if abs(c["r"] - g["circle"][1]) > 1e-4:
            c["r"] = g["circle"][1]
            out.add(c["id"])
    elif c["type"] == "arc" and "arc" in g:
        put(c["c"], g["arc"][3])
        put2(c["s"], c["e"], g["arc"][0], g["arc"][1])
    return out


def project(sk, pid, e, m, frame, uid):
    """Add a neighbour's edge to a sketch as fixed curves that follow it. False when it can't be projected."""
    g = flat_edge(e, m, frame)
    if not g:
        return False

    def pt(q):
        for k, p in sk["points"].items():
            if abs(p["x"] - q[0]) + abs(p["y"] - q[1]) < 1e-6:
                return k
        k = uid("p")
        sk["points"][k] = {"x": q[0], "y": q[1], "fixed": True}
        return k
    src = {"part": pid, "s": edge_sign(e)}
    add = lambda **kw: sk["curves"].append(dict({"id": uid("c")}, used=True, **kw))
    if "line" in g:
        a, b = [pt(q) for q in g["line"]]
        if a == b:
            return False
        add(type="line", p1=a, p2=b, src=src)
    elif "circle" in g:
        add(type="circle", c=pt(g["circle"][0]), r=g["circle"][1], fixedR=True, src=src)
    elif "arc" in g:
        a, b, mid, c = g["arc"]
        ccw = (b[0] - a[0]) * (mid[1] - a[1]) - (b[1] - a[1]) * (mid[0] - a[0]) < 0        # mid right of a->b: counter-clockwise
        a, b = pt(a), pt(b)
        add(type="arc", c=pt(c), s=a if ccw else b, e=b if ccw else a, src=src)
    else:
        ids = [pt(q) for q in g["pts"]]
        for i, (a, b) in enumerate(zip(ids, ids[1:])):
            if a != b:
                add(type="line", p1=a, p2=b, src=dict(src, i=i, of=len(ids)))
    return True


def renamed(st, new_id):
    """a copied Part Design with fit ids of its own, so that each copy keeps its own positions"""
    text, ids = json.dumps(st), [new_id() for _ in st.get("fits") or []]
    for fit, k in zip(st.get("fits") or [], ids):
        text = text.replace('"%s%s' % (fit["id"], SEP), '"%s%s' % (k, SEP))
    out = json.loads(text)
    for fit, k in zip(out.get("fits") or [], ids):
        fit["id"] = k
    return out
