import concurrent.futures
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import critic
import project
from research import critic as audits
from research.journal import open_lab


class Critic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "private"
        self.one, self.two = self.base / "первый", self.base / "second"
        with redirect_stdout(io.StringIO()):
            for name, root in (("one", self.one), ("two", self.two)):
                root.mkdir()
                project.main([str(root), "init", "--standalone", name, "Тест"])
        self.catalog = self.base / "catalog.json"
        self.catalog.write_text(json.dumps(dict(roots=[str(self.one), str(self.two), str(self.one)],
            threads=[dict(id=t, cwd=str(self.one / "subfolder"), status=s)
                     for t, s in (("a", "idle"), ("b", "notLoaded"), ("c", "active"))])))
        self.all = ["--all", "--catalog", str(self.catalog)]

    def cli(self, *args):
        return critic.run(critic.parser().parse_args(["--home", str(self.home), *map(str, args)]))

    def answer(self, task, status="ok", model="alpha"):
        spec = json.loads(task["prompt"].split("\n")[-1])
        report = spec["template"]
        report.update(model=model, version=spec["engineVersion"], limits="тест", ideas="идея")
        for row in report["checks"].values():
            row.update(status=status, evidence="наблюдение")
        path = Path(spec["output"])
        path.write_text(json.dumps(report))
        return path

    def test_discovery_and_scope(self):
        before = self.cli("discover", "--under", self.base)
        self.assertEqual(len(before["projects"]), 2)
        self.assertFalse(self.home.exists())
        plan = self.cli("start", "--project", self.one, "--catalog", self.catalog,
                        "--thread", "a", "--thread", "c")
        self.assertEqual(len(plan["jobs"]), 3)
        self.assertFalse(plan["gaps"])
        self.assertEqual([j["thread"] for j in plan["jobs"] if j.get("forkRequired")], ["a", "c"])
        self.assertEqual(len(plan["projects"]), 1)
        self.assertEqual(self.cli("discover", "--under", self.base), before)
        with self.assertRaises(ValueError):
            self.cli("start", "--project", self.two, "--catalog", self.catalog, "--thread", "a")
        with self.assertRaises(ValueError):
            self.cli("start", "--catalog", self.catalog)
        with self.assertRaises(ValueError):
            self.cli("start", "--all", "--project", self.one)

    def test_audit_records_navigation_drift_without_rebuilding(self):
        plan = self.cli("start", "--project", self.one, "--mode", "independent")
        run = plan["run"]
        self.assertEqual(plan["projects"][0]["navigation"], {"layout": 2, "manifest": "aligned"})
        task, = self.cli("batch", run)
        self.answer(task)
        marker = self.one / ".research/.layout.json"
        marker.unlink()
        (self.one / ".research/.navigation-v1.json").unlink()
        result = self.cli("collect", run, "--seal")["plan"]["projects"][0]
        self.assertEqual(result["navigationAfter"], {"layout": None, "manifest": "missing"})
        self.assertTrue(result["unchanged"])
        self.assertFalse(marker.exists())

    def test_busy_source_requires_distinct_fork_and_retains_provenance(self):
        plan = self.cli("start", "--project", self.one, "--catalog", self.catalog,
                        "--thread", "c", "--mode", "experience")
        run = plan["run"]
        task, = self.cli("batch", run)
        self.assertTrue(task["forkRequired"])
        self.answer(task)
        self.assertEqual(self.cli("collect", run)["results"], [])
        for args in ([], ["--thread", "c"], ["--via", "independent", "--thread", "copy"]):
            with self.assertRaises(ValueError):
                self.cli("receipt", run, task["id"], "sent", *args)
        self.cli("receipt", run, task["id"], "sent", "--via", "fork", "--thread", "copy")
        result, = self.cli("collect", run, "--seal")["results"]
        self.assertEqual((result["thread"], result["delivery"], result["via"]), ("c", "copy", "fork"))
        catalog = json.loads(self.catalog.read_text())
        catalog["threads"].append(dict(id="copy", cwd=str(self.one), status="idle"))
        self.catalog.write_text(json.dumps(catalog))
        inventory = self.cli("discover", "--catalog", self.catalog, "--project", self.one)
        self.assertEqual(set(inventory["projects"][0]["threads"]), {"a", "b", "c"})

    def test_legacy_direct_is_not_compared_as_fork(self):
        args = ("--project", self.one, "--catalog", self.catalog, "--thread", "a", "--mode", "experience")
        run = self.cli("start", *args)["run"]
        for dest in ("a", "copy"):
            if dest == "copy":
                run = self.cli("start", *args, "--repeat", run)["run"]
            task, = self.cli("batch", run)
            if dest == "a":
                with self.assertRaises(ValueError):
                    self.cli("receipt", run, task["id"], "sent", "--thread", dest)
                # Simulate a sealed historical result from the first pilot.
                folder = self.home / run
                legacy = audits.read(folder / "plan.json")
                legacy["jobs"][0]["forkRequired"] = False
                (folder / "plan.json").write_text(json.dumps(legacy))
                audits.publish(folder / (task["id"] + ".receipt"), dict(state="sent", via="direct", thread=dest))
            else:
                self.cli("receipt", run, task["id"], "sent", "--thread", dest)
            self.answer(task)
            self.cli("collect", run, "--seal")
            self.assertEqual(len(self.cli("archive-plan", run)["candidates"]), int(dest == "copy"))
        rows = self.cli("compare", run)["rows"]
        self.assertEqual({(r["beforeVia"], r["afterVia"], r["change"]) for r in rows},
                         {("direct", "fork", "incomparable")})

    def test_parallel_reservations_and_partial_collection(self):
        plan = self.cli("start", *self.all, "--thread", "a", "--thread", "b")
        run = plan["run"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            tasks = sum(pool.map(lambda _: self.cli("batch", run, "--limit", "1"), range(4)), [])
        self.assertEqual(len(set(t["id"] for t in tasks)), 4)
        self.assertEqual(self.cli("batch", run), [])
        tasks.sort(key=lambda t: t["role"])
        for t in tasks[:2]:
            self.cli("receipt", run, t["id"], "sent", "--thread", "copy-" + t["thread"])
            self.answer(t, "blocked")
        self.cli("receipt", run, tasks[2]["id"], "failed")
        self.answer(tasks[3]).write_text('{"job": 1, "job": 2}')
        status = self.cli("collect", run, "--brief")
        self.assertEqual(status["received"], 2)
        self.assertEqual(status["affected"]["entry"], ["one"])
        self.assertEqual({m["state"] for m in status["missing"]}, {"invalid", "failed"})
        snapshot = self.cli("collect", run, "--seal")
        self.answer(tasks[3])
        self.assertEqual(self.cli("collect", run), snapshot)
        self.assertEqual({j["thread"] for j in self.cli("archive-plan", run)["candidates"]},
                         {"copy-a", "copy-b"})
        with self.assertRaises(ValueError):
            self.cli("batch", run)

    def test_archive_only_after_seal_and_unchanged_report(self):
        run = self.cli("start", "--project", self.one, "--mode", "independent")["run"]
        task, = self.cli("batch", run)
        self.cli("receipt", run, task["id"], "sent", "--thread", "new")
        path = self.answer(task)
        with self.assertRaises(OSError):
            self.cli("archive-plan", run)
        self.cli("collect", run, "--seal")
        self.assertEqual(self.cli("archive-plan", run)["candidates"][0]["thread"], "new")
        path.write_text("{}")
        with self.assertRaises(ValueError):
            self.cli("archive-plan", run)

    def test_retest_is_blind_and_detects_drift(self):
        args = ("--project", self.one, "--mode", "independent")
        run = self.cli("start", *args)["run"]
        t = self.cli("batch", run)[0]
        self.answer(t, "friction")
        self.cli("collect", run, "--seal")
        for status, model, verdict in (("ok", "alpha", "improved"), ("blocked", "alpha", "regressed"),
                                       ("unknown", "alpha", "incomparable"), ("ok", "beta", "incomparable")):
            new = self.cli("start", *args, "--repeat", run)["run"]
            t = self.cli("batch", new)[0]
            self.assertNotIn(run, t["prompt"])
            self.assertNotIn("наблюдение", t["prompt"])
            self.answer(t, status, model)
            self.cli("collect", new, "--seal")
            self.assertEqual({r["change"] for r in self.cli("compare", new)["rows"]}, {verdict})
        new = self.cli("start", *args, "--repeat", run)["run"]
        self.answer(self.cli("batch", new)[0])
        with patch.object(audits, "fingerprint", return_value="changed"):
            self.cli("collect", new, "--seal")
        self.assertEqual(self.cli("compare", new)["rows"][0]["change"], "incomparable")

    def test_private_record_is_reviewed_and_idempotent(self):
        run = self.cli("start", "--project", self.one)["run"]
        self.answer(self.cli("batch", run)[0])
        self.cli("collect", run, "--seal")
        review = self.base / "review.json"
        row = dict(title="Аудит", fact="Проверено", meaning="Понятно", limits="Один", next="Повтор")
        review.write_text(json.dumps(row))
        db = self.two / ".research/lab.sqlite"
        args = ("record", run, "--review", review, "-a", "dev", "-p", "two", "--db")
        self.assertFalse(self.cli(*args, db)["written"])
        with open_lab(db) as lab:
            self.assertEqual(len(lab.history), 1)
        with self.assertRaises(ValueError):
            self.cli(*args, self.one / ".research/lab.sqlite", "--commit")
        self.assertTrue(self.cli(*args, db, "--commit")["written"])
        self.assertFalse(self.cli(*args, db, "--commit")["written"])
        with open_lab(db) as lab:
            self.assertEqual(len(lab.history), 2)
            self.assertNotIn("наблюдение", str(lab.history))
        with redirect_stdout(io.StringIO()):
            project.main([str(self.two), "sync"])
        self.assertEqual(json.loads((db.parent / "knowledge.json").read_text("utf8"))["findings"], [])
        review.write_text(json.dumps(dict(row, visibility="project")))
        with self.assertRaises(ValueError):
            self.cli(*args, db, "--commit")

    def test_private_boundaries(self):
        repo = self.base / "public"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        with self.assertRaises(OSError):
            self.cli("start", *self.all, "--engine", repo)
        with self.assertRaises(ValueError):
            audits.storage(repo / "feedback")
        with self.assertRaises(ValueError):
            audits.storage(self.one / ".research" / "feedback")
        with self.assertRaises(ValueError):
            self.cli("batch", "../other")
        run = self.cli("start", *self.all)["run"]
        t, u = self.cli("batch", run)
        path = self.answer(t)
        path.write_text(path.read_text().replace(t["id"], u["id"]))
        self.answer(u, model="secret=example")
        self.assertEqual(self.cli("collect", run)["results"], [])
        with self.assertRaises(ValueError):
            self.cli("collect", run, "--seal")
