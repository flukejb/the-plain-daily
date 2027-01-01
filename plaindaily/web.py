"""The web pages. Plain server-rendered HTML, no JavaScript needed, no outside requests."""
import ipaddress
import re
import time
from datetime import datetime
from html import escape as esc
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from zoneinfo import ZoneInfo

from . import store
from .config import CATEGORIES, LEANS, STATES, local_states

STATIC = Path(__file__).parent / "static"
FILES = {"style.css": "text/css; charset=utf-8", "public-sans.woff2": "font/woff2", "icon.svg": "image/svg+xml"}
THEMES = {"auto": "Auto", "light": "Light", "dark": "Dark"}
CSP = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


class Site:
    """Pages for one request. The theme comes from a cookie; "auto" follows the device."""

    def __init__(self, cfg, theme="auto", here="/"):
        self.theme, self.here = theme, here
        self.cfg, self.tz = cfg, ZoneInfo(cfg["timezone"])
        self.sources = {s["id"]: s for s in cfg["sources"]}
        self.states = local_states(cfg)

    # Pieces

    def clock(self, ts):
        d = datetime.fromtimestamp(ts, self.tz)
        today = datetime.now(self.tz).date()
        t = d.strftime("%I:%M %p").lstrip("0")
        return t if d.date() == today else f"{d.strftime('%a')} {t}"

    def source_name(self, sid):
        return self.sources.get(sid, {}).get("name", sid)

    def outlets(self, story):
        names = list(dict.fromkeys(self.source_name(a["source"]) for a in story["articles"]))
        shown = ", ".join(names[:3])
        return shown + (f" and {len(names) - 3} more" if len(names) > 3 else "")

    def meta(self, story):
        return f'<p class="meta">{esc(self.outlets(story))}<span>{esc(self.clock(story["published"]))}</span></p>'

    def raw_note(self, story):
        return "" if story["rewritten"] else '<p class="raw">Outlet\'s own headline. Not rewritten yet.</p>'

    def ledger(self, story, limit=None):
        """The heart of the page: who on the left, what they said or did on the right."""
        rows = []
        for f in story["facts"][:limit]:
            who = f["who"].strip()
            label = f'{esc(who)} <i>said</i>' if f["kind"] == "said" else esc(who) or "<i>What happened</i>"
            rows.append(f'<div class="row {f["kind"]}"><dt>{label}</dt><dd>{esc(f["what"])}</dd></div>')
        return f'<dl class="ledger">{"".join(rows)}</dl>' if rows else ""

    def photo(self, story, credit=False, big=False):
        p = story.get("image")
        if not p:
            return ""
        by = f"{p['credit']}, via {self.source_name(p['source'])}" if p["credit"] else self.source_name(p["source"])
        img = (f'<img src="/img/{p["file"]}" width="{p["width"]}" height="{p["height"]}" alt="{esc(p["alt"])}"'
               f'{"" if big else " loading=lazy"}>')
        note = f"<figcaption>Photo: {esc(by)}</figcaption>" if credit else ""
        return f'<figure class="photo{" tiny" if p["width"] < 600 else ""}">{img}{note}</figure>'

    def full(self, story, limit=3, tag="h3"):
        more = len(story["facts"]) - limit
        link = f'<a class="more" href="/story/{story["id"]}">{plural(more, "more statement")}</a>' if more > 0 else ""
        lead, photo = tag == "h2", self.photo(story, credit=True, big=tag == "h2")
        return (f'<article class="story{" pic" if photo and not lead else ""}">{"" if lead else photo}<div>'
                f'<{tag}><a href="/story/{story["id"]}">{esc(story["headline"])}</a></{tag}>{photo if lead else ""}'
                f'{self.raw_note(story)}{self.ledger(story, limit)}{link}{self.meta(story)}</div></article>')

    def brief(self, story):
        photo = self.photo(story)
        return (f'<li{" class=pic" if photo else ""}>{photo}<div><a href="/story/{story["id"]}">{esc(story["headline"])}</a>'
                f'{self.raw_note(story)}{self.meta(story)}</div></li>')

    def page(self, title, body, current="", hours=None, built=None, path="/"):
        q = "?hours=12" if hours == 12 else ""
        links = [("/", "Top stories", "")] + [
            (f"/local/{self.cfg['default_state']}" if c == "local" else f"/{c}",
             STATES[self.cfg["default_state"]] if c == "local" and len(self.states) < 2 else n, c)
            for c, n in CATEGORIES]
        nav = "".join(f'<a href="{h}{q}"{" aria-current=page" if c == current else ""}>{esc(n)}</a>'
                      for h, n, c in links)
        switch = ""
        if hours:
            both = "".join(f'<a href="{path}{"?hours=12" if h == 12 else ""}"'
                           f'{" aria-current=true" if h == hours else ""}>{h} hours</a>' for h in (12, 24))
            switch = f'<div class="window"><span>Last</span>{both}</div>'
        switch += '<div class="window" role="group" aria-label="Page colors">' + "".join(
            f'<a href="/theme?to={t}&amp;back={esc(quote(self.here, safe=""))}"{" aria-current=true" if t == self.theme else ""}>{n}</a>'
            for t, n in THEMES.items()) + "</div>"
        when = "No edition yet"
        if built:
            d = datetime.fromtimestamp(built, self.tz)
            when = f"{d.strftime('%A, %B')} {d.day}. Updated {self.clock(built)}"
        name = esc(self.cfg["site_name"])
        return f"""<!doctype html>
<html lang="en" data-theme="{self.theme}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · {name}</title><link rel="icon" href="/static/icon.svg"><link rel="stylesheet" href="/static/style.css"></head>
<body><a class="skip" href="#main">Skip to the news</a>
<header><div class="top"><a class="brand" href="/{q}">{name}</a><p>{esc(when)}</p><div class="controls">{switch}</div></div></header>
<nav aria-label="Sections"><div>{nav}</div></nav>
<main id="main">{body}</main>
<footer><p>Statements are written by AI from the outlets' own feeds, then checked by code for quotes, numbers and loaded words.
It can still make mistakes. Open the original articles to check.</p><p><a href="/sources">Sources and feed status</a></p></footer></body></html>"""

    # Pages

    def recent(self, built, stories, hours):
        """Count from when the edition was written, so the page does not empty out during the day."""
        return [s for s in stories if s["published"] >= (built or 0) - hours * 3600]

    def stale(self, built):
        if built and time.time() - built > 30 * 3600:
            return (f'<p class="notice">This edition is from {esc(self.clock(built))}. The morning update has not run since. '
                    'See the README, "If something is wrong".</p>')
        return ""

    def home(self, built, stories, hours):
        stories = self.recent(built, stories, hours)
        if not stories:
            text = ("No stories in the last 12 hours. <a href='/'>See the last 24 hours</a>." if built and hours == 12 else
                    "There is no edition yet. It is built each morning, or when you run the update by hand.")
            return self.page("Top stories", f'{self.stale(built)}<p class="empty">{text}</p>', "", hours, built)
        lead, rest = stories[0], stories[1:7]
        used = {s["id"] for s in stories[:7]}
        body = (f'{self.stale(built)}<h1 class="sr">Top stories</h1><section class="lead">{self.full(lead, 5, "h2")}'
                f'<ol class="briefs">{"".join(self.brief(s) for s in rest)}</ol></section><div class="sections">')
        for cat, name in CATEGORIES:
            st = self.cfg["default_state"]
            mine = [s for s in self.section(stories, cat, st) if s["id"] not in used
                    and not (cat == "us" and s["state"] == st)][:4]  # home-state news has its own block
            if mine:
                href = f"/local/{st}" if cat == "local" else f"/{cat}"
                used |= {s["id"] for s in mine}
                body += (f'<section><h2><a href="{href}{"?hours=12" if hours == 12 else ""}">'
                         f'{esc(STATES[st] if cat == "local" else name)}</a></h2>'
                         f'<ul class="briefs">{"".join(self.brief(s) for s in mine)}</ul></section>')
        return self.page("Top stories", body + "</div>", "", hours, built)

    @staticmethod
    def section(stories, cat, state=None):
        return [s for s in stories if (s["state"] == state if cat == "local" else s["topic"] == cat)]

    def category(self, built, stories, hours, cat, state=None):
        name = STATES[state] if cat == "local" else dict(CATEGORIES)[cat]
        every = self.section(stories, cat, state)
        mine = self.recent(built, every, hours)
        older = [s for s in every if s not in self.recent(built, every, 24)] if hours == 24 else []
        picker = ""
        if cat == "local" and len(self.states) > 1:
            opts = "".join(f'<option value="{s}"{" selected" if s == state else ""}>{STATES[s]}</option>' for s in self.states)
            picker = (f'<form class="picker" action="/local"><label for="st">State</label>'
                      f'<select id="st" name="state">{opts}</select><button>Show</button></form>')
        body = f'{self.stale(built)}<div class="head"><h1>{esc(name)}</h1><p>{"1 story" if len(mine) == 1 else f"{len(mine)} stories"}</p>{picker}</div>'
        body += f'<div class="list">{"".join(self.full(s) for s in mine)}</div>' if mine else \
            f'<p class="empty">No {esc(name)} stories in the last {hours} hours.</p>'
        if older:
            body += f'<h2 class="older">From the days before</h2><div class="list">{"".join(self.full(s) for s in older)}</div>'
        return self.page(name, body, cat, hours, built, f"/local/{state}" if cat == "local" else f"/{cat}")

    def story(self, built, s):
        rows = "".join(
            f'<li><p class="outlet">{esc(self.source_name(a["source"]))}'
            f'<span>{LEANS[self.sources.get(a["source"], {}).get("lean", "unrated")]}</span></p>'
            f'<a href="{esc(a["url"])}" rel="noopener noreferrer">{esc(a["title"])}</a>'
            f'<p class="meta">{esc(self.clock(a["published"]))}</p></li>' for a in s["articles"])
        topic = s["topic"]
        crumbs = f'<a href="/{topic}">{dict(CATEGORIES)[topic]}</a>'
        if s["state"] in self.states:
            crumbs += f' <a href="/local/{s["state"]}">{STATES[s["state"]]}</a>'
        body = (f'<article class="single"><p class="crumbs">{crumbs}</p><h1>{esc(s["headline"])}</h1>{self.raw_note(s)}{self.photo(s, True, True)}'
                f'{self.ledger(s)}<h2>How each outlet put it</h2><ul class="wording">{rows}</ul></article>')
        return self.page(s["headline"], body, topic, None, built)

    def source_page(self, built, status):
        body = ('<div class="head"><h1>Sources</h1></div><p class="intro">Ratings describe where an outlet leans, as published by the '
                'rater linked beside it. Opinion pieces are dropped before anything is written.</p><div class="sources">')
        for s in self.cfg["sources"]:
            lean = LEANS[s.get("lean", "unrated")]
            if s.get("rating_url", "").startswith("https://"):
                lean = f'<a href="{esc(s["rating_url"])}" rel="noopener noreferrer">{lean}</a>'
            feeds = ""
            for f in s["feeds"]:
                st = status.get(f["url"])
                state = "Not checked yet" if not st else f'Failed: {st["error"]}' if st["error"] else \
                    f'{plural(st["items"], "item")} at {self.clock(st["checked"])}'
                where = STATES[f["state"]] if f.get("state") else dict(CATEGORIES)[f["category"]]
                feeds += (f'<li{" class=bad" if st and st["error"] else ""}><b>{esc(where)}</b> {esc(state)}'
                          f'<code>{esc(f["url"])}</code></li>')
            body += f'<section><h2>{esc(s["name"])}</h2><p class="lean">{lean}</p><ul>{feeds}</ul></section>'
        return self.page("Sources", body + "</div>", "sources", None, built)


