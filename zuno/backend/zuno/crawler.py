"""A polite, concurrent, resumable web crawler.

How it works:
  1. Seed URLs go into the FRONTIER: the list of pages still to visit.
     The frontier is saved in the database, so a crawl can be stopped
     (Ctrl+C) and resumed later with  python -m zuno crawl --resume
  2. The frontier is split into one queue per website (host).
  3. A pool of worker threads downloads pages in parallel, but never more
     than ONE request at a time to the same host, and always waits `delay`
     seconds (or the site's robots.txt Crawl-delay, if longer) between hits
     to that host. Speed comes from visiting MANY sites at once, never from
     hammering one site.
  4. Workers download and parse; the main thread is the only one that writes
     to SQLite (SQLite allows one writer at a time).
  5. New links found on a page are added to the frontier, until max_pages.

Politeness rules built in: obey robots.txt (including Crawl-delay), identify
ourselves with a User-Agent, one connection per host, cap page size.
"""
import hashlib
import heapq
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from urllib import robotparser

import requests
from bs4 import BeautifulSoup

USER_AGENT = "ZunoBot/0.1 (student search engine; +https://github.com/sudeshnarama1-blip)"
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".zip", ".mp4",
            ".mp3", ".css", ".js", ".ico", ".woff", ".woff2", ".exe", ".dmg")
MAX_BYTES = 2_000_000


