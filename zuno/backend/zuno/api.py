"""HTTP API:  GET /search?q=...&page=1    GET /stats"""
import os
import time

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from . import autocomplete, db, ranker

conn = db.connect(os.environ.get("ZUNO_DB", db.DEFAULT_DB))
app = FastAPI(title="Zuno")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("ZUNO_CORS", "http://localhost:3000").split(","),
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/search")
def search(q: str = Query(..., min_length=1, max_length=200),
           page: int = Query(1, ge=1, le=100),
           per_page: int = Query(10, ge=1, le=50),
           exact: bool = Query(False, description="turn spelling correction off")):
    t0 = time.perf_counter()
    res = ranker.search(conn, q, page=page, per_page=per_page, exact=exact)
    res["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return res


@app.get("/suggest")
def suggest(q: str = Query("", max_length=100)):
    return {"query": q, "suggestions": autocomplete.suggest(conn, q)}


@app.get("/stats")
def stats():
    pages = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    indexed = conn.execute("SELECT COUNT(*) FROM doc_stats").fetchone()[0]
    terms = conn.execute("SELECT COUNT(DISTINCT term) FROM postings").fetchone()[0]
    return {"pages": pages, "indexed": indexed, "terms": terms}
