"""Command line:

  python -m zuno crawl https://example.com --max-pages 100
  python -m zuno index
  python -m zuno search "your query"
  python -m zuno serve
"""
import argparse

from . import db
from .crawler import Crawler
from .indexer import build_index
from .ranker import search


def _plain(segs):
    return "".join(f"[{s['text']}]" if s["hit"] else s["text"] for s in segs)


def main():
    ap = argparse.ArgumentParser(prog="zuno")
    ap.add_argument("--db", default=str(db.DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("crawl", help="crawl from seed URLs")
    c.add_argument("seeds", nargs="+")
    c.add_argument("--max-pages", type=int, default=100)
    c.add_argument("--max-depth", type=int, default=3)
    c.add_argument("--delay", type=float, default=1.0, help="seconds between hits to one host")
    c.add_argument("--any-domain", action="store_true", help="follow links off the seed domains")

    sub.add_parser("index", help="build the inverted index")

    s = sub.add_parser("search", help="search from the terminal")
    s.add_argument("query")
    s.add_argument("-n", type=int, default=10)

    v = sub.add_parser("serve", help="run the API")
    v.add_argument("--port", type=int, default=8000)

    args = ap.parse_args()
    conn = db.connect(args.db)

    if args.cmd == "crawl":
        n = Crawler(conn, max_pages=args.max_pages, max_depth=args.max_depth,
                    delay=args.delay, same_domain=not args.any_domain).crawl(args.seeds)
        print(f"Crawled {n} new pages. Now run:  python -m zuno index")
    elif args.cmd == "index":
        build_index(conn)
    elif args.cmd == "search":
        res = search(conn, args.query, per_page=args.n)
        print(f"{res['total']} results for {args.query!r}  (terms: {res['terms']})\n")
        for i, r in enumerate(res["results"], 1):
            print(f"{i}. {_plain(r['title'])}   score={r['score']}\n   {r['url']}\n   {_plain(r['snippet'])}\n")
    elif args.cmd == "serve":
        import os
        import uvicorn
        os.environ["ZUNO_DB"] = args.db
        uvicorn.run("zuno.api:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
