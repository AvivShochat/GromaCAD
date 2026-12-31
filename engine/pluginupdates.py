"""Official plugin updates: the signed plugin index, checking it, and installing, rolling back or removing plugin
updates. Standard library only (plus ed25519.py next to it).

The index (plugins.json) is published with every app release next to the per-plugin zips, made and signed in CI
by scripts/packaging/make_plugin_index.py:

    {"format": 1, "app": "<build>", "plugin_api": "1.0.0",
     "plugins": [{"id", "name", "version", "api", "requires", "description", "changelog",
                  "file": "groma-plugin-<id>-<version>.zip", "sha256", "size", "sig"}]}

"sig" is the Ed25519 signature (base64) of signed_message(entry): the id, version, api range, file name and sha256 of
the zip, made with the GromaCAD plugin signing key. Its public half is OFFICIAL_KEY below; the private half is a
GitHub Actions secret and never leaves CI. Only entries with a good signature are offered, so a changed zip, a changed
version or a widened api range is refused.

Where the feed comes from: the app's update.json ({"repo"}: plugins.json in the newest release, the same release the
app updater would pick; {"folder"}: plugins.json in that folder), or GROMA_PLUGIN_FEED=<folder> (tests, development).

On disk (<config dir>/plugin-updates, next to the user's plugins folder):
    <id>/             an installed update of an official plugin. plugins.discover() uses it instead of the bundled
                      copy when it is newer and fits this GromaCAD's plugin API.
    .previous/<id>/   the version before the last change, for rollback
    .staging/<id>/    downloaded and verified, waiting for the engine to restart; .staging/<id>.json says what to do
    settings.json     {"dev": false}: show development builds (versions like 1.2.0-dev.3) only when true

Nothing installs or changes without the user's click (POST /api/plugin-updates/install | rollback | remove); the
change takes effect when the engine restarts (apply_pending(), called before plugins load).
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ed25519  # noqa: E402
import plugins  # noqa: E402

# The GromaCAD plugin signing key (public half, hex). Made 2026-12-18; the private half is the GitHub Actions secret
# GROMA_PLUGIN_SIGNING_KEY. scripts/packaging/make_plugin_index.py refuses to sign with a key that does not match.
OFFICIAL_KEY = "aaa7b0737d59b2dc6b33075cdea0568b241afb88d197103404a7ec14e5cb540d"
INDEX_NAME = "plugins.json"
FORMAT = 1


class PluginUpdateError(Exception):
    pass


def _key():
    """The public key the index must be signed with. GROMA_PLUGIN_TEST_KEY replaces it only in a development engine
    (GROMA_DEV=1), so the tests can sign their own feed; an installed GromaCAD always uses OFFICIAL_KEY."""
    test = os.environ.get("GROMA_PLUGIN_TEST_KEY")
    if test and os.environ.get("GROMA_DEV"):
        return bytes.fromhex(test)
    return bytes.fromhex(OFFICIAL_KEY)


def signed_message(e):
    """The bytes an index entry's signature covers."""
    body = {k: e.get(k) for k in ("id", "version", "api", "file", "sha256")}
    return b"groma-plugin/1\n" + json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def entry_ok(e, key=None):
    """True when the entry's signature is good."""
    try:
        sig = base64.b64decode(e.get("sig") or "", validate=True)
    except (ValueError, TypeError):
        return False
    return ed25519.verify(key or _key(), signed_message(e), sig)


def sign_entry(e, secret):
    """CI: add the signature to an index entry (secret: the 32-byte private key)."""
    e["sig"] = base64.b64encode(ed25519.sign(secret, signed_message(e))).decode("ascii")
    return e


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_dev(version):
    """A development build: a version with a pre-release part that mentions dev (1.2.0-dev.3)."""
    v = str(version or "")
    return "-" in v and "dev" in v.split("-", 1)[1]


# ---------------------------------------------------------------- folders and settings
def home():
    return plugins.updates_dir()


def _p(*parts):
    return os.path.join(home(), *parts)


