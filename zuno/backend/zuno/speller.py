"""Spelling correction: "Did you mean ...?"

The dictionary is every word Zuno has seen while indexing (the `vocab`
table: word -> how many pages contain it). Popular words make better
suggestions, and words seen on only one page are often typos themselves,
so they never get suggested.

Finding close words fast: the SymSpell trick
--------------------------------------------
"Edit distance" = how many single-letter changes turn one word into another
(insert, delete, substitute, or swap two neighbours: "teh" -> "the").

Comparing a typo against every word in the dictionary is slow. SymSpell
instead uses only DELETIONS:
  - at index time, for every dictionary word store all versions of it with
    1 or 2 letters deleted:   "camera" -> "amera", "cmera", "caera", "camra", ...
  - at query time, make the same deletions of the typo:  "camra" -> "camr", "amra", ...
  - any dictionary word that shares a deletion with the typo is a candidate!
    ("camera" minus 'e' = "camra" = the typo itself)
Then we check the real edit distance only for those few candidates.
The deletions live in SQLite (`spell_deletes`), so memory use stays small.
"""
import re
from collections import Counter
from itertools import combinations

from .tokenizer import STOPWORDS, stem, tokenize

MIN_FREQ = 2           # a word must appear on at least this many pages to be suggested
MIN_LEN, MAX_LEN = 3, 20
WORD_RE = re.compile(r"^[a-z]+$")


def max_distance(word: str) -> int:
    """Short words get fewer allowed edits, or 'cat' would 'correct' to 'car'."""
    return 0 if len(word) < 3 else 1 if len(word) <= 4 else 2


def deletes(word: str, max_d: int) -> set[str]:
    out = {word}
    for d in range(1, max_d + 1):
        if len(word) - d < 1:
            break
        for idx in combinations(range(len(word)), d):
            out.add("".join(c for i, c in enumerate(word) if i not in idx))
    return out


def edit_distance(a: str, b: str) -> int:
    """Damerau-Levenshtein (optimal string alignment): insert, delete,
    substitute, or swap two adjacent letters each cost 1."""
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


# ---------------------------------------------------------------- building
def page_words(text: str) -> set[str]:
    """Dictionary-worthy words on one page (counted once per page)."""
    return {w for w in tokenize(text)
            if MIN_LEN <= len(w) <= MAX_LEN and WORD_RE.match(w) and w not in STOPWORDS}


def add_to_vocab(conn, counts: Counter):
    conn.executemany(
        "INSERT INTO vocab (word, freq) VALUES (?, ?) "
        "ON CONFLICT(word) DO UPDATE SET freq = freq + excluded.freq", counts.items())


def build_spell_index(conn, log=print):
    conn.execute("DELETE FROM spell_deletes")
    words = conn.execute("SELECT word FROM vocab WHERE freq >= ?", (MIN_FREQ,)).fetchall()
    batch = []
    for (word,) in words:
        batch.extend((d, word) for d in deletes(word, max_distance(word)))
        if len(batch) > 50_000:
            conn.executemany("INSERT OR IGNORE INTO spell_deletes VALUES (?, ?)", batch)
            batch.clear()
    conn.executemany("INSERT OR IGNORE INTO spell_deletes VALUES (?, ?)", batch)
    conn.commit()
    log(f"Spelling: {len(words)} dictionary words.")


# ---------------------------------------------------------------- querying
def _freq(conn, word: str) -> int:
    row = conn.execute("SELECT freq FROM vocab WHERE word = ?", (word,)).fetchone()
    return row[0] if row else 0


def suggest_word(conn, word: str) -> str | None:
    """Best dictionary word for `word`, or None if it looks fine / nothing close."""
    word = word.lower()
    max_d = max_distance(word)
    if max_d == 0 or not WORD_RE.match(word):
        return None
    own_freq = _freq(conn, word)
    if own_freq >= MIN_FREQ:
        return None                      # a real word in our index: leave it alone
    keys = list(deletes(word, max_d))
    rows = conn.execute(
        f"SELECT DISTINCT word FROM spell_deletes WHERE del IN ({','.join('?' * len(keys))})",
        keys).fetchall()
    best = None  # (distance, -freq, word)
    for (cand,) in rows:
        if cand == word:
            continue
        d = edit_distance(word, cand)
        if d > max_d:
            continue
        key = (d, -_freq(conn, cand), cand)
        if best is None or key < best:
            best = key
    if best is None:
        return None
    dist, neg_freq, cand = best
    if own_freq > 0 and not (dist == 1 and -neg_freq >= 20 * own_freq):
        return None                      # rare but present: only fix obvious typos
    if stem(cand) == stem(word):
        return None                      # "cameras" vs "camera": same search anyway
    return cand


def correct_query(conn, query: str) -> tuple[str | None, bool]:
    """Return (fixed query or None, sure).
    sure=True when every word we replaced appears nowhere in the index,
    so searching it as typed is pointless: the engine should auto-correct."""
    changed, sure = False, True

    def fix(m: re.Match) -> str:
        nonlocal changed, sure
        w = m.group()
        if w.lower() in STOPWORDS:
            return w
        s = suggest_word(conn, w)
        if s:
            changed = True
            if _freq(conn, w.lower()) > 0:
                sure = False
            return s
        return w

    fixed = re.sub(r"[A-Za-z]+", fix, query)
    return (fixed, sure) if changed else (None, False)
