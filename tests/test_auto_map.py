"""Regressions from the second audit. Exercise project CLI and durable journal together."""
from contextlib import redirect_stdout
import io
import json
from unittest.mock import patch

import project
from research import projection, upgrade
from research.journal import open_lab
from research.model import Invalid
from tests.helpers import EXAMPLES, example
from tests.test_audit_fixes import ProjectCase, finding


class AutoMap(ProjectCase):
    def snapshot(self):
        return {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in self.folder.rglob("*")
                if f.is_file() and f.name != "input.json"}

    def test_one_refresh_per_batch_none_for_preview_or_rollback(self):
        batch = [finding("a"), finding("b", visibility="project")]
        before = self.snapshot()
        with patch.object(upgrade, "refresh_saved", wraps=upgrade.refresh_saved) as refresh:
            preview = self.add(batch, "--dry-run", "--ids")
            self.assertEqual(preview["ids"], ["a", "b"])
            self.assertNotIn("navigation", preview)
            with self.assertRaises(Invalid):
                self.add(batch + [batch[0]])
            self.assertEqual(before, self.snapshot())
            refresh.assert_not_called()
            saved = self.add(batch, "--compact", "--ids")
            refresh.assert_called_once()
        self.assertEqual(saved["ids"], ["a", "b"])
        self.assertEqual(saved["navigation"]["head"], self.data("verify")["head"])
        self.assertIn("show b --short", self.cli("guide"))
        self.assertIn("show b --current", self.cli("guide"))
        self.cli("check-index")
        for name in ("knowledge.json", "README.md"):
            path = self.folder / name
            self.assertEqual(before.get(path), self.snapshot().get(path))

    def test_delayed_callback_cannot_publish_an_older_history(self):
        with open_lab(self.db, write=True) as prior:
            prior.add("demo", "owner", finding("early"))
        latest = self.add(finding("late"))
        before = self.snapshot()
        self.assertEqual(upgrade.refresh_saved(self.folder, self.db, prior), latest["navigation"])
        self.assertEqual(before, self.snapshot())
        self.cli("check-index")

    def test_read_only_explains_lag_then_search_or_show_repairs_it(self):
        for key, cmd in (("a", ("guide", "queue")), ("b", ("show", "b", "--short"))):
            with open_lab(self.db, write=True) as lab:
                lab.add("demo", "owner", finding(key))
            before = self.snapshot()
            for args in (("guide", "queue"), ("show", key, "--short"),
                         ("show", key, "--current"), ("show", key)):
                data = json.loads(self.cli("--read-only", "--json", *args))
                self.assertEqual(data["compatibility"]["index"], "behind")
                self.assertIn("Markdown", data["warning"])
                self.assertNotIn("card", data)
            self.assertIn("отстал", self.cli("--read-only", "show", key, "--short"))
            self.assertEqual(before, self.snapshot())
            self.assertNotIn("warning", self.data(*cmd))
            self.assertIn("card", self.data("show", key, "--short"))
            self.cli("check-index")

    def test_edited_page_blocks_map_only_and_recovery_never_duplicates(self):
        path = self.folder / "knowledge/index.md"
        original = path.read_bytes()
        path.write_bytes(b"personal")
        saved = self.add(finding("new"))
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["navigation"]["index"], "pending")
        self.assertIn("Не повторяйте", saved["navigation"]["warning"])
        result = self.data("guide", "queue")
        self.assertEqual(result["hits"][0]["id"], "new")
        self.assertIn("Ручные изменения", result["warning"])
        self.assertEqual(path.read_bytes(), b"personal")
        path.write_bytes(original)
        self.cli("guide")
        self.cli("check-index")
        self.assertEqual(len(self.data("show", "new")["history"]), 1)

    def test_failed_inventory_write_is_recoverable(self):
        store = projection._store

        def interrupt(path, data):
            if path.name == projection.INVENTORY:
                raise OSError("busy")
            store(path, data)

        with patch.object(projection, "_store", interrupt):
            self.assertEqual(self.add(finding("new"))["navigation"]["index"], "pending")
        self.assertTrue((self.folder / projection.PENDING).exists())
        self.assertIn("прервана", self.cli("--read-only", "guide", "queue"))
        self.assertIn("card", self.data("show", "new", "--short"))
        self.assertFalse((self.folder / projection.PENDING).exists())
        self.cli("check-index")

    def test_run_records_observation_even_after_interrupted_start_map(self):
        script = EXAMPLES / "search_pair.py"
        self.add([example("source"), example("idea")])
        self.add(example("plan"), "--runner", str(script))
        self.cli("-a", "owner", "claim", "p1")
        self.cli("check-index")
        store = projection._store
        phases = []

        def interrupt_once(path, data):
            if path.name == projection.INVENTORY:
                with open_lab(self.db) as saved:
                    phases.append(saved.history[-1]["record"]["kind"])
                if len(phases) == 1:
                    raise OSError("busy")
            store(path, data)

        with patch.object(projection, "_store", interrupt_once):
            run = self.data("-a", "owner", "run", "p1", str(script))
        self.assertEqual(phases, ["start", "observe"])
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["navigation"]["index"], "aligned")
        self.cli("check-index")

    def test_failed_measurement_also_refreshes_map(self):
        script = self.root / "failed.py"
        script.write_text("raise SystemExit(1)", "utf8")
        self.add([example("source"), example("idea")])
        self.add(example("plan"), "--runner", str(script))
        self.cli("-a", "owner", "claim", "p1")
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = project.main([str(self.root), "--json", "-a", "owner", "run", "p1", str(script)])
        self.assertEqual(code, 3)
        result = json.loads(stream.getvalue())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["navigation"]["head"], self.data("verify")["head"])
        self.cli("check-index")


