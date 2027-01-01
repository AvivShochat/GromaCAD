"""Comments pinned to what the user selected, for an AI agent to work through later.

They are in the document itself (doc["comments"]), so they are saved, undone-proof and travel in project files:
  {id, n (the number on its pin), text, time, tab, anchors: [...], view, picture, status: "open"|"look"|"done",
   asks?, ink?, clean?, by: "user"|"agent", sig, replies: [{id, by, text, time, sig}], changed, edited}
status: open = for the agent to do; look = the agent did it, or asks something (asks), and the user has to look; done = the user said so.
ink: what the user drew on the picture (ui/js/inkpad.js), picture: with it, clean: the picture without it.
An anchor names what was selected: {kind, label, ...} with, for a face, edge or corner, its signature `at` (see
ui/js/commentmath.js, which keeps it on its place as the model changes; `gone` once it was removed). Kind "area", brushed or drawn on a part: see ui/js/paintmath.js.

Who wrote it: text the user of this computer typed is signed with a key only this computer has. Everything else may come from
whoever sent the file, and agents are told so.

Writing: an agent's edit of the model and a comment the user writes meanwhile must not undo each other, so comments are only
changed through edit() (and by the window's own saves); Host.save_document keeps the ones on disk."""
import hashlib
import hmac
import os
import re
import secrets
import time

import hostos
import connectors

PICTURE = re.compile(r"^[0-9a-f]{10}_comment\.jpg$")
_KEY = [None]


# ---------------------------------------------------------------- who wrote it
def _key():
    if _KEY[0] is None:
        p = os.path.join(hostos.config_dir(), "comments-key")
        try:
            with open(p, encoding="ascii") as fh:
                _KEY[0] = fh.read().strip()
        except OSError:
            pass
        if not _KEY[0]:
            _KEY[0] = secrets.token_hex(32)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(_KEY[0])
    return _KEY[0].encode()


