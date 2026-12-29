"""Ranking ablations on an in-memory snapshot, independent of the live CLI.

No parameters are learned here. Preserve the unmodified baseline and change
one mechanism at a time. Use with the same questions as benchmarks.navigation.
"""
from collections import defaultdict
from math import log
import re
import hashlib
import json
from time import perf_counter
from research import navigation, retrieval as r
from .navigation import compact_text, score, build


def variants(index, question, state):
    tokens = list(dict.fromkeys(r._tokens(question)))
    terms = [t for t in tokens if t not in r._STOP] or tokens
    literal = r.clean(question)
    phrases = r._phrases(question)
    fts = index._fts(terms)
    peak = max(fts.values(), default=0) or 1
    n = len(index._rows)

    def weight(root):
        return 1 + .25 * log(1 + n / (1 + index._df[root]))

    attrs = [(t, r._root(t), r._ALIASES.get(r._root(t), ()), weight(r._root(t))) for t in terms]
    roots = defaultdict(list)
    near = {}
    for word, root, synonyms, _ in attrs:
        roots[root].append(word)
        if not index._df[root] and not synonyms and re.fullmatch(r"[а-я]{6,}|[a-z]{6,}", root):
            best = []
            for other in index._df:
                if other[:4] != root[:4] or not other.isalpha() or len(other) < 5:
                    continue
                shared = next((i for i,(a,b) in enumerate(zip(root,other)) if a != b), min(len(root),len(other)))
                share = shared / max(len(root),len(other))
                if share >= .64 and shared >= 5:
                    best.append((share, other))
            near[root] = [name for _, name in sorted(best, reverse=True)[:2]]

    base, coverage, prefix = [], [], []
    sequence = {}
    for i, (row, topics, _, words, stems, seq) in enumerate(index._rows):
        exact = literal in (row["id"], row["project"] + "/" + row["id"], row["method"])
        rank, hits = r.Index._rank(row, words, stems, attrs, literal, fts.get(i,0) / peak)
        if not hits:
            continue
        sequence[row["id"]] = seq
        base.append(dict(row, score=rank))
        total = matched = rough = 0.0
        literal_hit = False
        for root, originals in roots.items():
            direct = max(words.get(x,0) for x in originals)
            confidence, value = 1., direct
            actual = root
            if not direct and root in stems:
                confidence, value = .90, stems[root]
            if value:
                literal_hit = True
            else:
                fallback = [(stems[k], k) for k in r._ALIASES.get(root, ()) if k in stems]
                if fallback:
                    value, actual = max(fallback)
                    confidence = .45
                elif near.get(root):
                    rough += max((stems.get(y,0) for y in near[root]),default=0)
            if value:
                matched += confidence
                total += confidence * weight(actual) * (1 + value)
        adjusted = total * matched / len(roots) + fts.get(i,0)/peak
        if row["kind"] in ("lesson","finding") or row["state"] == "concluded":
            adjusted *= 1.15
        if row["state"] in ("withdrawn","cancelled","Требует сверки") or str(row["state"]).startswith("Заменено"):
            adjusted *= .4
        coverage.append(dict(row, score=rank if exact else round(adjusted,7)))
        prefix.append(dict(row,score=rank if exact or not literal_hit else rank + .25*rough))

    def ranked(data, *, late=False, collapse=False):
        result = [rec.copy() for rec in data]
        result.sort(key=lambda item:(-item["score"],-sequence[item["id"]],item["project"],item["id"]))
        if not late:
            result = r._diverse(result, literal)
        if phrases:
            for item in result:
                key = (item["project"],item["id"])
                if literal in (key[1],"/".join(key),item["method"]):
                    continue
                count = max(len(phrases & part) for part in index._phrase_sets[key])
                item["score"] *= 1 + count/len(phrases)
            result.sort(key=lambda item:-item["score"])
        if late:
            result = r._diverse(result,literal)
        if collapse:
            seen, top, tail = set(), [], []
            for row in result:
                key = (row["project"],row["method"],row["verdict"] or row["state"],row["decision"])
                if (key in seen and row["method"] and
                        literal not in (row["method"],row["id"],row["project"]+"/"+row["id"])):
                    tail.append(row)
                else:
                    top.append(row)
                seen.add(key)
            result = top + tail
        return dict(ids=[p["id"] for p in result[:5]],chars=len(compact_text([dict(t,status=state[t['id']]) for t in result[:5]])))

    return dict(classic=ranked(base), late=ranked(base,late=True), collapse=ranked(base,collapse=True),
                coverage=ranked(coverage), prefix=ranked(prefix))


def predict(journal,pid,questions):
    methods = defaultdict(list)
    t = perf_counter()
    with r.Index(journal,pid) as index:
        setup = perf_counter()-t
        state = {t['id']: navigation.cut(navigation.state(journal.projects[pid], t['id']),66)
                 for t in index.records()}
        for question in questions:
            for key,row in variants(index,question,state).items():
                methods[key].append(row)
    return dict(setup=setup, rankings=dict(methods), elapsed=perf_counter()-t,
                query_sha=hashlib.sha256(json.dumps(questions, ensure_ascii=False).encode()).hexdigest())


if __name__ == "__main__":
    journal,pid,questions = build()
    out = predict(journal,pid,[t["query"] for t in questions])
    for key,summary in score(out,questions).items():
        print(key,summary["hit1"],summary["hit3"],summary["hit5"])
