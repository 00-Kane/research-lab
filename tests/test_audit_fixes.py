"""Regression cases from the first field audit. All journals are synthetic."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project
from research import upgrade
from research.critic import fingerprint
from research.journal import open_lab
from research.model import Invalid
from research.retrieval import Index
from tests.helpers import example


def finding(key, **changes):
    record = dict(kind="finding", id=key, date="2026-01-03", title="Очередь",
                  fact="Задержка отчётов", meaning="Ограничить нагрузку", limits="Один сервер",
                  next="Повторить", ref="docs/test.md", outcome="decision", method="queue")
    return {**record, **changes}


class ProjectCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / ".research"
        self.db = self.folder / "lab.sqlite"
        self.cli("init", "--standalone", "demo", "Тест")

    def cli(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(io.StringIO()):
            self.assertEqual(project.main([str(self.root), *args]), 0)
        return stream.getvalue()

    def data(self, *args):
        return json.loads(self.cli("--json", *args))

    def add(self, payload, *flags):
        file = self.folder / "input.json"
        file.write_text(json.dumps(payload), "utf8")
        return self.data("-a", "owner", "add", str(file), *flags)

    def prepare_plan(self):
        plan = dict(example("plan"), method="queue")
        self.add([example("source"), example("idea"), plan])
        self.cli("-a", "owner", "claim", "p1")
        self.add([dict(kind="observe", plan="p1", status="ok", baseline=2, candidate=6,
                       evidence="Тест"), example("conclusion")])
        return plan


class AuditFixes(ProjectCase):
    def test_decision_beyond_top_five_does_not_displace_evidence(self):
        rows = [finding("relevant"), finding("old", date="2025-10-02"),
                finding("elsewhere", date="2026-01-05", fact="Получен ответ", ref="задержка отчётов"),
                finding("weak", date="2026-01-06", fact="Задержка почты")]
        rows += [finding(f"result-{i}", title="Задержка отчётов", method=f"m{i}",
                         outcome="negative") for i in range(7)]
        self.add(rows)
        with open_lab(self.db) as lab, Index(lab, ["demo"]) as index:
            expected = [r["id"] for r in index.search("задержка отчётов")]
        got = self.data("guide", "задержка отчётов")
        self.assertEqual([h["id"] for h in got["hits"]], expected)
        self.assertNotIn("relevant", expected)
        self.assertEqual(got["decision"]["id"], "relevant")
        self.assertIn("Решение по теме", self.cli("guide", "задержка отчётов"))
        self.assertNotIn("decision", self.data("guide", "result-1"))
        self.assertNotIn("decision", self.data("guide", "задержка", "--kind", "plan"))
        self.assertNotIn("decision", self.data("guide", "задержка", "--mode", "fts"))
        self.assertNotIn("decision", self.data("guide", "постороннее слово"))
        self.assertEqual(self.data("guide", "задержка отчётов", "--decisions", "--limit", "1")
                         ["hits"][0]["id"], "relevant")

    def test_full_json_and_current_item_match(self):
        self.add(finding("review", fact="ф" * 900))
        original = self.data("show", "review")
        self.assertEqual(original.pop("history")[0]["record"], original["item"])
        self.assertEqual(original, json.loads(self.cli("--read-only", "--json", "show", "review", "--current")))
        self.assertIn("…", self.cli("show", "review", "--short"))
        self.assertIn("--current", self.cli("guide"))
        self.assertIn("--decisions", self.cli("guide"))
        with self.assertRaisesRegex(Invalid, "без --root"):
            project.main(["--root", str(self.root), "guide"])

    def test_withdrawn_experiment_never_becomes_a_decision(self):
        self.prepare_plan()
        self.cli("-a", "owner", "withdraw", "p1", "ошибка")
        result = self.data("guide", "queue")
        self.assertNotIn("decision", result)
        self.assertEqual(self.data("guide", "queue", "--decisions")["hits"], [])
        self.assertIn("Отозван", self.cli("guide", "queue"))

    def test_replication_diagnostics_and_handoff(self):
        plan = self.prepare_plan()
        replica = dict(plan, id="copy", replicate_of="p1", reason="Сверка")
        before = self.data("verify")
        with self.assertRaisesRegex(Invalid, "budget, dataset.*retest_of"):
            self.add(dict(replica, dataset="Другое", budget="Больше"), "--dry-run")
        with self.assertRaisesRegex(Invalid, "retest_of.*reason.*difference"):
            self.add(dict(plan, id="retry", conditions="Новые", difference="Замена"), "--dry-run")
        with self.assertRaisesRegex(Invalid, "replicate_of.*reason"):
            self.add(dict(plan, id="again"), "--dry-run")
        preview = self.add(replica, "--dry-run", "--compact")
        self.assertIn("claim", preview["warnings"][0])
        self.assertEqual(before, self.data("verify"))
        self.assertIn("claim", self.add(replica)["records"][0]["warning"])
        with self.assertRaisesRegex(Invalid, "другой исполнитель"):
            self.cli("-a", "owner", "claim", "copy")
        self.cli("-a", "other", "claim", "copy")
        current = self.data("show", "copy", "--current")
        self.assertEqual(current["item"]["owner"], "other")
        self.assertTrue(current["sources"])
        self.assertNotIn("history", current)
        self.assertIn("replicate_of", self.cli("show", "p1", "--short"))

    def test_latest_decision_precedes_long_method_history(self):
        self.prepare_plan()
        self.add([finding("latest"), finding("prior", date="2025-01-01")] +
                 [finding("more-" + str(i), fact="ф" * 600, outcome="negative") for i in range(7)])
        self.cli("finish")
        card = (self.folder / "knowledge/methods/m-queue.md").read_text("utf8")
        self.assertIn("show latest", card)
        self.assertLess(card.index("show latest"), card.index("show p1"))
        self.assertIn("show prior", "".join(p.read_text("utf8") for p in
                      (self.folder / "knowledge").rglob("*.md")))

    def test_finish_is_bounded_and_never_exports_private_findings(self):
        result = self.add([finding("local"), finding("shared", visibility="project")], "--compact")
        self.assertTrue(result["saved"])
        self.assertEqual(result["count"], 2)
        self.assertNotIn("records", result)
        with self.assertRaises(Invalid):
            self.cli("--read-only", "--json", "finish")
        self.assertFalse((self.folder / "report-demo.html").exists())
        summary = self.data("finish")
        self.assertTrue(Path(summary["report"]).is_file())
        self.assertEqual(result["engine"], fingerprint())
        self.assertEqual(summary["engine"], self.data("verify")["engine"])
        self.assertEqual(summary["head"], self.data("verify")["head"])
        self.assertEqual([r["id"] for r in json.loads((self.folder / "knowledge.json").read_text("utf8"))
                          ["findings"]], ["shared"])
        self.assertIn("OK", self.cli("check-index"))
        self.assertIn("сборка", self.cli("finish"))

    def test_finish_stops_on_failure_and_preserves_foreign_report(self):
        report = self.folder / "report-demo.html"
        with patch.object(project.lab, "verify", side_effect=Invalid("test")):
            with self.assertRaisesRegex(ValueError, "finish · verify"):
                self.cli("finish")
        self.assertFalse(report.exists())
        report.write_text("manual", "utf8")
        with self.assertRaisesRegex(ValueError, "finish · report"):
            self.cli("finish")
        self.assertEqual("manual", report.read_text("utf8"))

    def test_v1_migration_is_reversible_and_read_only_stays_read_only(self):
        marker = self.folder / upgrade.MARKER
        marker.write_text('{"layout":1}', "utf8")
        head = self.data("verify")["head"]
        self.cli("--read-only", "guide")
        self.assertEqual(json.loads(marker.read_bytes())["layout"], 1)
        self.cli("update")
        self.assertEqual(json.loads(marker.read_bytes())["layout"], 2)
        self.assertEqual(self.data("verify")["head"], head)
        backup, = (self.folder / "backups").glob("before-v2-*")
        self.assertEqual(json.loads((backup / upgrade.MARKER).read_bytes())["layout"], 1)
        self.assertEqual(json.loads((backup / "backup.json").read_bytes())["head"], head)
        self.cli("check-index")
