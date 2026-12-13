# Zuno

A web search engine built from scratch: a polite crawler, an inverted index, BM25F relevance ranking blended with PageRank link authority, a FastAPI backend and a Next.js search UI.

No search libraries (no Elasticsearch, Lucene, Whoosh). Every part of the pipeline is written by hand so you can read how search actually works.

```
 seeds ──► CRAWLER ──► pages + links ──► INDEXER ──► inverted index ──┐
           robots.txt     (SQLite)          tokenize      term → docs     ├─► RANKER ──► API ──► UI
           politeness                       stem                          │   BM25F × PageRank
           dedupe                     └──► PAGERANK ──► link authority ───┘
```

## Quick start

```bash
# 1. Backend
cd backend
pip install -r requirements.txt

python -m zuno crawl https://quotes.toscrape.com/ --max-pages 50
python -m zuno index                          # builds the index AND PageRank
python -m zuno rank                           # most important pages by links
python -m zuno search "einstein life"     # try it in the terminal
python -m zuno serve                      # API on http://localhost:8000

# 2. Frontend (new terminal)
cd frontend
npm install
cp .env.example .env.local
npm run dev                                     # UI on http://localhost:3000
```

`crawl` can be run again with new seeds: already-crawled URLs are skipped, and `index` only processes new pages.
Crawl options: `--max-pages`, `--max-depth`, `--delay` (seconds between requests to one host, default 1), `--any-domain` (follow links off the seed sites).

Good first seeds that welcome crawlers: `https://quotes.toscrape.com/`, `https://books.toscrape.com/`, or a docs site you like. Always crawl politely.

## How each part works

| File | What it does | Concept to learn |
|---|---|---|
| `crawler.py` | BFS over links from seed URLs. Obeys `robots.txt`, rate-limits per host, skips non-HTML, normalises URLs, drops duplicate content by SHA-1 hash | Frontier, politeness, URL canonicalisation, dedup |
| `tokenizer.py` | lowercase → split → drop stopwords → stem (`lenses → lens`, `grading → grade`) | Text analysis; why the query and the index must use the same analyzer |
| `indexer.py` | Builds `term → [(doc, tf_title, tf_body)]` plus document lengths | Inverted index |
| `pagerank.py` | Builds the link graph between crawled pages and runs PageRank by power iteration (damping 0.85, dangling pages handled) | Random-surfer model, Markov chains, convergence |
| `ranker.py` | BM25F scoring, coordination bonus, best-window snippets, highlight segments | IDF, TF saturation (k1), length normalisation (b), field weighting |
| `api.py` | `GET /search?q=&page=&per_page=`, `GET /stats` | Serving search |
| `frontend/app/page.tsx` | Search box, results, highlighting, pagination, URL state (`?q=`) | Search UX |

### BM25F in one line

`score = Σ_terms IDF(t) · tf′·(k1+1) / (tf′+k1)`, where `tf′` = length-normalised term frequency from the title (×3 weight) plus the body.
Tune `K1`, `B_TITLE`, `B_BODY`, `W_TITLE` at the top of `ranker.py` and see how the results change.

### PageRank in one line

`PR(p) = (1−d)/N + d · Σ PR(q)/outlinks(q)` over pages `q` linking to `p`. A page is important if important pages link to it.
The final score is `BM25F × (1 + 0.5 × PR_norm)`, where `PR_norm` is PageRank on a 0–1 log scale. BM25F decides whether a page is *about* the query, and PageRank lifts the more trusted pages among the relevant ones. Set `PR_WEIGHT = 0` in `ranker.py` to compare results with and without it.

## Tests

```bash
cd backend && python tests/test_engine.py     # or: python -m pytest tests
```

## Roadmap (next versions)

- [x] **PageRank**: power iteration over the crawled link graph, blended with BM25F
- [ ] **Phrase search** (`"three point lighting"`): store term positions in postings
- [ ] **Concurrent crawler**: threads or asyncio with per-host queues; recrawl scheduling
- [ ] **Query features**: spelling correction ("did you mean"), autocomplete from the term dictionary, `site:` filter
- [ ] **Evaluation**: a small set of queries with relevant pages; measure precision@10 and nDCG while tuning k1/b
- [ ] **Scale**: compress posting lists (delta + varint), shard the index
- [ ] **Deploy**: backend on Render/Fly/Railway, frontend on Vercel