def serve(cfg):
    allowed = [ipaddress.ip_network(n) for n in cfg["allowed_networks"]]
    store.connect(cfg).close()

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version, timeout = "news", "", 15

        def reply(self, code, body, kind="text/html; charset=utf-8", extra=()):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Content-Security-Policy", CSP),
                         ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), *extra):
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_GET(self):
            ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if not any(ip in n for n in allowed if n.version == ip.version):
                return self.reply(403, "This site only answers on the home network.", "text/plain")
            url = urlsplit(self.path)
            path, query = url.path.rstrip("/") or "/", parse_qs(url.query)
            hours = 12 if query.get("hours") == ["12"] else 24
            if path.startswith("/static/"):
                name = path[8:]
                if name in FILES:
                    return self.reply(200, (STATIC / name).read_bytes(), FILES[name], [("Cache-Control", "max-age=3600")])
                return self.reply(404, "Not found", "text/plain")
            if re.fullmatch(r"/img/[0-9a-f]{16}\.(jpg|png|webp)", path):
                kind = {"jpg": "jpeg"}.get(path.rsplit(".", 1)[1], path.rsplit(".", 1)[1])
                try:
                    data = (cfg["data_dir"] / "images" / path[5:]).read_bytes()
                except OSError:
                    return self.reply(404, "Not found", "text/plain")
                return self.reply(200, data, f"image/{kind}", [("Cache-Control", "max-age=604800")])
            if path == "/local":
                state = query.get("state", [cfg["default_state"]])[0].upper()
                to = state if state in STATES else cfg["default_state"]
                return self.reply(303, "", extra=[("Location", f"/local/{to}")])
            if path == "/theme":
                to, back = query.get("to", ["auto"])[0], query.get("back", ["/"])[0]
                # Only return to a page of this site, never to another address.
                back = back if re.fullmatch(r"/(?!/)[\w/?=&-]*", back, re.A) else "/"
                cookie = f"theme={to if to in THEMES else 'auto'}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly"
                return self.reply(303, "", extra=[("Location", back), ("Set-Cookie", cookie)])
            theme = re.search(r"(?:^|;\s*)theme=(light|dark)(?:;|$)", self.headers.get("Cookie", ""))
            site = Site(cfg, theme.group(1) if theme else "auto", self.path)
            db = store.connect(cfg)
            try:
                _, built, stories = store.latest_edition(db)
                status = {r["url"]: r for r in db.execute("SELECT * FROM feeds")} if path == "/sources" else {}
            finally:
                db.close()
            if path == "/healthz":
                return self.reply(200, f"ok stories={len(stories)} built={int(built or 0)}\n", "text/plain")
            if path == "/":
                return self.reply(200, site.home(built, stories, hours))
            if path == "/sources":
                return self.reply(200, site.source_page(built, status))
            if re.fullmatch(r"/local/[A-Z]{2}", path) and path[7:] in STATES:
                return self.reply(200, site.category(built, stories, hours, "local", path[7:]))
            if path[1:] in dict(CATEGORIES):
                return self.reply(200, site.category(built, stories, hours, path[1:]))
            story = next((s for s in stories if path == f"/story/{s['id']}"), None)
            if story:
                return self.reply(200, site.story(built, story))
            self.reply(404, site.page("Not found", '<p class="empty">That page is not in today\'s edition. '
                                      '<a href="/">Go to top stories</a>.</p>', "none", None, built))

        do_HEAD = do_GET

        def log_message(self, fmt, *args):
            pass

    httpd = ThreadingHTTPServer((cfg["listen_host"], cfg["listen_port"]), Handler)
    httpd.daemon_threads = True
    print(f"Serving on http://{cfg['listen_host']}:{cfg['listen_port']}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
