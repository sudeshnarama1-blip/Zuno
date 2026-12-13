"""Run with:  python -m pytest tests  (or python tests/test_engine.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zuno import db
from zuno.crawler import normalize_url, parse_html
from zuno.indexer import build_index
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


if __name__ == "__main__":
    import tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(Path(tempfile.mkdtemp())) if "tmp_path" in fn.__code__.co_varnames else fn()
            print("ok ", name)