def settings():
    try:
        with open(_p("settings.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def set_settings(**kw):
    s = dict(settings(), **kw)
    os.makedirs(home(), exist_ok=True)
    with open(_p("settings.json"), "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=1)
    return s


def _manifest(path):
    try:
        with open(os.path.join(path, "plugin.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- the feed
def feed_config(root):
    folder = os.environ.get("GROMA_PLUGIN_FEED")
    if folder:
        return {"folder": folder}
    import updater
    why = updater.updatable(root)
    if why:
        return {"disabled": why}
    cfg, _ = updater.state(root)
    return cfg or {"disabled": "no update.json"}


def fetch_index(root, timeout=8):
    """-> (index dict, feed) or raises PluginUpdateError. Entries with a bad signature are dropped (listed in 'refused')."""
    cfg = feed_config(root)
    if cfg.get("disabled"):
        raise PluginUpdateError("plugin updates are off here (%s)" % cfg["disabled"])
    import updater
    try:
        feed = updater.Feed(cfg, timeout)
        if feed.folder:
            path = os.path.join(feed.folder, INDEX_NAME)
            with open(path, encoding="utf-8") as fh:
                idx = json.load(fh)
            idx["_assets"] = {}
        else:
            rel = feed.latest()
            assets = {a["name"]: a for a in rel["assets"]}
            if INDEX_NAME not in assets:
                raise PluginUpdateError("the newest release (%s) has no plugin index yet" % rel["build"])
            with feed._get(assets[INDEX_NAME]["url"], {"Accept": "application/octet-stream"}, timeout=60) as r:
                idx = json.load(r)
            idx["_assets"] = assets
    except updater.UpdateError as e:
        raise PluginUpdateError(str(e))
    except (OSError, ValueError) as e:
        raise PluginUpdateError("cannot read the plugin index: %s" % e)
    if not isinstance(idx, dict) or idx.get("format") != FORMAT or not isinstance(idx.get("plugins"), list):
        raise PluginUpdateError("the plugin index is not in a format this GromaCAD reads")
    good, refused = [], []
    for e in idx["plugins"]:
        if isinstance(e, dict) and plugins.ID_RE.match(str(e.get("id"))) and entry_ok(e):
            good.append(e)
        else:
            refused.append(str(e.get("id") if isinstance(e, dict) else e))
    idx["plugins"], idx["refused"] = good, refused
    return idx, feed


# ---------------------------------------------------------------- what is installed and what is offered
def _installed():
    """{id: {"version", "source": "bundled" | "update", "name", "previous"?}} of the official plugins on disk."""
    out = {}
    for info in plugins.discover():
        if info.official and not info.error:
            out[info.id] = {"version": info.version, "name": info.name, "source": getattr(info, "source", "bundled")}
    for pid in out:
        m = _manifest(_p(".previous", pid))
        if m and m.get("version"):
            out[pid]["previous"] = m["version"]
    return out


def pending():
    """{id: {"action", "version"?}} changes waiting for an engine restart."""
    out = {}
    try:
        names = os.listdir(_p(".staging"))
    except OSError:
        return out
    for n in names:
        if n.endswith(".json"):
            try:
                with open(_p(".staging", n), encoding="utf-8") as fh:
                    out[n[:-5]] = json.load(fh)
            except (OSError, ValueError):
                pass
    return out


def check(root, timeout=8):
    """The Updates page's plugin rows: {"plugins": [...], "dev": bool, "error"?, "refused"?}. A row:
    {"id", "name", "installed", "source", "latest", "available", "new", "compatible", "reason"?, "changelog",
     "previous"?, "pending"?}."""
    st = settings()
    dev = bool(st.get("dev"))
    inst = _installed()
    pend = pending()
    out = {"dev": dev, "plugin_api": plugins.PLUGIN_API_VERSION, "plugins": []}
    try:
        idx, _ = fetch_index(root, timeout)
    except PluginUpdateError as e:
        idx = {"plugins": []}
        out["error"] = str(e)
    if idx.get("refused"):
        out["refused"] = idx["refused"]
    best = {}
    for e in idx["plugins"]:
        if is_dev(e["version"]) and not dev:
            continue
        cur = best.get(e["id"])
        if cur is None or plugins.parse_version(e["version"]) > plugins.parse_version(cur["version"]) or \
                (plugins.parse_version(e["version"]) == plugins.parse_version(cur["version"]) and not is_dev(e["version"])):
            best[e["id"]] = e
    for pid in sorted(set(best) | set(inst)):
        e, i = best.get(pid), inst.get(pid)
        row = {"id": pid, "name": (e or i)["name"], "installed": i and i["version"], "source": i and i["source"],
               "latest": e and e["version"], "changelog": (e or {}).get("changelog") or "", "dev": bool(e and is_dev(e["version"]))}
        if i and i.get("previous"):
            row["previous"] = i["previous"]
        if pid in pend:
            row["pending"] = pend[pid]
        row["new"] = bool(e and not i)
        row["available"] = bool(e and (not i or plugins.parse_version(e["version"]) > plugins.parse_version(i["version"])))
        row["compatible"] = bool(e and plugins.satisfies(plugins.PLUGIN_API_VERSION, e.get("api") or ""))
        if e and not row["compatible"]:
            row["reason"] = "needs plugin API %s; this GromaCAD has %s (update GromaCAD first)" % (e.get("api"), plugins.PLUGIN_API_VERSION)
        out["plugins"].append(row)
    return out


# ---------------------------------------------------------------- install, rollback, remove (staged; swapped on restart)
def _unzip_checked(zpath, dest):
    base = os.path.realpath(dest)
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            full = os.path.realpath(os.path.join(dest, n))
            if not (full == base or full.startswith(base + os.sep)):
                raise PluginUpdateError("unsafe path in the plugin zip: %s" % n)
        z.extractall(dest)


def _write_pending(pid, data):
    os.makedirs(_p(".staging"), exist_ok=True)
    with open(_p(".staging", pid + ".json"), "w", encoding="utf-8") as fh:
        json.dump(dict(data, at=time.strftime("%Y-%m-%d %H:%M:%S")), fh)


def _clear_staging(pid):
    shutil.rmtree(_p(".staging", pid), ignore_errors=True)
    for n in (pid + ".zip", pid + ".json"):
        try:
            os.remove(_p(".staging", n))
        except OSError:
            pass


def install(root, pid, version=None, timeout=60):
    """Download, verify (sha256, signature, plugin API, manifest) and stage an official plugin; it is swapped in when
    the engine restarts. -> {"ok": True, "id", "version", "restart": True}."""
    if not plugins.ID_RE.match(str(pid)):
        raise PluginUpdateError("bad plugin id")
    idx, feed = fetch_index(root, timeout)
    dev = bool(settings().get("dev"))
    cands = [e for e in idx["plugins"] if e["id"] == pid and (version is None or e["version"] == version) and (dev or not is_dev(e["version"]))]
    if not cands:
        raise PluginUpdateError("%s %s is not in the official plugin index" % (pid, version or ""))
    e = max(cands, key=lambda x: plugins.parse_version(x["version"]))
    if not plugins.satisfies(plugins.PLUGIN_API_VERSION, e.get("api") or ""):
        raise PluginUpdateError("%s %s needs plugin API %s; this GromaCAD has %s" % (pid, e["version"], e.get("api"), plugins.PLUGIN_API_VERSION))
    fname = os.path.basename(str(e.get("file") or ""))
    if not fname.endswith(".zip"):
        raise PluginUpdateError("bad file name in the plugin index")
    _clear_staging(pid)
    os.makedirs(_p(".staging"), exist_ok=True)
    zpath = _p(".staging", pid + ".zip")
    try:
        if feed.folder:
            shutil.copyfile(os.path.join(feed.folder, fname), zpath)
        else:
            a = idx["_assets"].get(fname)
            if not a:
                raise PluginUpdateError("the release has no %s" % fname)
            with feed._get(a["url"], {"Accept": "application/octet-stream"}, timeout=300) as r, open(zpath, "wb") as fh:
                shutil.copyfileobj(r, fh, 1 << 20)
        if file_sha256(zpath) != e.get("sha256"):
            raise PluginUpdateError("the download of %s %s does not match the signed index (sha256)" % (pid, e["version"]))
        if not entry_ok(e):          # checked when the index was read; again here, on the entry actually used
            raise PluginUpdateError("bad signature")
        new = _p(".staging", pid)
        _unzip_checked(zpath, new)
        m = _manifest(new)
        if not m or m.get("id") != pid or str(m.get("version")) != e["version"] or str(m.get("api")) != str(e.get("api")):
            raise PluginUpdateError("the plugin in the zip is not the one the index describes")
        info = plugins.PluginInfo(new, True)
        try:
            plugins.read_manifest(info)
        except plugins.PluginError as ex:
            raise PluginUpdateError("bad plugin.json in the update: %s" % ex)
    except PluginUpdateError:
        _clear_staging(pid)
        raise
    except (OSError, zipfile.BadZipFile) as ex:
        _clear_staging(pid)
        raise PluginUpdateError("could not download or unpack %s: %s" % (pid, ex))
    os.remove(zpath)
    _write_pending(pid, {"action": "install", "version": e["version"], "sha256": e["sha256"]})
    return {"ok": True, "id": pid, "version": e["version"], "restart": True}


def rollback(pid):
    """Go back to the version before the last change (at the next engine restart)."""
    m = _manifest(_p(".previous", pid))
    if not m:
        raise PluginUpdateError("there is no earlier version of %s to go back to" % pid)
    _clear_staging(pid)
    _write_pending(pid, {"action": "rollback", "version": m.get("version")})
    return {"ok": True, "id": pid, "version": m.get("version"), "restart": True}


def remove(pid):
    """Drop an installed update and use the copy bundled with GromaCAD again (at the next engine restart)."""
    if not os.path.isdir(_p(pid)):
        raise PluginUpdateError("%s has no installed update" % pid)
    _clear_staging(pid)
    _write_pending(pid, {"action": "remove"})
    return {"ok": True, "id": pid, "restart": True}


def cancel(pid):
    _clear_staging(pid)
    return {"ok": True}


def _move(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(src, dst)


def apply_pending(log=None):
    """At engine start, before plugins load: carry out the staged changes. A change that fails leaves the plugin as
    it was. -> list of (id, action, ok, message)."""
    done = []
    for pid, job in pending().items():
        act = job.get("action")
        cur, prev, new = _p(pid), _p(".previous", pid), _p(".staging", pid)
        try:
            if act == "install":
                if not os.path.isdir(new):
                    raise PluginUpdateError("the staged files are missing")
                if os.path.isdir(cur):
                    _move(cur, prev)
                _move(new, cur)
            elif act == "rollback":
                if not os.path.isdir(prev):
                    raise PluginUpdateError("no earlier version")
                tmp = _p(".staging", pid + ".swap")
                if os.path.isdir(cur):
                    _move(cur, tmp)
                _move(prev, cur)
                if os.path.isdir(tmp):
                    _move(tmp, prev)
            elif act == "remove":
                if os.path.isdir(cur):
                    _move(cur, prev)
            else:
                raise PluginUpdateError("unknown action %r" % act)
            done.append((pid, act, True, job.get("version") or ""))
        except (OSError, PluginUpdateError) as e:
            done.append((pid, act, False, str(e)))
        _clear_staging(pid)
        if log:
            log(pid, act, done[-1][2], done[-1][3])
    return done


# ---------------------------------------------------------------- a core update and the plugins it would break
def release_plugin_api(feed, rel):
    """The plugin API version of a release the app updater found (its plugins.json, or release.json's plugin_api)."""
    if feed.folder:
        import updater
        rj = updater.read_json(os.path.join(feed.folder, "release.json")) or {}
        if rj.get("plugin_api"):
            return rj["plugin_api"]
        try:
            with open(os.path.join(feed.folder, INDEX_NAME), encoding="utf-8") as fh:
                return json.load(fh).get("plugin_api")
        except (OSError, ValueError):
            return None
    a = next((x for x in rel.get("assets", []) if x["name"] == INDEX_NAME), None)
    if not a:
        return None
    with feed._get(a["url"], {"Accept": "application/octet-stream"}, timeout=30) as r:
        return json.load(r).get("plugin_api")


def broken_by(new_api):
    """Installed third-party plugins whose plugin API range the new version does not meet (official ones come with the
    new release, and an installed update that does not fit it gives way to the bundled copy). -> [{"id", "name", "version", "api"}]."""
    if not new_api:
        return []
    out = []
    for info in plugins.discover():
        if info.error or not info.api:
            continue
        if info.official:
            continue                        # official plugins: the new release brings its own copy
        if not plugins.satisfies(new_api, info.api):
            out.append({"id": info.id, "name": info.name, "version": info.version, "api": info.api})
    return out
