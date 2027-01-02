"""Regenerate docs/llms-full.txt from docs/llms-guide.md + the live tool schemas in engine/agent.py and the bundled plugins.
Run after changing tools:  python scripts/gen_llms.py      (--check: only say, by the exit code, whether it is up to date)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
import agent  # noqa: E402
import plugins  # noqa: E402

plugins.ENGINE_INFO.update(mock=True)
plugins.load_all(ROOT)

SKIP = {"document", "part_studio"}


def describe(spec):
    parts = []
    if "type" in spec:
        t = spec["type"]
        if t == "array" and spec.get("items", {}).get("type"):
            t = "array of " + spec["items"]["type"]
        parts.append('number or "=expression"' if isinstance(t, list) else t)
    if "enum" in spec:
        parts.append("one of " + " | ".join(json.dumps(e) for e in spec["enum"]))
    head = "(" + ", ".join(parts) + ") " if parts else ""
    return head + spec.get("description", "")


def reference():
    out = []
    for t in agent.tool_list():
        props = t["inputSchema"]["properties"]
        req = set(t["inputSchema"].get("required", []))
        out.append("### %s\n%s\n" % (t["name"], t["description"]))
        rows = [(k, v) for k, v in props.items() if k not in SKIP]
        for k, v in rows:
            out.append("- `%s`%s: %s" % (k, "*" if k in req else "", describe(v).strip()))
        if not rows:
            out.append("- (no arguments besides document / part_studio)")
        out.append("")
    return "\n".join(out)


def main():
    guide = open(os.path.join(ROOT, "docs", "llms-guide.md"), encoding="utf-8").read()
    text = guide.replace("{{TOOL_REFERENCE}}", reference())
    full = os.path.join(ROOT, "docs", "llms-full.txt")
    if "--check" in sys.argv:       # is it up to date? (tests/guide_test.py)
        with open(full, encoding="utf-8") as fh:
            sys.exit(fh.read() != text)
    with open(full, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print("wrote docs/llms-full.txt (%d tools, %d chars)" % (len(agent.all_tools()), len(text)))


main()
