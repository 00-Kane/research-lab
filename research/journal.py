"""Транзакционный журнал. Проекции воспроизводятся после проверки всей цепочки."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3

from .model import Invalid, apply, canonical, check_new_entry, digest, fields, require, shape, strict_json, string

FORMAT = "research-lab/1"
# Project writers before v2 check this field after BEGIN IMMEDIATE. Keep the
# export format separate: neither the event representation nor its hashes change.
PROJECT_FORMAT = "research-lab/project-2"
ZERO = "0" * 64


def seal(body):
    return digest(canonical(body).encode("utf-8"))


def create_schema(connection):
    connection.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL, hash TEXT NOT NULL)")
    connection.execute("CREATE TABLE head (format TEXT PRIMARY KEY, size INTEGER NOT NULL, hash TEXT NOT NULL)")
    connection.execute("INSERT INTO head VALUES(?,?,?)", (FORMAT, 0, ZERO))


def header(connection):
    heads = connection.execute("SELECT format, size, hash FROM head").fetchall()
    require(len(heads) == 1 and heads[0][0] in (FORMAT, PROJECT_FORMAT),
            "Неизвестная версия базы или повреждён заголовок")
    return heads[0]


class Journal:
    def __init__(self, connection):
        self.conn = connection
        self.projects = {}
        self.history = []
        self.top = ZERO
        self.storage, size, top = header(connection)
        for seq, text, checksum in connection.execute("SELECT seq, body, hash FROM events ORDER BY seq"):
            body = strict_json(text)
            require(isinstance(body, dict) and body.get("seq") == seq, f"Повреждена запись #{seq}")
            self._accept(body, checksum)
        require((size, top) == (len(self.history), self.top), "Конец журнала не совпадает с заголовком")

    def protect_project(self):
        if self.storage == FORMAT:
            self.conn.execute("UPDATE head SET format=?", (PROJECT_FORMAT,))
            self.storage = PROJECT_FORMAT
        require(header(self.conn) == (PROJECT_FORMAT, len(self.history), self.top),
                "Не удалось проверить версию журнала проекта")

    def _accept(self, body, checksum):
        fields(body, "seq project actor at record prev")
        seq = len(self.history) + 1
        require(type(body["seq"]) is int and body["seq"] == seq and body["prev"] == self.top and
                seal(body) == checksum, f"Нарушена цепочка журнала на записи #{seq}")
        string(body["at"], "at")
        require(datetime.fromisoformat(body["at"]).tzinfo is not None, "Нет часового пояса")
        try:
            apply(self.projects, body["project"], body["actor"], body["record"], seq)
        except Invalid as e:
            raise Invalid(f"Запись #{seq}. {e}") from e
        self.history.append({**body, "hash": checksum})
        self.top = checksum

    def _insert(self, body, checksum):
        self._accept(body, checksum)
        self.conn.execute("INSERT INTO events VALUES(?,?,?)", (body["seq"], canonical(body), checksum))
        self.conn.execute("UPDATE head SET size=?, hash=?", (body["seq"], checksum))

    def add(self, project, actor, record):
        if (project in self.projects and isinstance(record, dict)
                and record.get("kind") in ("plan", "decide")):
            shape(record)
            check_new_entry(self.projects[project], record)
        body = {"seq": len(self.history) + 1, "prev": self.top, "project": project, "actor": actor,
                "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "record": record}
        self._insert(body, seal(body))
        return body["seq"]

    def choose(self, project):
        if project is None and len(self.projects) == 1:
            return next(iter(self.projects))
        require(project in self.projects, f"Уточните -p ПРОЕКТ. Доступны {', '.join(self.projects)}")
        return project

    def export(self):
        return {"format": FORMAT, "head": self.top, "events": self.history}

    def import_all(self, dump):
        fields(dump, "format head events")
        require(dump["format"] == FORMAT and isinstance(dump["events"], list) and dump["events"],
                "Неизвестный или пустой архив")
        for event in dump["events"]:
            require(isinstance(event, dict) and "hash" in event, "Нет контрольной суммы события")
            self._insert({k: val for k, val in event.items() if k != "hash"}, event["hash"])
        require(dump["head"] == self.top, "Архив неполный")


@contextmanager
def transaction(path, *, write=False, create=False, preview=False):
    """Для записи сначала захватывается блокировка, потом читается состояние."""
    path = Path(path).resolve()
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        require(path.is_file(), f"База не найдена {path}. Создайте первый проект командой new")
    mode = "rwc" if create else ("rw" if write else "ro")
    db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, isolation_level=None, timeout=12)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE" if write or create else "BEGIN")
        if create and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            create_schema(db)
        yield db
        db.execute("ROLLBACK" if preview else "COMMIT")
    finally:
        db.close()


@contextmanager
def open_lab(path, *, write=False, create=False, preview=False, guard=None, after_commit=None):
    with transaction(path, write=write, create=create, preview=preview) as db:
        journal = Journal(db)
        before = journal.top
        if guard:
            guard(journal)
        yield journal
    # Never publish a projection for rolled-back or uncommitted events.
    if after_commit and write and not preview and journal.top != before:
        after_commit(journal)


def write_new(path, content):
    """Не затираем файлы пользователя. Сначала пишем в новый файл."""
    with Path(path).open("xb") as writer:
        writer.write(content)
        writer.flush()
        os.fsync(writer.fileno())


def restore(path, dump):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    try:
        with open_lab(path, create=True) as lab:
            lab.import_all(dump)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
