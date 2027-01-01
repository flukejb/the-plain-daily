import copy
import json
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from plaindaily import __main__ as cli
from plaindaily import checks, config, edition, feeds, group, images, store, summarize, web

RSS = b"""<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item><title>Council votes 5-2 &amp; adjourns</title><link>https://x.test/a?utm_source=rss&amp;id=3#top</link>
<description>&lt;p&gt;Short.&lt;/p&gt;</description><content:encoded><![CDATA[<p>The council voted.</p><script>bad()</script><p>It adjourned.</p>]]></content:encoded>
<pubDate>Mon, 28 Dec 2026 12:00:00 GMT</pubDate></item>
<item><title>Opinion: The vote was a mistake</title><link>https://x.test/b</link></item>
<item><title>Why it matters</title><link>https://x.test/opinion/2026/c</link></item>
<item><title>Tagged</title><link>https://x.test/d</link><category>Commentary</category></item>
<item><title>Bad link</title><link>javascript:alert(1)</link></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom item</title><link rel="self" href="https://x.test/self"/>
<link href="https://x.test/e"/><updated>2026-12-28T12:00:00Z</updated><summary>Text</summary></entry></feed>"""


def art(i, title, text="", source="s1", category="us", state=None, age=1):
    return {"id": i, "source": source, "source_name": source, "url": f"https://x.test/{i}", "title": title, "text": text,
            "published": time.time() - age * 3600, "category": category, "state": state}


def entry(gid, **kw):
    return {"group": gid, "headline": "Council votes to repair bridge", "topic": "us", "state": "", "not_same_event": [],
            "skip": False, "facts": [{"kind": "done", "who": "The council", "what": "Voted 5-2.", "articles": ["a"]}], **kw}


class Feeds(unittest.TestCase):
    def test_rss(self):
        items, opinion = feeds.parse(RSS)
        self.assertEqual(opinion, 3)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Council votes 5-2 & adjourns")
        self.assertEqual(items[0]["url"], "https://x.test/a?id=3")
        self.assertEqual(items[0]["text"], "The council voted. It adjourned.")
        self.assertEqual(items[0]["published"], 1798459200)

    def test_html_entity_and_excluded_url(self):
        data = RSS.replace(b"Council votes", b"Pe&ntilde;a votes").replace(b"/a?", b"/skip/a?")
        self.assertEqual(feeds.parse(data)[0][0]["title"], "Pe\u00f1a votes 5-2 & adjourns")
        self.assertEqual(feeds.parse(data, ["/skip/"])[0], [])

    def test_atom(self):
        items, _ = feeds.parse(ATOM)
        self.assertEqual((items[0]["url"], items[0]["published"]), ("https://x.test/e", 1798459200))

    def test_news_slugs_are_kept(self):
        for path in ("/us/shopping-mall-fire", "/news/letters-found-in-attic", "/world/columns-of-tanks"):
            self.assertFalse(feeds.is_opinion("https://x.test" + path, "Title", []))


PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 800, 450)


