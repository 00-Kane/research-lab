"""Disposable, project-scoped index of the validated journal projection.

Both the full-text table and the supplementary lexical index live in memory.
Only selected text fields are indexed. No attachments, runner streams or external files.
"""
from collections import Counter
from math import log
import re
import sqlite3
from unicodedata import category

from .model import (ACTIONS, FINDINGS, OBS, STATUS, VERDICT, clean, effective,
                    lesson_state, require)
from .search import FAMILIES
from .views import clip


_CJK_CHARS = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff\U00020000-\U000323af"
_CJK = re.compile(f"[{_CJK_CHARS}]")
_CJK_RUNS = re.compile(f"[{_CJK_CHARS}]+|[^{_CJK_CHARS}]+")
_STOP = set(("а без в во где для до за из и или к как какая какие какой когда мы на о об от по почему "
             "при про с со у чем что чтобы это я "
             "a an and are as at be by for from how in is of on or our the to was what when why with").split())


def _tokens(text, *, indexing=False):
    """Preserve combining marks (e.g. Hindi). Split unsegmented CJK into overlapping pairs."""
    token = []
    for c in clean(text).replace("ё", "е") + " ":
        if c.isalnum() or (token and category(c).startswith("M")):
            token.append(c)
            continue
        if token:
            chunk = "".join(token)
            if not _CJK.search(chunk):
                yield chunk
            else:
                for part in _CJK_RUNS.findall(chunk):
                    if len(part) < 2 or not _CJK.match(part):
                        yield part
                    else:
                        yield from (a + b for a, b in zip(part, part[1:]))
                        if indexing:
                            yield from part
            token.clear()


_RU = re.compile(r"([а-я]{3,}?)(иями|иях|иям|ией|ями|ами|ого|его|ому|ему|ыми|ими|ая|яя|ое|ее|ой|ий|ый|ие|ые|"
                 r"ию|ии|ия|ую|юю|ах|ях|ам|ям|ом|ем|ов|ев|ей|ых|их|ым|им|а|я|ы|и|о|е|у|ю|ь)")
_EN = re.compile(r"([a-z]{3,}?)(ies|ing|ed|es|s)")


def _root(token):
    # These are low-weight alternatives only. Preserve original tokens for exact matches.
    if match := _RU.fullmatch(token):
        return match[1]
    if match := _EN.fullmatch(token):
        if match[2] == "ies":
            return match[1] + "y"
        if match[2] == "es" and not match[1].endswith(("s", "ch", "sh", "x", "z")):
            return token[:-1]
        return match[1]
    return token


# General engineering vocabulary only. No catalogue or project terms.
_FAMILIES = [*FAMILIES, *(s.split() for s in (
    "latency delay задержка отклик",
    "performance speed производительность быстродействие скорость",
    "benchmark бенчмарк",
    "baseline эталон",
    "metrics metric метрика показатель",
    "batch batching пакет пачка",
    "evaluation оценка измерение замер",
    "error ошибка bug дефект",
    "failure сбой отказ",
    "failed сбой неудача провал",
    "negative отрицательный неудача",
    "positive положительный выигрыш",
    "uncertain неопределенный",
    "disputed спорный возражение",
    "cache caching cached",
    "parsing parse parser парсинг разбор парсер",
    "quality качество",
    "precision точность",
    "recall полнота",
    "test тест испытание",
    "classification классификация",
    "embedding эмбеддинг",
    "vector вектор",
    "normalization нормализация нормализовать",
    "labeling разметка аннотация",
    "extraction извлечение",
    "noise шум помеха",
    "conflict противоречие конфликт",
    "cost цена стоимость",
    "context контекст",
    "memory память",
    "threshold порог",
))]
_ALIASES = {}
for family in _FAMILIES:
    roots = {_root(token) for token in family}
    for term in roots:
        _ALIASES.setdefault(term, set()).update(roots - {term})


def _join(*parts):
    return " ".join(dict.fromkeys(v for v in parts if v))


def _phrases(text):
    words = [_root(t) for t in _tokens(text) if t not in _STOP]
    return set(zip(words, words[1:]))


def matching_decisions(project, query, matches):
    """Prefer coverage, then source date. A mention in a path or next step is insufficient."""
    terms = {_root(t) for t in _tokens(query) if t not in _STOP}
    candidates = []
    for hit in matches:
        if hit["kind"] != "finding" or hit["state"] != "decision":
            continue
        key = hit["id"]
        f = project["findings"][key]
        explicit = clean(query) in (key, f"{hit['project']}/{key}", f.get("method"))
        content = _join(f["title"], f["fact"], f["meaning"], f.get("method"), *f.get("tags", ()))
        shared = terms.intersection(_root(t) for t in _tokens(content))
        if not explicit and (len(shared) < min(2, len(terms)) or not shared or 2 * len(shared) < len(terms)):
            continue
        priority = (explicit, len(shared), f["date"], project["origins"][key]["seq"])
        candidates.append((priority, hit))
    return [hit for _, hit in sorted(candidates, key=lambda pair: pair[0], reverse=True)]


