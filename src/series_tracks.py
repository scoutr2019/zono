"""Conservative, per-series track matching across episodes."""
import hashlib
import re
import unicodedata

KINDS = ("audio", "subtitles")
MAX_SERIES = 500
MAX_ATTEMPTS = 10
OFF = "off"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_NUMBERED = re.compile(r"(?:track|spoor|piste|spur)\s*#?\s*\d+(?:\s*[-–—:]\s*(.+))?$")


def digest(value):
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def series_key(source, item):
    if not source or item.get("kind") != "movie":
        return None
    sid = item.get("series_sid")
    if sid in (None, "") or not source.get("server"):
        return None
    return digest(f'{source["server"]}\0{source.get("user", "")}\0{sid}')


def fingerprint(kind, track_id, label):
    if track_id < 0:
        return OFF if kind == "subtitles" and track_id == -1 else None
    if not isinstance(label, str):
        return None
    text = " ".join(unicodedata.normalize("NFKC", label).casefold().split())
    numbered = _NUMBERED.fullmatch(text)
    if numbered:
        text = (numbered.group(1) or "").strip(" []")
    if not text or len(text) > 160 or "/" in text or "\\" in text or text in {
        "unknown", "undetermined", "und", "undefined", "disable", "disabled",
    }:
        return None
    return digest(text)


def identify(kind, tracks, selected):
    label = next((name for track_id, name in tracks if track_id == selected), None)
    if label is None:
        return None
    value = fingerprint(kind, selected, label)
    return value if value is not None and match(kind, tracks, value) == selected else None


def match(kind, tracks, value):
    candidates = [track_id for track_id, name in tracks if fingerprint(kind, track_id, name) == value]
    return candidates[0] if len(candidates) == 1 else None


def normalize(raw):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, entry in raw.items():
        if isinstance(key, str) and _DIGEST.fullmatch(key) and isinstance(entry, dict):
            clean = {kind: value for kind in KINDS if isinstance(value := entry.get(kind), str)
                     and (_DIGEST.fullmatch(value) or (kind == "subtitles" and value == OFF))}
            if clean:
                result[key] = clean
    return dict(list(result.items())[-MAX_SERIES:])


def remember(saved, key, kind, value):
    updated = dict(saved)
    entry = dict(updated.pop(key, {}))
    if value is None:
        entry.pop(kind, None)
    else:
        entry[kind] = value
    if entry:
        updated[key] = entry
    return dict(list(updated.items())[-MAX_SERIES:])


class Playback:
    """A bounded attempt to apply remembered choices, independent of Tk and VLC."""
    def __init__(self):
        self.pending = {}
        self.manual = {}
        self.external_subtitle = False
        self.attempts = 0

    def arm(self, preferences):
        self.pending = {kind: value for kind, value in preferences.items() if kind not in self.manual}
        self.attempts = MAX_ATTEMPTS

    def choose(self, kind):
        self.pending.pop(kind, None)
        token = self.manual[kind] = object()
        return token

    def add_external(self):
        self.external_subtitle = True
        self.choose("subtitles")

    def apply(self, engine):
        if not self.pending or not self.attempts:
            return
        self.attempts -= 1
        for kind, value in tuple(self.pending.items()):
            selected = match(kind, engine.tracks(kind), value)
            if selected is not None:
                if engine.current_track(kind) == selected:
                    self.pending.pop(kind)
                else:
                    engine.set_track(kind, selected)
        if not self.attempts:
            self.pending.clear()
