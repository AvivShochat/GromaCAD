"""Start a new plugin: a small one that works, to change into yours.

    python scripts/new_plugin.py gears "Gears"                  a plugin of your own, in <config dir>/plugins/gears
    python scripts/new_plugin.py gears "Gears" --out some/dir   the same, in some/dir/gears
    python scripts/new_plugin.py gears "Gears" --official       one that ships with GromaCAD, in plugins/gears

It adds a feature (a block) with its toolbar button and dialog, an agent tool, an engine route and a guide.
docs/PLUGINS.md says what else a plugin can do. To run it, restart the engine and allow it under engine menu > Plugins…
GromaCAD asks again each time its files change; while you work on it, a development engine doesn't:
    GROMA_DEV=1 GROMA_TRUST_PLUGINS=gears python engine/server.py --mock
When it is ready for other people: python scripts/pack_plugin.py <its folder>
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
import plugins  # noqa: E402

ENGINE = '''"""@NAME@ plugin, engine side."""


def register(groma):
    def size_of(f):
        size = float(f.get("size") or 0)
        if size <= 0:
            raise groma.FeatureError("Size must be greater than zero")
        return size

    def mock(ctx, f):                       # the stand-in for the mock engine (no FreeCAD)
        s = size_of(f)
        ctx.add_box(f["id"] + ".0", (0, 0, 0), (s, s, s))

    @groma.feature("@F@", mock=mock)
    def build(ctx, f):                      # ctx: the rebuild, f: the feature from the document
        s = size_of(f)
        import Part                         # FreeCAD: import it where geometry is built, not at the top
        ctx.add_part(f["id"] + ".0", Part.makeBox(s, s, s))

    @groma.route("about")                   # /api/p/@ID@/about
    def about(req):
        return {"plugin": groma.id, "version": groma.plugin.version}

    @groma.agent_tool("@T@_block", "Add a @NAME@ block to a Part Design.",
                      {"size": {"type": "number", "description": "Edge length in mm"}})
    def add_block(host, args):
        from groma_sdk import Session, next_name, uid
        s = Session(host, args)
        f = {"id": uid("F"), "type": "@F@", "name": next_name(s.studio, "Block"), "size": args.get("size") or 10}
        return s.add_feature(f)
'''

UI = '''// @NAME@ plugin, window side.
export function activate(groma) {
  groma.addIcon('@F@', '<svg viewBox="0 0 24 24" width="20" height="20"><rect x="5" y="5" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>');
  groma.registerFeatureDialog('@F@', {
    label: 'Block', icon: groma.ui.icons['@F@'],
    defaults: () => ({ size: 10 }),
    build(d) { d.number('Size', 'size'); },
  });
  // a "tool.<feature type>" button opens that feature's dialog; for anything else, use groma.addAction
  groma.addTool('partStudio', ['tool.@F@', '@F@', 'Block (@NAME@)']);
  groma.addGuide({ id: '@ID@.start', title: '@NAME@', summary: 'What the @NAME@ plugin adds.', file: 'guides/start.md' });
}
'''

GUIDE = '''# @NAME@

1. Open a Part Design.
2. Click **Block** at the end of the toolbar and set its size.
'''


def create(pid, name, base, official=False):
    if not plugins.ID_RE.match(pid) or pid in plugins.RESERVED_IDS:
        raise SystemExit("bad id %r: use lowercase letters, digits and '-', 2-40 characters, and not a reserved word" % pid)
    dest = os.path.join(base, pid)
    if os.path.exists(dest):
        raise SystemExit("%s already exists" % dest)
    tool = pid.replace("-", "_")
    ftype = tool + "Block" if official else pid + ".block"
    major, minor = plugins.parse_version(plugins.PLUGIN_API_VERSION)[:2]
    manifest = {"id": pid, "name": name, "version": "0.1.0", "api": "^%d.%d" % (major, minor), "description": "What %s adds." % name, "author": "",
                "provides": {"features": [ftype], "toolbar": ["partStudio"], "routes": ["about"], "agent_tools": [tool + "_block"]},
                "permissions": []}

    def fill(s):
        return s.replace("@NAME@", name).replace("@ID@", pid).replace("@F@", ftype).replace("@T@", tool)
    for rel, text in (("plugin.json", json.dumps(manifest, indent=2) + "\n"), ("engine/__init__.py", fill(ENGINE)),
                      ("ui/main.js", fill(UI)), ("guides/start.md", fill(GUIDE))):
        path = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    return dest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Start a new GromaCAD plugin.")
    ap.add_argument("id")
    ap.add_argument("name", nargs="?")
    ap.add_argument("--out", help="folder to make it in")
    ap.add_argument("--official", action="store_true", help="a plugin that ships with GromaCAD (short names, in plugins/)")
    a = ap.parse_args()
    nm = a.name or a.id.replace("-", " ").capitalize()
    if any(c in nm for c in "\"'\\\n<>`"):
        raise SystemExit("keep quotes, backslashes and < > out of the name")
    out = a.out or (os.path.join(ROOT, "plugins") if a.official else plugins.user_dir())
    print("made %s" % create(a.id, nm, out, a.official))
    if not a.official:
        print("run it: restart GromaCAD's engine and allow it in engine menu > Plugins…")
        print("while you work on it: GROMA_DEV=1 GROMA_TRUST_PLUGINS=%s%s python engine/server.py --mock"
              % (a.id, " GROMA_PLUGIN_DIR=%s" % os.path.abspath(a.out) if a.out else ""))
    else:
        print("add it to OFFICIAL_CATALOG in engine/plugins.py, so documents can name it when it is missing")
