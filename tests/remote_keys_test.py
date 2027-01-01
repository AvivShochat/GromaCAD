"""Per-agent keys in server mode: add, check, remove — each key works on its own and removing one leaves the
rest (and the access code) working. No FreeCAD needed. Run: python tests/remote_keys_test.py
"""
import os
import sys
import tempfile

ENG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine")
sys.path.insert(0, ENG)

# turn on server mode and point the config dir at a throwaway folder, before importing remote (it reads at import)
os.environ["GROMA_HOST"] = "10.0.0.50"
os.environ.pop("GROMA_ACCESS_CODE", None)
sys.argv = [sys.argv[0]]
_tmp = tempfile.mkdtemp()
import hostos          # noqa: E402
hostos.config_dir = lambda: _tmp
import remote          # noqa: E402

fails = []


def want(cond, msg):
    if not cond:
        fails.append(msg)


want(remote.ENABLED, "server mode should be on for this test")
code = remote.CODE
want(remote.check_code(code), "the access code should pass")
want(not remote.check_code("not-the-code"), "a wrong code should fail")
want(remote.agent_keys() == [], "there should be no agent keys yet")

a = remote.add_agent_key("Claude Desktop")
b = remote.add_agent_key("Codex")
want(remote.check_code(a["key"]), "agent key A should pass")
want(remote.check_code(b["key"]), "agent key B should pass")
want(a["key"] != b["key"], "each agent gets its own key")
want(all("key" not in e for e in remote.agent_keys()), "agent_keys() must not leak the secret")
want({e["name"] for e in remote.agent_keys()} == {"Claude Desktop", "Codex"}, "both agents should be listed")

want(remote.remove_agent_key(a["id"]) is True, "removing agent A should report success")
want(not remote.check_code(a["key"]), "removed agent key A must stop working at once")
want(remote.check_code(b["key"]), "agent B should still work after A is removed")
want(remote.check_code(code), "the access code should still work after removing an agent")
want(remote.remove_agent_key("nope") is False, "removing an unknown id reports nothing removed")

mode = oct(os.stat(remote._code_file()).st_mode & 0o777)
want(mode == "0o600", "remote.json must be owner-only, got %s" % mode)

if fails:
    print("FAIL:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("remote_keys_test: all checks passed")
