import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles(
  id TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, text TEXT,
  published REAL, seen REAL, category TEXT, state TEXT, images TEXT DEFAULT '[]');
CREATE INDEX IF NOT EXISTS articles_published ON articles(published);
CREATE TABLE IF NOT EXISTS summaries(key TEXT PRIMARY KEY, body TEXT, created REAL);
CREATE TABLE IF NOT EXISTS editions(id INTEGER PRIMARY KEY, built REAL, body TEXT);
CREATE TABLE IF NOT EXISTS feeds(
  url TEXT PRIMARY KEY, source TEXT, checked REAL, last_ok REAL, items INTEGER, error TEXT);
"""


def connect(cfg):
    cfg["data_dir"].mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(cfg["data_dir"] / "news.db", timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    if "images" not in {r["name"] for r in db.execute("PRAGMA table_info(articles)")}:
        db.execute("ALTER TABLE articles ADD COLUMN images TEXT DEFAULT '[]'")  # made by an earlier version
    return db


def prune(db, now=None):
    now = now or time.time()
    with db:
        db.execute("DELETE FROM articles WHERE seen < ?", (now - 7 * 86400,))
        db.execute("DELETE FROM summaries WHERE created < ?", (now - 7 * 86400,))
        db.execute("DELETE FROM editions WHERE id NOT IN (SELECT id FROM editions ORDER BY id DESC LIMIT 7)")


def save_edition(db, stories, built):
    with db:
        db.execute("INSERT INTO editions(built, body) VALUES(?,?)", (built, json.dumps(stories)))


def all_editions(db):
    return [json.loads(r["body"]) for r in db.execute("SELECT body FROM editions")]


def latest_edition(db):
    row = db.execute("SELECT id, built, body FROM editions ORDER BY id DESC LIMIT 1").fetchone()
    return (row["id"], row["built"], json.loads(row["body"])) if row else (0, None, [])