def _card(pid, p, key, origin):
    """Return the existing find fields, a concise overview, and searchable fields."""
    kind = origin["kind"]
    item = p[kind + "s"][key]
    state = item.get("state", item.get("outcome"))
    decision = verdict = None
    method = item.get("method")
    topics = list(item.get("tags", ()))
    lesson, revisit = item.get("meaning"), item.get("next")
    context = details = ""
    if kind == "finding":
        title = item["title"]
        summary = _join(lesson, item["fact"])
        context = item["limits"]
        details = _join(item["ref"], item["date"], FINDINGS[state], state)
    elif kind == "lesson":
        state = lesson_state(p, item)
        title = item["claim"]
        summary = _join(state, item["scope"], item["caveat"])
        details = _join(*item["plans"], item.get("supersedes"))
        revisit = item["revisit"]
    elif kind == "source":
        title = item["observation"]
        summary = item["why"]
        topics.append(item["domain"])
        details = _join(item["ref"], item["location"], item["version"])
    elif kind == "idea":
        title = item["mechanism"]
        summary = item["hypothesis"]
        context = _join(item["transfer"], item["risk"], item["falsifier"])
        details = _join(*item["sources"])
    else:
        plan = item["plan"]
        idea = p["ideas"][plan["idea"]]
        title, method = plan["candidate"], plan.get("method")
        topics.extend(idea.get("tags", ()))
        conclusion = item.get("conclusion", {})
        note = item.get("note", {})
        decision = effective(item)
        if state in ("cancelled", "withdrawn"):
            lesson = item["change"]["reason"]
            summary = _join(STATUS[state], lesson)
        else:
            verdict = item.get("verdict")
            lesson = conclusion.get("facts")
            revisit = conclusion.get("revisit", note.get("next"))
            summary = _join("Есть возражения." if decision == "disputed" else "",
                            lesson or note.get("fact") or idea["hypothesis"])
        context = _join(idea["mechanism"], conclusion.get("explanation"), conclusion.get("limits"),
                        idea["risk"], idea["transfer"])
        obs = item.get("observation", {})
        details = _join(plan["idea"], plan["dataset"], plan["baseline"], plan["metric"],
                        plan["procedure"], plan["conditions"], plan.get("reason"), plan.get("difference"),
                        conclusion.get("next"), note.get("fact"), obs.get("evidence"),
                        *(r["reason"] for r in item["reviews"]), item.get("decision", {}).get("reason"),
                        STATUS[state], verdict, VERDICT.get(verdict), decision, ACTIONS.get(decision),
                        obs.get("status"), OBS.get(obs.get("status")))
    if method:
        topics.append(method)
    record = dict(project=pid, id=key, kind=kind, label=title, state=state, decision=decision,
                  verdict=verdict, lesson=lesson, revisit=revisit, method=method,
                  topic=topics[0] if topics else None, summary=clip(summary, 240))
    fields = (title, _join(key, *topics), summary, context, _join(details, revisit))
    return record, topics, fields


def _connect():
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(title, meta, summary, context, details, tokenize='ascii')")
    except sqlite3.OperationalError as exc:
        db.close()
        if "no such module: fts5" in str(exc).lower():
            return None
        raise
    return db


