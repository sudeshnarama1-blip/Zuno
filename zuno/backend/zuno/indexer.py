"""Build the inverted index from stored pages.

A normal ("forward") index maps  document -> words.
An INVERTED index flips it:      word -> list of documents containing it.
That flip is what makes search fast: for a query we only touch the
posting lists of the query's words, never every page.

We store two term counts per (term, doc): one for the title and one for the
body, so the ranker can weight title matches more (BM25F).
"""
from collections import Counter

from .tokenizer import analyze


def build_index(conn, log=print) -> dict:
    """(Re)build the index for every page that isn't indexed yet."""
    pending = conn.execute(
        "SELECT id, title, body FROM pages WHERE id NOT IN (SELECT doc_id FROM doc_stats)"
    ).fetchall()
    for n, page in enumerate(pending, 1):
        title_terms = analyze(page["title"] or "")
        body_terms = analyze(page["body"] or "")
        tf_title, tf_body = Counter(title_terms), Counter(body_terms)
        rows = [(t, page["id"], tf_title.get(t, 0), tf_body.get(t, 0))
                for t in set(tf_title) | set(tf_body)]
        conn.executemany(
            "INSERT OR REPLACE INTO postings (term, doc_id, tf_title, tf_body) VALUES (?,?,?,?)", rows)
        conn.execute("INSERT OR REPLACE INTO doc_stats VALUES (?,?,?)",
                     (page["id"], len(title_terms), len(body_terms)))
        if n % 100 == 0:
            log(f"  indexed {n}/{len(pending)}")
    # Collection-wide statistics BM25 needs.
    n_docs, avg_title, avg_body = conn.execute(
        "SELECT COUNT(*), AVG(len_title), AVG(len_body) FROM doc_stats").fetchone()
    stats = {"n_docs": n_docs or 0, "avg_title": avg_title or 1.0, "avg_body": avg_body or 1.0}
    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                     [(k, str(v)) for k, v in stats.items()])
    conn.commit()
    n_terms = conn.execute("SELECT COUNT(DISTINCT term) FROM postings").fetchone()[0]
    log(f"Indexed {len(pending)} new pages. Total: {stats['n_docs']} pages, {n_terms} unique terms.")
    return stats
