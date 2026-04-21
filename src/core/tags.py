import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _load() -> dict[str, int]:
    path = Path(__file__).parent.parent.parent / "data" / "steam_tags.json"
    with open(path) as f:
        raw = json.load(f)
    # Поддержка {"id": "name"} и [{"tagid": id, "name": "..."}]
    if isinstance(raw, dict):
        items = [{"tagid": int(k), "name": v} for k, v in raw.items()]
    else:
        items = raw
    mapping = {}
    for t in items:
        mapping[t["name"]] = t["tagid"]
        mapping[t["name"].lower()] = t["tagid"]
    return mapping


def get_tag_id(name: str) -> int | None:
    m = _load()
    return m.get(name) or m.get(name.lower())
