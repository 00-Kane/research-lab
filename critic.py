"""Research Lab Critic. The host agent handles message delivery, never this CLI."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from research import critic
from research.model import identifier, require, strict_json


def source(path):
    return strict_json(sys.stdin.read()) if path == "-" else critic.read(Path(path))


def parser():
    ap = argparse.ArgumentParser(description="Аудит Research Lab по запросу владельца")
    ap.add_argument("--home", type=Path, default=Path.home() / ".research-lab/critic",
                    help="локальная папка вне Git")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("discover", "start"):
        p = sub.add_parser(cmd, help="проверить охват" if cmd == "discover" else "создать аудит")
        p.add_argument("--catalog", help="JSON каталога клиента или - для stdin")
        p.add_argument("--project", type=Path, action="append", default=[], help="корень проекта")
        p.add_argument("--under", type=Path, action="append", default=[], help="искать в разрешённом дереве")
        if cmd == "start":
            p.add_argument("--all", action="store_true", help="весь переданный каталог")
            p.add_argument("--thread", action="append", default=[], help="ID чата с подтверждённым опытом")
            p.add_argument("--mode", choices=("combined", "experience", "independent"), default="combined")
            p.add_argument("--engine", type=Path, default=Path(__file__).resolve().parent)
            p.add_argument("--repeat", help="ID завершённого аудита для сравнения")
    for cmd, label in (("batch", "зарезервировать партию заданий"), ("collect", "собрать ответы"),
                       ("compare", "сравнить два завершённых аудита"), ("record", "вывод разработчика"),
                       ("receipt", "зафиксировать доставку задания"),
                       ("archive-plan", "подготовить список завершённых чатов критика")):
        p = sub.add_parser(cmd, help=label)
        p.add_argument("run")
        if cmd == "batch":
            p.add_argument("--limit", type=int, default=4)
        if cmd == "receipt":
            p.add_argument("job")
            p.add_argument("state", choices=("sent", "failed", "uncertain"))
            p.add_argument("--thread")
            p.add_argument("--via", choices=("fork", "independent"))
        if cmd == "collect":
            p.add_argument("--seal", action="store_true", help="зафиксировать неизменяемый снимок")
            p.add_argument("--brief", action="store_true")
        if cmd == "record":
            p.add_argument("--db", type=Path, required=True)
            p.add_argument("-p", required=True, help="ID проекта разработчика")
            p.add_argument("-a", required=True, help="автор проверки")
            p.add_argument("--review", required=True, help="JSON с проверенным выводом или - для stdin")
            p.add_argument("--commit", action="store_true", help="записать в SQLite после проверки")
    return ap


def run(args):
    home = critic.storage(args.home)
    if args.cmd in ("discover", "start"):
        catalog = source(args.catalog) if args.catalog else {}
        if catalog.get("threads"):
            excluded = critic.reviewer_threads(home)
            catalog["threads"] = [t for t in catalog["threads"] if t["id"] not in excluded]
        if args.cmd == "start":
            require(args.all != bool(args.project or args.under), "Выберите --all либо --project/--under")
            if args.repeat:
                old = critic.read(critic.run_dir(home, args.repeat) / "final.json")
                require(old["plan"]["scenarios"] == critic.SCENARIOS, "Изменились условия повторной проверки")
        inventory = critic.discover(args.project, catalog, args.under, selected=bool(args.project or args.under))
        if args.cmd == "discover":
            return inventory
        return critic.start(home, inventory, args.mode, args.thread, args.engine, args.repeat)
    folder = critic.run_dir(home, args.run)
    if args.cmd == "batch":
        return critic.batch(folder, args.limit)
    if args.cmd == "archive-plan":
        return critic.archive_candidates(folder)
    if args.cmd == "receipt":
        jobs = critic.read(folder / "plan.json")["jobs"]
        job = next((j for j in jobs if j["id"] == args.job), None)
        require(job, "Нет такого задания")
        require((folder / (args.job + ".reserved")).is_file(), "Задание не выдавалось")
        if args.thread:
            identifier(args.thread)
        if job["role"] == "independent":
            via = "independent"
        else:
            via = "fork"
            require(args.thread or args.state != "sent", "Укажите ID форка")
        require(args.thread not in {j["thread"] for j in jobs if j["thread"]},
                "Адресат должен отличаться от исходных чатов")
        require(args.via in (None, via), "Способ доставки не соответствует заданию")
        receipt = dict(state=args.state, thread=args.thread, via=via, at=critic.now())
        critic.publish(folder / (args.job + ".receipt"), receipt)
        return receipt
    if args.cmd == "collect":
        summary = critic.collect(folder, args.seal)
        if args.brief:
            return dict(run=args.run, received=len(summary["results"]), expected=len(summary["plan"]["jobs"]),
                        missing=summary["missing"], gaps=summary["plan"]["gaps"], affected=summary["affected"],
                        sealed=summary.get("sealed"))
        return summary
    if args.cmd == "compare":
        new = critic.read(folder / "final.json")
        old = critic.read(critic.run_dir(home, new["plan"]["previous"]) / "final.json")
        return critic.compare(old, new)
    return critic.record(folder, args.db, args.p, args.a, source(args.review), args.commit)


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf8")
    try:
        print(json.dumps(run(parser().parse_args()), ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error, RecursionError, TypeError, KeyError) as exc:
        print(f"Ошибка. {exc}", file=sys.stderr)
        sys.exit(2)
