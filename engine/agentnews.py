"""What an update brought, for an AI agent that used GromaCAD before it. Its first answer after the update says it in
`whats_new` (server.agent_call). Which version an app last used is in config/agents-seen.json, by the same app id as its
permissions. For some days every conversation of the app is told, as each has its own memory of what GromaCAD could not do.

Every version needs an entry in NEWS (tests/agent_news_test.py): one short line per thing an agent would do differently now,
with the tool it is in, or [] when there is nothing. Keep it short, an agent pays for each word. Fixes and what only
people see belong in CHANGELOG.md."""
import json
import os
import re
import threading
import time

import hostos
import logs
import permissions

NEWS = {        # newest first
    "0.39": ["get_guide: short instructions for each kind of work.",
             "Variables work in create_sketch sizes and positions (the sketch follows later changes), and in feature fields right when you create them.",
             "Drawing dimensions, balloons, section lines and notes stay on their points when the model changes; get_drawing's problems "
             "names those that could not be placed for certain.",
             "edit_tab move_folder: tab folders inside folders."],
    "0.38": ["You can work in one project or tab while the user works in another: name document in your calls. show_user: true shows them something.",
             "export_part: format 3mf."],
}
BEFORE = "0.37"          # taken for an app the user had allowed before this was kept
DAYS = 3
MAX = 1500               # characters of news, newest first
LOCK = threading.Lock()


def number(version):
    """'v0.39-dev' -> (0, 39); None when it is no version"""
    m = re.match(r"v?(\d+)\.(\d+)", str(version or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _path():
    return os.path.join(hostos.config_dir(), "agents-seen.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def _save(d):
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".new", "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
        os.replace(_path() + ".new", _path())
    except OSError as e:
        logs.warn("could not save which version the AI agents know: %s", e)


def text(since, now):
    """the news of the versions after `since`, up to `now` ((major, minor) each), or None"""
    out, size = [], 0
    for v, lines in sorted(NEWS.items(), key=lambda x: number(x[0]), reverse=True):
        if not since < number(v) <= now:
            continue
        for line in lines:
            size += len(line)
            if size > MAX:
                return "\n".join(out + ["- More in older versions: get_guide lists every tool."])
            out.append("- %s (%s)" % (line, v))
    if out:
        return "\n".join(["GromaCAD was updated to %d.%d since you used it before. New for you:" % now] + out
                         + ["A tool missing from your list runs through call_tool."])


def first_call(app_id, build):
    """At the first call of a conversation: the news for it, or None. build: the version that runs, None in a development copy
    (which then tells and remembers nothing)."""
    now = number(build)
    if not now or not app_id:
        return None
    with LOCK:
        d, t = _load(), time.time()
        was = d.get(app_id)
        last = number((was or {}).get("version"))
        if last is None:
            last = number(BEFORE) if permissions.known(app_id) else now
        if last == now and was:
            since = number(was.get("since"))
            return text(since, now) if since and t < (was.get("until") or 0) else None
        # an update while the news of the one before is still told: both
        since = number(was.get("since")) if was and t < (was.get("until") or 0) else None
        since = min(since or last, last)
        d[app_id] = {"version": "%d.%d" % now}
        if since < now:
            d[app_id].update(since="%d.%d" % since, until=int(t + DAYS * 86400))
        _save(d)
        return text(since, now) if since < now else None
