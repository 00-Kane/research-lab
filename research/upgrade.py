"""Version the local projection, never rewrite events during an upgrade."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile

from .journal import open_lab, write_new
from .model import digest, require, strict_json
from . import projection as pages

MARKER = ".layout.json"
VERSION = 1
# Each supported predecessor must be explicitly reviewed for a lossless rebuild.
SUPPORTED = {0}


def current(folder):
    marker = folder / MARKER
    for manifest in folder.glob(".navigation-*.json"):
        require(manifest.name in (pages.INVENTORY, pages.PENDING),
                "Неизвестная версия навигации. Сначала проверьте совместимость движка.")
    if not pages._safe(marker):
        return False
    record = strict_json(marker.read_text("utf8"))
    require(isinstance(record, dict) and set(record) == {"layout"} and
            type(record["layout"]) is int and record["layout"] in SUPPORTED | {VERSION},
            "Неизвестная версия структуры. Автообновление остановлено. Сверьте версию движка.")
    return (record["layout"] == VERSION and pages._safe(folder / pages.INVENTORY)
            and not pages._safe(folder / pages.PENDING))


def mark(folder):
    pages._store(folder / MARKER, pages._encode({"layout": VERSION}))


def snapshot(folder, db, journal, key):
    """The caller holds BEGIN IMMEDIATE. Use a second reader for SQLite backup."""
    root = folder / "backups"
    if not pages._safe(root, folder=True):
        root.mkdir(mode=0o700)
    stage = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    files = {}
    if db is not None:
        target = stage / "lab.sqlite"
        src = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        with open_lab(target) as copy:
            require(copy.conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
                    copy.top == journal.top and copy.history == journal.history,
                    "Копия журнала не прошла проверку. Обновление остановлено.")
        files = {"lab.sqlite": digest(target.read_bytes())}
    for name in (MARKER, ".gitignore", "README.md", "knowledge.json", "index.md",
                 pages.INVENTORY, pages.PENDING):
        path = folder / name
        if pages._safe(path):
            data = path.read_bytes()
            write_new(stage / name, data)
            files[name] = digest(data)
    # Preserve all Markdown in the managed subtree, including local edits.
    def save_tree(parent):
        if not pages._safe(parent, folder=True):
            return
        for path in parent.iterdir():
            if path.is_dir():
                save_tree(path)
            elif path.suffix.lower() == ".md" and pages._safe(path):
                relative = path.relative_to(folder)
                data = path.read_bytes()
                (stage / relative).parent.mkdir(parents=True, exist_ok=True)
                write_new(stage / relative, data)
                files[relative.as_posix()] = digest(data)
    save_tree(folder / "knowledge")
    require(all(digest((stage / name).read_bytes()) == checksum for name, checksum in files.items()),
            "Контрольные суммы копии не совпали")
    info = dict(created=datetime.now(timezone.utc).isoformat(), project=key, files=files,
                head=journal.top if db is not None else None,
                events=len(journal.history) if db is not None else None)
    write_new(stage / "backup.json", pages._encode(info))
    final = root / ("before-v%d-" % VERSION + stage.name.removeprefix(".partial-"))
    stage.rename(final)
    print(f"Проверенная копия · {final}", file=sys.stderr)
    return final


def protect_map(folder, db, journal, key):
    """Keep the last local pages if the journal was lost or rolled back.

    Called inside the writer transaction before adding any events. A normal
    sync advances along the same history and never needs an extra backup.
    """
    inventory = pages._inventory(folder / pages.INVENTORY, key)
    if not journal.history:
        # A new database can recover only portable findings. Never claim the
        # empty database is a backup of the original local events.
        if inventory or pages._safe(folder / pages.PENDING):
            snapshot(folder, None, journal, key)
            print("Сохранены страницы утраченного журнала. Исходной базы в копии нет.", file=sys.stderr)
    elif inventory and not any(event["hash"] == inventory["head"] for event in journal.history):
        snapshot(folder, db, journal, key)
        print("Карта и база имеют разную историю. Сверьте сохранённые страницы.", file=sys.stderr)


def ensure(folder, db, *, manual=False):
    if current(folder) and not manual:
        return
    with open_lab(db, write=True) as journal:
        # Another client may have finished while we waited for the writer.
        if current(folder) and not manual:
            return
        require(len(journal.projects) == 1, "Нужен журнал одного проекта")
        key = journal.choose(None)
        snapshot(folder, db, journal, key)
        pages.refresh(folder, journal, key)
        pages.refresh(folder, journal, key, check=True)
        mark(folder)
        print(f"Навигация v{VERSION} · {key} · событий {len(journal.history)} · {journal.top}",
              file=sys.stderr)
