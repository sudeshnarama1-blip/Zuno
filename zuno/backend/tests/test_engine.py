"""Run with:  python -m pytest tests  (or python tests/test_engine.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zuno import db
import threading
import time

from zuno.crawler import Crawler, normalize_url, parse_crawl_delay, parse_html
from zuno.indexer import build_index
from zuno import autocomplete, speller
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


def test_crawl_delay_parsing():
    assert parse_crawl_delay("User-agent: *\nCrawl-delay: 0.5\n") == 0.5
    txt = "User-agent: *\nCrawl-delay: 10\n\nUser-agent: ZunoBot\nCrawl-delay: 2\n"
    assert parse_crawl_delay(txt) == 2.0                      # our own group wins
    assert parse_crawl_delay("User-agent: Googlebot\nCrawl-delay: 5\n") is None
    assert parse_crawl_delay("User-agent: *\nDisallow: /x\n") is None


def test_edit_distance():
    assert speller.edit_distance("camra", "camera") == 1
    assert speller.edit_distance("teh", "the") == 1          # swapped letters cost 1
    assert speller.edit_distance("kitten", "sitting") == 3


def test_stem_keeps_eed_and_vowelless_words():
    assert stem("speed") == "speed" and stem("string") == "string" and stem("running") == "run"


def _spell_db(tmp_path):
    conn = db.connect(tmp_path / "s.db")
    docs = [("u1", "Camera guide", "camera aperture shutter settings for documentary film"),
            ("u2", "Camera basics", "camera shutter speed aperture explained"),
            ("u3", "Documentary tips", "documentary festival shutter camera story"),
            ("u4", "Festival news", "festival documentary aperture premiere camera shutter")]
    for url, title, body in docs:
        conn.execute("INSERT INTO pages (url, title, body) VALUES (?,?,?)", (url, title, body))
    build_index(conn, log=lambda *_: None)
    return conn


def test_speller_suggests_and_leaves_real_words(tmp_path):
    conn = _spell_db(tmp_path)
    assert speller.suggest_word(conn, "camra") == "camera"
    assert speller.suggest_word(conn, "aperature") == "aperture"
    assert speller.suggest_word(conn, "camera") is None       # already right
    assert speller.suggest_word(conn, "xyzzq") is None        # nothing close


def test_search_autocorrects_unknown_words(tmp_path):
    conn = _spell_db(tmp_path)
    res = search(conn, "documentry camra")
    assert res["corrected_from"] == "documentry camra"
    assert res["query"] == "documentary camera" and res["total"] > 0
    assert "corrected_from" not in search(conn, "documentry camra", exact=True)
    assert "suggestion" not in search(conn, "camera aperture")


def test_autocomplete_words_and_next_words(tmp_path):
    conn = _spell_db(tmp_path)
    assert autocomplete.suggest(conn, "cam")[0] == "camera"               # most common first
    assert "camera shutter" in autocomplete.suggest(conn, "camera ")       # next word after a space
    assert autocomplete.suggest(conn, "documentary f")[0] == "documentary festival"
    assert autocomplete.suggest(conn, "zzz") == []
    assert autocomplete.suggest(conn, "") == []


class FakeWebCrawler(Crawler):
    """Crawler with the network swapped for a fake web: 3 sites x 10 pages.
    Records how many requests hit each site at the same moment, and when."""

    def __init__(self, *a, **kw):
        super().__init__(*a, log=lambda *_: None, **kw)
        self.active, self.max_active, self.hits = {}, {}, {}
        self.lock = threading.Lock()

    def fetch(self, url):
        host = url.split("/")[2]
        with self.lock:
            self.active[host] = self.active.get(host, 0) + 1
            self.max_active[host] = max(self.max_active.get(host, 0), self.active[host])
            self.hits.setdefault(host, []).append(time.monotonic())
        time.sleep(0.02)
        with self.lock:
            self.active[host] -= 1
        n = int(url.rsplit("/p", 1)[1]) if "/p" in url else 0
        links = [f"http://{host}/p{(n + k) % 10}" for k in (1, 2)]
        return {"status": "ok", "url": url, "final_url": url, "title": f"{host} page {n}",
                "text": f"unique page {host} number {n} " + "filler words here " * 5, "links": links}


SEEDS = [f"http://site{i}.test/" for i in range(3)]


def test_crawler_one_request_per_host_and_delay(tmp_path):
    c = FakeWebCrawler(db.connect(tmp_path / "c.db"), max_pages=30, max_depth=20,
                       delay=0.05, workers=8)
    assert c.crawl(SEEDS) == 30
    assert all(v == 1 for v in c.max_active.values()), c.max_active   # never 2 at once per site
    for times in c.hits.values():
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert min(gaps) >= 0.05 + 0.02 - 0.005                          # fetch time + delay


def test_crawler_resume_continues_without_refetching(tmp_path):
    conn = db.connect(tmp_path / "r.db")
    assert FakeWebCrawler(conn, max_pages=12, max_depth=20, delay=0, workers=4).crawl(SEEDS) == 12
    c2 = FakeWebCrawler(conn, max_pages=100, max_depth=20, delay=0, workers=4)
    assert c2.crawl([]) == 18                                            # the remaining pages
    urls = [r[0] for r in conn.execute("SELECT url FROM pages")]
    assert len(urls) == len(set(urls)) == 30


if __name__ == "__main__":
    import tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(Path(tempfile.mkdtemp())) if "tmp_path" in fn.__code__.co_varnames else fn()
            print("ok ", name)