def sign(cid, text):
    return hmac.new(_key(), ("%s\n%s" % (cid, text)).encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def written_here(entry):
    """did the user type this (a comment or a reply) on this computer?"""
    return hmac.compare_digest(str(entry.get("sig") or ""), sign(entry.get("id"), entry.get("text")))


# ---------------------------------------------------------------- pictures: with the imported files, named by content
def store_picture(data, files_dir):
    if not data.startswith(b"\xff\xd8") or len(data) > 4 * 1024 * 1024:
        raise ValueError("A comment's picture must be a JPEG under 4 MB")
    name = hashlib.sha1(data).hexdigest()[:10] + "_comment.jpg"
    p = os.path.join(files_dir, name)
    if not os.path.exists(p):
        os.makedirs(files_dir, exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)
    return name


def read_picture(name, files_dir):
    if not PICTURE.match(str(name or "")):
        return None
    try:
        with open(os.path.join(files_dir, name), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def pictures(doc):
    return {c[k] for c in doc.get("comments") or [] for k in ("picture", "clean") if PICTURE.match(str(c.get(k) or ""))}


# ---------------------------------------------------------------- what a pin is on now
def sig_of(kind, e):
    s = {"k": kind, "t": connectors.type_of(kind, e), "c": e["c"]}
    if kind == "face" and e.get("n"):
        s["n"] = e["n"]
    if e.get("r") is not None:
        s["r"] = e["r"]
    return s


def _far(a, b):
    return sum((x - y) ** 2 for x, y in zip(a["c"], b["c"])) ** 0.5


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def locate(part, sig, gone=False):
    """(how, record, signature) of what a signature means in this part. how: 'ok'; 'guess', the nearest of its kind (the model
    changed and no window was there to follow it); 'gone'."""
    k = sig["k"]
    if k == "vertex":
        recs = [(e, {"k": k, "t": k, "c": e["p"][i:i + 3]}) for e in part.get("edges") or [] for i in (0, len(e["p"]) - 3)]
    else:
        recs = [(e, sig_of(k, e)) for e in part.get("edges" if k == "edge" else "faces") or [] if e.get("c")]
    best, bd = None, float("inf")
    for e, s in recs:
        if s["t"] != sig["t"]:
            continue
        d, dr = _far(s, sig), abs((s.get("r") or 0) - (sig.get("r") or 0))
        if d < 2e-3 and dr < 2e-3 and (not s.get("n") or not sig.get("n") or _dot(s["n"], sig["n"]) > 0.9999):
            return "ok", e, s
        if s["t"] == "plane" and _dot(s["n"], sig["n"]) < 0.99:
            continue
        if d + dr < bd:
            best, bd = (e, s), d + dr
    return ("guess",) + best if best and not gone else ("gone", None, None)


def area_now(part, a):
    """('ok'|'guess'|'gone', facts) of a painted area. The window moves paint with the model (ui/js/paintmath.js); here only its faces are looked up"""
    hows, faces = [], []
    for f in a["faces"]:
        how, _, sig = locate(part, f["at"])
        hows.append(how)
        if sig:
            faces.append(dict({"face": [round(x, 3) for x in sig["c"]], "shape": sig["t"], "share_of_area": f["s"]},
                              **({"normal": [round(x, 3) for x in sig["n"]]} if sig["t"] == "plane" and sig.get("n") else {}),
                              **({"radius": round(sig["r"], 4)} if sig.get("r") is not None else {})))
    paths, pts = [], []
    for s in a["strokes"]:
        ps = [s["p"][i:i + 3] for i in range(0, len(s["p"]) - 2, 3)]
        pts += ps
        k = max(1, len(ps) // 30)
        few = ps[::k] + ([ps[-1]] if (len(ps) - 1) % k else [])
        long = sum(_far({"c": p}, {"c": q}) for p, q in zip(ps, ps[1:]))
        paths.append(dict({"points": [[round(x, 2) for x in p] for p in few], "length": round(long, 2)},
                          **({"closed_loop": True} if len(ps) > 4 and long > 8 * a["r"] and _far({"c": ps[0]}, {"c": ps[-1]}) < max(2.5 * a["r"], 0.1 * long) else {})))
    lo, hi = [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
    out = {"faces": faces, "strokes": paths, "center": [round((x + y) / 2, 2) for x, y in zip(lo, hi)], "from": [round(x, 2) for x in lo], "to": [round(x, 2) for x in hi]}
    if a.get("tool") == "brush":
        out.update(brush_radius=a["r"], area_mm2=a.get("area"))
    return ("gone" if not faces else "ok" if all(h == "ok" for h in hows) else "guess"), out


def on_surface(part, p):
    """index of the face nearest to a point, by its triangles' corners and middles"""
    v, idx, best, bd = part["verts"], part["idx"], None, float("inf")
    for start, count, fi in part["groups"]:
        for t in range(start, start + count):
            c = [v[i * 3:i * 3 + 3] for i in idx[t * 3:t * 3 + 3]]
            d = _off_triangle(p, *c)
            if d < bd:
                best, bd = fi, d
    return best, bd


def _off_triangle(p, a, b, c):
    sub = lambda x, y: [x[i] - y[i] for i in range(3)]      # noqa: E731
    ab, ac, ap = sub(b, a), sub(c, a), sub(p, a)
    n = [ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0]]
    nn = _dot(n, n)
    if nn > 1e-20:
        w = [ap[1] * ac[2] - ap[2] * ac[1], ap[2] * ac[0] - ap[0] * ac[2], ap[0] * ac[1] - ap[1] * ac[0]]
        u = [ab[1] * ap[2] - ab[2] * ap[1], ab[2] * ap[0] - ab[0] * ap[2], ab[0] * ap[1] - ab[1] * ap[0]]
        s, t = _dot(w, n) / nn, _dot(u, n) / nn
        if s >= 0 and t >= 0 and s + t <= 1:
            return abs(_dot(ap, n)) / nn ** 0.5

    def seg(x, y):
        d, q = sub(y, x), sub(p, x)
        k = min(1, max(0, _dot(d, q) / (_dot(d, d) or 1)))
        return sum((q[i] - d[i] * k) ** 2 for i in range(3)) ** 0.5
    return min(seg(a, b), seg(b, c), seg(c, a))


# ---------------------------------------------------------------- the list
def find(doc, sel):
    """a comment by its number or id"""
    for c in doc.get("comments") or []:
        if str(sel).lstrip("#") in (c["id"], str(c.get("n"))):
            return c
    return None


def now():
    return int(time.time() * 1000)


def new(doc, text, tab, anchors, by="agent"):
    import uuid
    t = now()
    cs = doc.setdefault("comments", [])
    c = {"id": "N" + uuid.uuid4().hex[:7], "n": max([x.get("n") or 0 for x in cs] or [0]) + 1, "text": text, "time": t, "tab": tab,
         "anchors": anchors, "status": "look" if by == "agent" else "open", "by": by, "replies": [], "changed": t, "edited": t}
    cs.append(c)
    return c
