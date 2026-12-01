"""How Zono is doing on this PC, sent along with the anonymous daily statistics (when those are on).

Only counts and times, never what is watched, titles, channel names, the provider, logins or error messages:
- starts, and how many of them followed a crash, a freeze or an unclean close;
- how often the screen hung for more than a second, the longest hang, and on which page (home, live, …);
- how long starting and refreshing the library took (the middle value of the last few times);
- the size of the library as a range ("10-50k"), never the titles;
- which errors happened: only the kind and the place in Zono's code ("KeyError app.py:draw_hero");
- whether the last update worked, failed or was blocked by a virus scanner.

Counts add up between two daily statistics and start again once they were sent.
"""
import json
import os
import threading
import traceback
from pathlib import Path

ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Zono"
FILE = ROOT / "health.json"
STALL_MS = 1000  # a screen that does not respond for a second feels broken
_LOCK = threading.Lock()
_state = None


def _load():
    global _state
    if _state is None:
        try:
            value = json.loads(FILE.read_text(encoding="utf-8"))
            _state = value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            _state = {}
    return _state


def save():
    """Write the counts to disk (on close, after a crash note, and after sending)."""
    with _LOCK:
        state = dict(_load())
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        temporary = FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, FILE)
    except OSError:
        pass


def count(name, amount=1):
    with _LOCK:
        state = _load()
        state[name] = min(10 ** 6, int(state.get(name, 0) or 0) + amount)


def count_in(name, key, amount=1, limit=12):
    """A count per key (a page, an error kind), at most `limit` different keys."""
    key = str(key)[:80]
    with _LOCK:
        table = _load().setdefault(name, {})
        if not isinstance(table, dict):
            table = _load()[name] = {}
        if key in table or len(table) < limit:
            table[key] = min(10 ** 6, int(table.get(key, 0) or 0) + amount)


def highest(name, value):
    with _LOCK:
        state = _load()
        state[name] = max(int(state.get(name, 0) or 0), int(value))


def timing(name, milliseconds, keep=7):
    """Remember the last few times of something (start, library refresh); the middle one is sent."""
    with _LOCK:
        values = _load().setdefault(name, [])
        if not isinstance(values, list):
            values = _load()[name] = []
        values.append(int(milliseconds))
        del values[:-keep]


def note(name, value):
    with _LOCK:
        _load()[name] = str(value)[:40]


def stall(milliseconds, where):
    count("stalls")
    highest("worst_stall_ms", milliseconds)
    count_in("stall_pages", where or "?")


def error_kind(kind, trace_back):
    """ "KeyError app.py:draw_hero": the error's kind and the deepest place in Zono's own code. No message."""
    place = "?"
    for frame in traceback.extract_tb(trace_back) if trace_back else []:
        name = Path(frame.filename).name
        if name.endswith((".py", ".pyc")) and "Python" not in frame.filename and "\\Lib\\" not in frame.filename \
                and "/lib/" not in frame.filename:
            place = f"{name.replace('.pyc', '.py')}:{frame.name}"
    return f"{getattr(kind, '__name__', 'Error')} {place}"


def error(kind, trace_back):
    count("errors")
    count_in("error_kinds", error_kind(kind, trace_back))


def library_size(total):
    for limit, label in ((1000, "<1k"), (10000, "1-10k"), (50000, "10-50k"), (100000, "50-100k")):
        if total < limit:
            return label
    return "100k+"


def middle(values):
    values = sorted(int(v) for v in values if isinstance(v, (int, float)))
    return values[len(values) // 2] if values else 0


def report(library_total=None):
    """What goes with today's statistics: plain numbers, nothing personal."""
    with _LOCK:
        state = dict(_load())
    body = {key: int(state.get(key, 0) or 0)
            for key in ("starts", "unclean", "crashes", "freezes", "stalls", "worst_stall_ms", "errors")}
    body["start_ms"] = middle(state.get("start_ms") or [])
    body["refresh_ms"] = middle(state.get("refresh_ms") or [])
    for key in ("stall_pages", "error_kinds"):
        table = state.get(key)
        body[key] = {str(k)[:80]: int(v) for k, v in table.items()} if isinstance(table, dict) else {}
    body["update"] = str(state.get("update", ""))[:40]
    if library_total is not None:
        body["library"] = library_size(library_total)
    return body


def sent():
    """The statistics went out: start counting again (the times stay, they are a running middle value)."""
    with _LOCK:
        state = _load()
        for key in ("starts", "unclean", "crashes", "freezes", "stalls", "worst_stall_ms", "errors",
                    "stall_pages", "error_kinds", "update"):
            state.pop(key, None)
    save()
