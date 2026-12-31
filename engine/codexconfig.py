"""Groma's entry in ~/.codex/config.toml, which the ChatGPT desktop app, the Codex CLI and the Codex IDE extension share.

Python can read TOML but not write it, and people keep comments and hand-made settings in this file. So only the
lines of Groma's own table are replaced; the result is then parsed and compared with the original, and nothing is
written unless every other setting is still the same.
"""
import copy
import json
import os
import re
import shutil

try:
    import tomllib
except ImportError:      # Python older than 3.11 (some system FreeCADs)
    tomllib = None

NAMES = ("groma", "strata")       # strata: the same bridge under its pre-rename name
# Codex gives a server 10 s to start and a tool 60 s: too short to start the engine, and for simulations
TIMEOUTS = {"startup_timeout_sec": 120, "tool_timeout_sec": 600}


def path():
    return os.path.join(os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex"), "config.toml")


def _value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")      # a JSON string is a TOML basic string
    if isinstance(v, list):
        return "[%s]" % ", ".join(_value(x) for x in v)
    if isinstance(v, dict):
        return "{ %s }" % ", ".join("%s = %s" % (_key(k), _value(x)) for k, x in v.items()) if v else "{}"
    return str(v)


def _key(k):
    return k if re.match(r"^[A-Za-z0-9_-]+$", k) else _value(k)


def table(entry, name="groma"):
    """The TOML text of one server."""
    return "[mcp_servers.%s]\n" % name + "".join("%s = %s\n" % (_key(k), _value(v)) for k, v in entry.items())


def _header(line):
    """The path of a [table] line as a tuple, None for any other line."""
    if not line.lstrip().startswith("["):
        return None
    try:
        d = tomllib.loads(line)
    except ValueError:
        return None
    out = []
    while isinstance(d, (dict, list)) and d:
        if isinstance(d, list):      # [[array of tables]]
            d = d[0]
            continue
        k = next(iter(d))
        out.append(k)
        d = d[k]
    return tuple(out)


def _parse(text):
    if tomllib is None:
        raise ValueError("this Python can't read it. Add the Codex text under “Other AI tools” to it yourself")
    try:
        return tomllib.loads(text)
    except ValueError as e:
        raise ValueError("it has a mistake, so Codex can't read it either (%s). Fix that first" % e)


def _servers(data):
    s = data.get("mcp_servers")
    return s if isinstance(s, dict) else {}


def merge(text, entry):
    """The config text with Groma's server set to entry. What the user set on it (approvals, timeouts...) stays."""
    text = text.replace("\r\n", "\n")
    old = _parse(text)
    mine = _servers(old).get("groma")
    mine = mine if isinstance(mine, dict) else {}
    new = dict(entry)
    env = dict(mine.get("env") or {}, **entry.get("env", {}))
    if env:
        new["env"] = env
    for k, v in TIMEOUTS.items():
        new[k] = mine.get(k, v)

    # split into tables; keep every line except those of Groma's own table, its env, and the old name's tables
    parts = [[(), []]]
    for line in text.splitlines(True):
        h = _header(line)
        if h is not None:
            parts.append([h, []])
        parts[-1][1].append(line)
    subtables = {h[2] for h, _ in parts if len(h) > 2 and h[:2] == ("mcp_servers", "groma")}
    # a server is either a command or an address, and adding it means it is wanted
    drop = {"url", "bearer_token_env_var", "http_headers", "env_http_headers", "enabled"}
    for k, v in mine.items():
        if k not in new and k not in drop and k not in subtables:
            new[k] = v
    out, placed = [], False
    for h, lines in parts:
        main = h == ("mcp_servers", "groma")
        if not (main or h[:3] == ("mcp_servers", "groma", "env") or h[:2] == ("mcp_servers", "strata")):
            out += lines
            continue
        if main and not placed:
            out.append(table(new))
            placed = True
        tail = len(lines)            # blank lines and comments at the end belong to the next table
        while tail > 1 and (not lines[tail - 1].strip() or lines[tail - 1].lstrip().startswith("#")):
            tail -= 1
        out += lines[tail:]
    result = "".join(out)
    if not placed:
        result = (result.rstrip("\n") + "\n\n" if result.strip() else "") + table(new)

    want = copy.deepcopy(old)
    servers = want.setdefault("mcp_servers", {})
    servers.pop("strata", None)
    servers["groma"] = dict(new, **{k: v for k, v in mine.items() if k in subtables and k != "env"})
    try:
        same = tomllib.loads(result) == want
    except ValueError:
        same = False
    if not same:
        raise ValueError("Groma can't add itself without touching your other settings. Add the Codex text under "
                         "“Other AI tools” to it yourself")
    return result


def _read(file):
    if not os.path.exists(file):
        return ""
    with open(file, "r", encoding="utf-8-sig", newline="") as fh:
        return fh.read()


def added(file):
    servers = _servers(_parse(_read(file)))
    return any(isinstance(servers.get(n), dict) and servers[n].get("enabled", True) for n in NAMES)


def add(file, entry):
    """Write Groma into the file; the first time, the file as it was is kept as config.toml.groma-backup."""
    text = _read(file)
    result = merge(text, entry)
    if "\r\n" in text:
        result = result.replace("\n", "\r\n")
    write_settings(file, result)


def write_settings(file, text):
    """Replace another app's settings file in one step; the first time, the file as it was is kept as <file>.groma-backup.
    These files can hold keys, so the new file and the backup stay as private as the file was, from their first byte."""
    real = os.path.realpath(file)        # often a link into a dotfiles folder: the link stays
    old = os.path.exists(real)

    def write(path, data):
        with open(path, "wb") as fh:
            if old:
                shutil.copymode(real, path)
            fh.write(data)
    if old and not os.path.exists(file + ".groma-backup"):
        with open(real, "rb") as fh:
            before = fh.read()
        write(file + ".groma-backup", before)
    tmp = real + ".groma-tmp"
    write(tmp, text.encode("utf-8"))
    os.replace(tmp, real)
