import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = [
    ("world", "World"), ("us", "US"), ("local", "Local"), ("politics", "Politics"),
    ("business", "Business"), ("technology", "Technology"), ("science", "Science"),
    ("health", "Health"), ("sports", "Sports"), ("entertainment", "Entertainment"),
]
# "local" is not a topic: a story is local because of its state, whatever its topic.
TOPICS = [c for c, _ in CATEGORIES if c != "local"]
STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
    "Alabama,Alaska,Arizona,Arkansas,California,Colorado,Connecticut,Delaware,Florida,Georgia,Hawaii,Idaho,Illinois,Indiana,Iowa,Kansas,Kentucky,Louisiana,Maine,Maryland,Massachusetts,Michigan,Minnesota,Mississippi,Missouri,Montana,Nebraska,Nevada,New Hampshire,New Jersey,New Mexico,New York,North Carolina,North Dakota,Ohio,Oklahoma,Oregon,Pennsylvania,Rhode Island,South Carolina,South Dakota,Tennessee,Texas,Utah,Vermont,Virginia,Washington,West Virginia,Wisconsin,Wyoming".split(",")))
LEANS = {"lean-left": "Lean left", "center": "Center", "lean-right": "Lean right", "unrated": "Not rated"}


class ConfigError(Exception):
    pass


def load():
    """Read config.json, sources.json and loaded_words.txt, and check them."""
    folder = Path(os.environ.get("NEWS_CONFIG_DIR", ROOT / "config"))
    try:
        cfg = json.loads((folder / "config.json").read_text())
        cfg["sources"] = json.loads((folder / "sources.json").read_text())["sources"]
    except (OSError, ValueError, KeyError) as e:
        raise ConfigError(f"cannot read settings in {folder}: {e}") from e
    words = (folder / "loaded_words.txt").read_text().splitlines()
    cfg["loaded_words"] = [w.strip().lower() for w in words if w.strip() and not w.startswith("#")]
    cfg["data_dir"] = Path(os.environ.get("NEWS_DATA_DIR", ROOT / "data"))
    seen = set()
    for s in cfg["sources"]:
        where = f"source {s.get('id')!r}"
        if not re.fullmatch(r"[a-z0-9-]+", s.get("id", "")) or s["id"] in seen:
            raise ConfigError(f"{where}: id must be unique, lower-case letters, digits or dashes")
        seen.add(s["id"])
        if s.get("lean", "unrated") not in LEANS:
            raise ConfigError(f"{where}: lean must be one of {', '.join(LEANS)}")
        for f in s["feeds"]:
            if not f["url"].startswith("https://"):
                raise ConfigError(f"{where}: feed must be https: {f['url']}")
            if f["category"] not in dict(CATEGORIES):
                raise ConfigError(f"{where}: unknown category {f['category']!r}")
            if f["category"] == "local" and f.get("state") not in STATES:
                raise ConfigError(f"{where}: a local feed needs a two-letter state")
    return cfg


def local_states(cfg):
    """States that have at least one local feed. The picker appears once there are two."""
    return sorted({f["state"] for s in cfg["sources"] for f in s["feeds"] if f.get("state")})
