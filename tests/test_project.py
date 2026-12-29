import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import tempfile
import unittest

import project
from research.model import Invalid


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / ".research"
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.row = dict(kind="finding", id="older", method="fold", date="2026-12-03",
                        title="Проверка ё", outcome="negative", fact="Без изменений",
                        meaning="Нет выигрыша", limits="6 пар", next="Другой словарь",
                        ref="docs/log.md", visibility="project")

    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(project.main([str(self.root), *args]), 0)
        return output.getvalue()

    def add(self, data, *args):
        file = self.folder / "input.json"
        file.write_text(json.dumps(data), encoding="utf8")
        return self.cli("-a", "tester", "add", str(file), *args)

    def test_portability(self):
        self.cli("init", "demo", "Тест")
        self.add([self.row, dict(self.row, id="private", title="Локальная", visibility="local")])
        self.cli("report")
        self.cli("sync")
        before = self.cli("verify")
        self.cli("init")
        self.assertEqual(before, self.cli("verify"))
        self.assertIn("older", self.cli("find", "словарь"))
        self.assertIn("Локальная", self.cli("brief"))
        self.assertIn("project.py", self.cli("brief"))
        self.assertNotIn("lab.py", self.cli("brief"))
        self.assertIn("Локальная", (self.folder / "report-demo.html").read_text("utf8"))
        files = subprocess.check_output(["git", "-C", str(self.root), "ls-files", "-o", "--exclude-standard"],
                                        encoding="utf8").splitlines()
        self.assertEqual(set(files), {".research/" + s for s in (".gitignore", "README.md", "knowledge.json")})
        for path in files:
            self.assertNotIn("Локальная", (self.root / path).read_text("utf8"))
        (self.folder / "lab.sqlite").unlink()
        self.cli("init")
        self.assertIn("older", self.cli("show", "older"))
        self.assertNotIn("Локальная", self.cli("brief"))
        with self.assertRaises(Invalid):
            self.cli("init", "other", "Другой проект")

    def test_conflicts_and_scope(self):
        self.cli("init", "demo", "Тест")
        self.add(self.row)
        self.cli("sync")
        file = self.folder / "knowledge.json"
        original = json.loads(file.read_text("utf8"))
        original["findings"][0]["fact"] = "Изменено"
        file.write_text(json.dumps(original), encoding="utf8")
        with self.assertRaises(Invalid):
            self.cli("sync")
        self.assertIn("Изменено", json.loads(file.read_text("utf8"))["findings"][0]["fact"])
        self.assertIn("Без изменений", self.cli("show", "older"))
        with self.assertRaises(Invalid):
            self.cli("--db", "other.sqlite", "status")
        with self.assertRaises(Invalid):
            project.paths(self.folder)
        with self.assertRaises(Invalid):
            project.paths(Path(project.__file__).parent)

    def test_dry_run_and_private_inputs(self):
        self.cli("init", "demo", "Тест")
        before = self.cli("verify")
        self.add(self.row, "--dry-run")
        for bad in ("person@example.org", "C:/private", "token=abc"):
            with self.assertRaises(Invalid):
                self.add(dict(self.row, ref=bad))
        self.assertEqual(before, self.cli("verify"))
        self.add(dict(self.row, ref="https://example.org/notes"))

    def test_negative_before_reworded_plan(self):
        self.cli("init", "demo", "Тест")
        self.add(self.row)
        examples = Path(project.__file__).parent / "examples"
        source, idea, plan = [json.loads((examples / (s + ".json")).read_text("utf8"))
                              for s in ("source", "idea", "plan")]
        self.add([source, idea])
        plan.update(method="fold", candidate="Другая формулировка")
        with self.assertRaisesRegex(Invalid, "show older"):
            self.add(plan)
        self.add(dict(plan, difference="После older меняем словарь"))

    def test_standalone_without_repository(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(Invalid):
                project.main([name, "init", "local", "Цель"])
            with redirect_stdout(io.StringIO()):
                for args in (["init", "--standalone", "local", "Цель"], ["init"],
                             ["sync"], ["verify"], ["report"], ["brief"]):
                    self.assertEqual(project.main([name, *args]), 0)
            self.assertFalse((root / ".git").exists())
            self.assertTrue((root / ".research/report-local.html").is_file())

    def test_ignored_standalone_project_keeps_journal(self):
        sub = self.root / "ignored"
        sub.mkdir()
        (self.root / ".gitignore").write_text("/ignored/\n", encoding="utf8")
        with redirect_stdout(io.StringIO()):
            project.main([str(sub), "init", "--standalone", "demo", "Цель"])
            project.main([str(sub), "verify"])
        self.assertFalse((sub / ".git").exists())
        self.assertFalse(self.folder.exists())
        # A tracked file rules out an independent folder, even under an ignore rule.
        (sub / "code").write_text("tracked")
        subprocess.run(["git", "-C", str(self.root), "add", "-f", "ignored/code"], check=True)
        with self.assertRaises(Invalid):
            project.paths(sub, standalone=True)

    def test_standalone_cannot_split_repository_or_journal(self):
        self.cli("init", "demo", "Тест")
        sub = self.root / "src"
        sub.mkdir()
        for target in (sub, self.folder, self.root / ".git", Path(project.__file__).parent):
            with self.assertRaises(Invalid):
                project.paths(target, standalone=True)
        self.assertFalse((sub / ".research").exists())
        self.assertFalse((self.folder / ".research").exists())

    def test_unknown_folder(self):
        self.folder.mkdir()
        (self.folder / "notes.md").write_text("existing")
        with self.assertRaises(Invalid):
            self.cli("init", "demo", "Тест")
        self.assertFalse((self.folder / "lab.sqlite").exists())