class SecondAudit(ProjectCase):
    def test_retest_and_independent_idea_in_batch(self):
        plan = self.prepare_plan()
        retest = dict(plan, id="next", dataset="validation", retest_of="p1", reason="Больше данных")
        other = dict(example("idea"), id="other", mechanism="Сравнить по индексу")
        separate = dict(plan, id="distinct", idea="other", candidate="Индекс", method="index",
                        difference="Поиск по индексу")
        self.assertEqual(self.add([retest, other, separate], "--dry-run", "--ids")["ids"],
                         ["next", "other", "distinct"])
        with self.assertRaisesRegex(Invalid, r"Запись 3.*clash.*next .*method.*retest_of.*difference"):
            self.add([retest, other, dict(separate, id="clash", method="queue")], "--dry-run")
        self.assertIn("claim", self.add(dict(plan, id="copy", replicate_of="p1", reason="Сверка"),
                                        "--dry-run", "--ids")["warnings"][0])

    def test_completed_by_conclusion_order_with_new_review_decision_and_open_plan(self):
        plan = self.prepare_plan()
        self.add(dict(plan, id="p2", dataset="new", retest_of="p1", reason="Больше данных"))
        self.cli("-a", "owner", "claim", "p2")
        result = self.add([dict(kind="observe", plan="p2", status="ok", baseline=2, candidate=6,
                                evidence="Тест"), dict(example("conclusion"), plan="p2")], "--ids")
        self.assertEqual(result["ids"], ["p2", "p2"])
        self.cli("-a", "peer", "review", "p1", "support", "ОК")
        self.add([finding("decision"), dict(plan, id="p3", dataset="next",
                                            retest_of="p2", reason="Новые данные")])
        data = self.data("guide", "queue", "--limit", "1")
        self.assertEqual(data["decision"]["id"], "decision")
        self.assertEqual(data["lastCompleted"]["id"], "p2")
        self.assertEqual(len(data["hits"]), 1)
        self.assertRegex(data["repeatHint"], "отмените.*retest_of.*replicate_of.*другой")
        self.assertNotIn("repeatHint", self.data("guide", "queue", "--decisions"))
        self.assertNotIn("lastCompleted", self.data("guide", "queue", "--kind", "finding"))
        self.cli("-a", "owner", "withdraw", "p2", "Ошибка")
        self.assertEqual(self.data("guide", "queue")["lastCompleted"]["id"], "p1")
        self.cli("check-index")

    def test_service_commands_explain_actor(self):
        for cmd in ("sync", "finish", "check-index"):
            for args in (("-a", "owner", cmd), ("--json", "--actor=x", cmd), (cmd, "-a", "owner")):
                with self.assertRaisesRegex(ValueError, f"не принимает -a/--actor.*КОРЕНЬ {cmd}"):
                    self.cli(*args)
        self.add(finding("sync"))
        self.assertIn("sync", self.cli("show", "sync", "--short"))
        project.service_options(["-a", "finish", "claim", "sync"])
