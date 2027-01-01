"""Make a plugin ready to give to other people: a .zip they add in GromaCAD (Plugins… > Add a plugin from a file…) and,
when its plugin.json has an "updates" address, the update file to put there.

    python scripts/pack_plugin.py path/to/gears [--out dist]

writes dist/gears-1.1.0.zip and dist/gears-update.json. Both go to the same place, and the "updates" address is the one of
the .json. With GitHub releases, attach both files to each release and use
    "updates": "https://github.com/<you>/<repo>/releases/latest/download/gears-update.json"
so the address never changes. What is new comes from the newest section of the plugin's CHANGELOG.md.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "scripts", "packaging"))
import make_plugin_index as mpi  # noqa: E402
import plugins  # noqa: E402
import pluginupdates  # noqa: E402


def pack(src, out):
    """-> (zip path, update file path or None)"""
    src = os.path.abspath(src)
    info = plugins.PluginInfo(src, False)
    try:
        plugins.read_manifest(info)
    except (plugins.PluginError, OSError) as e:
        raise SystemExit("plugin.json: %s" % e)
    if info.id in plugins.OFFICIAL_CATALOG:
        raise SystemExit("%r is the id of a plugin that comes with GromaCAD; pick another" % info.id)
    os.makedirs(out, exist_ok=True)
    name = "%s-%s.zip" % (info.id, info.version)
    path = mpi.zip_plugin(src, os.path.join(out, name))
    if not info.updates:
        return path, None
    upd = os.path.join(out, info.id + "-update.json")
    with open(upd, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"id": info.id, "version": info.version, "api": info.api, "file": name,
                   "sha256": pluginupdates.file_sha256(path), "changelog": mpi.changelog(src)}, fh, indent=2)
        fh.write("\n")
    return path, upd


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Pack a GromaCAD plugin for other people.")
    ap.add_argument("folder", help="the plugin's folder (the one with plugin.json)")
    ap.add_argument("--out", default="dist")
    a = ap.parse_args()
    made, update = pack(a.folder, a.out)
    print("made %s" % made)
    print("made %s: put both at the \"updates\" address" % update if update else
          'no update file: add "updates": "https://…" to plugin.json to offer newer versions')
