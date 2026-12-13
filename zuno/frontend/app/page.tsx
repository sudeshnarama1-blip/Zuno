"use client";

import { Suspense, useEffect, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const PER_PAGE = 10;

type Seg = { text: string; hit: boolean };
type Result = {
  id: number; url: string; title: Seg[]; snippet: Seg[];
  score: number; bm25: number; pagerank: number;
};
type Response = {
  query: string; terms: string[]; total: number; page: number; results: Result[]; took_ms: number;
  suggestion?: string; corrected_from?: string;
};
type Stats = { pages: number; indexed: number; terms: number };

function Highlight({ segs }: { segs: Seg[] }) {
  return <>{segs.map((s, i) => (s.hit ? <mark key={i}>{s.text}</mark> : <span key={i}>{s.text}</span>))}</>;
}

function displayUrl(url: string) {
  try {
    const u = new URL(url);
    return { host: u.host, path: decodeURIComponent(u.pathname + u.search).replace(/\/$/, "") };
  } catch {
    return { host: url, path: "" };
  }
}

function Search() {
  const router = useRouter();
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const exact = params.get("exact") === "1";

  const [input, setInput] = useState(q);
  const [data, setData] = useState<Response | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => setInput(q), [q]);

  useEffect(() => {
    fetch(`${API}/stats`).then((r) => r.json()).then(setStats).catch(() => {});
  }, []);

  useEffect(() => {
    if (!q.trim()) { setData(null); return; }
    const ctrl = new AbortController();
    setLoading(true);
    setError(null);
    fetch(`${API}/search?q=${encodeURIComponent(q)}&page=${page}&per_page=${PER_PAGE}${exact ? "&exact=true" : ""}`,
      { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`API returned ${r.status}`))))
      .then((d: Response) => setData(d))
      .catch((e) => { if (e.name !== "AbortError") setError("Can't reach the search API. Is the backend running?"); })
      .finally(() => setLoading(false));
    return () => ctrl.abort();
  }, [q, page, exact]);

  function submit(e: FormEvent) {
    e.preventDefault();
    const v = input.trim();
    router.push(v ? `/?q=${encodeURIComponent(v)}` : "/");
  }

  const searchUrl = (query: string, opts: { page?: number; exact?: boolean } = {}) =>
    `/?q=${encodeURIComponent(query)}${opts.page && opts.page > 1 ? `&page=${opts.page}` : ""}${opts.exact ? "&exact=1" : ""}`;
  // Keep paging through the corrected query, not the typo.
  const shownQuery = data?.corrected_from ? data.query : q;
  const goPage = (p: number) => router.push(searchUrl(shownQuery, { page: p, exact }));
  const pages = data ? Math.ceil(data.total / PER_PAGE) : 0;
  const home = !q;

  return (
    <main className={home ? "home" : "serp"}>
      <header className="bar">
        <a href="/" className="logo" aria-label="Zuno home">
          Zu<span>no</span>
        </a>
        <form onSubmit={submit} className="box" role="search">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Search the index…"
            aria-label="Search query"
            autoFocus={home}
          />
          <button type="submit" aria-label="Search">→</button>
        </form>
      </header>

      {home && stats && (
        <p className="stats">
          {stats.pages.toLocaleString()} pages · {stats.terms.toLocaleString()} terms indexed
        </p>
      )}

      {!home && (
        <section className="results" aria-live="polite">
          {error && <p className="error">{error}</p>}
          {loading && !data && <p className="meta">Searching…</p>}
          {data && !error && (
            <>
              {data.corrected_from && (
                <p className="spell">
                  Showing results for <a href={searchUrl(data.query)}><b><i>{data.query}</i></b></a>
                  <br />
                  <span>Search instead for <a href={searchUrl(data.corrected_from, { exact: true })}>{data.corrected_from}</a></span>
                </p>
              )}
              {data.suggestion && (
                <p className="spell">
                  Did you mean: <a href={searchUrl(data.suggestion)}><b><i>{data.suggestion}</i></b></a>?
                </p>
              )}
              <p className="meta">
                {data.total.toLocaleString()} result{data.total === 1 ? "" : "s"} · {data.took_ms} ms
                <span className="terms"> · terms: {data.terms.join(" ")}</span>
              </p>
              {data.total === 0 && <p className="empty">Nothing matched “{q}”. Try fewer or different words.</p>}
              <ol start={(page - 1) * PER_PAGE + 1}>
                {data.results.map((r) => {
                  const u = displayUrl(r.url);
                  return (
                    <li key={r.id} className="hit">
                      <a href={r.url} rel="noopener noreferrer">
                        <cite>{u.host}<span>{u.path}</span></cite>
                        <h2><Highlight segs={r.title} /></h2>
                      </a>
                      <p><Highlight segs={r.snippet} /></p>
                      <small title="final = BM25F × (1 + 0.5 × PageRank)">
                        score {r.score.toFixed(3)} · BM25F {r.bm25.toFixed(3)} · PageRank {r.pagerank.toFixed(2)}
                      </small>
                    </li>
                  );
                })}
              </ol>
              {pages > 1 && (
                <nav className="pager" aria-label="Pages">
                  <button disabled={page <= 1} onClick={() => goPage(page - 1)}>← Prev</button>
                  <span>{page} / {pages}</span>
                  <button disabled={page >= pages} onClick={() => goPage(page + 1)}>Next →</button>
                </nav>
              )}
            </>
          )}
        </section>
      )}
    </main>
  );
}

export default function Page() {
  return (
    <Suspense>
      <Search />
    </Suspense>
  );
}
