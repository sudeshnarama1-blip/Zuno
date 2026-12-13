"""Command line:

  python -m zuno crawl https://example.com --max-pages 100
  python -m zuno crawl --seeds-file seeds.txt --any-domain --max-pages 5000
  python -m zuno crawl --resume                 (continue a stopped crawl)
  python -m zuno index          (also recomputes PageRank)
  python -m zuno rank           (show the most important pages)
  python -m zuno search "your query"
  python -m zuno serve
"""
import argparse

from . import db
from .crawler import Crawler
from .indexer import build_index
from .pagerank import compute_pagerank
from .ranker import search


def _plain(segs):
    return "".join(f"[{s['text']}]" if s["hit"] else s["text"] for s in segs)


def main():
    ap = argparse.ArgumentParser(prog="zuno")
    ap.add_argument("--db", default=str(db.DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("crawl", help="crawl from seed URLs")
    c.add_argument("seeds", nargs="*", help="start URLs")
    c.add_argument("--seeds-file", help="text file with one start URL per line")
    c.add_argument("--resume", action="store_true", help="continue the saved frontier")
    c.add_argument("--max-pages", type=int, default=100, help="pages to store in this run")
    c.add_argument("--max-depth", type=int, default=3)
    c.add_argument("--delay", type=float, default=1.0, help="seconds between hits to one host")
    c.add_argument("--workers", type=int, default=8, help="pages downloaded in parallel")
    c.add_argument("--max-per-host", type=int, default=None, help="cap pages per website")
    c.add_argument("--any-domain", action="store_true", help="follow links off the seed domains")

    sub.add_parser("index", help="build the inverted index and PageRank")

    r = sub.add_parser("rank", help="show pages with the highest PageRank")
    r.add_argument("-n", type=int, default=15)

    s = sub.add_parser("search", help="search from the terminal")
    s.add_argument("query")
    s.add_argument("-n", type=int, default=10)

    a = sub.add_parser("suggest", help="autocomplete from the terminal")
    a.add_argument("text")

    v = sub.add_parser("serve", help="run the API")
    v.add_argument("--port", type=int, default=8000)

    args = ap.parse_args()
    conn = db.connect(args.db)

    if args.cmd == "crawl":
        seeds = list(args.seeds)
        if args.seeds_file:
            with open(args.seeds_file, encoding="utf-8") as f:
                seeds += [l.strip() for l in f if l.strip() and not l.startswith("#")]
        if not seeds and not args.resume:
            ap.error("give seed URLs, --seeds-file, or --resume")
        n = Crawler(conn, max_pages=args.max_pages, max_depth=args.max_depth,
                    delay=args.delay, same_domain=not args.any_domain, workers=args.workers,
                    max_per_host=args.max_per_host).crawl(seeds)
        if n:
            print("Now run:  python -m zuno index")
    elif args.cmd == "index":
        build_index(conn)
        compute_pagerank(conn)
    elif args.cmd == "rank":
        rows = conn.execute(
            """SELECT p.url, p.title, r.score FROM pagerank r JOIN pages p ON p.id = r.doc_id
               ORDER BY r.score DESC LIMIT ?""", (args.n,)).fetchall()
        if not rows:
            print("No PageRank yet. Run:  python -m zuno index")
        n = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        for i, row in enumerate(rows, 1):
            print(f"{i:>3}. {row['score']:.5f}  ({row['score'] * n:4.1f}x avg)  {row['title'][:50]:<50}  {row['url']}")
    elif args.cmd == "search":
        res = search(conn, args.query, per_page=args.n)
        if res.get("corrected_from"):
            print(f"Showing results for {res['query']!r} (you typed {args.query!r})")
        elif res.get("suggestion"):
            print(f"Did you mean: {res['suggestion']!r}?")
        print(f"{res['total']} results for {res['query']!r}  (terms: {res['terms']})\n")
        for i, r in enumerate(res["results"], 1):
            print(f"{i}. {_plain(r['title'])}   score={r['score']} (bm25={r['bm25']}, pr={r['pagerank']})\n   {r['url']}\n   {_plain(r['snippet'])}\n")
    elif args.cmd == "suggest":
        from .autocomplete import suggest
        for s in suggest(conn, args.text):
            print(" ", s)
    elif args.cmd == "serve":
        import os
        import uvicorn
        os.environ["ZUNO_DB"] = args.db
        uvicorn.run("zuno.api:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
