import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import install


class Installation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Тест install ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / ".codex/AGENTS.md"
        self.common = self.home / ".agents/skills/research-lab"
        self.claude = self.home / ".claude/skills/research-lab"

    def configure(self, clients=tuple(install.CLIENTS), **options):
        with redirect_stdout(io.StringIO()):
            install.configure(self.home, clients, **options)

    def test_preview_and_repeat(self):
        self.configure(dry=True)
        self.assertEqual(list(self.home.iterdir()), [])
        self.config.parent.mkdir()
        raw = "\ufeff# Мои правила\r\nБез изменений\r\n".encode()
        self.config.write_bytes(raw)
        self.configure()
        self.configure()
        self.assertTrue(self.config.read_bytes().startswith(raw))
        self.assertEqual(self.config.read_text("utf8").count(install.BEGIN), 1)
        for client, link in install.CLIENTS.values():
            self.assertIn(install.BEGIN, (self.home / client).read_text("utf8"))
            self.assertTrue((self.home / link / "SKILL.md").samefile(install.SKILL / "SKILL.md"))
        copies = list(self.home.glob(".research-lab/install-backups/*/*"))
        self.assertEqual([p.read_bytes() for p in copies], [raw])
        self.configure(["codex"], remove=True)
        self.assertEqual(self.config.read_bytes(), raw)
        self.assertTrue(self.common.is_dir())
        self.configure(remove=True)
        self.configure(remove=True)
        self.assertFalse(self.common.exists())
        self.assertFalse(self.claude.exists())
        self.assertTrue((install.SKILL / "SKILL.md").exists())

    def test_previous_release_upgrade(self):
        self.config.parent.mkdir()
        prefix = "\ufeff# Мои инструкции\r\n\r\n"
        older = install.previous_rule().replace("\n", "\r\n")
        original = (prefix + older + "\r\n").encode()
        self.config.write_bytes(original)
        self.configure(["codex"], dry=True)
        self.assertEqual(self.config.read_bytes(), original)
        self.configure(["codex"])
        expected = prefix + install.rule().replace("\n", "\r\n") + "\r\n"
        self.assertEqual(self.config.read_bytes(), expected.encode())
        self.configure(["codex"])
        backups = list(self.home.glob(".research-lab/install-backups/*/*"))
        self.assertEqual([f.read_bytes() for f in backups], [original])

    def test_navigation_rule_upgrades_to_mandatory_entry(self):
        self.config.parent.mkdir()
        self.config.write_text(install.navigation_rule(), encoding="utf8")
        self.configure(["codex"])
        updated = self.config.read_text("utf8")
        self.assertIn("Start each session with project.py ROOT guide", updated)
        self.assertIn("--read-only guide", updated)

    def test_previous_release_with_user_changes(self):
        self.config.parent.mkdir()
        edited = install.previous_rule().replace("recent verified", "selected").encode()
        self.config.write_bytes(edited)
        with self.assertRaises(ValueError):
            self.configure(["codex"])
        self.assertEqual(self.config.read_bytes(), edited)
        self.assertFalse(self.common.exists())

    def test_foreign_skill_blocks_every_edit(self):
        self.claude.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.configure()
        self.assertTrue(self.claude.is_dir())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.common.exists())

    def test_preserve_manual_changes(self):
        self.config.parent.mkdir()
        self.config.write_text("## Research Lab\nManual research-lab setup", encoding="utf8")
        with self.assertRaises(ValueError):
            self.configure()
        self.config.write_text("Original", encoding="utf8")
        self.configure(["codex"])
        self.assertFalse(self.claude.exists())
        modified = self.config.read_bytes().replace(b"Skip casual", b"Skip all casual")
        self.config.write_bytes(modified)
        with self.assertRaises(ValueError):
            self.configure(["codex"], remove=True)
        self.assertEqual(modified, self.config.read_bytes())
        self.assertTrue(self.common.is_dir())

    def test_rollback_partial_failure(self):
        original = install.replace

        def fail(path, data):
            if path.name == "CLAUDE.md":
                raise OSError("write failed")
            original(path, data)

        with patch("install.replace", side_effect=fail), self.assertRaises(OSError):
            self.configure()
        self.assertFalse(self.config.exists())
        self.assertFalse(self.common.exists())
        self.assertFalse(self.claude.exists())
