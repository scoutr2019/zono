"""Small, profile-local watchlists; never store provider URLs or credentials."""
import hashlib
import re
from os import urandom

MAX_LISTS = 30
MAX_ITEMS = 1000
MAX_NAME = 48
_ID = re.compile(r"[0-9a-f]{24}")
_KEY = re.compile(r"[0-9a-f]{64}")
KINDS = ("movie", "series")


def title_key(item):
    kind, identifier = item.get("kind"), item.get("id")
    if kind in KINDS and isinstance(identifier, str) and identifier:
        return hashlib.sha256(f"{kind}\0{identifier}".encode("utf-8", "surrogatepass")).hexdigest()
    return None


def normalize(raw):
    lists = {}
    if not isinstance(raw, dict):
        return lists
    for lid, value in raw.items():
        if len(lists) >= MAX_LISTS:
            break
        if not isinstance(lid, str) or not _ID.fullmatch(lid) or not isinstance(value, dict):
            continue
        name, titles = value.get("name"), value.get("titles")
        if not isinstance(name, str) or not name.strip() or not isinstance(titles, list):
            continue
        name = " ".join(name.split())[:MAX_NAME]
        if any(row["name"].casefold() == name.casefold() for row in lists.values()):
            continue
        keys = {}
        for key in titles:
            if isinstance(key, str) and _KEY.fullmatch(key):
                keys[key] = None
                if len(keys) >= MAX_ITEMS:
                    break
        lists[lid] = {"name": name, "titles": list(keys)}
    return lists


def name_available(lists, name, except_id=None):
    return bool(name and len(name) <= MAX_NAME and all(
        lid == except_id or row["name"].casefold() != name.casefold() for lid, row in lists.items()))


def new_id():
    return urandom(12).hex()


def with_title(lists, lid, key):
    """Return a changed copy, or None when a list cannot accept another title."""
    row = lists[lid]
    titles = row["titles"]
    if key in titles:
        titles = [old for old in titles if old != key]
    elif len(titles) >= MAX_ITEMS:
        return None
    else:
        titles = [key, *titles]
    return dict(lists, **{lid: dict(row, titles=titles)})
