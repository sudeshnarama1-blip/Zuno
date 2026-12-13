"""PageRank: how important is a page, judged by who links to it?

Imagine a "random surfer" who starts on a random page and keeps clicking:
  - with probability d (0.85) they click a random link on the current page
  - with probability 1-d they get bored and jump to any random page
PageRank of a page = the share of time the surfer spends on it, in the long run.

So a page ranks high when MANY pages link to it, or when IMPORTANT pages
link to it (their importance flows through their links).

    PR(p) = (1-d)/N  +  d * sum over pages q linking to p of  PR(q) / outlinks(q)

We solve it by "power iteration": start every page at 1/N, apply the
formula again and again until the numbers stop changing.

Pages with no outgoing links ("dangling" pages) would leak rank out of the
system, so their rank is shared out evenly across all pages instead.
"""
from collections import defaultdict

DAMPING = 0.85
MAX_ITER = 200
TOLERANCE = 1e-6


def build_graph(conn) -> tuple[list[int], dict[int, set[int]]]:
    """Links between CRAWLED pages only (links to pages we never fetched are ignored)."""
    url_to_id = {url: i for i, url in conn.execute("SELECT id, url FROM pages")}
    nodes = list(url_to_id.values())
    for url, doc_id in conn.execute("SELECT url, doc_id FROM url_alias"):
        url_to_id.setdefault(url, doc_id)
    out_links: dict[int, set[int]] = defaultdict(set)
    for src, dst_url in conn.execute("SELECT src, dst FROM links"):
        dst = url_to_id.get(dst_url)
        if dst is not None and dst != src:        # skip unknown targets and self-links
            out_links[src].add(dst)
    return nodes, out_links


def pagerank(nodes: list[int], out_links: dict[int, set[int]],
             d: float = DAMPING, max_iter: int = MAX_ITER, tol: float = TOLERANCE):
    n = len(nodes)
    if n == 0:
        return {}, 0
    rank = {p: 1.0 / n for p in nodes}
    dangling = [p for p in nodes if not out_links.get(p)]

    for it in range(1, max_iter + 1):
        dangling_share = d * sum(rank[p] for p in dangling) / n
        new = {p: (1 - d) / n + dangling_share for p in nodes}
        for src, targets in out_links.items():
            share = d * rank[src] / len(targets)
            for dst in targets:
                new[dst] += share
        delta = sum(abs(new[p] - rank[p]) for p in nodes)
        rank = new
        if delta < tol:
            break
    return rank, (it if delta < tol else None)


def compute_pagerank(conn, log=print) -> dict[int, float]:
    nodes, out_links = build_graph(conn)
    rank, iters = pagerank(nodes, out_links)
    conn.execute("DELETE FROM pagerank")
    conn.executemany("INSERT INTO pagerank (doc_id, score) VALUES (?, ?)", rank.items())
    conn.commit()
    n_edges = sum(len(t) for t in out_links.values())
    status = f"converged in {iters} iterations" if iters else f"stopped after {MAX_ITER} iterations"
    log(f"PageRank: {len(nodes)} pages, {n_edges} links, {status}.")
    return rank