def normalize_url(url: str) -> str | None:
    """Canonical form so the same page isn't crawled twice under different spellings."""
    url, _ = urldefrag(url.strip())
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    host = p.hostname.lower() if p.hostname else ""
    port = p.port
    if port and not ((p.scheme == "http" and port == 80) or (p.scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = p.path or "/"
    if path.lower().endswith(SKIP_EXT):
        return None
    return urlunparse((p.scheme, host, path, "", p.query, ""))


def parse_html(html: str, base_url: str) -> tuple[str, str, list[str]]:
    """Return (title, visible_text, absolute_links)."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header", "form"]):
        tag.decompose()
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    if soup.title:
        soup.title.decompose()  # keep <title> out of the body text
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else base_url
    text = " ".join(soup.get_text(" ", strip=True).split())
    links = []
    for a in soup.find_all("a", href=True):
        if "nofollow" in (a.get("rel") or []):
            continue
        u = normalize_url(urljoin(base_url, a["href"]))
        if u:
            links.append(u)
    return title[:300], text, links


MAX_CRAWL_DELAY = 30.0


def parse_crawl_delay(robots_txt: str, agent: str = "zunobot") -> float | None:
    """Crawl-delay for our bot from robots.txt. (Python's robotparser ignores
    decimal values like 0.5, so we read it ourselves.) A group naming our bot
    wins over the catch-all "User-agent: *" group."""
    groups, agents, in_rules = [], [], False
    for raw in robots_txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                agents, in_rules = [], False
            agents.append(value.lower())
        else:
            in_rules = True
            if key == "crawl-delay":
                try:
                    groups.append((list(agents), float(value)))
                except ValueError:
                    pass
    mine = [d for a, d in groups if any(x and x in agent for x in a if x != "*")]
    star = [d for a, d in groups if "*" in a]
    found = mine or star
    return found[0] if found else None


class Crawler:
    def __init__(self, conn, max_pages=200, max_depth=3, delay=1.0, same_domain=True,
                 workers=8, max_per_host=None, timeout=10, log=print):
        self.conn = conn
        self.max_pages = max_pages
        self.max_depth = max_depth
        self.delay = delay
        self.same_domain = same_domain
        self.workers = workers
        self.max_per_host = max_per_host
        self.timeout = timeout
        self.log = log
        self._local = threading.local()          # one HTTP session per thread
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}
        self._robots_lock = threading.Lock()
        self.host_delay: dict[str, float] = {}

    # ---------- runs inside worker threads ---------------------------------
    def _session(self) -> requests.Session:
        if not hasattr(self._local, "s"):
            self._local.s = requests.Session()
            self._local.s.headers["User-Agent"] = USER_AGENT
        return self._local.s

    def _robots_for(self, url: str):
        p = urlparse(url)
        root = f"{p.scheme}://{p.netloc}"
        with self._robots_lock:
            if root in self._robots:
                return self._robots[root]
        rp = robotparser.RobotFileParser()
        delay = self.delay
        try:
            r = self._session().get(root + "/robots.txt", timeout=self.timeout)
            if r.status_code >= 400:
                rp = None                         # no robots.txt -> all allowed
            else:
                rp.parse(r.text.splitlines())
                cd = parse_crawl_delay(r.text)
                if cd:
                    delay = max(delay, min(cd, MAX_CRAWL_DELAY))
        except requests.RequestException:
            rp = None
        with self._robots_lock:
            self._robots[root] = rp
            self.host_delay[p.netloc] = delay
        return rp

    def fetch(self, url: str) -> dict:
        """Download + parse one page. Never touches the database."""
        rp = self._robots_for(url)
        if rp is not None and not rp.can_fetch(USER_AGENT, url):
            return {"status": "robots", "url": url}
        try:
            r = self._session().get(url, timeout=self.timeout, stream=True)
            ctype = r.headers.get("Content-Type", "")
            if r.status_code != 200 or "text/html" not in ctype:
                r.close()
                return {"status": "skipped", "url": url, "why": f"{r.status_code} {ctype[:30]}"}
            raw = r.raw.read(MAX_BYTES, decode_content=True)
            r.close()
            html = raw.decode(r.encoding or "utf-8", errors="replace")
        except requests.RequestException as e:
            return {"status": "failed", "url": url, "why": e.__class__.__name__}
        final_url = normalize_url(r.url) or url
        title, text, links = parse_html(html, final_url)
        return {"status": "ok", "url": url, "final_url": final_url,
                "title": title, "text": text, "links": links}

    # ---------- runs in the main thread ------------------------------------
    def _save(self, res: dict, depth: int) -> int | None:
        """Store a fetched page. Returns its doc id, or None if not stored."""
        url, final_url, text = res["url"], res["final_url"], res["text"]
        if len(text) < 50:
            return None
        # Same content under two URLs (/ and /index.html, ?utm=...) -> keep one.
        digest = hashlib.sha1(text.encode()).hexdigest()
        dup = self.conn.execute("SELECT id FROM pages WHERE content_hash = ?", (digest,)).fetchone()
        if dup:
            # Remember the alias so links to this URL still count for PageRank.
            self.conn.executemany("INSERT OR IGNORE INTO url_alias VALUES (?, ?)",
                                  [(final_url, dup[0]), (url, dup[0])])
            return None
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO pages (url, title, body, content_hash, fetched_at, depth)"
            " VALUES (?,?,?,?,?,?)",
            (final_url, res["title"], text, digest, datetime.now(timezone.utc).isoformat(), depth))
        if cur.rowcount == 0:
            return None
        doc_id = cur.lastrowid
        if url != final_url:  # we were redirected: the original URL is an alias
            self.conn.execute("INSERT OR IGNORE INTO url_alias VALUES (?, ?)", (url, doc_id))
        self.conn.executemany("INSERT INTO links (src, dst) VALUES (?,?)",
                              [(doc_id, l) for l in set(res["links"])])
        return doc_id

    def crawl(self, seeds: list[str] | None = None) -> int:
        conn = self.conn
        seeds = [u for u in (normalize_url(s) for s in (seeds or [])) if u]
        conn.executemany("INSERT OR IGNORE INTO frontier (url, depth, status) VALUES (?, 0, 'queued')",
                         [(s,) for s in seeds])
        conn.commit()

        # Everything we already know about, so nothing is fetched twice.
        known = {r[0] for r in conn.execute("SELECT url FROM frontier")}
        known |= {r[0] for r in conn.execute("SELECT url FROM pages")}
        known |= {r[0] for r in conn.execute("SELECT url FROM url_alias")}
        allowed_hosts = {urlparse(r[0]).netloc
                         for r in conn.execute("SELECT url FROM frontier WHERE depth = 0")}

        # Per-host queues + a heap of (time the host may be hit next, host).
        queues: dict[str, deque] = defaultdict(deque)
        heap: list[tuple[float, str]] = []
        scheduled: set[str] = set()       # hosts in the heap or currently being fetched
        next_ok: dict[str, float] = {}
        per_host = defaultdict(int)
        for (url,) in conn.execute("SELECT url FROM pages"):
            per_host[urlparse(url).netloc] += 1

        def add(url: str, depth: int):
            host = urlparse(url).netloc
            queues[host].append((url, depth))
            if host not in scheduled:
                scheduled.add(host)
                heapq.heappush(heap, (next_ok.get(host, 0.0), host))

        for url, depth in conn.execute(
                "SELECT url, depth FROM frontier WHERE status = 'queued' ORDER BY depth, rowid"):
            add(url, depth)
        if not heap:
            self.log("Nothing to crawl: give seed URLs, or the frontier is empty.")
            return 0
        self.log(f"Frontier: {sum(len(q) for q in queues.values())} URLs queued "
                 f"across {len(queues)} sites. Workers: {self.workers}.")

        stored, started = 0, time.monotonic()
        in_flight: dict = {}              # future -> (url, depth, host)
        stopping = False
        pool = ThreadPoolExecutor(max_workers=self.workers)

        def finish(fut):
            nonlocal stored
            url, depth, host = in_flight.pop(fut)
            res = fut.result()
            status = res["status"]
            doc_id = None
            if status == "ok":
                doc_id = self._save(res, depth)
                status = "done" if doc_id else "skipped"
            conn.execute("UPDATE frontier SET status = ? WHERE url = ?", (status, url))
            if doc_id:
                stored += 1
                per_host[host] += 1
                rate = stored / max(time.monotonic() - started, 1e-9)
                self.log(f"[{stored}/{self.max_pages}] {rate:4.1f} p/s  d={depth}  "
                         f"{res['final_url']}  -- {res['title'][:50]}")
                if depth < self.max_depth and not stopping:
                    new = []
                    for link in res["links"]:
                        if link in known:
                            continue
                        lhost = urlparse(link).netloc
                        if self.same_domain and lhost not in allowed_hosts:
                            continue
                        known.add(link)
                        new.append((link, depth + 1))
                    conn.executemany(
                        "INSERT OR IGNORE INTO frontier (url, depth, status) VALUES (?, ?, 'queued')", new)
                    for link, d in new:
                        add(link, d)
            elif res["status"] == "robots":
                self.log(f"  robots.txt disallows {url}")
            elif res["status"] == "failed":
                self.log(f"  failed {url}: {res['why']}")
            conn.commit()
            # This host may be visited again after its delay.
            next_ok[host] = time.monotonic() + self.host_delay.get(host, self.delay)
            capped = self.max_per_host and per_host[host] >= self.max_per_host
            if queues[host] and not capped:
                heapq.heappush(heap, (next_ok[host], host))
            else:
                scheduled.discard(host)

        try:
            while (heap or in_flight) and not stopping:
                now = time.monotonic()
                while (heap and heap[0][0] <= now and len(in_flight) < self.workers
                       and stored + len(in_flight) < self.max_pages):
                    _, host = heapq.heappop(heap)
                    url, depth = queues[host].popleft()
                    in_flight[pool.submit(self.fetch, url)] = (url, depth, host)
                if not in_flight:
                    if stored >= self.max_pages or not heap:
                        break
                    time.sleep(min(0.5, max(0.0, heap[0][0] - now)))
                    continue
                timeout = 0.5 if not heap else min(0.5, max(0.01, heap[0][0] - now))
                done, _ = wait(list(in_flight), timeout=timeout, return_when=FIRST_COMPLETED)
                for fut in done:
                    finish(fut)
                if stored >= self.max_pages and not in_flight:
                    break
        except KeyboardInterrupt:
            stopping = True
            self.log("\nStopping: finishing pages already downloading. "
                     "Resume later with:  python -m zuno crawl --resume")
        finally:
            for fut in list(in_flight):
                try:
                    finish(fut)
                except Exception:
                    in_flight.pop(fut, None)
            pool.shutdown(wait=True)
            conn.commit()

        took = time.monotonic() - started
        left = conn.execute("SELECT COUNT(*) FROM frontier WHERE status = 'queued'").fetchone()[0]
        self.log(f"Crawled {stored} pages in {took:.1f}s ({stored / max(took, 1e-9):.1f} pages/s). "
                 f"{left} URLs still queued.")
        return stored
