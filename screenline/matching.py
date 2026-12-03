"""Name normalization and fuzzy matching, implemented from scratch (stdlib only)."""
import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
_WS = re.compile(r"\s+")


def normalize(name: str) -> str:
    """Lowercase, strip accents/punctuation, collapse whitespace."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", str(name))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = _NON_ALNUM.sub(" ", text)
    return _WS.sub(" ", text).strip()


def levenshtein(a: str, b: str) -> int:
    """Classic DP edit distance, O(len(a)*len(b)) time, O(len(b)) space."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            current[j] = min(
                previous[j] + 1,        # deletion
                current[j - 1] + 1,     # insertion
                previous[j - 1] + cost,  # substitution
            )
        previous = current
    return previous[len(b)]


def _similarity(a: str, b: str) -> float:
    """Levenshtein similarity as a 0-100 score."""
    if not a and not b:
        return 100.0
    if not a or not b:
        return 0.0
    distance = levenshtein(a, b)
    return round(100.0 * (1.0 - distance / max(len(a), len(b))), 2)


def score_match(query: str, candidate: str):
    """
    Score a query against one candidate name.
    Returns (score: float 0-100, match_type: str).
    match_type is one of: exact, token_reorder, fuzzy.
    Alias handling is done by the caller (it scores each alias and
    relabels an exact alias hit as 'alias').
    """
    q = normalize(query)
    c = normalize(candidate)
    if not q or not c:
        return 0.0, "fuzzy"
    if q == c:
        return 100.0, "exact"
    q_tokens = q.split()
    c_tokens = c.split()
    if sorted(q_tokens) == sorted(c_tokens):
        return 95.0, "token_reorder"
    direct = _similarity(q, c)
    # Token-sorted comparison makes reordering + a typo still score well.
    reordered = _similarity(" ".join(sorted(q_tokens)), " ".join(sorted(c_tokens)))
    # Best single-token alignment helps short names with one typo'd token.
    token_best = 0.0
    if len(q_tokens) == len(c_tokens):
        per_token = [_similarity(qt, ct) for qt, ct in zip(sorted(q_tokens), sorted(c_tokens))]
        token_best = round(sum(per_token) / len(per_token), 2) if per_token else 0.0
    return max(direct, reordered, token_best), "fuzzy"
