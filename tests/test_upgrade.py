import io
import json
import sqlite3
from contextlib import closing
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project
from research import upgrade, projection
from research.journal import FORMAT, PROJECT_FORMAT, open_lab
from research.model import Invalid, attachment, digest
from tests.helpers import example


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = f = self.root / ".research"
        f.mkdir()
        (f / ".gitignore").write_text(project.IGNORE, encoding="utf8")
        self.marker = f / upgrade.MARKER
        self.db = f / "lab.sqlite"
        self.public = f / "knowledge.json"
        self.public.write_text(json.dumps(dict(format=project.FORMAT, project="demo", findings=[])), "utf8")
        with open_lab(self.db, create=True, write=True) as journal:
            journal.add("demo", "tester", dict(kind="project", goal="Тест"))
            journal.add("demo", "tester", dict(kind="finding", id="secret", method="pilot",
                         date="2026-12-02", title="Важный результат", outcome="negative",
                         fact="Нет прироста", meaning="Повтор не нужен", limits="Один тест",
                         next="Проверить перенос", ref="docs/test.md", visibility="local"))
            self.events = journal.history
        self.original = self.db.read_bytes()
        # Reference migration on a separate file. Only the writer compatibility
        # field may change, including when resuming an interrupted migration.
        reference = self.root / "expected.sqlite"
        reference.write_bytes(self.original)
        with closing(sqlite3.connect(reference)) as conn:
            conn.execute("UPDATE head SET format=?", (PROJECT_FORMAT,))
            conn.commit()
        self.upgraded = reference.read_bytes()

    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            project.main([str(self.root), *args])
        return out.getvalue()

    def backups(self):
        return list((self.folder / "backups").glob("before-*"))

    def test_upgrade_once_and_manual(self):
        saved = self.public.read_bytes()
        data = json.loads(self.cli("--json", "guide", "результат"))
        self.assertEqual(data["hits"][0]["id"], "secret")
        self.assertEqual(saved, self.public.read_bytes())
        self.assertEqual(self.upgraded, self.db.read_bytes())
        copy, = self.backups()
        with open_lab(copy / "lab.sqlite") as lab:
            self.assertEqual(lab.storage, FORMAT)
            self.assertEqual(lab.history, self.events)
        self.assertEqual((copy / "knowledge.json").read_bytes(), saved)
        self.cli("check-index")
        marker_time = self.marker.stat().st_mtime_ns
        self.cli("guide")
        self.cli("sync")
        self.assertEqual(self.marker.stat().st_mtime_ns, marker_time)
        self.assertEqual([copy], self.backups())
        (self.folder / "index.md").unlink()
        self.cli("update")
        self.assertEqual(len(self.backups()), 2)
        self.cli("check-index")
        self.assertEqual(self.upgraded, self.db.read_bytes())

    def test_readonly(self):
        self.cli("--read-only", "guide")
        self.cli("verify")
        with self.assertRaises(Invalid):
            self.cli("--read-only", "update")
        self.assertFalse(self.marker.exists() or self.backups())

    def test_newer_format(self):
        self.marker.write_text('{"layout":99}', "utf8")
        for cmd in ("guide", "sync", "update"):
            with self.assertRaises(Invalid):
                self.cli(cmd)
        self.assertFalse(self.backups())
        self.assertEqual(self.original, self.db.read_bytes())

    def test_copy_failed(self):
        with patch.object(upgrade, "write_new", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.cli("guide")
        self.assertFalse(self.marker.exists() or self.backups() or (self.folder / "index.md").exists())
        self.assertEqual(self.original, self.db.read_bytes())

    def test_interruption(self):
        original = projection._store

        def stop(path, data):
            if path.name == projection.INVENTORY:
                raise OSError("interrupted")
            original(path, data)

        with patch.object(projection, "_store", stop):
            with self.assertRaises(OSError):
                self.cli("guide")
        self.assertFalse(self.marker.exists())
        self.assertEqual(len(self.backups()), 1)
        self.cli("guide")
        self.cli("check-index")
        self.assertEqual(self.upgraded, self.db.read_bytes())

    def test_user_changes(self):
        self.cli("guide")
        page = self.folder / "knowledge/index.md"
        page.write_text("Личный текст", "utf8")
        with self.assertRaises(Invalid):
            self.cli("update")
        self.assertEqual(page.read_text("utf8"), "Личный текст")
        self.assertTrue(any((b / "knowledge/index.md").is_file() and
                            (b / "knowledge/index.md").read_bytes() == page.read_bytes()
                            for b in self.backups()))
        self.assertEqual(self.upgraded, self.db.read_bytes())

    def test_concurrent_first_open(self):
        from concurrent.futures import ThreadPoolExecutor
        with redirect_stderr(io.StringIO()), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(upgrade.ensure, self.folder, self.db) for _ in range(2)]
            for job in jobs:
                job.result()
        self.assertEqual(len(self.backups()), 1)
        self.cli("check-index")
        self.assertEqual(self.upgraded, self.db.read_bytes())

    def test_unknown_navigation(self):
        (self.folder / ".navigation-v2.json").write_text("{}", "utf8")
        with self.assertRaises(Invalid):
            self.cli("update")
        self.assertFalse(self.backups())
        self.assertEqual(self.original, self.db.read_bytes())

    def test_sync_old_project(self):
        self.cli("sync")
        self.assertTrue(upgrade.current(self.folder))
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.upgraded, self.db.read_bytes())

    def test_old_sync_that_passed_preflight_cannot_enter_after_migration(self):
        # The shipped v1 Journal reads head.format after BEGIN IMMEDIATE.
        self.marker.write_text('{"layout":1}', "utf8")
        self.assertEqual(json.loads(self.marker.read_bytes())["layout"], 1)
        self.cli("guide")
        with closing(sqlite3.connect(self.db)) as old:
            old.execute("BEGIN IMMEDIATE")
            storage, count, top = old.execute("SELECT format, size, hash FROM head").fetchone()
            self.assertNotEqual(storage, FORMAT)
            self.assertEqual((count, top), (len(self.events), self.events[-1]["hash"]))
        self.cli("check-index")
        with open_lab(self.db) as lab:
            self.assertEqual(lab.export()["format"], FORMAT)
            self.assertEqual(lab.history, self.events)

    def test_transition_rolls_back_and_retries_if_files_get_ahead(self):
        original = upgrade.mark
        def interrupt(folder):
            original(folder)
            raise OSError("power off")
        with patch.object(upgrade, "mark", interrupt), self.assertRaises(OSError):
            self.cli("guide")
        self.assertTrue(upgrade.current(self.folder))
        self.assertEqual(self.original, self.db.read_bytes())
        with self.assertRaises(Invalid):
            self.cli("check-index")
        readonly = json.loads(self.cli("--read-only", "--json", "guide"))["compatibility"]
        self.assertFalse(readonly["ready"])
        self.assertEqual(self.db.read_bytes(), self.original)
        status = json.loads(self.cli("--json", "guide"))["compatibility"]
        self.assertTrue(status["ready"])
        self.assertEqual(status["storage"], PROJECT_FORMAT)
        self.assertEqual(self.db.read_bytes(), self.upgraded)

    def test_late_layout_change_blocks_each_writer(self):
        self.cli("guide")
        request = self.root / "request.json"
        request.write_text(json.dumps(example("source")), "utf8")
        def switched(*args, **kwargs):
            self.marker.write_text('{"layout":99}', "utf8")
        for cmd in [("sync",), ("-a", "tester", "add", str(request)), ("report",)]:
            with self.subTest(cmd=cmd):
                upgrade.mark(self.folder)
                with patch.object(upgrade, "ensure", side_effect=switched), self.assertRaises(Invalid):
                    self.cli(*cmd)
                self.assertEqual(self.db.read_bytes(), self.upgraded)
                self.assertFalse((self.folder / "report-demo.html").exists())

    def test_inflight_run_keeps_its_old_writer_until_it_finishes(self):
        script = b"pass"
        with open_lab(self.db, write=True) as journal:
            for record in [example("source"), example("idea"),
                           dict(example("plan"), runner_sha256=digest(script)),
                           dict(kind="claim", plan="p1"),
                           dict(kind="start", plan="p1", sha256=digest(script), timeout=20,
                                script=attachment("run.py", script))]:
                journal.add("demo", "tester", record)
        before = self.db.read_bytes()
        for cmd in ("guide", "update", "sync"):
            with self.assertRaisesRegex(Invalid, "run.*p1"):
                self.cli(cmd)
        self.assertFalse(self.backups())
        self.assertEqual(before, self.db.read_bytes())
        with open_lab(self.db, write=True) as journal:
            journal.add("demo", "tester", dict(kind="observe", plan="p1", status="failed",
                                                evidence="Отмена эксперимента"))
            events = journal.history
        self.cli("guide")
        with open_lab(self.db) as journal:
            self.assertEqual(journal.history, events)
        self.cli("check-index")

    def test_entry_repairs_lag_without_importing_portable_findings(self):
        self.cli("guide")
        with open_lab(self.db, write=True) as journal:
            journal.add("demo", "tester", example("source"))
        saved = self.public.read_bytes()
        old = json.loads(self.cli("--read-only", "--json", "guide"))["compatibility"]
        self.assertEqual(old["index"], "behind")
        with self.assertRaises(Invalid):
            self.cli("check-index")
        new = json.loads(self.cli("--json", "guide"))["compatibility"]
        self.assertEqual(new["index"], "aligned")
        self.assertEqual(self.public.read_bytes(), saved)
        self.assertEqual(len(self.backups()), 1)
        self.cli("check-index")
