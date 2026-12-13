"""Run with:  python -m pytest tests  (or python tests/test_engine.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zuno import db
from zuno.crawler import normalize_url, parse_html
from zuno.indexer import build_index
from zuno.pagerank import compute_pagerank, pagerank
from zuno.ranker import search
from zuno.tokenizer import analyze, stem


def test_stem_pairs_match():
    pairs = [("lens", "lenses"), ("grade", "grading"), ("run", "running"),
             ("search", "searches"), ("study", "studies"), ("box", "boxes"),
             ("camera", "cameras"), ("open", "opening"), ("case", "cases")]
    for a, b in pairs:
        assert stem(a) == stem(b), (a, b, stem(a), stem(b))


def test_stopwords_removed():
    assert analyze("The best of the cameras") == ["best", "camera"]


def test_normalize_url():
    assert normalize_url("HTTP://Example.COM:80/a#frag") == "http://example.com/a"
    assert normalize_url("mailto:x@y.z") is None
    assert normalize_url("https://x.com/pic.jpg") is None


def test_parse_drops_scripts_and_resolves_links():
    title, text, links = parse_html(
        "<title>T</title><script>evil()</script><p>Hello</p><a href='/b'>b</a>", "https://x.com/a")
    assert title == "T" and "evil" not in text and links == ["https://x.com/b"]


def test_bm25_ranks_title_match_first(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    docs = [("u1", "Cooking pasta", "boil water add pasta salt " * 5),
            ("u2", "Camera lenses guide", "a prime lens is sharp and fast"),
            ("u3", "Random blog", "i once saw a lens in a shop next to the pasta")]
    for url, title, body in docs:
        conn.execute("INSERT INTO pages (url, title, body) VALUES (?,?,?)", (url, title, body))
    build_index(conn, log=lambda *_: None)
    res = search(conn, "prime lenses")
    assert res["results"][0]["url"] == "u2"
    assert res["total"] == 2


def test_pagerank_hub_wins_and_sums_to_one():
    # 2, 3 and 4 all link to 1; 1 links to 2; 4 is linked by nobody.
    links = {1: {2}, 2: {1}, 3: {1}, 4: {1, 3}}
    rank, _ = pagerank([1, 2, 3, 4], links)
    assert abs(sum(rank.values()) - 1) < 1e-6
    assert max(rank, key=rank.get) == 1
    assert rank[4] == min(rank.values())


def test_pagerank_handles_dangling_pages():
    rank, _ = pagerank([1, 2, 3], {1: {2}, 2: {3}})  # 3 links nowhere
    assert abs(sum(rank.values()) - 1) < 1e-6


def test_pagerank_breaks_ties(tmp_path):
    # Two pages equally relevant to "camera"; the one everyone links to should win.
    conn = db.connect(tmp_path / "t.db")
    pages = [("a", "Camera tips", "camera basics"), ("b", "Camera guide", "camera basics"),
             ("c", "Blog one", "hello world post"), ("d", "Blog two", "another post here")]
    for url, title, body in pages:
        conn.execute("INSERT INTO pages (url, title, body) VALUES (?,?,?)", (url, title, body))
    ids = {u: i for i, u in conn.execute("SELECT id, url FROM pages")}
    for src in ("a", "c", "d"):
        conn.execute("INSERT INTO links (src, dst) VALUES (?, 'b')", (ids[src],))
    build_index(conn, log=lambda *_: None)
    compute_pagerank(conn, log=lambda *_: None)
    res = search(conn, "camera")
    assert [r["url"] for r in res["results"]] == ["b", "a"]


if __name__ == "__main__":
    import tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(Path(tempfile.mkdtemp())) if "tmp_path" in fn.__code__.co_varnames else fn()
            print("ok ", name)
