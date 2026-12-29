"""Development-only ablation of ordered query terms in title and summary."""
from research.retrieval import _root, _tokens, _STOP, Index


def pairs(text):
    words = [_root(t) for t in _tokens(text) if t not in _STOP]
    return set(zip(words, words[1:]))


def proximity(rows, query):
    terms = pairs(query)
    if not terms:
        return rows
    matched = []
    for row in rows:
        quality = max(len(pairs(row[k]) & terms) for k in ("label", "summary"))
        matched.append((row["score"] * (1 + quality / len(terms)), row))
    return [r for _, r in sorted(matched, key=lambda v: -v[0])]


def compare(journal, pid, queries, reference):
    with Index(journal, pid) as i:
        proposed = []
        for query, old in zip(queries, reference, strict=True):
            ranking = i.search(query, limit=len(journal.history), proximity=False)
            if [r["id"] for r in ranking[:5]] != old["ids"]:
                raise ValueError("Failed to reproduce baseline")
            new = proximity(ranking, query)
            proposed.append([r["id"] for r in new[:5]])
    return proposed
