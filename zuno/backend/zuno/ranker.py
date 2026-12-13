"""Ranking with BM25F, plus result snippets.

BM25 scores a document D for a query Q as a sum over query terms t:

    score(D, Q) = sum_t  IDF(t) * tf' * (k1 + 1) / (tf' + k1)

  IDF(t)  = log(1 + (N - df + 0.5) / (df + 0.5))
            Rare words matter more: "photogrammetry" says more than "page".
  tf'     = how often t is in D, normalised by document length:
            tf / (1 - b + b * len(D) / avg_len)
            Long pages repeat words by accident, so they are scaled down.
  k1      : saturation. The 10th mention of a word adds far less than the 1st.
  b       : how strongly to normalise for length (0 = none, 1 = full).

BM25F ("F" for fields) computes tf' separately for title and body, weights
them (title counts W_TITLE times more), adds them, THEN applies saturation.

Final score blends in PageRank (link authority):

    final = BM25F * (1 + PR_WEIGHT * pr_norm)

pr_norm is the page's PageRank scaled to 0..1 on a log scale (PageRank
values are very skewed: a few pages hold most of the rank). BM25F decides
WHETHER a page is about the query; PageRank breaks ties between relevant
pages in favour of the ones the web trusts more. PR_WEIGHT = 0 turns it off.
"""
import math
import re

from . import speller
from .tokenizer import STOPWORDS, analyze, stem, tokenize

K1 = 1.2
B_TITLE, B_BODY = 0.5, 0.75
W_TITLE, W_BODY = 3.0, 1.0
PR_WEIGHT = 0.5


def _stats(conn) -> dict:
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    return {"n_docs": int(meta.get("n_docs", 0)),
            "avg_title": float(meta.get("avg_title", 1)),
            "avg_body": float(meta.get("avg_body", 1))}


def search(conn, query: str, page: int = 1, per_page: int = 10, exact: bool = False) -> dict:
    """Search with spelling correction, the way big engines do it:
      - nothing found but a fix exists -> show results for the fix
        ("Showing results for camera"), and offer the original
      - results found but a fix exists -> keep results, suggest the fix
        ("Did you mean: camera?")
    exact=True turns correction off (the "search instead for ..." link)."""
    res = _search(conn, query, page, per_page)
    if exact:
        return res
    fixed, sure = speller.correct_query(conn, query)
    if not fixed:
        return res
    if sure or res["total"] == 0:
        alt = _search(conn, fixed, page, per_page)
        if alt["total"] > 0:
            alt["corrected_from"] = query
            return alt
    res["suggestion"] = fixed
    return res


def _search(conn, query: str, page: int = 1, per_page: int = 10) -> dict:
    terms = list(dict.fromkeys(analyze(query)))  # unique, keep order
    stats = _stats(conn)
    N = stats["n_docs"]
    if not terms or N == 0:
        return {"query": query, "terms": terms, "total": 0, "results": []}

    scores: dict[int, float] = {}
    matched: dict[int, int] = {}
    for term in terms:
        rows = conn.execute(
            """SELECT p.doc_id, p.tf_title, p.tf_body, s.len_title, s.len_body
               FROM postings p JOIN doc_stats s ON s.doc_id = p.doc_id
               WHERE p.term = ?""", (term,)).fetchall()
        df = len(rows)
        if df == 0:
            continue
        idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
        for doc_id, tf_t, tf_b, len_t, len_b in rows:
            tf = (W_TITLE * tf_t / (1 - B_TITLE + B_TITLE * len_t / stats["avg_title"]) +
                  W_BODY * tf_b / (1 - B_BODY + B_BODY * len_b / stats["avg_body"]))
            scores[doc_id] = scores.get(doc_id, 0.0) + idf * tf * (K1 + 1) / (tf + K1)
            matched[doc_id] = matched.get(doc_id, 0) + 1

    # Coordination bonus: pages matching ALL query words beat pages matching one.
    for doc_id in scores:
        scores[doc_id] *= (1 + matched[doc_id]) / (1 + len(terms))

    # Blend in PageRank.
    pr = _pagerank_norm(conn, list(scores), N)
    bm25 = dict(scores)
    for doc_id in scores:
        scores[doc_id] *= 1 + PR_WEIGHT * pr.get(doc_id, 0.0)

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    total = len(ranked)
    window = ranked[(page - 1) * per_page: page * per_page]

    results = []
    for doc_id, score in window:
        row = conn.execute("SELECT url, title, body FROM pages WHERE id = ?", (doc_id,)).fetchone()
        results.append({
            "id": doc_id,
            "url": row["url"],
            "title": highlight(row["title"] or row["url"], set(terms)),
            "snippet": highlight(make_snippet(row["body"] or "", set(terms)), set(terms)),
            "score": round(score, 4),
            "bm25": round(bm25[doc_id], 4),
            "pagerank": round(pr.get(doc_id, 0.0), 4),
        })
    return {"query": query, "terms": terms, "total": total, "page": page,
            "per_page": per_page, "results": results}


def _pagerank_norm(conn, doc_ids: list[int], n_docs: int) -> dict[int, float]:
    """PageRank mapped to 0..1 on a log scale.
    An 'average' page has PR = 1/N; we measure how many times above average a page is."""
    if not doc_ids:
        return {}
    max_pr = conn.execute("SELECT MAX(score) FROM pagerank").fetchone()[0]
    if not max_pr:
        return {}
    top = math.log1p(max_pr * n_docs)
    out = {}
    for i in range(0, len(doc_ids), 900):  # SQLite caps the number of ? placeholders
        chunk = doc_ids[i:i + 900]
        q = f"SELECT doc_id, score FROM pagerank WHERE doc_id IN ({','.join('?' * len(chunk))})"
        for doc_id, pr in conn.execute(q, chunk):
            out[doc_id] = math.log1p(pr * n_docs) / top if top else 0.0
    return out


def make_snippet(body: str, terms: set[str], width: int = 30) -> str:
    """Pick the run of `width` words containing the most query-term hits."""
    words = body.split()
    if not words:
        return ""
    hits = [1 if stem(w.lower().strip(".,;:!?()\"'")) in terms else 0 for w in words]
    # prefix[i] = number of hits in words[:i]  ->  hits in any window in O(1)
    prefix = [0]
    for h in hits:
        prefix.append(prefix[-1] + h)
    best_start, best = 0, -1
    for start in range(0, max(1, len(words) - width + 1)):
        count = prefix[min(start + width, len(words))] - prefix[start]
        if count > best:
            best, best_start = count, start
    chunk = " ".join(words[best_start: best_start + width])
    prefix = "… " if best_start > 0 else ""
    suffix = " …" if best_start + width < len(words) else ""
    return prefix + chunk + suffix


_WORD = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?")


def highlight(text: str, terms: set[str]) -> list[dict]:
    """Split text into segments [{text, hit}] so the UI can bold matches
    without the backend ever sending raw HTML (avoids XSS)."""
    segs, last = [], 0
    for m in _WORD.finditer(text):
        w = m.group().lower()
        if w not in STOPWORDS and stem(w) in terms:
            if m.start() > last:
                segs.append({"text": text[last:m.start()], "hit": False})
            segs.append({"text": m.group(), "hit": True})
            last = m.end()
    if last < len(text):
        segs.append({"text": text[last:], "hit": False})
    return segs


__all__ = ["search", "make_snippet", "highlight", "tokenize"]
