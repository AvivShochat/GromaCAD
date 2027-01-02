"""Built models kept on disk, so opening a document doesn't rebuild what was already built (documents/_built/).

An entry is the finished answer to one full-detail /api/regen, gzipped, under a hash of everything that decides it:
the feature list, the rollback position, the imported files, the FreeCAD version and the code that builds shapes: the
engine modules regen.py can reach (model_code), and the plugins when the list has a plugin's feature. An update that
only changes the window, simulations or anything else keeps every entry. Change any of those and the hash is another one,
so an entry is never out of date, only unused; the ones used longest ago go first when the folder reaches its limit.
Deleting the folder is always safe.

When the building code did change, look() still finds the model the previous version built of the same features. The
window shows it, faded, until the new one is ready. It is never an answer to /api/regen.

A Derived feature reads another Part Design from its saved document: the features of that one, and of those it derives from,
are in the hash too (sources), so the entry holds until one of them changes.

Not kept: a result with errors (the next try may work) and a dialog's preview. GROMA_SAVED_MODELS=0 turns it off."""
import ast
import gzip
import hashlib
import json
import os
import queue
import threading
import time

import incontext

LIMIT_MB = 300
MAX_AGE_DAYS = 60
ENABLED = os.environ.get("GROMA_SAVED_MODELS", "1") != "0"

DIR = None
_CODE = _PLUGIN_CODE = ""
_PLUGIN_FEATURE = lambda ftype: False
_SOURCE = lambda doc, tab: None       # regen.load_studio_features
NOT_MODELS = {"logs", "hostos", "progress", "builder"}     # regen.py uses these, but no shape depends on them
_QUEUE = queue.Queue(maxsize=64)
_LOG = lambda msg: None


