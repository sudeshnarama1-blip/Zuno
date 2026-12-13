"""Autocomplete: suggestions while you type.

Two sources, both learned from the pages Zuno has indexed:

1. WORD COMPLETION. "cam" -> camera, camping, campus ...
   The vocab table is sorted by word (it's the primary key), so all words
   starting with "cam" sit next to each other: SQLite finds them with a
   range scan  word >= 'cam' AND word < 'can'.  We rank them by how many
   pages contain them.

2. NEXT-WORD PREDICTION. "shutter s" -> shutter speed
   At index time we count BIGRAMS: pairs of words that appear side by side
   ("shutter speed", "depth field"...). If the previous typed word is
   "shutter", completions that often follow "shutter" come first.
   After a space ("shutter ") we suggest the most common next words.
"""
import re
from collections import Counter

from .tokenizer import STOPWORDS, tokenize
from .speller import MAX_LEN, MIN_LEN, WORD_RE

MIN_PAIR_FREQ = 2      # a pair must appear on 2+ pages to be suggested
LIMIT = 8


def page_bigrams(text: str) -> set[tuple[str, str]]:
    """Neighbouring word pairs on a page (stopwords break a pair)."""
    words = tokenize(text)
    pairs = set()
    for a, b in zip(words, words[1:]):
        if (a not in STOPWORDS and b not in STOPWORDS and a != b
                and WORD_RE.match(a) and WORD_RE.match(b)
                and MIN_LEN <= len(a) <= MAX_LEN and MIN_LEN <= len(b) <= MAX_LEN):
            pairs.add((a, b))
    return pairs


def add_bigrams(conn, counts: Counter):
    conn.executemany(
        "INSERT INTO bigrams (w1, w2, freq) VALUES (?, ?, ?) "
        "ON CONFLICT(w1, w2) DO UPDATE SET freq = freq + excluded.freq",
        [(a, b, n) for (a, b), n in counts.items()])


def _prefix_end(prefix: str) -> str:
    """'cam' -> 'can': the first string AFTER every word starting with 'cam'."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def suggest(conn, text: str, limit: int = LIMIT) -> list[str]:
    raw = text.lower()
    if not raw.strip() or len(raw) > 100:
        return []
    ends_with_space = raw.endswith(" ")
    words = re.findall(r"[a-z0-9']+", raw)
    if not words:
        return []

    if ends_with_space:
        partial, head = "", " ".join(words)
    else:
        partial, head = words[-1], " ".join(words[:-1])
    content_prev = None
    for w in reversed(words if ends_with_space else words[:-1]):
        if w not in STOPWORDS:
            content_prev = w
            break

    found: list[str] = []

    # 1) words that often follow the previous word
    if content_prev and (partial or ends_with_space):
        args = [content_prev, MIN_PAIR_FREQ]
        cond = ""
        if partial:
            cond, args = " AND w2 >= ? AND w2 < ?", args + [partial, _prefix_end(partial)]
        rows = conn.execute(
            f"SELECT w2 FROM bigrams WHERE w1 = ? AND freq >= ?{cond} "
            f"ORDER BY freq DESC LIMIT ?", args + [limit]).fetchall()
        found += [r[0] for r in rows]

    # 2) plain word completion, most common first
    #    (one letter is enough once there are earlier words: "documentary f")
    if partial and (len(partial) >= 2 or head):
        rows = conn.execute(
            "SELECT word FROM vocab WHERE word >= ? AND word < ? AND freq >= 2 "
            "ORDER BY freq DESC LIMIT ?", (partial, _prefix_end(partial), limit * 2)).fetchall()
        found += [r[0] for r in rows if r[0] != partial]

    out, seen = [], set()
    for w in found:
        full = f"{head} {w}".strip()
        if w not in seen and full != raw.strip():
            seen.add(w)
            out.append(full)
        if len(out) >= limit:
            break
    return out
