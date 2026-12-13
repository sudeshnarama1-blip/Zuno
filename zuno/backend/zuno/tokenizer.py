"""Turn raw text into index terms.

Pipeline:  text -> lowercase -> split into words -> drop stopwords -> stem

The SAME function must be used at index time and at query time, otherwise
"Running" in a page would never match "runs" in a query.
"""
import re

TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just me more most my myself no nor
not now of off on once only or other our ours ourselves out over own same she
should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where
which while who whom why will with would you your yours yourself yourselves
""".split())


# Words that look plural/inflected but aren't -- every stemmer needs a few.
NO_STEM = frozenset("lens news series species physics analysis basis thesis bus gas "
                    "this yes always perhaps canvas chaos atlas bias".split())
IRREGULAR = {"lenses": "lens", "analyses": "analysis", "theses": "thesis"}
VOWELS = set("aeiou")


def _cvc(w: str) -> bool:
    """consonant-vowel-consonant ending, e.g. 'grad', 'mak', 'hop'."""
    return (len(w) >= 3 and w[-1] not in VOWELS and w[-1] not in "wxy"
            and w[-2] in VOWELS and w[-3] not in VOWELS)


def stem(word: str) -> str:
    """A small rule-based suffix stripper (a 'light' stemmer).

    Real engines use Porter/Snowball; this keeps the idea visible:
    map word variants onto one shared root so they match each other.
      cats -> cat, running -> run, searched -> search, studies -> study
    """
    if len(word) <= 3 or word.isdigit() or word in NO_STEM:
        return word
    w = word
    if w.endswith("'s"):
        w = w[:-2]
    if w in IRREGULAR:
        return IRREGULAR[w]
    if w.endswith("ies") and len(w) > 4:            # studies -> study
        w = w[:-3] + "y"
    elif w.endswith(("sses", "xes", "zes", "ches", "shes")):  # boxes -> box
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):  # cameras -> camera
        w = w[:-1]
    if w.endswith("eed"):                        # speed, need, exceed, proceed: not past tense
        return w
    for suffix in ("ingly", "edly", "ing", "ed", "ly"):
        rest = w[: -len(suffix)]
        # Porter's rule: what's left must contain a vowel (string, spring stay whole)
        if w.endswith(suffix) and len(rest) >= 3 and any(c in VOWELS for c in rest):
            w = w[: -len(suffix)]
            # running -> runn -> run   (undo doubled consonant)
            if len(w) >= 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            # grading -> grad -> grade,  making -> mak -> make  (restore lost 'e')
            elif _cvc(w) and (len(w) == 3 or (len(w) == 4 and w[0] not in VOWELS)):
                w += "e"
                return w
            break
    return w


def tokenize(text: str) -> list[str]:
    """Words exactly as they appear (lowercased). Used for snippets."""
    return TOKEN_RE.findall(text.lower())


def analyze(text: str) -> list[str]:
    """Index terms: tokenized, stopwords removed, stemmed."""
    return [stem(t) for t in tokenize(text) if t not in STOPWORDS]