def model_code(engine_dir, start="regen"):
    """The engine modules that build models: regen.py and everything it imports, directly or not."""
    have = {f[:-3] for f in os.listdir(engine_dir) if f.endswith(".py")}
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m in seen or m not in have or m in NOT_MODELS:
            continue
        seen.add(m)
        with open(os.path.join(engine_dir, m + ".py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                todo += [a.name.split(".")[0] for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module:
                todo.append(n.module.split(".")[0])
    return sorted(seen)


class Key(str):
    """An entry name; look: the name under which any version's model of the same features is found; derived: it also stands
    for Part Designs read from saved documents."""
    look = None
    derived = False


def setup(doc_dir, version, engine_dir, plugin_dirs=(), plugin_feature=None, log=None, source=None):
    """plugin_dirs: the loaded plugins' folders. plugin_feature(type): is this feature type built by a plugin?
    source(doc, tab): the features of a saved Part Design, or None."""
    global DIR, _CODE, _PLUGIN_CODE, _PLUGIN_FEATURE, _LOG, _SOURCE
    if log:
        _LOG = log
    _PLUGIN_FEATURE = plugin_feature or _PLUGIN_FEATURE
    _SOURCE = source or _SOURCE
    h = hashlib.sha1(("2|" + version).encode())
    for m in model_code(engine_dir):
        with open(os.path.join(engine_dir, m + ".py"), "rb") as fh:
            h.update(m.encode() + fh.read())
    hp = hashlib.sha1()
    for d in plugin_dirs:
        for base, sub, files in os.walk(d):
            sub[:] = sorted(s for s in sub if s != "__pycache__")
            for f in sorted(files):
                if f.endswith(".py"):
                    hp.update(f.encode())
                    with open(os.path.join(base, f), "rb") as fh:
                        hp.update(fh.read())
    sizes = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "data", "hole_sizes.json")   # the Hole feature builds from this table
    if os.path.exists(sizes):
        with open(sizes, "rb") as fh:
            h.update(fh.read())
    _CODE, _PLUGIN_CODE = h.hexdigest(), hp.hexdigest()
    DIR = os.path.join(doc_dir, "_built")
    threading.Thread(target=_writer, name="saved-models", daemon=True).start()


def sources(features):
    """{"document/tab": features} of every Part Design these features derive parts from, directly or through another one;
    None when one of them can't be read."""
    out, todo = {}, [features]
    while todo:
        for f in incontext.all_features(todo.pop()):
            if f.get("type") != "derived":
                continue
            name = "%s/%s" % (f.get("doc"), f.get("tab"))
            if name in out:
                continue
            try:
                src = _SOURCE(f.get("doc"), f.get("tab"))
            except Exception:
                src = None
            if src is None:
                return None
            out[name] = src
            todo.append(src)
    return out


def still(k, features, rollback, files_dir=None):
    """k when a result built since k was made may be kept under it: not when a Part Design it derives from was saved
    differently meanwhile, because nobody knows which of the two the build read."""
    return k if not k or not k.derived or k == key(features, rollback, files_dir) else None


def key(features, rollback, files_dir=None):
    """The entry name for a rebuild, or None when its result can't be kept."""
    if not ENABLED or DIR is None or not features:
        return None
    files = []
    src = sources(features)
    if src is None:
        return None
    every = list(incontext.all_features(features)) + [f for fs in src.values() for f in incontext.all_features(fs)]
    for f in every:
        t = f.get("type")
        if t in ("import", "photo") and f.get("file") and files_dir:
            try:
                s = os.stat(os.path.join(files_dir, os.path.basename(f["file"])))
                files.append([f["file"], s.st_size, s.st_mtime_ns])
            except OSError:
                return None
    n = len(features) if rollback is None else int(rollback)
    text = json.dumps([n, files, features] + ([src] if src else []), sort_keys=True, default=str)
    code = _CODE + (_PLUGIN_CODE if any(_PLUGIN_FEATURE(f.get("type")) for f in every) else "")
    k = Key(hashlib.sha1((code + text).encode()).hexdigest())
    k.look = hashlib.sha1(text.encode()).hexdigest()
    k.derived = bool(src)
    return k


def _path(k):
    return os.path.join(DIR, k[:2], k + ".json.gz")


def load(k):
    """The gzipped JSON answer, or None."""
    if not k:
        return None
    p = _path(k)
    try:
        with open(p, "rb") as fh:
            data = fh.read()
        os.utime(p)      # used now: the last to go
        return data
    except OSError:
        return None


def _look_path(lk):
    return os.path.join(DIR, "looks", lk[:2], lk)


def look(k):
    """The model an earlier version built of the same features (gzipped JSON), or None."""
    if not k or not getattr(k, "look", None):
        return None
    try:
        with open(_look_path(k.look)) as fh:
            old = fh.read().strip()
    except OSError:
        return None
    return load(old) if len(old) == 40 and old.isalnum() else None


def _note_look(k):
    """remember which entry shows these features (a small file with its name)"""
    if getattr(k, "look", None):
        p = _look_path(k.look)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = "%s.%d.tmp" % (p, os.getpid())
        with open(tmp, "w") as fh:
            fh.write(k)
        os.replace(tmp, p)


def store(k, res):
    """Keep a finished result; it is written by a background thread, so the window never waits for the disk."""
    if not k or res.get("errors"):
        return
    try:
        _QUEUE.put_nowait((k, dict(res, saved=True)))
    except queue.Full:
        pass


def store_bytes(k, data):
    """Keep an answer that is already gzipped (from a build worker), or a function that makes it."""
    if not k:
        return
    try:
        _QUEUE.put_nowait((k, data))
    except queue.Full:
        pass


def _writer():
    since_prune = 10 ** 9      # tidy up once at the start
    while True:
        if since_prune > LIMIT_MB * 1e6 / 10:
            since_prune = 0
            try:
                prune()
            except Exception as e:
                _LOG("saved models: could not tidy up (%s)" % e)
        k, res = _QUEUE.get()
        p = _path(k)
        tmp = "%s.%d.tmp" % (p, os.getpid())
        try:
            if not os.path.exists(p):
                data = res() if callable(res) else res if isinstance(res, bytes) else gzip.compress(json.dumps(res, separators=(",", ":")).encode(), 1)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, p)       # an entry is there completely or not at all
                _note_look(k)
                since_prune += len(data)
        except Exception as e:           # a full disk, a read-only folder: the model is simply rebuilt next time
            _LOG("saved models: not kept (%s)" % e)
            try:
                os.remove(tmp)
            except OSError:
                pass
        finally:
            _QUEUE.task_done()


def prune(limit_mb=None):
    """Drop entries not used for MAX_AGE_DAYS, then the ones used longest ago until the folder fits the limit."""
    limit = (LIMIT_MB if limit_mb is None else limit_mb) * 1e6
    items, now = [], time.time()
    looks = os.path.join(DIR, "looks")
    for base, _, files in os.walk(DIR):
        if base.startswith(looks):
            continue
        for f in files:
            p = os.path.join(base, f)
            if not f.endswith((".json.gz", ".tmp")):
                continue
            try:
                s = os.stat(p)
                items.append((s.st_mtime, s.st_size, p))
            except OSError:
                pass
    total = sum(i[1] for i in items)
    for mt, size, p in sorted(items):
        stale_tmp = p.endswith(".tmp") and now - mt > 3600
        if total > limit or now - mt > MAX_AGE_DAYS * 86400 or stale_tmp:
            try:
                os.remove(p)
                total -= size
            except OSError:
                pass
    for base, _, files in os.walk(looks):         # and the pointers to entries that are gone
        for f in files:
            p = os.path.join(base, f)
            try:
                with open(p) as fh:
                    if not os.path.exists(_path(fh.read().strip() or "-")):
                        os.remove(p)
            except OSError:
                pass
    return total