class Index:
    """A read-only snapshot. Rebuild after a journal update. Can be used as a context manager."""

    def __init__(self, lab, projects):
        self._rows = []
        self._phrase_sets = {}
        self._df = Counter()
        self._db = _connect()
        self.has_fts = self._db is not None
        self._closed = False
        try:
            for pid in dict.fromkeys([projects] if isinstance(projects, str) else projects):
                require(pid in lab.projects, f"Неизвестный проект {pid}")
                p = lab.projects[pid]
                for key, origin in p["origins"].items():
                    self._index(*_card(pid, p, key, origin), origin["seq"])
        except BaseException:
            self.close()
            raise

    def _index(self, record, topics, fields, seq):
        self._phrase_sets[(record["project"], record["id"])] = (
            _phrases(record["label"]), _phrases(record["summary"]))
        title, _, summary, context, _ = fields
        text = clip(_join(title, summary, context), 900)
        sections = [list(_tokens(field, indexing=True)) for field in fields]
        if self.has_fts:
            self._db.execute("INSERT INTO docs VALUES(?,?,?,?,?)", [" ".join(v) for v in sections])
        # The highest weight wins when a term occurs in several sections.
        words = {t: w for column, w in zip(reversed(sections), (1, 1.7, 2.5, 3, 3.5)) for t in column}
        stems = {}
        for t, weight in words.items():
            root = _root(t)
            stems[root] = max(weight, stems.get(root, 0))
        self._df.update(stems.keys())
        self._rows.append((record, {clean(v) for v in topics}, text, words, stems, seq))

    def records(self):
        """Copy the display fields to compare alternative rankings on the same snapshot."""
        require(not self._closed, "Индекс закрыт")
        return [dict(row[0]) for row in self._rows]

    def documents(self):
        """Short text for optional local embeddings. IDs are separate, raw evidence is omitted."""
        require(not self._closed, "Индекс закрыт")
        return [dict(project=r["project"], id=r["id"], text=text) for r, _, text, *_ in self._rows]

    def _fts(self, query):
        if not self.has_fts:
            # Deterministic lexical fallback on SQLite builds compiled without FTS5.
            return {i: sum(1 for t in query if t in words) for i, (_, _, _, words, _, _) in enumerate(self._rows)}
        # Bind quoted terms only, never user-supplied FTS expressions.
        expression = " OR ".join(f'"{t}"' for t in query)
        rows = self._db.execute("SELECT rowid, -bm25(docs) FROM docs WHERE docs MATCH ?", (expression,))
        return {i - 1: score for i, score in rows}

    def search(self, query, limit=5, *, mode="ranked", kind=None, topic=None, proximity=True):
        require(not self._closed, "Индекс закрыт")
        require(mode in ("fts", "ranked"), "Неизвестный режим поиска")
        require(type(limit) is int and limit > 0, "Нужен положительный предел выдачи")
        require(isinstance(query, str), "Введите текст запроса")
        require(topic is None or isinstance(topic, str), "Укажите текстовую тему")
        raw = list(dict.fromkeys(_tokens(query)))
        require(raw, "Введите слова для поиска")
        require(len(raw) <= 128, "Сократите запрос до 128 разных слов или пар символов")
        literal = clean(query)
        terms = ([t for t in raw if t not in _STOP] or raw) if mode == "ranked" else raw
        ranks = self._fts(terms)
        peak = max(ranks.values(), default=0) or 1
        wanted = clean(topic) if topic else None
        features = []
        if mode == "ranked":
            for term in terms:
                root = _root(term)
                rarity = log(1 + len(self._rows) / (1 + self._df[root]))
                features.append((term, root, _ALIASES.get(root, ()), 1 + .25 * rarity))
        ranked = []
        for i, (r, topics, _, words, stems, seq) in enumerate(self._rows):
            if (kind and r["kind"] != kind) or (wanted and wanted not in topics):
                continue
            found = [t for t in terms if t in words]
            fts = ranks.get(i, 0)
            if mode == "fts":
                if not fts:
                    continue
                score, matched = fts, found
            else:
                score, matched = self._rank(r, words, stems, features, literal, fts / peak)
                if not matched:
                    continue
            expanded = not found and literal not in (r["id"], f"{r['project']}/{r['id']}")
            ranked.append((score, seq, dict(r, terms=matched, expanded=expanded, score=score)))
        ranked.sort(key=lambda row: (-row[0], -row[1], row[2]["project"], row[2]["id"]))
        results = [r for _, _, r in ranked]
        if mode == "ranked":
            # Prefer the same words next to one another in a short field.
            # Keep exact ID and method bonuses independent of the wording.
            if proximity and (pairs := _phrases(query)):
                for item in results:
                    key = (item["project"], item["id"])
                    if literal in (key[1], "/".join(key), item["method"]):
                        continue
                    count = max(len(pairs & part) for part in self._phrase_sets[key])
                    item["score"] *= 1 + count / len(pairs)
                results.sort(key=lambda item: -item["score"])
            # Decide which result represents a method only after the final
            # wording score. Otherwise insertion order can suppress the best hit.
            results = _diverse(results, literal)
        return results[:limit]

    @staticmethod
    def _rank(row, words, stems, features, literal, fts):
        # Reward coverage before frequency, and distinguish inflections from looser alternatives.
        matched, total = [], 0.0
        for term, root, variants, importance in features:
            weight = max(words.get(term, 0), .90 * stems.get(root, 0))
            if not weight and variants:
                weight = .45 * max(stems.get(a, 0) for a in variants)
            if weight:
                matched.append(term)
                total += importance * (1 + weight)
        coverage = len(matched) / len(features)
        score = total * coverage + fts
        if row["kind"] in ("lesson", "finding") or row["state"] == "concluded":
            score *= 1.15
        if row["state"] in ("withdrawn", "cancelled", "Требует сверки") or str(row["state"]).startswith("Заменено"):
            score *= .4
        if literal == row["id"] or literal == f"{row['project']}/{row['id']}":
            return round(score + 10000, 7), matched or [row["id"]]
        if literal == row["method"]:
            score += 1000
        return round(score, 7), matched

    def close(self):
        if self._db is not None:
            self._db.close()
        self._rows.clear()
        self._phrase_sets.clear()
        self._df.clear()
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _diverse(rows, literal):
    """Favor independent approaches among close scores, keeping conflicting outcomes distinct."""
    seen = set()
    for row in rows:
        method = row["method"]
        if not method or literal == method:
            continue
        group = (row["project"], method, row["verdict"] or row["state"], row["decision"])
        if group in seen:
            row["score"] = round(.7 * row["score"], 7)
        seen.add(group)
    return sorted(rows, key=lambda r: -r["score"])
