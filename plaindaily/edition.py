"""Build one edition: pick the stories, get them rewritten, save the result."""
import hashlib
import json
import time

from . import images
from .group import group
from .store import all_editions, save_edition
from .summarize import PROMPT_VERSION, SummarizerError, merge, summarize


def coverage(arts):
    """How many outlets wrote about it. Stations that share one text count once."""
    return min(len({a["source"] for a in arts}), len({a["title"].lower() for a in arts}))


def pick(cfg, groups):
    """Most widely covered first, then newest, with a cap per category so no section fills the page."""
    def rank(g):
        # Press releases come after reported news.
        return (-coverage(g), all(a["own_statement"] for a in g), -max(a["published"] for a in g))
    count, out = {}, []
    for g in sorted(groups, key=rank):
        cat = _feed_category(g)
        if count.get(cat, 0) < cfg["max_local" if cat == "local" else "max_per_category"]:
            count[cat] = count.get(cat, 0) + 1
            out.append(g)
    return out[:cfg["max_stories"]]


def quiet_sections(cfg, chosen, older):
    """Slow sections such as Science can go a day without news. Offer them a few stories from the days before."""
    count = {}
    for g in chosen:
        count[_feed_category(g)] = count.get(_feed_category(g), 0) + 1
    extra = []
    for g in pick(cfg, older):
        cat = _feed_category(g)
        if count.get(cat, 0) < 3:
            count[cat] = count.get(cat, 0) + 1
            extra.append(g)
    return extra


def _feed_category(arts):
    cats = [a["category"] for a in arts]
    return max(sorted(set(cats)), key=cats.count)


def _key(arts):
    raw = PROMPT_VERSION + "|" + "|".join(sorted(f"{a['id']}:{a['title']}" for a in arts))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _story(key, arts, entry):
    drop = set(entry["not_same_event"]) if entry else set()
    arts = sorted((a for a in arts if a["id"] not in drop), key=lambda a: -a["published"])
    rewritten = bool(entry and entry["headline"] and entry["facts"])
    topic = entry["topic"] if entry else _feed_category(arts)
    state = entry["state"] if entry else next((a["state"] for a in arts if a["state"]), "")
    return {
        "id": key, "rewritten": rewritten, "headline": entry["headline"] if rewritten else arts[0]["title"],
        "facts": entry["facts"] if rewritten else [], "topic": "us" if topic == "local" else topic, "state": state or "",
        "published": arts[0]["published"], "outlets": coverage(arts),
        "articles": [{k: a[k] for k in ("id", "source", "url", "title", "published")} for a in arts],
    }


def build(cfg, db, log=print):
    """Returns True if every story could be rewritten, False if the summarizer failed part-way."""
    now = time.time()
    sources = {s["id"]: s for s in cfg["sources"]}
    start = now - cfg["window_hours"] * 3600
    rows = db.execute("SELECT * FROM articles WHERE published >= ? ORDER BY published DESC",
                      (now - cfg["slow_section_hours"] * 3600,))
    arts, titles = [], set()
    for r in rows:
        same = (r["source"], r["title"].lower())
        if r["source"] in sources and same not in titles:
            titles.add(same)
            s = sources[r["source"]]
            arts.append({**dict(r), "source_name": s["name"],
                         "images": [] if s.get("headline_only") else json.loads(r["images"] or "[]"),
                         "headline_only": bool(s.get("headline_only")),
                         "own_statement": s.get("kind") in ("primary", "statements")})
    # A headline-only outlet is linked when others cover the event. Alone, its headline could not be made neutral.
    groups, ok = group(arts, cfg["group_similarity"]), True
    current = [g for g in groups if max(a["published"] for a in g) >= start]
    try:
        groups = merge(cfg, current) + [g for g in groups if g not in current]
    except SummarizerError as e:
        log(f"ERROR: {e}")
        ok = False
    groups = [g for g in groups if not all(a["headline_only"] for a in g)]
    fresh = pick(cfg, [g for g in groups if max(a["published"] for a in g) >= start])
    older = [g for g in groups if max(a["published"] for a in g) < start]
    chosen = {_key(g): g for g in fresh + quiet_sections(cfg, fresh, older)}
    entries = {}
    for k in chosen:
        row = db.execute("SELECT body FROM summaries WHERE key=?", (k,)).fetchone()
        if row:
            entries[k] = json.loads(row["body"])
    todo = {k: [a for a in g if not a["headline_only"]] for k, g in chosen.items() if k not in entries}
    log(f"{len(arts)} articles, {len(chosen)} stories, {len(todo)} to rewrite")
    try:
        for done in summarize(cfg, todo if ok else {}):
            entries.update(done)
            with db:
                for k, e in done.items():
                    db.execute("INSERT OR REPLACE INTO summaries VALUES(?,?,?)", (k, json.dumps(e), now))
            log(f"rewritten {len(entries)} of {len(chosen)}")
    except SummarizerError as e:
        log(f"ERROR: {e}")
        ok = False
    stories = [_story(k, g, entries.get(k)) for k, g in chosen.items()
               if not (k in entries and (entries[k]["skip"] or len(entries[k]["not_same_event"]) == len(g)))]
    stories.sort(key=lambda s: (-s["outlets"], -s["published"]))
    for s in stories:
        s["image"] = None
    if cfg["images"]:
        log(f"photos for {images.add(cfg, stories, {a['id']: a for a in arts})} of {len(stories)} stories")
    if stories:
        save_edition(db, stories, now)
        images.prune(cfg, all_editions(db))
    log(f"edition saved: {len(stories)} stories, {sum(s['rewritten'] for s in stories)} rewritten")
    return ok and bool(stories)
