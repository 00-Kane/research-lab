"""Офлайн-поиск в журнале и в явно выбранных исходниках."""
from pathlib import Path
import os
import stat

from .model import MAX_FILE, canonical, digest, effective, lesson_state, require, words, source_record

TEXT_EXT = {".md", ".txt", ".py", ".rs", ".go", ".java", ".js", ".ts", ".tsx", ".jsx",
            ".css", ".html", ".c", ".cpp", ".h", ".hpp", ".cs", ".sql", ".rb", ".swift", ".kt",
            ".ps1", ".toml", ".yaml", ".yml", ".json", ".jsonl", ".csv"}
SKIP = {"node_modules", "venv", "dist", "build", "target", "__pycache__", "vendor", "secrets"}


def visible(obj):
    if isinstance(obj, list):
        return [visible(x) for x in obj]
    if isinstance(obj, dict):
        return {k: visible(v) for k, v in obj.items() if k not in ("data", "stdout", "stderr")}
    return obj


def detail(lab, project, key, *, history=True):
    p = lab.projects[project]
    require(key in p["origins"], f"Не найдено {project}/{key}")
    origin = p["origins"][key]
    kind = origin["kind"]
    item = p[kind + "s"][key]
    result = {"project": project, "goal": p["goal"], **origin, "item": item}
    if kind == "plan":
        idea = p["ideas"][item["plan"]["idea"]]
        result["idea"] = idea
        result["sources"] = [source_record(lab.projects, project, ref) for ref in idea["sources"]]
        result["followups"] = [k for k, t in p["plans"].items()
                               if key in (t["plan"].get("retest_of"), t["plan"].get("replicate_of"))]
    elif kind == "lesson":
        result["state"] = lesson_state(p, item)
        result["support"] = {name: {k: v for k, v in p["plans"][name].items()
                                     if k in ("verdict", "state", "conclusion", "decision", "reviews")}
                             for name in item["plans"]}
    elif kind == "idea":
        result["sources"] = [source_record(lab.projects, project, ref) for ref in item["sources"]]
        result["plans"] = [k for k, t in p["plans"].items() if t["plan"]["idea"] == key]
    elif kind == "source":
        result["uses"] = [f"{pr}/{k}" for pr, data in lab.projects.items() for k, idea in data["ideas"].items()
                          if f"{project}/{key}" in idea["sources"] or (project == pr and key in idea["sources"])]
    if history:
        result["history"] = [e for e in lab.history if e["project"] == project and
                             e["record"].get("plan", e["record"].get("id")) == key]
    return visible(result)


# Лексические подсказки из второго прототипа. Сначала ранжируем точные слова.
FAMILIES = [
    set(row.split()) for row in (
        "восстановление откат checkpoint restore recovery rollback resume",
        "дубли дубликаты дедупликация dedup deduplicate unique distinct",
        "кэш кеш cache memoize memoization reuse",
        "ранжирование сортировка rank ranking rerank сортировать",
        "поиск индекс lookup index search",
        "проверка проверять контроль validate verify audit",
    )
]


def alternatives(query):
    return set().union(*(family for family in FAMILIES if query & family)) - query


def terms(query):
    result = set(words(query))
    require(result, "Введите слова для поиска")
    return result


def hits(text, query):
    target = " ".join(words(text))
    return sorted(term for term in query if term in target)


def find(lab, projects, query, limit=15):
    q = terms(query)
    extra = alternatives(q)
    matches = []
    for pid in projects:
        p = lab.projects[pid]
        for key, origin in p["origins"].items():
            kind = origin["kind"]
            item = p[kind + "s"][key]
            if kind == "finding":
                label = item["title"]
            elif kind == "source":
                label = item["observation"]
            elif kind == "lesson":
                label = item["claim"]
            elif kind == "idea":
                label = item["mechanism"]
            else:
                label = item["plan"]["candidate"]
            text = canonical(visible(item))
            linked = ""
            if kind == "plan":
                linked = canonical(p["ideas"][item["plan"]["idea"]])
            found = hits(text + linked, q)
            literal = len(found)
            if not found and extra:
                found = hits(text + linked, extra)
            if found:
                active = item.get("state") not in ("withdrawn", "cancelled")
                matches.append({"project": pid, "id": key, "kind": kind, "label": label,
                                "terms": found, "expanded": not literal,
                                "decision": effective(item) if kind == "plan" else None,
                                "state": lesson_state(p, item) if kind == "lesson" else item.get("state", item.get("outcome")),
                                "verdict": item.get("verdict") if active else None,
                                "lesson": (item.get("conclusion", {}).get("facts", item.get("meaning")) if active else item["change"]["reason"]),
                                "revisit": item.get("conclusion", item).get("revisit", item.get("next")) if active else None,
                                "score": literal * 10 + len(hits(label, q))})
    return sorted(matches, key=lambda m: -m["score"])[:limit]


def related(project, r):
    if r["kind"] not in ("idea", "plan"):
        return []
    group = project[r["kind"] + "s"]

    def tokens(item):
        return set(words(item.get("candidate", item.get("mechanism", ""))))

    q = tokens(r)
    return [key for key, value in group.items()
            if (v := tokens(value.get("plan", value))) and len(q & v) / len(q | v) >= 0.5]


def safe_path(path):
    if path.is_symlink() or path.name.startswith(".") or path.name.casefold() in SKIP:
        return False
    attrs = getattr(path.stat(follow_symlinks=False), "st_file_attributes", 0)
    return not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT


def excerpt(line, found):
    text = line.strip()
    if len(text) <= 300:
        return text
    normalized = text.casefold().replace("ё", "е")
    offsets = [normalized.find(term) for term in found if term in normalized]
    center = min(offsets, default=0)
    start = min(max(0, center - 90), len(text) - 300)
    return ("…" if start else "") + text[start:start + 300] + ("…" if start + 300 < len(text) else "")


def scan(root, query, limit=15):
    root = Path(root).absolute()
    require(root.is_dir() and not root.is_symlink() and
            not getattr(root.stat(follow_symlinks=False), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "Укажите обычную локальную папку")
    q = terms(query)
    extra = alternatives(q)
    results, skipped, scanned = [], 0, 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if safe_path(base / d))
        for name in sorted(files):
            path = base / name
            if path.suffix.lower() not in TEXT_EXT or any(token in name.lower()
                                                         for token in ("secret", "credential", "password")):
                continue
            try:
                if not safe_path(path) or not path.is_file() or path.stat().st_size > MAX_FILE:
                    skipped += 1
                    continue
                data = path.read_bytes()
                text = data.decode("utf-8-sig")
                scanned += 1
            except (UnicodeError, OSError):
                skipped += 1
                continue
            best = None
            for n, line in enumerate(text.splitlines(), 1):
                found = hits(line, q)
                literal = len(found)
                if not found and extra:
                    found = hits(line, extra)
                if found and (best is None or literal > best["literal"]):
                    best = {"path": path.relative_to(root).as_posix(), "line": n,
                            "text": excerpt(line, found), "terms": found, "literal": literal}
            if best:
                results.append({**best, "sha256": digest(data)})
    return {"scanned": scanned, "skipped": skipped, "matching": len(results),
            "hits": sorted(results, key=lambda row: -row["literal"])[:limit]}
