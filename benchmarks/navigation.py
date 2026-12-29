"""Paired retrieval comparison on an immutable read model.

Run python -m benchmarks.navigation for the dependency-free example.
A caller may supply an offline dense() callback, returning a ranked list of
IDs per query. This is deliberately outside the journal and its read path.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
from time import perf_counter

from research import navigation, retrieval, search
from research.model import require
from research.views import brief
from tests.navigation_cases import build


def baseline_text(matches):
    lines = [f"{m['project']}/{m['id']} · {m['kind']} · {m['label']} · "
             f"{m['state'] or ''} {m['verdict'] or ''} {m['lesson'] or ''} {m['revisit'] or ''}".rstrip()
             for m in matches]
    for i, m in enumerate(matches):
        if m["decision"] == "disputed":
            lines[i] = "Есть возражения · " + lines[i]
        if m["expanded"]:
            lines[i] += " · близкий термин"
    return "\n".join(lines) or "Совпадений нет"


def compact_text(matches):
    lines = []
    for row in matches:
        label = navigation.cut(row["label"], 96)
        desc = navigation.cut(row["summary"], 138)
        if desc and not label.startswith(desc):
            label += " — " + desc
        lines.append(f"{row['id']} · {row['status']} · {navigation.cut(label, 188)}")
    return "\n".join(lines) or "Совпадений нет. Попробуйте точный метод, синоним или find."


def fusion(first, second, k=60, depth=20):
    scores = Counter()
    for ranking in (first, second):
        for pos, key in enumerate(ranking[:depth], 1):
            scores[key] += 1 / (k + pos)
    return [key for key, _ in scores.most_common()]


def predict(lab, project, queries, dense=None):
    """No answer IDs are supplied to retrieval."""
    raw, times = {}, {}
    started = perf_counter()
    with retrieval.Index(lab, [project]) as index:
        times["build"] = perf_counter() - started
        docs = index.documents()
        records = {r["id"]: dict(r, status=navigation.cut(
                       navigation.state(lab.projects[project], r["id"]), 66))
                   for r in index.records()}
        modes = ["classic", "ranked_v1", "ranked"] + (["fts"] if index.has_fts else [])
        for mode in modes:
            results = []
            t = perf_counter()
            for q in queries:
                matches = (search.find(lab, [project], q, 20) if mode == "classic"
                           else index.search(q, limit=max(len(records), 20), mode="fts" if mode == "fts" else "ranked",
                                             proximity=mode == "ranked"))
                ids = [r["id"] for r in matches[:20]]
                if mode == "classic":
                    chars = len(baseline_text(matches[:5]))
                elif mode in ("ranked", "fts"):
                    engine = mode if index.has_fts else "lexical"
                    chars = len(navigation.search_view(lab.projects[project], project, lab.top, q,
                                                       matches, 5, engine, mode)[1])
                else:
                    chars = len(compact_text([records[k] for k in ids[:5]]))
                results.append(dict(ids=ids, chars=chars))
            times[mode] = perf_counter() - t
            raw[mode] = results
        if dense is not None:
            all_ids, timing = dense(docs, queries)
            require(len(all_ids) == len(queries), "Incomplete dense run")
            times["dense"] = timing
            raw["dense"] = [dict(ids=row[:20]) for row in all_ids]
            raw["rrf"] = [dict(ids=fusion(a["ids"], b["ids"])) for a, b in
                          zip(raw["ranked"], raw["dense"], strict=True)]
        preds = {}
        for name, groups in raw.items():
            preds[name] = []
            for g in groups:
                ids = g["ids"][:5]
                require(len(ids) == len(set(ids)) and set(ids) <= records.keys(), "Bad result")
                length = g["chars"] if "chars" in g else len(compact_text([records[k] for k in ids]))
                preds[name].append(dict(ids=ids, chars=length))
    query_sha = hashlib.sha256(json.dumps(queries, ensure_ascii=False).encode()).hexdigest()
    return dict(head=lab.top, query_sha=query_sha, docs=len(docs), times=times, rankings=preds,
                guide_chars=len(navigation.overview(lab, project)[1]), brief_chars=len(brief(lab, project)),
                source={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
                        (Path(__file__), Path(navigation.__file__), Path(search.__file__),
                         Path(retrieval.__file__))})


def score(predictions, cases):
    queries = [c["query"] for c in cases]
    require(predictions["query_sha"] == hashlib.sha256(json.dumps(queries, ensure_ascii=False)
                                                      .encode()).hexdigest(), "Queries changed")
    summary, base = {}, None
    for name, rows in predictions["rankings"].items():
        ranks, groups = [], {}
        for c, row in zip(cases, rows, strict=True):
            rank = next((i for i, k in enumerate(row["ids"], 1) if k in c["accept"]), 0)
            ranks.append(rank)
            g = groups.setdefault(c["group"], [0, 0])
            g[1] += 1
            g[0] += 0 < rank <= 3
        good = {i for i, r in enumerate(ranks) if 0 < r <= 3}
        if name == "classic":
            base = good
        summary[name] = dict(n=len(cases), hit1=ranks.count(1), hit3=len(good),
                             hit5=sum(bool(v) for v in ranks), ranks=ranks,
                             mrr5=sum(1 / v for v in ranks if v) / len(ranks),
                             chars=sum(row["chars"] for row in rows), by_group=groups,
                             won=sorted(good - base), lost=sorted(base - good))
    return summary


if __name__ == "__main__":
    journal, project_id, tests = build()
    result = predict(journal, project_id, [c["query"] for c in tests])
    print(json.dumps(score(result, tests), indent=2, ensure_ascii=False))
