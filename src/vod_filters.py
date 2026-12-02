"""Filter a cached catalogue; never resolve title metadata over the network."""
import re

_YEAR = r"(?:18[89]\d|19\d{2}|20\d{2})"
_TAGGED_YEAR = re.compile(r"(?:\((" + _YEAR + r")\)|\[(" + _YEAR + r")\])\s*$")


def valid_year(value):
    value = str(value or "").strip()
    return value if re.fullmatch(_YEAR, value) else ""


def release_year(item):
    for key in ("year", "release_year", "releasedate", "releaseDate"):
        raw = str(item.get(key) or "")
        value = valid_year(raw.split("-", 1)[0].split("/", 1)[0])
        if value:
            return value
    raw = str(item.get("raw_title") or item.get("title") or "").strip()
    found = _TAGGED_YEAR.search(raw)
    return (found.group(1) or found.group(2)) if found and found.start() > 0 else ""


def normalize(value):
    value = value if isinstance(value, dict) else {}
    result = {}
    if year := valid_year(value.get("year")):
        result["year"] = year
    if value.get("unwatched") is True:
        result["unwatched"] = True
    return result


def matches(item, filters, watched):
    if item.get("kind") not in ("movie", "series"):
        return True  # global search still shows live TV channels
    return ((not filters.get("unwatched") or item.get("id") not in watched)
            and (not filters.get("year") or release_year(item) == filters["year"]))
