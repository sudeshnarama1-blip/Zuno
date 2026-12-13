"""SQLite storage.

pages     : one row per crawled page (the "document store")
links     : the web graph (src -> dst), kept for PageRank later
postings  : the INVERTED INDEX: term -> (doc, how often in title, how often in body)
doc_stats : document lengths, needed by BM25's length normalisation
frontier  : the crawler's to-do list, saved so crawls can resume
url_alias : other URLs that lead to a stored page (/ vs /index.html, redirects)
pagerank  : link-based importance of each page (see pagerank.py)
vocab, spell_deletes : the spelling dictionary (see speller.py)
bigrams   : word pairs, for autocomplete (see autocomplete.py)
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
CREATE TABLE IF NOT EXISTS frontier (
    url    TEXT PRIMARY KEY,
    depth  INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'   -- queued | done | skipped | failed | robots
);
CREATE INDEX IF NOT EXISTS idx_frontier_status ON frontier(status);
CREATE TABLE IF NOT EXISTS url_alias (
    url    TEXT PRIMARY KEY,
    doc_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pagerank (
    doc_id INTEGER PRIMARY KEY,
    score  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS vocab (
    word TEXT PRIMARY KEY,
    freq INTEGER NOT NULL           -- number of pages containing the word
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS spell_deletes (
    del  TEXT NOT NULL,             -- a word with 0-2 letters deleted (see speller.py)
    word TEXT NOT NULL,
    PRIMARY KEY (del, word)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bigrams (
    w1   TEXT NOT NULL,
    w2   TEXT NOT NULL,
    freq INTEGER NOT NULL,          -- number of pages where w2 directly follows w1
    PRIMARY KEY (w1, w2)
) WITHOUT ROWID;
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
