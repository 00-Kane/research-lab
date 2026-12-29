"""Local navigation rollout. Hosts dispatch argv to isolated workers, one journal per job."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys
from uuid import uuid4

import lab
import project
from . import projection, upgrade
from .critic import discover, navigation_state, now, publish, read, run_dir, storage
from .journal import open_lab, seal
from .model import canonical, digest, require
from .version import fingerprint

ERRORS = (ValueError, OSError, sqlite3.Error, RecursionError)
ENGINE = Path(__file__).resolve().parents[1]


def location(root):
    folder, db = project.paths(root)
    require(folder.parent == Path(root), "Изменился путь к проекту")
    require(db.is_file() and (folder / ".gitignore").read_text("utf8") == project.IGNORE,
            "Нет обычного локального журнала")
    return folder, db


def inspect(folder, journal, expected):
    key = journal.choose(None)
    require(key != "lab-self" and key == expected["project"], "Специальный или другой проект")
    require(journal.top == expected["head"], "История изменилась. Нужен новый план")
    modern = upgrade.ready(folder, journal)
    count = projection.refresh(folder, journal, key, preview=True)
    if not modern or count is None:
        upgrade.idle(journal, key)
    return count if modern else None


def inventory(roots, catalog, under, audit=None):
    prior = {}
    if audit:
        snapshot = read(audit)
        require(snapshot.get("sealed"), "Нужен завершённый аудит Critic")
        for row in snapshot["plan"]["projects"]:
            root = Path(row["root"])
            require(root.is_absolute() and root.resolve() == root and root not in prior,
                    "Проверьте пути в аудите")
            prior[root] = (row["project"], row["head"])
    found = discover([*roots, *prior], catalog, under)
    counts = Counter(p["project"] for p in found["projects"])
    result = dict(jobs=[], current=[], skipped=found["skipped"])
    for item in found["projects"]:
        item.pop("threads")
        try:
            require(counts[item["project"]] == 1, "Несколько копий одного проекта. Выберите один корень")
            folder, db = location(item["root"])
            with open_lab(db) as journal:
                if folder.parent in prior:
                    key, head = prior[folder.parent]
                    require(item["project"] == key and any(e["hash"] == head for e in journal.history),
                            "Журнал отличается от проверенного критиком. Сверьте корень и историю")
                pages = inspect(folder, journal, item)
                item["events"] = lab.verify(journal)["events"]
                item["navigation"] = navigation_state(folder, journal, item["project"])
                if pages is None:
                    result["jobs"].append(item)
                else:
                    result["current"].append(dict(item, pages=pages))
        except ERRORS as exc:
            result["skipped"].append(dict(root=item["root"], project=item["project"], reason=str(exc)))
    return result


def identity(plan):
    return seal(plan)[:32]


def start(home, found, client):
    version = fingerprint()
    require(fingerprint(client) == version, "Сборка клиентов отличается. Сначала обновите общий движок")
    plan = dict(created=now(), nonce=uuid4().hex, client=str(client), layout=upgrade.VERSION,
                version=version, **found)
    for item in plan["jobs"]:
        item["id"] = uuid4().hex
    run = identity(plan)
    folder = storage(home / run)
    folder.mkdir(mode=0o700, parents=True)
    publish(folder / "plan.json", plan)
    return dict(run=run, **plan)


def load(home, run):
    folder = run_dir(home, run)
    plan = read(folder / "plan.json")
    require(identity(plan) == run, "План обновления изменён")
    return folder, plan


def check_version(plan):
    require(plan["layout"] == upgrade.VERSION and plan["version"] == fingerprint() ==
            fingerprint(Path(plan["client"])), "Сборка изменилась. Нужен новый план")


def batch(folder, plan, limit):
    require(1 <= limit <= 32, "Размер группы от 1 до 32")
    check_version(plan)
    tasks = []
    for item in plan["jobs"]:
        job = item["id"]
        if (folder / (job + ".result")).exists():
            continue
        argv = [sys.executable, "-B", str(ENGINE / "rollout.py"), "--home", str(folder.parent),
                "work", folder.name, job]
        message = ("Выполни ровно одно задание Research Lab. Твоя область работы ограничена этим job. "
                   "Другие исполнители работают параллельно. Не меняй и не отменяй их правки. "
                   "Запусти один процесс с приведёнными аргументами без подстановки в строку оболочки. "
                   "Не читай чаты, не запускай код проекта или дополнительные команды. "
                   "Верни job и status либо ошибку. Аргументы JSON ниже.\n" + canonical(argv))
        tasks.append(dict(job=job, argv=argv, agent=dict(task_name="update_" + job[:12],
                          agent_type="worker", fork_turns="none", message=message)))
        if len(tasks) == limit:
            break
    return dict(run=folder.name, tasks=tasks)


def proof(backup):
    return dict(directory=backup.name, checksum=digest((backup / "backup.json").read_bytes()))


def update(folder, item, plan, result):
    base, db = location(item["root"])
    key = item["project"]
    # Re-read under the same writer lock used by add, sync and project.py update.
    with open_lab(db, write=True) as journal:
        pages = inspect(base, journal, item)
        lab.verify(journal)
        check_version(plan)
        saved = folder / (item["id"] + ".backup")
        if pages is None:
            backup = upgrade.snapshot(base, db, journal, key)
            result["backup"] = proof(backup)
            # Keep evidence even if the worker disappears before its receipt.
            projection._store(saved, projection._encode(result["backup"]))
            check_version(plan)
            pages = upgrade.rebuild(base, journal, key)
            status = "updated"
        elif saved.exists():
            result["backup"] = read(saved)
            status = "recovered"
        else:
            status = "current"
        require(upgrade.ready(base, journal) and journal.top == item["head"], "Ошибка сверки после обновления")
        result.update(pages=pages, head=journal.top, layout=upgrade.VERSION)
    return status


def work(folder, plan, job, skip=False):
    item = next((j for j in plan["jobs"] if j["id"] == job), None)
    require(item is not None, "Задание не принадлежит запуску")
    path = folder / (job + ".result")
    # An OS-backed per-job lock disappears on crash. Different projects never share it.
    lock = folder / (job + ".lock")
    projection._safe(lock)
    with closing(sqlite3.connect(lock, timeout=0)) as guard:
        guard.execute("BEGIN EXCLUSIVE")
        if path.exists():
            return read(path)
        result = dict(job=job, project=item["project"], run=folder.name, started=now())
        if skip:
            result.update(status="skipped", reason="Исполнитель недоступен")
        else:
            try:
                check_version(plan)
                result["status"] = update(folder, item, plan, result)
            except ERRORS as exc:
                result.update(status="blocked", reason=str(exc))
        result["finished"] = now()
        publish(path, result)
        return result


def check_backup(base, item, record):
    name = record["directory"]
    require(re.fullmatch(r"before-v[0-9]+-[a-zA-Z0-9_-]+", name), "Неверный путь копии")
    backup = base / "backups" / name
    require(projection._safe(backup.parent, folder=True) and projection._safe(backup, folder=True),
            "Отсутствует резервная копия")
    manifest = read(backup / "backup.json")
    require(proof(backup) == record and manifest.get("head") == item["head"] and
            manifest.get("project") == item["project"] and manifest.get("events") == item["events"],
            "Паспорт копии изменился")
    files = manifest["files"]
    require("lab.sqlite" in files, "Отсутствует база в резервной копии")
    for key, checksum in files.items():
        relative = Path(key)
        require(not relative.anchor and ".." not in relative.parts and relative.as_posix() == key,
                "Неверное имя файла копии")
        path = backup / relative
        for parent in relative.parents:
            require(projection._safe(backup / parent, folder=True), "Нет каталога в копии")
        require(projection._safe(path) and digest(path.read_bytes()) == checksum, "Изменён файл копии")


def confirm(item, receipt):
    base, db = location(item["root"])
    with open_lab(db) as journal:
        pages = inspect(base, journal, item)
        require(pages is not None and pages == receipt["pages"], "Карта изменилась после проверки")
        require(lab.verify(journal)["events"] == item["events"], "Число событий изменилось")
        if receipt.get("status") in ("updated", "recovered"):
            check_backup(base, item, receipt["backup"])


def collect(folder, plan):
    final = folder / "final.json"
    if final.exists():
        return read(final)
    rows = []
    for item in plan["jobs"] + plan["current"]:
        job = item.get("id")
        row = dict(item, status="pending" if job else "current")
        try:
            if job:
                path = folder / (job + ".result")
                if path.exists():
                    receipt = read(path)
                    require(receipt["run"] == folder.name and receipt["job"] == job and
                            receipt["project"] == item["project"] and
                            receipt["status"] in ("updated", "current", "blocked", "skipped", "recovered"),
                            "Чужой результат")
                    row["status"] = receipt["status"]
                    row["receipt"] = receipt
            if row["status"] in ("updated", "current", "recovered"):
                check_version(plan)
                confirm(item, receipt if job else item)
        except (*ERRORS, KeyError, TypeError) as exc:
            row.update(status="unverified", reason=str(exc))
        rows.append(row)
    rows.extend(dict(item, status="skipped") for item in plan["skipped"])
    counts = Counter(row["status"] for row in rows)
    report = dict(run=folder.name, checked=now(), layout=plan["layout"], version=plan["version"],
                  complete=not counts["pending"], counts=dict(counts), projects=rows)
    if report["complete"]:
        report["file"] = str(final)
        publish(final, report)
    return report
