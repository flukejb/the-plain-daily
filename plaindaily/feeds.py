"""Fetch the feeds, drop opinion pieces, keep the rest."""
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.entities import name2codepoint
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

MAX_BYTES = 6_000_000
MAX_TEXT = 3000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ThePlainDaily/0.1; personal feed reader)",
           "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.5"}
NOT_NEWS_PATH = re.compile(
    r"/(opinions?|commentary|editorials?|columnists?|columns?|op-?eds?|letters|perspectives?|ideas|"
    r"blogs?|horoscopes?|puzzles|crosswords?|podcasts?|shopping|deals|sponsored)(/|$)|/opinion-", re.I)
NOT_NEWS_TITLE = re.compile(
    r"^\s*(opinion|editorial|commentary|column|op-ed|letters?( to the editor)?|perspective|analysis|review|"
    r"sponsored|quiz|horoscopes?)\s*[:|\-–—]", re.I)
NOT_NEWS_TAG = {"opinion", "opinions", "editorial", "editorials", "commentary", "op-ed", "column", "columnists",
                "perspective", "sponsored", "letters to the editor"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "figure"):
            self.skip += 1
        elif tag in ("p", "br", "li", "div", "h2", "h3"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "figure") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def plain(html):
    p = _Text()
    p.feed(html or "")
    p.close()
    return re.sub(r"\s+", " ", unescape("".join(p.out))).strip()


def clean_url(url):
    """Drop fragments and tracking parameters, so one article has one address."""
    u = urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    query = [(k, v) for k, v in parse_qsl(u.query)
             if not k.lower().startswith(("utm_", "at_")) and k.lower() not in ("cmpid", "ftag", "ref", "rss", "source")]
    return urlunsplit((u.scheme, u.netloc.lower(), u.path, urlencode(query), ""))


def parse_date(text):
    if not text:
        return None
    text = text.strip()
    try:
        d = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def is_opinion(url, title, tags):
    return bool(NOT_NEWS_PATH.search(urlsplit(url).path) or NOT_NEWS_TITLE.search(title)
                or NOT_NEWS_TAG & {t.strip().lower() for t in tags})


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _tidy(data):
    """Some feeds use HTML entities such as &ntilde; or stray control bytes, which XML does not allow."""
    def known(m):
        name = m.group(1).decode()
        return m.group(0) if name in ("amp", "lt", "gt", "quot", "apos") or name not in name2codepoint \
            else b"&#%d;" % name2codepoint[name]
    return re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", re.sub(rb"&([A-Za-z][A-Za-z0-9]*);", known, data)).lstrip()


class _Pictures(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            a = dict(attrs)
            self.found.append((a.get("src") or "", a.get("width"), a.get("alt") or ""))


CREDIT = re.compile(r"\s*\(Image credit: ([^()]{1,120})\)")
STOCK = re.compile(r"\b(adobe stock|istock|shutterstock)|\bstock (photo|image|graphic)", re.I)


def pictures(node, html):
    """Photos the feed offers for one item, best first: media tags, then enclosures, then pictures in the text."""
    raw, credit, caption = [], "", ""
    for n in node.iter():
        if not isinstance(n.tag, str):
            continue
        media, name = "search.yahoo.com/mrss" in n.tag, _local(n.tag)
        kind = n.get("type", "") or ("image/" if n.get("medium") == "image" else "")
        if media and name == "credit" and n.get("role") != "author":
            credit = credit or plain(n.text)
        elif media and name == "description":
            caption = caption or plain(n.text)
        elif (media and name == "content" and kind.startswith("image/")) or (media and name == "thumbnail") or \
                (name == "enclosure" and kind.startswith("image/")):
            raw.append((n.get("url") or "", n.get("width"), ""))
    p = _Pictures()
    p.feed(html)
    found = CREDIT.search(plain(html)) if not credit else None
    credit = credit or (found.group(1) if found else "")
    out, seen = [], set()
    for url, width, alt in raw + p.found:
        url = url.strip()
        if url.startswith("https://") and url not in seen and "pixel" not in url and "/tracking/" not in url:
            seen.add(url)
            width = int(width) if str(width or "").isdigit() else 0
            if (width == 0 or width >= 200) and not STOCK.search(f"{alt} {caption} {credit}"):
                out.append({"url": url, "width": width, "alt": (plain(alt) or caption)[:300], "credit": credit[:120]})
    return out[:4]


def parse(data, exclude=()):
    """Return (items, opinion_count). Handles RSS 2.0, RSS 1.0 and Atom."""
    root = ElementTree.fromstring(_tidy(data))
    items, opinion = [], 0
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        got, tags = {}, []
        for child in node:
            name, value = _local(child.tag), (child.text or "").strip()
            if name == "link" and child.get("href"):
                if child.get("rel", "alternate") == "alternate":
                    got.setdefault("link", child.get("href"))
            elif name == "category":
                tags.append(value or child.get("term", ""))
            elif value:
                got.setdefault(name, value)
        title, url = plain(got.get("title")), clean_url(got.get("link") or got.get("guid") or "")
        if not title or not url:
            continue
        if is_opinion(url, title, tags) or any(x in url for x in exclude):
            opinion += 1
            continue
        text = max((plain(got.get(k)) for k in ("encoded", "content", "description", "summary")), key=len)
        when = next((d for d in (parse_date(got.get(k)) for k in ("pubdate", "published", "date", "updated")) if d), None)
        items.append({"title": title, "url": url, "text": CREDIT.sub("", text)[:MAX_TEXT], "published": when,
                      "images": pictures(node, " ".join(got.get(k, "") for k in ("encoded", "content", "description", "summary")))})
    return items, opinion


def fetch(url, timeout=25):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("feed is larger than 6 MB")
    return data


def _one(job):
    source, feed = job
    try:
        items, opinion = parse(fetch(feed["url"]), source.get("exclude_url_contains", ()))
        return source, feed, items, opinion, None if items else "feed has no news items"
    except urllib.error.HTTPError as e:
        return source, feed, [], 0, f"HTTP {e.code}"
    except (OSError, ValueError, ElementTree.ParseError) as e:
        return source, feed, [], 0, f"{type(e).__name__}: {e}"[:200]


def collect(cfg, db):
    """Fetch every feed and store new articles. Returns a list of (feed url, items, opinion dropped, error)."""
    jobs = [(s, f) for s in cfg["sources"] for f in s["feeds"]]
    report = []
    with ThreadPoolExecutor(8) as pool:
        for source, feed, items, opinion, error in pool.map(_one, jobs):
            now = time.time()
            with db:
                for a in items:
                    aid = hashlib.sha256(a["url"].encode()).hexdigest()[:16]
                    when = min(a["published"] or now, now)
                    db.execute(
                        """INSERT INTO articles(id, source, url, title, text, published, seen, category, state, images)
                           VALUES(?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET title=excluded.title, text=excluded.text, images=excluded.images,
                           state=COALESCE(articles.state, excluded.state)""",
                        (aid, source["id"], a["url"], a["title"], a["text"], when, now,
                         feed["category"], feed.get("state"), json.dumps(a["images"])))
                db.execute(
                    """INSERT INTO feeds VALUES(?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET source=excluded.source,
                       checked=excluded.checked, last_ok=COALESCE(excluded.last_ok, feeds.last_ok),
                       items=excluded.items, error=excluded.error""",
                    (feed["url"], source["id"], now, None if error else now, len(items), error))
            report.append((feed["url"], len(items), opinion, error))
    return report
