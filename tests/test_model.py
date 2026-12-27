from copy import deepcopy
import unittest

from research.model import (Invalid, apply, disputed, effective, lesson_state,
                            strict_json, validate_observation, score)
from research.search import detail, find, related
from research.views import brief, counts, report
from tests.helpers import example


def observe(plan="p1", baseline=1, candidate=3):
    return dict(kind="observe", plan=plan, status="ok", baseline=baseline, candidate=candidate, evidence="Пары A, B")


class Workflow(unittest.TestCase):
    def setUp(self):
        self.projects = {}
        self.history = []
        self.top = "testing"
        self.add({"kind": "project", "goal": "Поиск слов"}, "owner")
        self.p = self.projects["x"]
        self.add(example("source"))
        self.add(example("idea"))

    def add(self, record, actor="alice", project="x"):
        apply(self.projects, project, actor, record, len(self.history) + 1)
        self.history.append({"project": project, "actor": actor, "record": record, "at": "2026-05-01T12:00+00:00"})

    def plan(self, **values):
        self.add({**example("plan"), **values})
        return self.p["plans"][values.get("id", "p1")]

    def close(self, name="p1", candidate=3, actor="alice"):
        self.add({"kind": "claim", "plan": name}, actor)
        self.add(observe(name, candidate=candidate), actor)
        self.add({**example("conclusion"), "plan": name}, actor)

    def test_group_rules(self):
        plan = self.plan(groups=["a", "b"], direction="min")["plan"]
        for values, expected in [((8, 7), "positive"), ((10, 8), "uncertain"), ((11, 10), "negative")]:
            obs = observe(baseline={"a": 10, "b": 10}, candidate=dict(zip(plan["groups"], values)))
            validate_observation(plan, obs)
            self.assertEqual(expected, score(plan, obs)["verdict"])
        for invalid in ({"a": 8}, {"a": 8, "b": True}, {"a": 8, "z": 7}, 8):
            with self.assertRaises(Invalid):
                validate_observation(plan, observe(baseline={"a": 10, "b": 10}, candidate=invalid))

    def test_input_filenames(self):
        from research.model import attachment, check_inputs
        for name in ("../data", "c:logs", "CON", "runner.py", "log.", "a/b"):
            with self.assertRaises(Invalid):
                check_inputs([attachment(name, b"test")])
        with self.assertRaises(Invalid):
            check_inputs([attachment("x", b"test"), attachment("X", b"test")])

    def test_links_cross_project_are_explicit(self):
        self.add({"kind": "project", "goal": "Тест"}, project="y")
        with self.assertRaises(Invalid):
            self.add(example("idea"), project="y")
        self.add({**example("idea"), "sources": ["x/dictionary"]}, project="y")
        self.assertEqual(["x/fold", "y/fold"], detail(self, "x", "dictionary")["uses"])
        self.assertEqual(example("source"), detail(self, "y", "fold")["sources"][0])

    def test_broken_links_and_duplicate_ids(self):
        for r in [{**example("plan"), "idea": "missing"}, {**example("idea"), "sources": ["bad"], "id": "v"},
                  {**example("source"), "id": "fold"}, {**example("idea"), "sources": [], "id": "y"}]:
            with self.subTest(r=r), self.assertRaises(Invalid):
                self.add(r)

    def test_shape_rejects_unknown_or_empty(self):
        for patch in ({"other": 1}, {"metric": "  "}, {"direction": "lower"},
                      {"threshold": None}, {"threshold": True}, {"threshold": -1},
                      {"id": "../x"}, {"baseline": example("plan")["candidate"]}):
            with self.subTest(patch=patch), self.assertRaises(Invalid):
                self.plan(**patch)
        for text in ('{"a":1,"a":2}', '{"n":NaN}', '{"n":Infinity}'):
            with self.assertRaises(ValueError):
                strict_json(text)

    def test_transitions_and_handoff(self):
        t = self.plan()
        with self.assertRaises(Invalid):
            self.add(observe())
        self.add({"kind": "claim", "plan": "p1"})
        self.add({"kind": "note", "plan": "p1", "fact": "В работе", "next": "Прочитать архив"})
        self.assertIn("Прочитать архив", brief(self, "x"))
        with self.assertRaises(Invalid):
            self.add({"kind": "release", "plan": "p1", "reason": "oops"}, "bob")
        self.add({"kind": "takeover", "plan": "p1", "reason": "другая сессия"}, "bob")
        self.assertEqual("bob", t["owner"])
        with self.assertRaises(Invalid):
            self.add(observe())
        self.add(observe(), "bob")
        self.assertIn("Нужен вывод", brief(self, "x"))
        with self.assertRaises(Invalid):
            self.add(observe(), "bob")
        self.add(example("conclusion"), "bob")
        self.assertEqual("concluded", t["state"])
        self.assertIn("Предположение", brief(self, "x"))
        self.assertEqual("dictionary", detail(self, "x", "p1")["sources"][0]["id"])

    def test_release_cancel_requeue(self):
        self.plan()
        self.add({"kind": "claim", "plan": "p1"})
        self.add({"kind": "release", "plan": "p1", "reason": "Выход"})
        self.add({"kind": "cancel", "plan": "p1", "reason": "Пауза"})
        self.plan(id="p2", retest_of="p1", reason="Вернулся исполнитель")

    def test_repeat_requires_changed_inputs_and_parent(self):
        self.plan()
        self.close()
        for changes in [{"id": "p2"}, {"id": "p2", "threshold": 1, "split": "validation"},
                        {"id": "p2", "retest_of": "p1", "reason": "Формально", "dataset": "   PILOT-v1  "},
                        {"id": "p2", "dataset": "v2"}, {"id": "p2", "dataset": "v2", "retest_of": "p1"}]:
            with self.subTest(changes=changes), self.assertRaises(Invalid):
                self.plan(**changes)
        self.add(example("retest"))
        self.assertIn("Продолжение в опытах p2", brief(self, "x"))
        self.assertEqual(["p2"], detail(self, "x", "p1")["followups"])

    def test_renamed_idea_and_new_metric_do_not_evade_duplicate(self):
        self.plan()
        self.add({**example("idea"), "id": "alias", "hypothesis": "Второе название"})
        with self.assertRaises(Invalid):
            self.plan(id="p2", idea="alias", metric="Другой показатель")
        self.assertEqual(["p1"], related(self.p, {**example("plan"), "candidate": "Заменять ё во всех ключах!"}))

    def test_threshold_and_missing_observations(self):
        p = example("plan")
        p.update(threshold=0.1)
        for direction, a, b, expected in (("max", 0.2, 0.3, "positive"), ("min", 3, 1, "positive"),
                                         ("max", 1, 1, "negative"), ("min", 1, 2, "negative"),
                                         ("max", 0, 0.05, "uncertain")):
            self.assertEqual(expected, score({**p, "direction": direction}, observe("p1", a, b))["verdict"])
        for status in ("failed", "incomplete", "incomparable"):
            obs = {"kind": "observe", "status": status, "plan": "p1", "evidence": "Обрыв"}
            validate_observation(p, obs)
            self.assertEqual({"verdict": "uncertain"}, score(p, obs))
            with self.assertRaises(Invalid):
                validate_observation(p, {**obs, "baseline": 0})

    def test_no_missing_or_invented_measurement(self):
        for bad in (True, None, float("inf"), float("nan"), "0.4", 2**600):
            with self.subTest(bad=bad), self.assertRaises(Invalid):
                validate_observation(example("plan"), observe(candidate=bad))
        with self.assertRaises(Invalid):
            validate_observation(example("plan"), {**observe(), "judgment": "positive"})

    def test_product_qualitative(self):
        for r in example("product"):
            self.add(r)
        self.add({"kind": "claim", "plan": "handover"})
        with self.assertRaises(Invalid):
            self.add(observe("handover"))
        self.add(example("product-complete"))
        self.assertEqual("positive", self.p["plans"]["handover"]["verdict"])
        self.assertIn("оценка исполнителя", report(self, "x"))

    def test_qualified_decision_and_disagreement(self):
        t = self.plan(split="validation")
        self.close()
        review = {"kind": "review", "plan": "p1", "opinion": "support", "reason": "Сверено"}
        decision = {"kind": "decide", "plan": "p1", "action": "adopt", "reason": "Порог пройден"}
        with self.assertRaises(Invalid):
            self.add(decision, "owner")
        with self.assertRaises(Invalid):
            self.add(review)
        self.add(review, "bob")
        with self.assertRaises(Invalid):
            self.add(review, "bob")
        with self.assertRaises(Invalid):
            self.add(decision)
        self.add(decision, "owner")
        self.assertEqual("adopt", effective(t))
        self.add({**review, "opinion": "challenge", "reason": "Утечка примеров"}, "cecile")
        self.assertEqual("disputed", effective(t))
        self.assertIn("Утечка примеров", brief(self, "x"))
        with self.assertRaises(Invalid):
            self.add(decision, "owner")

    def test_pilot_and_non_positive_cannot_be_adopted(self):
        self.plan()
        self.close()
        self.add({"kind": "review", "plan": "p1", "opinion": "support", "reason": "Сверено"}, "bob")
        with self.assertRaises(Invalid):
            self.add({"kind": "decide", "plan": "p1", "action": "adopt", "reason": "Пилот"}, "owner")

    def test_replication_is_independent_and_conflicts_visible(self):
        t = self.plan()
        self.close()
        with self.assertRaises(Invalid):
            self.plan(id="p2", threshold=9, replicate_of="p1", reason="Проверка")
        self.plan(id="p2", replicate_of="p1", reason="Проверка")
        with self.assertRaises(Invalid):
            self.add({"kind": "claim", "plan": "p2"})
        self.close("p2", candidate=0, actor="bob")
        self.assertTrue(disputed(t))
        self.assertIn("Разные итоги", brief(self, "x"))
        self.assertIn("Расхождение с опытами p2", report(self, "x"))
        self.add({"kind": "withdraw", "plan": "p2", "reason": "Брак"}, "owner")
        self.assertFalse(disputed(t))
        self.assertEqual(1, counts(self.p)["closed"])

    def test_lessons_refresh_and_supersede(self):
        self.plan()
        item = {**example("lesson"), "plans": ["p1"]}
        with self.assertRaises(Invalid):
            self.add(item)
        self.close()
        self.add(item)
        self.assertEqual("Сводка", lesson_state(self.p, item))
        self.add({"kind": "review", "plan": "p1", "opinion": "challenge", "reason": "Новые данные"}, "bob")
        self.assertIn("Требует сверки", brief(self, "x"))
        self.add({**item, "id": "revision", "supersedes": "scope"})
        self.assertIn("Заменено", detail(self, "x", "scope")["state"])
        self.add({"kind": "withdraw", "plan": "p1", "reason": "Ошибочен"})
        self.assertEqual("Требует сверки", detail(self, "x", "revision")["state"])

    def test_search_unicode_and_html_escaping(self):
        self.assertTrue(find(self, ["x"], "ОТЧЕТ"))
        self.assertFalse(find(self, ["x"], "абракадабра"))
        raw = '<script>alert("x")</script>$goal'
        self.plan(candidate=raw)
        before = deepcopy(self.projects)
        text = report(self, "x")
        self.assertNotIn(raw, text)
        self.assertIn("&lt;script&gt;", text)
        self.assertEqual(before, self.projects)
