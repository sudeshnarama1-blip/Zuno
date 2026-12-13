"""A polite breadth-first web crawler.

How it works:
  1. Start with seed URLs in a FIFO queue (the "frontier").
  2. Pop a URL, check robots.txt, wait if we hit that host too recently.
  3. Download it; keep it only if it is HTML.
  4. Extract title, visible text and links; store the page.
  5. Push new, unseen links onto the frontier and repeat until max_pages.

Politeness rules built in: obey robots.txt, identify ourselves with a
User-Agent, wait between requests to the same host, cap page size.
"""
import hashlib
import time
from collections import deque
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


class Crawler:
    def __init__(self, conn, max_pages=200, max_depth=3, delay=1.0,
                 same_domain=True, timeout=10, log=print):
        self.conn = conn
        self.max_pages = max_pages
        self.max_depth = max_depth
        self.delay = delay
        self.same_domain = same_domain
        self.timeout = timeout
        self.log = log
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.robots: dict[str, robotparser.RobotFileParser | None] = {}
        self.last_hit: dict[str, float] = {}

    # --- politeness -------------------------------------------------------
    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        root = f"{p.scheme}://{p.netloc}"
        if root not in self.robots:
            rp = robotparser.RobotFileParser()
            try:
                r = self.session.get(root + "/robots.txt", timeout=self.timeout)
                if r.status_code >= 400:
                    rp = None  # no robots.txt -> everything allowed
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self.robots[root] = rp
        rp = self.robots[root]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def wait_turn(self, host: str):
        wait = self.delay - (time.monotonic() - self.last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self.last_hit[host] = time.monotonic()

    # --- main loop --------------------------------------------------------
    def crawl(self, seeds: list[str]) -> int:
        seeds = [u for u in (normalize_url(s) for s in seeds) if u]
        allowed_hosts = {urlparse(s).netloc for s in seeds}
        seen = {row[0] for row in self.conn.execute("SELECT url FROM pages")}
        frontier = deque((s, 0) for s in seeds if s not in seen)
        queued = set(seen) | set(seeds)
        stored = 0

        while frontier and stored < self.max_pages:
            url, depth = frontier.popleft()
            host = urlparse(url).netloc
            if not self.allowed(url):
                self.log(f"  robots.txt disallows {url}")
                continue
            self.wait_turn(host)
            try:
                r = self.session.get(url, timeout=self.timeout, stream=True)
                ctype = r.headers.get("Content-Type", "")
                if r.status_code != 200 or "text/html" not in ctype:
                    r.close()
                    continue
                raw = r.raw.read(MAX_BYTES, decode_content=True)
                r.close()
                html = raw.decode(r.encoding or "utf-8", errors="replace")
            except requests.RequestException as e:
                self.log(f"  error {url}: {e.__class__.__name__}")
                continue

            final_url = normalize_url(r.url) or url
            title, text, links = parse_html(html, final_url)
            if len(text) < 50:
                continue
            # Same content under two URLs (/ and /index.html, ?utm=...) -> keep one.
            digest = hashlib.sha1(text.encode()).hexdigest()
            dup = self.conn.execute("SELECT id FROM pages WHERE content_hash = ?", (digest,)).fetchone()
            if dup:
                # Remember the alias so links to this URL still count for PageRank.
                self.conn.executemany("INSERT OR IGNORE INTO url_alias VALUES (?, ?)",
                                      [(final_url, dup[0]), (url, dup[0])])
                self.conn.commit()
                self.log(f"  duplicate content, skipped {final_url}")
                continue
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO pages (url, title, body, content_hash, fetched_at, depth)"
                " VALUES (?,?,?,?,?,?)",
                (final_url, title, text, digest, datetime.now(timezone.utc).isoformat(), depth))
            if cur.rowcount == 0:
                continue
            doc_id = cur.lastrowid
            if url != final_url:  # we were redirected: the original URL is an alias
                self.conn.execute("INSERT OR IGNORE INTO url_alias VALUES (?, ?)", (url, doc_id))
            self.conn.executemany("INSERT INTO links (src, dst) VALUES (?,?)",
                                  [(doc_id, l) for l in set(links)])
            self.conn.commit()
            stored += 1
            self.log(f"[{stored}/{self.max_pages}] d={depth} {final_url}  -- {title[:60]}")

            if depth < self.max_depth:
                for link in links:
                    if link in queued:
                        continue
                    if self.same_domain and urlparse(link).netloc not in allowed_hosts:
                        continue
                    queued.add(link)
                    frontier.append((link, depth + 1))
        return stored