class Images(unittest.TestCase):
    def test_pictures_from_feed(self):
        data = b"""<rss xmlns:media="http://search.yahoo.com/mrss/"><item><title>T</title><link>https://x.test/a</link>
        <media:content url="https://x.test/big.jpg" medium="image" width="1024"/><media:credit role="author">Writer</media:credit>
        <media:credit>Pat Lee/AP</media:credit><media:thumbnail url="https://x.test/t.jpg" width="90"/>
        <media:content url="https://x.test/v.mp4" type="video/mp4"/><enclosure url="http://x.test/plain.jpg" type="image/jpeg"/>
        <description>&lt;img src='undefined'&gt;&lt;img src='https://x.test/tracking/pixel.png'&gt;&lt;img src='https://x.test/i.jpg' alt='A road'&gt;</description>
        </item></rss>"""
        self.assertEqual(feeds.parse(data)[0][0]["images"], [
            {"url": "https://x.test/big.jpg", "width": 1024, "alt": "", "credit": "Pat Lee/AP"},
            {"url": "https://x.test/i.jpg", "width": 0, "alt": "A road", "credit": "Pat Lee/AP"}])

    def test_image_credit_in_text_and_stock_pictures(self):
        item = "<item><title>T</title><link>https://x.test/%s</link><description>&lt;img src='https://x.test/%s.jpg' alt='%s'&gt; Words. %s</description></item>"
        data = ("<rss>" + item % ("a", "a", "A road", "(Image credit: Pat Lee/AP)") + item % ("b", "b", "police lights adobe stock", "") + "</rss>").encode()
        a, b = feeds.parse(data)[0]
        self.assertEqual((a["text"], a["images"][0]["credit"]), ("Words.", "Pat Lee/AP"))
        self.assertEqual(b["images"], [])

    def test_measure(self):
        jpg = b"\xff\xd8\xff\xe0\0\x04ab\xff\xc2\0\x11\x08" + struct.pack(">HH", 450, 800) + b"\0" * 9
        vp8x = b"RIFF\0\0\0\0WEBPVP8X\x0a\0\0\0\0\0\0\0" + (799).to_bytes(3, "little") + (449).to_bytes(3, "little")
        vp8 = b"RIFF\0\0\0\0WEBPVP8 \0\0\0\0\0\0\0\x9d\x01\x2a" + struct.pack("<HH", 800, 450)
        vp8l = b"RIFF\0\0\0\0WEBPVP8L\0\0\0\0\x2f" + (799 | 449 << 14).to_bytes(4, "little")
        for data, kind in ((PNG, "png"), (jpg, "jpg"), (vp8x, "webp"), (vp8, "webp"), (vp8l, "webp")):
            self.assertEqual(images.measure(data), (kind, 800, 450))
        for data in (b"<svg/>", b"", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"):
            self.assertIsNone(images.measure(data))

    def test_home_network_addresses_are_refused(self):
        with mock.patch("urllib.request.getproxies", return_value={}):
            for url in ("http://x.test/a.jpg", "https://127.0.0.1/a.jpg", "https://192.168.1.1/a.jpg", "https://[::1]/a.jpg"):
                with self.assertRaises(OSError):
                    images._check_address(url)

    def test_same_picture_is_used_once(self):
        with tempfile.TemporaryDirectory() as d:
            story = lambda i: {"facts": [], "articles": [{"id": i, "source": "npr"}]}
            arts = {i: {"images": [{"url": u, "width": 0, "alt": "", "credit": ""}]} for i, u in (("a", "u1"), ("b", "u1"), ("c", "bad"))}
            stories = [story("a"), story("b"), story("c")]
            def fake(url, folder):
                if url == "bad":
                    raise ValueError("broken")
                return "0" * 16 + ".png", 800, 450
            with mock.patch.object(images, "download", fake):
                self.assertEqual(images.add({"data_dir": Path(d)}, stories, arts), 1)
            self.assertEqual([bool(s["image"]) for s in stories], [True, False, False])

    def test_database_from_earlier_version_is_upgraded(self):
        with tempfile.TemporaryDirectory() as d:
            old = sqlite3.connect(Path(d) / "news.db")
            old.execute("CREATE TABLE articles(id TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, text TEXT,"
                        " published REAL, seen REAL, category TEXT, state TEXT)")
            old.execute("INSERT INTO articles VALUES('a','npr','u','t','x',1,1,'us',NULL)")
            old.commit()
            old.close()
            db = store.connect({"data_dir": Path(d)})
            self.assertEqual(db.execute("SELECT images FROM articles").fetchone()[0], "[]")
            db.close()


class Grouping(unittest.TestCase):
    def test_same_event_joined_and_others_apart(self):
        arts = [art("1", "Senate passes farm bill in 61-38 vote", "The Senate passed the farm bill on Monday."),
                art("2", "Farm bill clears Senate, 61-38", "Senators voted for the farm bill Monday.", "s2"),
                art("3", "Packers sign quarterback", "Green Bay signed a quarterback."),
                art("4", "Quake of magnitude 6.1 hits Chile", "An earthquake struck northern Chile."),
                art("5", "Hospital opens new wing in Madison", "The hospital opened a wing.")]
        got = sorted(sorted(a["id"] for a in g) for g in group.group(arts, 0.34))
        self.assertEqual(got, [["1", "2"], ["3"], ["4"], ["5"]])


class Checks(unittest.TestCase):
    source = "Mayor Lee said “We will open it on Friday.” Three people and 1,200 cars crossed."

    def test_good(self):
        self.assertEqual(checks.problems('"We will open it on Friday," Lee said. 3 people, 1200 cars.', self.source, ["slammed"]), [])

    def test_bad_quote_number_and_word(self):
        self.assertEqual(len(checks.problems('Lee slammed it: "We will never open." 45 cars.', self.source, ["slammed"])), 3)

    def test_loaded_word_allowed_in_quote(self):
        self.assertEqual(checks.problems('"a shocking bill"', "He called it a shocking bill", ["shocking"]), [])


class Summaries(unittest.TestCase):
    def setUp(self):
        self.cfg = {"summarizer": "fake", "stories_per_call": 8, "loaded_words": ["slammed"]}
        self.groups = {"g": [art("a", "Council votes 5-2 to repair bridge"), art("b", "Other event")]}

    def run_with(self, *answers):
        fake = mock.Mock(side_effect=[{"entries": a} for a in answers])
        with mock.patch.dict(summarize.BACKENDS, fake=fake):
            return list(summarize.summarize(self.cfg, self.groups))[0]["g"], fake

    def test_retry_then_keep(self):
        bad = entry("g", headline="Council slammed over bridge")
        got, fake = self.run_with([bad], [entry("g")])
        self.assertEqual(got["headline"], "Council votes to repair bridge")
        self.assertIn("loaded word: slammed", fake.call_args_list[1].args[2])

    def test_unsupported_fact_is_dropped(self):
        facts = entry("g")["facts"] + [
            {"kind": "done", "who": "", "what": "It cost $9 million.", "articles": ["a"]},
            {"kind": "said", "who": "", "what": "It is needed.", "articles": ["a"]},
            {"kind": "done", "who": "", "what": "Made up.", "articles": ["zzz"]}]
        got, _ = self.run_with([entry("g", facts=facts)], [entry("g", facts=facts)])
        self.assertEqual([f["what"] for f in got["facts"]], ["Voted 5-2."])

    def test_press_release_cannot_be_reported_as_fact(self):
        self.groups["g"][0]["own_statement"] = True
        got, fake = self.run_with([entry("g")], [entry("g")])
        self.assertEqual(got["facts"], [])
        self.assertIn("press release", fake.call_args_list[1].args[2])

    def test_command_contract(self):
        with tempfile.TemporaryDirectory() as d:
            prog = Path(d) / "s"
            cfg = {"summary_command": str(prog), "call_timeout_seconds": 10}
            prog.write_text("#!/bin/sh\ncat\n")
            prog.chmod(0o755)
            self.assertEqual(summarize.command(cfg, "s", "u", {}), {"system": "s", "user": "u", "schema": {}})
            for body, message in (("echo Not signed in >&2; exit 1", "Not signed in"), ("echo hello", "JSON")):
                prog.write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\n")
                with self.assertRaisesRegex(summarize.SummarizerError, message):
                    summarize.command(cfg, "s", "u", {})
            prog.unlink()
            with self.assertRaisesRegex(summarize.SummarizerError, "cannot run"):
                summarize.command(cfg, "s", "u", {})

    def test_check_command_reaches_the_summarizer(self):
        reply = {"entries": [entry("test", facts=[])]}
        with tempfile.TemporaryDirectory() as d:
            prog = Path(d) / "s"
            prog.write_text(f"#!/bin/sh\ncat >/dev/null\ncat <<'END'\n{json.dumps(reply)}\nEND\n")
            prog.chmod(0o755)
            cfg = {**config.load(), "summary_command": str(prog)}
            with mock.patch.object(config, "load", return_value=cfg), mock.patch("sys.argv", ["plaindaily", "check"]), \
                    mock.patch("builtins.print") as out:
                self.assertEqual(cli.main(), 0)
        self.assertIn("Summaries OK", out.call_args.args[0])

    def test_merge_ignores_bad_ids(self):
        fake = lambda *a: {"same_event": [["0", "2", "99", "x"], ["2", "1"]]}
        with mock.patch.dict(summarize.BACKENDS, fake=fake):
            got = summarize.merge({"summarizer": "fake"}, [[art("a", "A")], [art("b", "B")], [art("c", "C")]])
        self.assertEqual([[a["id"] for a in g] for g in got], [["a", "c"], ["b"]])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = config.load()
        self.cfg.update(data_dir=Path(self.tmp.name), summarizer="none", listen_host="127.0.0.1", listen_port=0)
        self.db = store.connect(self.cfg)
        self.addCleanup(self.db.close)

    def add(self, a):
        with self.db:
            self.db.execute("INSERT INTO articles(id, source, url, title, text, published, seen, category, state)"
                            " VALUES(?,?,?,?,?,?,?,?,?)",
                            (a["id"], a["source"], a["url"], a["title"], a["text"], a["published"], time.time(), a["category"], a["state"]))

    def test_falls_back_to_outlet_headlines_and_escapes(self):
        self.add(art("a", "<script>alert(1)</script> Vote", source="bbc"))
        self.add(art("b", "Too old story", source="bbc", age=100))
        self.add(art("c", "Paywalled alone", source="wsj"))
        self.assertTrue(edition.build(self.cfg, self.db, log=lambda m: None))
        _, built, stories = store.latest_edition(self.db)
        self.assertEqual(len(stories), 1)
        html = web.Site(self.cfg).home(built, stories, 24)
        self.assertNotIn("<script>", html)
        self.assertIn("Not rewritten yet", html)

    def test_quiet_section_gets_older_story_marked_apart(self):
        self.add(art("a", "Probe reaches asteroid", source="npr", category="science", age=40))
        self.add(art("b", "Council votes", source="npr"))
        edition.build(self.cfg, self.db, log=lambda m: None)
        _, built, stories = store.latest_edition(self.db)
        site = web.Site(self.cfg)
        self.assertNotIn("asteroid", site.home(built, stories, 24))
        self.assertIn("From the days before", site.category(built, stories, 24, "science"))

    def test_failed_call_keeps_finished_work(self):
        self.cfg.update(summarizer="fake", stories_per_call=1)
        self.add(art("a", "Council votes 5-2 to repair bridge", source="bbc"))
        self.add(art("b", "Quake hits Chile", source="bbc", age=2))
        def fake(cfg, system, user, schema):
            if schema is summarize.MERGE_SCHEMA:
                return {"same_event": []}
            gid = json.loads(user)["groups"][0]
            if gid["articles"][0]["id"] == "a":
                return {"entries": [entry(gid["group"])]}
            raise summarize.SummarizerError("usage limit")
        with mock.patch.dict(summarize.BACKENDS, fake=fake):
            self.assertFalse(edition.build(self.cfg, self.db, log=lambda m: None))
        stories = store.latest_edition(self.db)[2]
        self.assertEqual(sorted(s["rewritten"] for s in stories), [False, True])

    def test_state_picker_appears_with_second_state(self):
        self.assertNotIn("<select", web.Site(self.cfg).category(None, [], 24, "local", "WI"))
        cfg = copy.deepcopy(self.cfg)
        cfg["sources"][0]["feeds"].append({"url": "https://x.test/mn", "category": "local", "state": "MN"})
        self.assertIn("Minnesota", web.Site(cfg).category(None, [], 24, "local", "WI"))

    def test_server(self):
        servers = []
        real = web.ThreadingHTTPServer
        def capture(*a):
            servers.append(real(*a))
            return servers[0]
        with mock.patch.object(web, "ThreadingHTTPServer", capture), mock.patch("builtins.print"):
            t = threading.Thread(target=web.serve, args=(self.cfg,), daemon=True)
            t.start()
            while not servers:
                time.sleep(0.01)
            base = f"http://127.0.0.1:{servers[0].server_port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for path in ("/", "/world", "/local/WI", "/local?state=wi", "/sources", "/healthz", "/static/style.css"):
                self.assertEqual(opener.open(base + path).status, 200, path)
            folder = self.cfg["data_dir"] / "images"
            folder.mkdir()
            (folder / ("a" * 16 + ".png")).write_bytes(PNG)
            self.assertEqual(opener.open(f"{base}/img/{'a' * 16}.png").headers["Content-Type"], "image/png")
            for path in ("/nope", "/img/../news.db", "/img/" + "b" * 16 + ".jpg", "/static/../config.py", "/local/ZZ"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    opener.open(base + path)
                self.assertEqual(e.exception.code, 404)
                e.exception.close()
            jar = urllib.request.HTTPCookieProcessor()
            keep = urllib.request.build_opener(urllib.request.ProxyHandler({}), jar)
            page = keep.open(base + "/theme?to=dark&back=%2Fworld%3Fhours%3D12")
            self.assertEqual(page.url, base + "/world?hours=12")
            self.assertIn('data-theme="dark"', page.read().decode())
            self.assertEqual(keep.open(base + "/theme?to=light&back=//evil.test").url, base + "/")
            self.cfg["allowed_networks"].clear()
            servers[0].shutdown()
            servers[0].server_close()


if __name__ == "__main__":
    unittest.main()
