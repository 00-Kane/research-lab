import json
from unittest.mock import patch

from research.journal import open_lab
from research.model import Invalid, digest
from research.runner import run_local
from tests.helpers import LocalTest, EXAMPLES, example


class Runner(LocalTest):
    def prepare(self, script):
        with open_lab(self.db, create=True) as lab:
            lab.add("x", "owner", {"kind": "project", "goal": "Запуск"})
            for r in (example("source"), example("idea"), {**example("plan"), "runner_sha256": digest(script.read_bytes())},
                      {"kind": "claim", "plan": "p1"}):
                lab.add("x", "runner", r)

    def execute(self, code, timeout=5):
        script = self.path / "runner test.py"
        script.write_text(code, encoding="utf-8")
        self.prepare(script)
        return run_local(self.db, "x", "runner", "p1", script, timeout)

    def test_measure_real_local_data(self):
        script = EXAMPLES / "search_pair.py"
        self.prepare(script)
        result = run_local(self.db, "x", "runner", "p1", script, 5)
        self.assertEqual("positive", result["verdict"])
        self.assertEqual(2, result["observation"]["baseline"])
        self.assertEqual(6, result["observation"]["candidate"])
        with open_lab(self.db) as lab:
            t = lab.projects["x"]["plans"]["p1"]
            self.assertEqual(json.loads(t["observation"]["run"]["stdout"])["candidate"], 6)
            self.assertEqual(digest(script.read_bytes()), t["start"]["sha256"])

    def test_dirty_script_is_rejected_before_execution(self):
        script = self.path / "changed.py"
        script.write_text("print('ok')")
        self.prepare(script)
        script.write_text("raise RuntimeError()")
        with self.assertRaises(Invalid):
            run_local(self.db, "x", "runner", "p1", script, 5)
        with open_lab(self.db) as lab:
            self.assertEqual("claimed", lab.projects["x"]["plans"]["p1"]["state"])

    def test_error_despite_valid_stdout(self):
        result = self.execute('print(\'{"baseline":1,"candidate":9,"evidence":"partial"}\')\nraise SystemExit(1)')
        self.assertEqual("uncertain", result["verdict"])
        self.assertNotIn("candidate", result["observation"])
        self.assertEqual(1, result["observation"]["run"]["returncode"])

    def test_malformed_output(self):
        t = self.execute("print('score: 100')")
        self.assertEqual("failed", t["observation"]["status"])
        self.assertNotIn("gain", t)

    def test_timeout_not_zero(self):
        t = self.execute("import time\ntime.sleep(8)", 1)
        self.assertTrue(t["observation"]["run"]["timeout"])
        self.assertEqual("uncertain", t["verdict"])

    def test_late_result_cannot_overwrite_takeover(self):
        script = EXAMPLES / "search_pair.py"
        self.prepare(script)

        def switch(*args, **kwargs):
            with open_lab(self.db, write=True) as lab:
                lab.add("x", "other", {"kind": "takeover", "plan": "p1", "reason": "Смена"})
            from subprocess import CompletedProcess
            return CompletedProcess(args, 0, b'{"baseline":1,"candidate":9,"evidence":"ok"}', b"")

        with patch("research.runner.subprocess.run", side_effect=switch), self.assertRaises(Invalid):
            run_local(self.db, "x", "runner", "p1", script, 5)
        with open_lab(self.db) as lab:
            t = lab.projects["x"]["plans"]["p1"]
            self.assertEqual("other", t["owner"])
            self.assertNotIn("observation", t)
