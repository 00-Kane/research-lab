"""Точка входа Research Lab. Все рабочие пути задаются явно или относительно текущей папки."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from research.journal import open_lab, restore, write_new
from research.model import (MAX_FILE, SCHEMA, Invalid, attachment, clean, digest, file_bytes, needs_other_actor,
                            require, shape, strict_json)
from research.runner import run_local
from research.search import detail, find, related, scan, visible
from research.views import brief, comparison, counts, outcome, report
from research.version import fingerprint


def parser():
    ap = argparse.ArgumentParser(description="Research Lab · локальный журнал исследований",
                                 epilog="Общие параметры укажите до команды. Пример — python lab.py -p demo -a anna claim p1")
    ap.add_argument("--db", type=Path, default=Path(".lab/lab.sqlite"), help="база, по умолчанию .lab/lab.sqlite")
    ap.add_argument("-p", "--project", help="проект, при единственном проекте можно опустить")
    ap.add_argument("-a", "--actor", help="имя исполнителя, обязательно для записей, кроме new")
    ap.add_argument("--json", action="store_true", help="машиночитаемый вывод")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="КОМАНДА")
    new = sub.add_parser("new", help="создать проект и при необходимости базу")
    new.add_argument("id")
    new.add_argument("goal")
    sub.add_parser("status", help="обзор проектов")
    sub.add_parser("verify", help="проверить SQLite, связи и историю всех проектов")
    schema = sub.add_parser("schema", help="поля записи для ИИ")
    schema.add_argument("kind", choices=[k for k in SCHEMA if k not in ("project", "start")])
    add = sub.add_parser("add", help="записать JSON или массив JSON одной транзакцией")
    add.add_argument("file", help="файл UTF-8 или - для stdin")
    add.add_argument("--attach", type=Path, help="сохранить локальный файл с source или observe")
    add.add_argument("--runner", type=Path, help="закрепить версию скрипта в plan")
    add.add_argument("--dry-run", action="store_true", help="проверить без записи")
    add.add_argument("--compact", action="store_true", help="краткое подтверждение и предупреждения")
    add.add_argument("--ids", action="store_true", help="краткая квитанция со всеми ID в порядке записи")
    add.add_argument("--input", type=Path, action="append", help="сохранить входной файл для --runner, можно повторить")
    for cmd, label in (("claim", "взять план"), ("release", "освободить план"), ("takeover", "перехватить с объяснением"),
                       ("cancel", "отменить свободный или свой план"), ("withdraw", "отозвать вывод или измерение"),
                       ("review", "проверить вывод другого исполнителя"), ("decide", "записать решение владельца"),
                       ("note", "сохранить промежуточный факт и следующий шаг")):
        p = sub.add_parser(cmd, help=label)
        p.add_argument("plan")
        if cmd == "review":
            p.add_argument("opinion", choices=("support", "challenge", "unsure"))
        if cmd == "decide":
            p.add_argument("action", choices=("adopt", "reject", "defer"))
        if cmd == "note":
            p.add_argument("fact")
            p.add_argument("next")
        elif cmd != "claim":
            p.add_argument("reason")
    run = sub.add_parser("run", help="запустить явно указанный доверенный скрипт Python")
    run.add_argument("plan")
    run.add_argument("script", type=Path)
    run.add_argument("--timeout", type=int, default=60)
    show = sub.add_parser("show", help="карточка по ID с зависимостями и историей")
    show.add_argument("id")
    form = show.add_mutually_exclusive_group()
    form.add_argument("--short", action="store_true", help="вывод, риски и ссылки с сокращениями")
    form.add_argument("--current", action="store_true", help="все поля и связи без повторов из истории")
    guide = sub.add_parser("guide", help="короткий вход или поиск по теме в одном проекте")
    guide.add_argument("query", nargs="?", help="без запроса показать открытые вопросы")
    guide.add_argument("--limit", type=int, default=5, help="число ответов от 1 до 20")
    guide.add_argument("--mode", choices=("ranked", "fts"), default="ranked")
    guide.add_argument("--topic", help="тег, область или метод")
    guide.add_argument("--kind", choices=("finding", "lesson", "source", "idea", "plan"))
    guide.add_argument("--decisions", action="store_true", help="только тематические записи с исходом decision")
    for cmd, label in (("scan", "поиск в локальных текстах и коде"), ("find", "поиск в журнале"),
                       ("brief", "передача дел в следующую сессию"), ("log", "последние действия проекта")):
        p = sub.add_parser(cmd, help=label)
        if cmd == "scan":
            p.add_argument("folder", type=Path)
        if cmd == "find":
            p.add_argument("--all", action="store_true", help="искать во всех проектах базы")
        if cmd in ("find", "scan"):
            p.add_argument("query")
        p.add_argument("--limit", type=int, default=5 if cmd == "brief" else 15)
    view = sub.add_parser("report", help="создать автономный HTML-отчёт")
    view.add_argument("--out", type=Path, help="путь .html, по умолчанию рядом с БД")
    for cmd, label in (("export", "архив всей базы в JSON"), ("restore", "восстановить в новую базу"),
                       ("extract", "сохранить вложение или журнал запуска по номеру события")):
        p = sub.add_parser(cmd, help=label)
        if cmd == "extract":
            p.add_argument("seq", type=int)
            p.add_argument("--input", help="извлечь именованный файл из события plan")
        p.add_argument("path", type=Path)
    return ap


def actor(args):
    require(args.actor and args.actor.strip(), "Укажите исполнителя перед командой, например -a anna")
    return clean(args.actor)


def records(args):
    if args.cmd != "add":
        return [{"kind": args.cmd, **{field: getattr(args, field) for field in SCHEMA[args.cmd][0].split()}}]
    raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
    value = strict_json(raw.decode("utf-8-sig"))
    rows = value if isinstance(value, list) else [value]
    require(0 < len(rows) <= 500, "Нужна одна запись или список из 1–500 записей")
    for r in rows:
        require(isinstance(r, dict) and r.get("kind") not in ("project", "start") and
                not ({"file", "run", "inputs"} & r.keys()), "Вход add не допускает project, start, file, inputs или run")
    if args.attach:
        require(len(rows) == 1 and rows[0].get("kind") in ("source", "observe"), "Вложение только для одного source или observe")
        require(args.attach.stat().st_size <= MAX_FILE, "Размер вложения превышает 1 МиБ")
        rows[0]["file"] = attachment(args.attach.name, args.attach.read_bytes())
    if args.input:
        require(args.runner and len(args.input) <= 16, "Для --input нужен --runner, до 16 файлов")
        require(all(f.is_file() and f.stat().st_size <= MAX_FILE for f in args.input),
                "Входной файл отсутствует или больше 1 МиБ")
    if args.runner:
        require(len(rows) == 1 and rows[0].get("kind") == "plan" and "runner_sha256" not in rows[0],
                "--runner только для одного plan без runner_sha256")
        require(args.runner.suffix == ".py" and 0 < args.runner.stat().st_size <= MAX_FILE,
                "Укажите скрипт .py размером до 1 МиБ")
        rows[0]["runner_sha256"] = digest(args.runner.read_bytes())
        if args.input:
            rows[0]["inputs"] = [attachment(f.name, f.read_bytes()) for f in args.input]
    return rows


def record_batch(args):
    by = actor(args)
    rows = records(args)
    preview = getattr(args, "dry_run", False)
    ids = getattr(args, "ids", False)
    compact = getattr(args, "compact", False) or ids
    version = fingerprint()
    with open_lab(args.db, write=True, preview=preview, guard=getattr(args, "guard", None),
                  after_commit=getattr(args, "after_commit", None)) as lab:
        project = lab.choose(args.project)
        p = lab.projects[project]
        before = len(lab.history)
        added = []
        for r in rows:
            kind = shape(r)
            similar = related(p, r)
            if kind == "observe":
                t = p["plans"].get(r["plan"])
                require(t and t.get("lease", before + 1) <= before,
                        "Сначала сохраните план и возьмите его через claim отдельной командой")
            try:
                seq = lab.add(project, by, r)
            except Invalid as exc:
                if kind == "plan" and len(rows) > 1:
                    raise Invalid(f"Запись {len(added) + 1} пакета, план {r['id']}. {exc}") from exc
                raise
            key = r.get("id", r.get("plan"))
            item = {"seq": seq, "kind": kind, "id": key, "similar": similar}
            if kind == "plan" and needs_other_actor(r, p, by):
                item["warning"] = (f"План {key} можно зарегистрировать, но claim выполнит другой исполнитель. "
                                   f"Вы участвовали в исходном опыте {r['replicate_of']}.")
            if kind == "observe":
                t = p["plans"][key]
                item["verdict"] = t["verdict"]
                item["comparison"] = comparison(t)
            added.append(item)
    result = {"project": project, "saved": not preview, "engine": version, "records": added}
    status = "Проверено без записи" if preview else f"Сохранено · {project}"
    lines = [f"{status} · сборка {version[:12]}"]
    if compact:
        warnings = [r["warning"] for r in added if "warning" in r]
        result.pop("records")
        result.update(count=len(added), first=added[0]["seq"], last=added[-1]["seq"], warnings=warnings)
        lines[0] += f" · записей {len(added)} · #{added[0]['seq']}–#{added[-1]['seq']}"
        if len(added) == 1:
            result["id"] = added[0]["id"]
            lines[0] += f" · {result['id']}"
        if ids:
            result["ids"] = [row["id"] for row in added]
            if len(added) > 1:
                lines.append("ID · " + ", ".join(result["ids"]))
        for row in added:
            if row["similar"]:
                warnings.append(f"{row['id']} · близкие записи: " + ", ".join(row["similar"]))
        return result, "\n".join(lines + warnings)
    for row in added:
        lines.append(f"#{row['seq']} {row['kind']} {row['id']} {row.get('comparison', '')}".rstrip())
        if row.get("warning"):
            lines.append(row["warning"])
        if row["similar"]:
            lines.append("Похожие записи, проверьте через show — " + ", ".join(row["similar"]))
    return result, "\n".join(lines)


def save_html(path, content):
    path = Path(path).absolute()
    require(path.suffix.lower() == ".html", "Отчёту нужно расширение .html")
    marker = b"<!-- research-lab report v1 -->\n"
    require(not path.is_symlink(), "Нельзя заменить ссылку отчётом")
    if path.exists():
        with path.open("rb") as f:
            require(f.read(len(marker)) == marker, "Здесь уже есть другой файл")
    with tempfile.NamedTemporaryFile("wb", delete=False, dir=path.parent) as f:
        temp = Path(f.name)
        f.write(marker + content.encode("utf-8"))
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def verify(lab):
    rows = lab.conn.execute("PRAGMA integrity_check").fetchall()
    require(rows == [("ok",)], f"Повреждение SQLite {rows!r}")
    return {"events": len(lab.history), "head": lab.top, "engine": fingerprint()}


def read(args, lab):
    cmd = args.cmd
    if cmd == "verify":
        data = verify(lab)
        return data, f"OK · {data['events']} записей · сборка {data['engine'][:12]} · SHA-256 {lab.top}"
    if cmd == "export":
        write_new(args.path, (json.dumps(lab.export(), indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        return {"head": lab.top, "path": str(args.path)}, f"Архив всех проектов · {args.path.resolve()}"
    if cmd == "extract":
        require(1 <= args.seq <= len(lab.history), "Неизвестный номер события")
        event = lab.history[args.seq - 1]
        require(args.project in (None, event["project"]), "Событие другого проекта")
        r = event["record"]
        if args.input:
            item = next((i for i in r.get("inputs", []) if i["name"] == args.input), None)
            require(item, "Нет такого входного файла в указанной записи плана")
            content = file_bytes(item)
        elif "run" in r:
            content = json.dumps(r["run"], ensure_ascii=False, indent=2).encode("utf-8")
        else:
            require("file" in r or "script" in r, "В этом событии нет файла")
            content = file_bytes(r.get("file", r.get("script")))
        write_new(args.path, content)
        return {"sha256": digest(content)}, f"Извлечено · {args.path.resolve()}"
    if cmd == "status":
        ps = [lab.choose(args.project)] if args.project else lab.projects
        rows = {k: {"goal": lab.projects[k]["goal"], "findings": len(lab.projects[k]["findings"]), **counts(lab.projects[k])} for k in ps}
        return rows, "\n".join(f"{k} · {d['goal']} · открыто {d['open']}, улучшений {d['positive']}, "
                               f"без улучшения {d['negative']}, неопределённых {d['uncertain']}, снято {d['closed']}, записей истории {d['findings']}"
                               for k, d in rows.items())
    if cmd == "find":
        projects = lab.projects if args.all else [lab.choose(args.project)]
        matches = find(lab, projects, args.query, args.limit)
        lines = [f"{m['project']}/{m['id']} · {m['kind']} · {m['label']} · "
                 f"{m['state'] or ''} {m['verdict'] or ''} {m['lesson'] or ''} {m['revisit'] or ''}".rstrip()
                 for m in matches]
        for i, match in enumerate(matches):
            if match["decision"] == "disputed":
                lines[i] = "Есть возражения · " + lines[i]
            if match["expanded"]:
                lines[i] += " · близкий термин"
        return matches, "\n".join(lines) or "Совпадений нет"
    project = lab.choose(args.project)
    if cmd == "guide":
        from research.navigation import guide
        return guide(lab, project, args.query, args.limit, mode=args.mode, kind=args.kind, topic=args.topic,
                     decisions=args.decisions)
    if cmd == "brief":
        text = brief(lab, project, args.limit, args.db)
        return {"project": project, "brief": text}, text
    if cmd == "log":
        events = [e for e in lab.history if e["project"] == project][-args.limit:]
        return visible(events), "\n".join(f"#{e['seq']} {e['at']} {e['actor']} {e['record']['kind']} "
                                         f"{e['record'].get('plan', e['record'].get('id', ''))}" for e in events)
    if cmd == "show":
        if args.short:
            from research.navigation import preview
            return preview(lab, project, args.id)
        return detail(lab, project, args.id, history=not args.current), None
    if cmd == "report":
        path = args.out or args.db.parent / f"report-{project}.html"
        save_html(path, report(lab, project))
        return {"path": str(path.resolve())}, f"Обзор · {path.resolve()}"
    raise Invalid(f"Неизвестная команда {cmd}")


def dispatch(args):
    cmd = args.cmd
    if hasattr(args, "limit"):
        require(1 <= args.limit <= 1000, "--limit от 1 до 1000")
    if cmd == "new":
        require(args.project in (None, args.id), "Не смешивайте два проекта в new")
        with open_lab(args.db, create=True) as lab:
            lab.add(args.id, actor(args) if args.actor else "owner", {"kind": "project", "goal": args.goal})
        return {"project": args.id, "db": str(args.db.resolve())}, f"Проект {args.id} создан · {args.db.resolve()}"
    if cmd == "schema":
        mandatory, optional = SCHEMA[args.kind]
        return {"kind": args.kind, "required": mandatory.split(),
                "optional": [k for k in optional.split() if k not in ("file", "run", "inputs")]}, None
    if cmd == "restore":
        data = strict_json(args.path.read_text(encoding="utf-8-sig"))
        restore(args.db, data)
        return {"head": data["head"]}, f"База восстановлена · {args.db.resolve()}"
    if cmd == "scan":
        data = scan(args.folder, args.query, args.limit)
        lines = [f"{r['path']}:{r['line']} · {r['text']}" for r in data["hits"]]
        return data, "\n".join(lines + [f"Прочитано {data['scanned']}, пропущено {data['skipped']}, "
                                       f"совпадений в файлах {data['matching']}"])
    if cmd == "run":
        trial = run_local(args.db, args.project, actor(args), args.plan, args.script, args.timeout,
                          guard=getattr(args, "guard", None), after_commit=getattr(args, "after_commit", None))
        status = trial["observation"]["status"]
        return {"status": status, "verdict": trial["verdict"], "comparison": comparison(trial),
                "evidence": trial["observation"]["evidence"]}, (
            f"{outcome(trial)} · {comparison(trial)}\n{trial['observation']['evidence']}\n"
            "Наблюдение записано. Следующий шаг — conclude.")
    if cmd == "add" or cmd in SCHEMA:
        return record_batch(args)
    with open_lab(args.db, write=cmd == "report" and hasattr(args, "guard"),
                  guard=getattr(args, "guard", None)) as lab:
        return read(args, lab)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    try:
        data, text = dispatch(args)
        if args.json or text is None:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(text)
        return 3 if args.cmd == "run" and data["status"] != "ok" else 0
    except (OSError, ValueError, sqlite3.Error, RecursionError, OverflowError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False) if args.json else f"Ошибка. {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
