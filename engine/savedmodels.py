"""Built models kept on disk, so opening a document doesn't rebuild what was already built (documents/_built/).

An entry is the finished answer to one full-detail /api/regen, gzipped, under a hash of everything that decides it:
the feature list, the rollback position, the imported files, the FreeCAD version and the engine's and plugins' own
code. Change any of those and the hash is another one, so an entry is never out of date, only unused; the ones
used longest ago go first when the folder reaches its limit. Deleting the folder is always safe.

Not kept: a result with errors (the next try may work), a dialog's preview, and Part Designs with a Derived feature
(they read other documents). GROMA_SAVED_MODELS=0 turns it off."""
import gzip
import hashlib
import json
import os
import queue
import threading
import time

LIMIT_MB = 300
MAX_AGE_DAYS = 60
ENABLED = os.environ.get("GROMA_SAVED_MODELS", "1") != "0"

DIR = None
_CODE = ""
_QUEUE = queue.Queue(maxsize=64)
_LOG = lambda msg: None


def setup(doc_dir, version, code_dirs, log=None):
    """code_dirs: the folders whose .py files build models (the engine and the loaded plugins)."""
    global DIR, _CODE, _LOG
    if log:
        _LOG = log
    h = hashlib.sha1(("1|" + version).encode())
    for d in code_dirs:
        for base, sub, files in os.walk(d):
            sub[:] = sorted(s for s in sub if s != "__pycache__")
            for f in sorted(files):
                if f.endswith(".py"):
                    h.update(f.encode())
                    with open(os.path.join(base, f), "rb") as fh:
                        h.update(fh.read())
    sizes = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "data", "hole_sizes.json")   # the Hole feature builds from this table
    if os.path.exists(sizes):
        with open(sizes, "rb") as fh:
            h.update(fh.read())
    _CODE = h.hexdigest()
    DIR = os.path.join(doc_dir, "_built")
    threading.Thread(target=_writer, name="saved-models", daemon=True).start()


def key(features, rollback, files_dir=None):
    """The entry name for a rebuild, or None when its result can't be kept."""
    if not ENABLED or DIR is None or not features:
        return None
    files = []
    for f in features:
        t = f.get("type")
        if t == "derived":
            return None
        if t == "import" and f.get("file") and files_dir:
            try:
                s = os.stat(os.path.join(files_dir, os.path.basename(f["file"])))
                files.append([f["file"], s.st_size, s.st_mtime_ns])
            except OSError:
                return None
    n = len(features) if rollback is None else int(rollback)
    text = json.dumps([_CODE, n, files, features], sort_keys=True, default=str)
    return hashlib.sha1(text.encode()).hexdigest()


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


def store(k, res):
    """Keep a finished result; it is written by a background thread, so the window never waits for the disk."""
    if not k or res.get("errors"):
        return
    try:
        _QUEUE.put_nowait((k, dict(res, saved=True)))
    except queue.Full:
        pass


def store_bytes(k, data):
    """Keep an answer that is already gzipped (from a build worker)."""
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
                data = res if isinstance(res, bytes) else gzip.compress(json.dumps(res, separators=(",", ":")).encode(), 1)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, p)       # an entry is there completely or not at all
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
    for base, _, files in os.walk(DIR):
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
    return total
