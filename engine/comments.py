"""Comments pinned to what the user selected, for an AI agent to work through later.

They are in the document itself (doc["comments"]), so they are saved, undone-proof and travel in project files:
  {id, n (the number on its pin), text, time, tab, anchors: [...], view, picture, status: "open"|"done",
   by: "user"|"agent", sig, replies: [{id, by, text, time, sig}], changed, edited}
An anchor names what was selected: {kind, label, ...} with, for a face, edge or corner, its signature `at` (see
ui/js/commentmath.js, which keeps it on its place as the model changes; `gone` once it was removed).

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
    return {c["picture"] for c in doc.get("comments") or [] if PICTURE.match(str(c.get("picture") or ""))}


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
         "anchors": anchors, "status": "open", "by": by, "replies": [], "changed": t, "edited": t}
    cs.append(c)
    return c
