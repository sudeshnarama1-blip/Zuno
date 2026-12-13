"""SQLite storage.

pages     : one row per crawled page (the "document store")
links     : the web graph (src -> dst), kept for PageRank later
postings  : the INVERTED INDEX: term -> (doc, how often in title, how often in body)
doc_stats : document lengths, needed by BM25's length normalisation
"""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id          INTEGER PRIMARY KEY,
    url         TEXT UNIQUE NOT NULL,
    title       TEXT,
    body        TEXT,
    content_hash TEXT,
    fetched_at  TEXT,
    depth       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_pages_hash ON pages(content_hash);
CREATE TABLE IF NOT EXISTS links (
    src INTEGER NOT NULL,
    dst TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS postings (
    term     TEXT NOT NULL,
    doc_id   INTEGER NOT NULL,
    tf_title INTEGER NOT NULL,
    tf_body  INTEGER NOT NULL,
    PRIMARY KEY (term, doc_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS doc_stats (
    doc_id    INTEGER PRIMARY KEY,
    len_title INTEGER NOT NULL,
    len_body  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "index.db"


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn
