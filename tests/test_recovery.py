"""Exercise a local recovery without touching any real project."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project
from research import upgrade
from research.journal import open_lab
from research.model import Invalid, attachment, digest, file_bytes
from tests.helpers import example


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / ".research"
        self.db = self.folder / "lab.sqlite"
        self.run_cli("init", "--standalone", "demo", "Пример")
        self.old = self.db.read_bytes()
        with open_lab(self.db, write=True) as j:
            j.add("demo", "demo", {**example("source"), "file": attachment("sample", b"private")})
            j.add("demo", "demo", dict(kind="finding", id="local-only", title="Пропущенная запись",
                  method="local-only", date="2026-12-29", outcome="negative", fact="Больше пропусков",
                  meaning="Без улучшения", limits="Две строки", next="Сменить подход",
                  ref="docs/test.md", visibility="local"))
        self.run_cli("sync")
        self.card = next(self.folder.rglob("m-local-only.md"))
        self.content = self.card.read_bytes()
        self.assertFalse(self.copies())

    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(project.main([str(self.root), *args]), 0)
        return out.getvalue()

    def copies(self):
        return list((self.folder / "backups").glob("*/backup.json"))

    def assert_saved(self, has_db):
        copies = self.copies()
        self.assertEqual(len(copies), 1)
        root = copies[0].parent
        meta = json.loads(copies[0].read_bytes())
        self.assertEqual("lab.sqlite" in meta["files"], has_db)
        self.assertEqual((root / self.card.relative_to(self.folder)).read_bytes(), self.content)
        for name, value in meta["files"].items():
            self.assertEqual(digest((root / name).read_bytes()), value)
        self.run_cli("check-index")
        self.run_cli("sync")
        self.assertEqual(self.copies(), copies)
        return root

    def test_missing(self):
        self.db.unlink()
        self.run_cli("init", "--standalone")
        self.assert_saved(False)
        self.assertNotIn("local-only", self.run_cli("brief"))

    def test_failed_copy_before_recovery(self):
        self.db.write_bytes(b"")
        with patch.object(upgrade, "write_new", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.run_cli("init", "--standalone")
        self.assertEqual(self.content, self.card.read_bytes())
        self.assertFalse(self.copies())
        self.run_cli("init", "--standalone")
        self.assert_saved(False)

    def test_older_database(self):
        self.db.write_bytes(self.old)
        self.run_cli("sync")
        root = self.assert_saved(True)
        with open_lab(root / "lab.sqlite") as j:
            self.assertEqual(len(j.history), 1)

    def test_unknown_manifest_alongside_current(self):
        (self.folder / ".navigation-v99.json").write_text("{}", "utf8")
        self.assert_incompatible()

    def test_unknown_layout(self):
        (self.folder / upgrade.MARKER).write_text('{"layout":99}', "utf8")
        self.assert_incompatible()

    def assert_incompatible(self):
        old = self.db.read_bytes()
        for mode in ("check-index", "sync", "update", "guide"):
            with self.subTest(mode=mode), self.assertRaises(Invalid):
                self.run_cli(mode)
        self.assertIn("demo", self.run_cli("--read-only", "guide"))
        self.assertEqual(old, self.db.read_bytes())
        self.assertFalse(self.copies())

    def test_embedded_file(self):
        self.run_cli("update")
        root = self.assert_saved(True)
        with open_lab(root / "lab.sqlite") as j:
            self.assertEqual(file_bytes(j.history[1]["record"]["file"]), b"private")
