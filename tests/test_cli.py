from contextlib import redirect_stdout
from io import StringIO
import json
import subprocess
import sys
from unittest.mock import patch

import owner
from research.journal import open_lab
from tests.helpers import LocalTest, EXAMPLES, ROOT, example


class CommandLine(LocalTest):
    def cli(self, *args, expected=0, db=None, actor="owner", stdin=None):
        result = subprocess.run(
            [sys.executable, "lab.py", "--db", str(db or self.db), "--json", "-a", actor, *args],
            cwd=ROOT, capture_output=True, input=stdin, encoding="utf-8", timeout=20)
        self.assertEqual(expected, result.returncode, result.stderr + result.stdout)
        return json.loads(result.stderr if expected == 2 else result.stdout)

    def project(self):
        self.cli("new", "demo", "Поиск ключей")

    def test_invalid_batch_rolls_back(self):
        self.project()
        payload = json.dumps([example("source"), example("plan")])
        self.cli("add", "-", stdin=payload, expected=2)
        self.assertEqual(1, self.cli("verify")["events"])
        self.cli("add", "examples/product.json", "--dry-run")
        self.assertEqual(1, self.cli("verify")["events"])

    def test_manual_observation_and_conflict(self):
        self.project()
        self.cli("add", "examples/product.json")
        payload = json.dumps([{"kind": "claim", "plan": "handover"}, example("product-result")])
        self.cli("add", "-", stdin=payload, expected=2)
        self.cli("claim", "handover", actor="team1")
        self.cli("add", "examples/product-result.json", actor="team2", expected=2)
        self.cli("add", "examples/product-result.json", actor="team1")
        t = self.cli("show", "handover")["item"]
        self.assertEqual("uncertain", t["verdict"])
        self.assertIn("Нужен вывод", self.cli("brief")["brief"])
        self.cli("log")
        self.assertEqual(1, self.cli("status")["demo"]["open"])

    def test_archive_cli_and_attachment(self):
        self.project()
        self.cli("add", "examples/source.json", "--attach", "examples/search_pair.py")
        archive = self.path / "Архив.json"
        result = self.cli("export", str(archive))
        self.cli("export", str(archive), expected=2)
        target = self.path / "restore.sqlite"
        self.cli("restore", str(archive), db=target)
        self.assertEqual(result["head"], self.cli("verify", db=target)["head"])
        out = self.path / "текст.py"
        self.cli("extract", "2", str(out), db=target)
        self.assertEqual((EXAMPLES / "search_pair.py").read_bytes(), out.read_bytes())

    def test_html_no_overwrite(self):
        self.project()
        file = self.path / "чужой.html"
        file.write_text("user")
        self.cli("report", "--out", str(file), expected=2)
        self.assertEqual("user", file.read_text())
        self.cli("report")
        self.cli("report")

    def test_demo_sessions_and_cli(self):
        output = self.path / "Полный пример"
        proc = subprocess.run([sys.executable, "demo.py", "--folder", str(output)], cwd=ROOT,
                              timeout=80, encoding="utf-8", capture_output=True)
        self.assertEqual(0, proc.returncode, proc.stderr)
        db = output / "lab.sqlite"
        archive = self.cli("-p", "archive", "brief", db=db)["brief"]
        self.assertIn("5 → 2", archive)
        self.assertIn("Разберите разногласия", archive)
        self.assertIn(str(db), archive)
        self.assertNotIn("Макеты", archive)
        self.assertTrue(self.cli("find", "--all", "карточка", db=db))
        results = self.cli("status", db=db)
        self.assertEqual(2, results["archive"]["positive"])
        self.assertEqual(1, results["orders"]["uncertain"])
        self.assertEqual(1, results["orders"]["open"])
        self.assertEqual(1, results["archive"]["negative"])
        self.cli("brief", db=db, expected=2)
        with open_lab(db) as lab:
            self.assertEqual("demo-observer", lab.projects["orders"]["plans"]["repeat"]["owner"])
        self.assertTrue((output / "report-archive.html").exists())

    def test_owner_menu_does_not_require_cli(self):
        with patch.object(owner, "DB", self.db), redirect_stdout(StringIO()) as stream:
            with patch("builtins.input", side_effect=["н", "lab", "Наша цель", "и"]):
                self.assertTrue(owner.choose())
            self.assertIn("python lab.py -p lab brief", stream.getvalue())
            with patch("builtins.input", side_effect=["1", "о"]), patch("webbrowser.open") as web:
                self.assertTrue(owner.choose())
                self.assertTrue(web.call_args.args[0].startswith("file:"))
            with patch("builtins.input", return_value="а"):
                self.assertTrue(owner.choose())
            self.assertEqual(1, len(list(self.path.glob("backup-*.json"))))
