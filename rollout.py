"""Coordinator and one-job worker for local Research Lab upgrades."""
import argparse
import json
from pathlib import Path
import sys

from research import critic, rollout
from research.model import require, strict_json


def parser():
    ap = argparse.ArgumentParser(description="Обновление локальных карт Research Lab через субагентов")
    ap.add_argument("--home", type=Path, default=Path.home() / ".research-lab/updates")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("discover", "start"):
        p = sub.add_parser(cmd)
        scope = p.add_mutually_exclusive_group(required=True)
        scope.add_argument("--all", action="store_true", help="Все корни каталога и указанных деревьев")
        scope.add_argument("--project", type=Path, action="append", help="Один корень, можно повторять")
        p.add_argument("--catalog", help="Каталог Critic или - для stdin")
        p.add_argument("--from-audit", type=Path, help="Дополнить --all проектами из final.json Critic")
        p.add_argument("--under", type=Path, action="append", default=[], help="Разрешённое дерево")
        if cmd == "start":
            p.add_argument("--client-engine", type=Path, default=Path(__file__).absolute().parent,
                           help="Проверять совпадение с этой установкой перед изменениями")
    for cmd in ("batch", "work", "skip", "collect"):
        p = sub.add_parser(cmd)
        p.add_argument("run")
        if cmd == "batch":
            p.add_argument("--limit", type=int, default=3)
        if cmd in ("work", "skip"):
            p.add_argument("job")
    return ap


def run(args):
    home = critic.storage(args.home)
    if args.cmd in ("discover", "start"):
        require(args.all == bool(args.catalog or args.under or args.from_audit),
                "Для --all нужен --catalog, --from-audit или --under. Для --project укажите только корни")
        catalog = {}
        if args.catalog:
            catalog = strict_json(sys.stdin.read()) if args.catalog == "-" else critic.read(Path(args.catalog))
            require(isinstance(catalog, dict) and isinstance(catalog.get("roots", []), list) and
                    isinstance(catalog.get("threads", []), list), "Некорректный каталог")
            for path in catalog.get("roots", []) + [t["cwd"] for t in catalog.get("threads", [])]:
                require(isinstance(path, str) and Path(path).is_absolute(), "В каталоге нужны полные пути")
        found = rollout.inventory(args.project or [], catalog, args.under, args.from_audit)
        if args.cmd == "discover":
            return found
        return rollout.start(home, found, args.client_engine.absolute())
    folder, plan = rollout.load(home, args.run)
    if args.cmd == "batch":
        return rollout.batch(folder, plan, args.limit)
    if args.cmd == "collect":
        return rollout.collect(folder, plan)
    return rollout.work(folder, plan, args.job, skip=args.cmd == "skip")


if __name__ == "__main__":
    try:
        data = run(parser().parse_args())
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if data.get("status") == "blocked":
            sys.exit(2)
    except (*rollout.ERRORS, KeyError, TypeError) as exc:
        print(f"Ошибка обновления. {exc}", file=sys.stderr)
        sys.exit(1)
