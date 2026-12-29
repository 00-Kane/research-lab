import concurrent.futures
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import project
import rollout
from research import upgrade
from research.journal import FORMAT, PROJECT_FORMAT, open_lab


class Rollout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "private"
        self.one, self.two = self.base / "первый проект", self.base / "two"
        for name, root in (("one", self.one), ("two", self.two)):
            root.mkdir()
            with redirect_stdout(io.StringIO()):
                project.main([str(root), "init", "--standalone", name, "Тест"])
        self.folder = self.one / ".research"
        self.marker = self.folder / ".layout.json"
        self.marker.write_text('{"layout":1}', "utf8")
        self.catalog = self.base / "catalog.json"
        self.catalog.write_text(json.dumps(dict(roots=[str(self.one), str(self.one), str(self.base)],
            threads=[dict(id="private-source", cwd=str(self.two / "subfolder"), status="active")])))
        self.all = ("--all", "--catalog", self.catalog)

    def cli(self, *args):
        return rollout.run(rollout.parser().parse_args(["--home", str(self.home), *map(str, args)]))

    def selected(self):
        plan = self.cli("start", "--project", self.one)
        return plan["run"], plan["jobs"][0]["id"]

    def test_scope_and_privacy(self):
        scan = self.cli("discover", *self.all)
        self.assertEqual([i["project"] for i in scan["jobs"]], ["one"])
        self.assertEqual([i["project"] for i in scan["current"]], ["two"])
        self.assertEqual(len(scan["skipped"]), 1)
        self.assertFalse(self.home.exists())
        self.assertNotIn("private-source", json.dumps(scan))
        for args in [("--all",), ("--project", self.one, "--under", self.base),
                     ("--project", self.one, "--catalog", self.catalog)]:
            with self.assertRaises(ValueError):
                self.cli("start", *args)
        with self.assertRaises(ValueError):
            rollout.run(rollout.parser().parse_args(["--home", str(self.folder), "start", "--project", str(self.one)]))
        plan = self.cli("start", "--project", self.two)
        self.assertEqual(self.cli("batch", plan["run"])["tasks"], [])
        self.assertEqual(self.cli("collect", plan["run"])["counts"], {"current": 1})
        self.assertFalse((self.folder / "backups").exists())

    def test_reserved_project_duplicate_and_manual_edits(self):
        labself = self.base / "self"
        labself.mkdir()
        with redirect_stdout(io.StringIO()):
            project.main([str(labself), "init", "--standalone", "lab-self", "Тест"])
        shutil.copytree(self.one, self.base / "clone")
        manual = self.two / ".research/index.md"
        manual.write_text("ручная правка", "utf8")
        scan = self.cli("discover", "--all", "--under", self.base)
        self.assertFalse(scan["jobs"] or scan["current"])
        self.assertEqual(len(scan["skipped"]), 4)
        self.assertEqual(manual.read_text("utf8"), "ручная правка")
        self.assertEqual(len(self.cli("discover", "--project", self.one)["jobs"]), 1)

    def test_real_parallel_workers_and_second_run(self):
        (self.two / ".research/index.md").unlink()
        before = {(root / ".research" / name): (root / ".research" / name).read_bytes()
                  for root in [self.one, self.two] for name in ("lab.sqlite", "README.md", "knowledge.json")}
        plan = self.cli("start", *self.all)
        run = plan["run"]
        self.assertFalse(self.cli("collect", run)["complete"])
        self.assertEqual(len(self.cli("batch", run, "--limit", 1)["tasks"]), 1)
        tasks = self.cli("batch", run)["tasks"]
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            self.assertEqual(task["agent"]["fork_turns"], "none")
            self.assertEqual(json.loads(task["agent"]["message"].splitlines()[-1]), task["argv"])
            self.assertNotIn("private-source", task["agent"]["message"])

        def worker(task):
            return subprocess.run([sys.executable, *task["argv"][1:]], capture_output=True, check=True)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(worker, tasks))
        self.assertFalse(self.cli("batch", run)["tasks"])
        report = self.cli("collect", run)
        self.assertEqual(report["counts"], {"updated": 2, "skipped": 1})
        self.assertEqual(report, json.loads(Path(report["file"]).read_bytes()))
        self.assertEqual(report, self.cli("collect", run))
        self.assertEqual(self.cli("work", run, tasks[0]["job"])["status"], "updated")
        self.assertEqual(len(list((self.folder / "backups").iterdir())), 1)
        self.assertEqual(len(self.cli("discover", *self.all)["current"]), 2)
        self.assertTrue(all(path.read_bytes() == value for path, value in before.items()))

    def test_confirmed_prior_audit_extends_only_all(self):
        audit = self.base / "audit.json"
        other = self.base / "other"
        other.mkdir()
        with redirect_stdout(io.StringIO()):
            project.main([str(other), "init", "--standalone", "other", "Тест"])
        with open_lab(other / ".research/lab.sqlite") as journal:
            row = dict(root=str(other), project="other", head=journal.top)
        def save():
            audit.write_text(json.dumps(dict(sealed="2026-12-29", plan=dict(projects=[row]))))
        save()
        merged = (*self.all, "--from-audit", audit)
        self.assertEqual(len(self.cli("discover", *merged)["current"]), 2)
        with self.assertRaises(ValueError):
            self.cli("start", "--project", self.one, "--from-audit", audit)
        row["head"] = "0" * 64
        save()
        scan = self.cli("discover", *merged)
        self.assertEqual(len(scan["current"]), 1)
        self.assertTrue(any(item.get("project") == "other" for item in scan["skipped"]))

    def test_two_overlapping_runs_recheck_inside_lock(self):
        jobs = [self.selected(), self.selected()]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda pair: self.cli("work", *pair)["status"], jobs))
        self.assertEqual(sorted(results), ["current", "updated"])
        self.assertEqual(len(list((self.folder / "backups").iterdir())), 1)
        for run, job in jobs:
            self.assertTrue(self.cli("collect", run)["complete"])

    def test_v2_files_alone_cannot_bypass_storage_upgrade(self):
        upgrade.mark(self.folder)
        db = self.folder / "lab.sqlite"
        with open_lab(db, write=True) as journal:
            history = journal.export()
            journal.conn.execute("UPDATE head SET format=?", (FORMAT,))
        run, job = self.selected()
        result = self.cli("work", run, job)
        self.assertEqual(self.cli("collect", run)["counts"], {"updated": 1})
        copy = self.folder / "backups" / result["backup"]["directory"] / "lab.sqlite"
        with open_lab(copy) as original, open_lab(db) as current:
            self.assertEqual(original.storage, FORMAT)
            self.assertEqual(current.storage, PROJECT_FORMAT)
            self.assertEqual(original.export(), history)
            self.assertEqual(current.export(), history)

    def test_changed_journal_blocked_and_stale_current_map_detected(self):
        run, job = self.selected()
        with open_lab(self.folder / "lab.sqlite", write=True) as journal:
            journal.add("one", "test", dict(kind="finding", id="test", outcome="observation",
                        date="2026-12-29", fact="Факт", title="Замер", meaning="Вывод", limits="Риск",
                        ref="test.md", next="Дальше"))
        result = self.cli("work", run, job)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse((self.folder / "backups").exists())
        self.marker.write_text('{"layout":2}', "utf8")
        self.assertEqual(self.cli("work", *self.selected())["status"], "updated")

    def test_mixed_result_and_interrupted_recovery(self):
        (self.two / ".research/.layout.json").unlink()
        plan = self.cli("start", "--project", self.one, "--project", self.two)
        run = plan["run"]
        first, second = [t["id"] for t in plan["jobs"]]
        self.cli("skip", run, first)
        self.assertEqual(self.cli("batch", run)["tasks"][0]["job"], second)
        self.cli("work", run, second)
        (self.home / run / (second + ".result")).unlink()
        self.assertEqual(self.cli("work", run, second)["status"], "recovered")
        self.assertEqual(self.cli("collect", run)["counts"], {"skipped": 1, "recovered": 1})

    def test_installation_and_plan_change(self):
        run, job = self.selected()
        with self.assertRaises(ValueError):
            self.cli("work", run, "wrong-id")
        with patch("research.rollout.fingerprint", return_value="other"):
            self.assertEqual(self.cli("work", run, job)["status"], "blocked")
        path = self.home / run / "plan.json"
        data = json.loads(path.read_bytes())
        data["jobs"][0]["root"] = str(self.two)
        path.write_text(json.dumps(data), "utf8")
        with self.assertRaises(ValueError):
            self.cli("work", run, job)
        self.assertFalse((self.folder / "backups").exists())

    def test_backup_failure_or_tamper(self):
        run, job = self.selected()
        with patch.object(upgrade, "snapshot", side_effect=OSError("full")):
            self.assertEqual(self.cli("work", run, job)["status"], "blocked")
        self.assertEqual(json.loads(self.marker.read_bytes())["layout"], 1)
        run, job = self.selected()
        result = self.cli("work", run, job)
        (self.folder / "backups" / result["backup"]["directory"] / "lab.sqlite").write_bytes(b"bad")
        self.assertEqual(self.cli("collect", run)["counts"], {"unverified": 1})

    def test_conflict_before_and_after_worker(self):
        run, job = self.selected()
        self.marker.write_text('{"layout":99}', "utf8")
        self.assertEqual(self.cli("work", run, job)["status"], "blocked")
        self.assertEqual(self.cli("collect", run)["counts"], {"blocked": 1})
        self.marker.unlink()
        run, job = self.selected()
        self.cli("work", run, job)
        (self.folder / "index.md").write_text("edit", "utf8")
        self.assertEqual(self.cli("collect", run)["counts"], {"unverified": 1})
