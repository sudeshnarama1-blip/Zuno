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

### Bigger crawls

```bash
python -m zuno crawl --seeds-file seeds.txt --max-pages 3000 --max-per-host 500
# Press Ctrl+C any time. It finishes the pages in progress and saves its to-do list.
python -m zuno crawl --resume --max-pages 3000     # carry on where it stopped
python -m zuno index                               # index the new pages + recompute PageRank
```

The crawler downloads from many sites in parallel (`--workers`, default 8) but sends only **one request at a time to each site**. It waits `--delay` seconds between hits to the same site, or longer if that site's `robots.txt` sets a `Crawl-delay`. More seed sites give more speed. Against six test sites with realistic 400 ms responses, 8 workers crawled **4× faster** than 1.

| Option | Meaning |
|---|---|
| `--seeds-file FILE` | start URLs, one per line |
| `--resume` | continue the saved frontier |
| `--max-pages N` | pages to store in this run |
| `--max-depth N` | how many links away from a seed to go (default 3) |
| `--workers N` | downloads in parallel (default 8) |
| `--delay S` | seconds between hits to one site (default 1) |
| `--max-per-host N` | cap per site, so one big site can't take over the index |
| `--any-domain` | also follow links to sites that aren't seeds |

Good first seeds that welcome crawlers: `https://quotes.toscrape.com/`, `https://books.toscrape.com/`, or a docs site you like. Always crawl politely.

## How each part works

| File | What it does | Concept to learn |
|---|---|---|
| `crawler.py` | Thread pool fetching many sites in parallel; per-host queues and a scheduling heap so each site gets one request at a time after its delay. Obeys `robots.txt` and `Crawl-delay`, saves the frontier for resuming, normalises URLs, drops duplicate content by SHA-1 hash | Concurrency, scheduling, politeness, crash-safe state, dedup |
| `tokenizer.py` | lowercase → split → drop stopwords → stem (`lenses → lens`, `grading → grade`) | Text analysis; why the query and the index must use the same analyzer |
| `indexer.py` | Builds `term → [(doc, tf_title, tf_body)]` plus document lengths | Inverted index |
| `pagerank.py` | Builds the link graph between crawled pages and runs PageRank by power iteration (damping 0.85, dangling pages handled) | Random-surfer model, Markov chains, convergence |
| `speller.py` | "Did you mean…?" Dictionary built from indexed words. SymSpell delete-index in SQLite finds candidates, Damerau-Levenshtein picks the closest and most common. Unknown words are auto-corrected; rare ones get a suggestion | Edit distance, SymSpell, precomputing for fast lookups |
| `autocomplete.py` | Suggestions while typing: prefix range scan over the sorted dictionary, plus next-word prediction from word pairs (bigrams) seen on pages | Sorted indexes and range scans, n-gram language models |
| `ranker.py` | BM25F scoring, coordination bonus, best-window snippets, highlight segments | IDF, TF saturation (k1), length normalisation (b), field weighting |
| `api.py` | `GET /search?q=&page=&per_page=&exact=`, `GET /suggest?q=`, `GET /stats` | Serving search |
| `frontend/app/page.tsx` | Search box, results, highlighting, pagination, URL state (`?q=`) | Search UX |

### BM25F in one line

`score = Σ_terms IDF(t) · tf′·(k1+1) / (tf′+k1)`, where `tf′` = length-normalised term frequency from the title (×3 weight) plus the body.
Tune `K1`, `B_TITLE`, `B_BODY`, `W_TITLE` at the top of `ranker.py` and see how the results change.

### Spelling correction

Type `camra aperature` and Zuno shows results for **camera aperture**, with a "Search instead for…" link. A word that appears nowhere in the index gets auto-corrected. A word that exists but is rare gets a "Did you mean" suggestion instead. With a 40,000-word dictionary, a lookup takes about 0.1 ms.

### Autocomplete

Type `documentary f` and the box offers *documentary **festival***, *documentary **film***… Use ↑/↓ to preview a suggestion, Enter to search, Esc to close. Words that often follow your previous word come first. After a space, Zuno predicts the next word. API: `GET /suggest?q=...`, CLI: `python -m zuno suggest "shutter s"`.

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
- [x] **Concurrent crawler**: thread pool, per-host queues, Crawl-delay, stop and resume
- [ ] **Recrawling**: revisit pages on a schedule and update changed ones
- [x] **Spelling correction**: "Did you mean" / "Showing results for" via SymSpell
- [x] **Autocomplete**: word completion + next-word prediction from bigrams
- [ ] **Query features**: `site:` filter, phrase search
- [ ] **Evaluation**: a small set of queries with relevant pages; measure precision@10 and nDCG while tuning k1/b
- [ ] **Scale**: compress posting lists (delta + varint), shard the index
- [ ] **Deploy**: backend on Render/Fly/Railway, frontend on Vercel
