"""Build the official plugin index: one zip per plugin in plugins/ and plugins.json listing them with their sha256 and
an Ed25519 signature (see engine/pluginupdates.py). Run in CI when a release is made; the files go up as release
assets next to the app zip.

    python scripts/packaging/make_plugin_index.py --out dist [--build v0.30] [--changelog-dir plugins]
The private key comes from the environment: GROMA_PLUGIN_SIGNING_KEY (64 hex characters, the 32-byte seed), or
--key-file <path>. The script refuses a key whose public half is not engine/pluginupdates.py's OFFICIAL_KEY (unless
--any-key, for tests). Zips are reproducible: the same plugin folder always gives the same bytes.

Each plugin's changelog for the index is the first section of its CHANGELOG.md, when it has one.
"""
import argparse
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "engine"))
import ed25519  # noqa: E402
import plugins  # noqa: E402
import pluginupdates  # noqa: E402

SKIP_DIRS = {"__pycache__", ".git"}
SKIP_EXT = (".pyc", ".pyo")
STAMP = (1980, 1, 1, 0, 0, 0)


def zip_plugin(src, dest):
    """A reproducible zip of a plugin folder (top-level entries are the folder's contents)."""
    files = []
    for d, dirs, names in os.walk(src):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in sorted(names):
            if not n.endswith(SKIP_EXT):
                full = os.path.join(d, n)
                files.append((os.path.relpath(full, src).replace(os.sep, "/"), full))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, full in sorted(files):
            zi = zipfile.ZipInfo(rel, STAMP)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o644 & 0xFFFF) << 16
            with open(full, "rb") as fh:
                z.writestr(zi, fh.read())
    return dest


def changelog(src):
    try:
        with open(os.path.join(src, "CHANGELOG.md"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return ""
    parts = [p for p in text.split("\n## ") if p.strip()]
    if len(parts) < 2:
        return text.strip()
    return ("## " + parts[1]).strip()


def build(plugin_dir, out, secret, build_name=None):
    os.makedirs(out, exist_ok=True)
    entries = []
    for pid in sorted(os.listdir(plugin_dir)):
        src = os.path.join(plugin_dir, pid)
        if not os.path.isfile(os.path.join(src, "plugin.json")):
            continue
        info = plugins.PluginInfo(src, True)
        m = plugins.read_manifest(info)
        fname = "groma-plugin-%s-%s.zip" % (pid, info.version)
        path = zip_plugin(src, os.path.join(out, fname))
        e = {"id": pid, "name": info.name, "version": info.version, "api": info.api, "requires": info.requires,
             "description": info.description, "changelog": changelog(src), "file": fname,
             "sha256": pluginupdates.file_sha256(path), "size": os.path.getsize(path)}
        if m.get("min_app"):
            e["min_app"] = m["min_app"]
        entries.append(pluginupdates.sign_entry(e, secret))
    idx = {"format": pluginupdates.FORMAT, "app": build_name, "plugin_api": plugins.PLUGIN_API_VERSION, "plugins": entries}
    with open(os.path.join(out, pluginupdates.INDEX_NAME), "w", encoding="utf-8") as fh:
        json.dump(idx, fh, indent=1)
    return idx


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--plugins", default=os.path.join(ROOT, "plugins"))
    ap.add_argument("--build")
    ap.add_argument("--key-file")
    ap.add_argument("--any-key", action="store_true", help="tests: sign with a key that is not the official one")
    a = ap.parse_args(argv)
    hexkey = None
    if a.key_file:
        with open(a.key_file, encoding="utf-8") as fh:
            hexkey = fh.read().strip()
    else:
        hexkey = os.environ.get("GROMA_PLUGIN_SIGNING_KEY", "").strip()
    if not hexkey:
        sys.exit("no signing key: set GROMA_PLUGIN_SIGNING_KEY or pass --key-file")
    try:
        secret = bytes.fromhex(hexkey)
    except ValueError:
        sys.exit("the signing key is not hex")
    if len(secret) != 32:
        sys.exit("the signing key must be 32 bytes (64 hex characters)")
    if not a.any_key and ed25519.public_key(secret).hex() != pluginupdates.OFFICIAL_KEY:
        sys.exit("this signing key does not match OFFICIAL_KEY in engine/pluginupdates.py")
    idx = build(a.plugins, a.out, secret, a.build)
    print("wrote %s with %d plugins: %s" % (os.path.join(a.out, pluginupdates.INDEX_NAME), len(idx["plugins"]),
                                            ", ".join("%s %s" % (e["id"], e["version"]) for e in idx["plugins"])))


if __name__ == "__main__":
    main()
