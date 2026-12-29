"""No database files or external corpora. Only the projected model and artificial examples."""
from copy import deepcopy
import sqlite3
import unittest
from unittest.mock import patch

from research.model import Invalid, apply, attachment
from research.retrieval import Index
from research.search import find
from tests.helpers import example


class RetrievalTest(unittest.TestCase):
    def setUp(self):
        self.projects = {}
        self.seq = 0
        self.add(dict(kind="project", goal="Документация"), actor="owner")

    def add(self, event, project="demo", actor="tester"):
        self.seq += 1
        apply(self.projects, project, actor, event, self.seq)

    def finding(self, key, title, *, project="demo", **fields):
        item = dict(kind="finding", id=key, date="2026-01-15", title=title,
                    outcome="observation", fact="Измерение", meaning="Сводка",
                    limits="Одна машина", next="Проверить", ref="notes.md")
        self.add({**item, **fields}, project)

    def trial(self):
        self.add(example("source"))
        self.add(example("idea"))
        self.add(dict(example("plan"), method="fold-case"))
        self.add(dict(kind="claim", plan="p1"))
        self.add(dict(kind="observe", plan="p1", status="ok", baseline=1, candidate=4,
                      evidence="Проверочный маркер"))
        self.add(example("conclusion"))

    def test_phrase_selects_representative_before_duplicate_penalty(self):
        for n, entries in enumerate((
            (("specific", "чтение данных счетчика проверка ошибка"), ("other", "проверка данных чтение счетчика ошибка")),
            (("other", "проверка данных чтение счетчика ошибка"), ("specific", "чтение данных счетчика проверка ошибка")),
        )):
            method = f"method-{n}"
            for key, title in entries:
                self.finding(f"{key}-{n}", title, method=method, outcome="positive")
            self.finding(f"failed-{n}", "чтение данных счетчика проверка ошибка",
                         method=method, outcome="negative")
            with Index(self, ["demo"]) as index:
                rows = index.search("чтение данных ошибка проверка счетчика", topic=method)
                ids = [r["id"] for r in rows]
                self.assertLess(ids.index(f"specific-{n}"), ids.index(f"other-{n}"))
                self.assertIn(f"failed-{n}", ids[:2])
                self.assertEqual(index.search(f"other-{n}")[0]["id"], f"other-{n}")
                self.assertEqual(len(index.search(method, topic=method)), 3)

    def test_snapshot_and_shape(self):
        self.trial()
        before = deepcopy(self.projects)
        with Index(self, ["demo"]) as index:
            plan = index.search("заменять", kind="plan")[0]
            self.assertEqual(set(find(self, ["demo"], "заменять")[0]) |
                             {"summary", "method", "topic"}, set(plan))
            self.assertEqual("p1", plan["id"])
            self.assertEqual("fold-case", plan["method"])
            self.assertEqual("positive", plan["verdict"])
            self.assertEqual("concluded", plan["state"])
            self.assertTrue(plan["lesson"])
            self.assertTrue(plan["revisit"])
            plan["label"] = "changed externally"
            self.assertNotEqual(plan["label"], index.search("p1")[0]["label"])
            self.assertEqual(before, self.projects)
            self.finding("other", "Позже")
            self.assertFalse(index.search("позже"))
        index.close()
        with self.assertRaises(Invalid):
            index.search("заменять")
        with self.assertRaises(Invalid):
            index.documents()

    def test_project_isolation_and_stable_order(self):
        self.finding("first", "Линза")
        self.add(dict(kind="project", goal="Другое"), "other")
        self.finding("other", "Линза в микроскопе", project="other")
        with Index(self, (x for x in ("demo", "demo"))) as index:
            self.assertEqual(["first"], [r["id"] for r in index.documents()])
            self.assertEqual([], index.search("микроскоп"))
            self.assertEqual([], index.search("микроскопе", mode="fts"))
        with Index(self, ["demo", "other"]) as index:
            self.assertEqual(2, len(index.search("линза")))
            self.assertEqual(index.search("линза"), index.search("линза"))
            self.assertEqual(1, len(index.search("линза", limit=1)))
        with self.assertRaises(Invalid):
            Index(self, ["missing"])

    def test_id_and_specific_method_beat_mentions(self):
        self.finding("ab-1.2", "Первый", method="parallel", tags=["запуски", "профиль"])
        self.finding("wrong", "Описание parallel ab-1.2")
        with Index(self, "demo") as index:
            for query in ("AB-1.2", "demo/ab-1.2", "parallel"):
                self.assertEqual("ab-1.2", index.search(query)[0]["id"])
            for topic in ("ПРОФИЛЬ", "запуски", "PARALLEL"):
                self.assertEqual(["ab-1.2"], [x["id"] for x in index.search("ab", topic=topic)])
            self.assertFalse(index.search("ab", topic="проф"))
            self.assertFalse(index.search("ab", kind="source"))
            self.assertFalse(index.search("ab", kind="unknown"))
            self.assertEqual(2, len(index.search("ab", kind=None, topic=None)))

    def test_inherited_plan_tags_with_full_text_filter(self):
        self.trial()
        with Index(self, "demo") as index:
            for mode in ("fts", "ranked"):
                result = index.search("Ключах", kind="plan", topic="архив", mode=mode)
                self.assertEqual(["p1"], [r["id"] for r in result])
                sources = index.search("отчёт", kind="source", topic="Лексикография", mode=mode)
                self.assertEqual(["dictionary"], [r["id"] for r in sources])

    def test_normalization_folding_aliases_and_stems(self):
        self.finding("fold", "Нормализация отчётов")
        self.finding("slow", "Задержки получения результатов")
        self.finding("ml", "Small libraries")
        with Index(self, "demo") as index:
            for query, key in (("отчетов", "fold"), ("нормализации", "fold"),
                               ("LATENCY", "slow"), ("library", "ml"), ("ＮＯＲＭＡＬＩＺＡＴＩＯＮ", "fold")):
                with self.subTest(query=query):
                    self.assertEqual(key, index.search(query)[0]["id"])
            self.assertTrue(index.search("latency")[0]["expanded"])
            self.assertFalse(index.search("отчетов")[0]["expanded"])
            self.assertFalse(index.search("latency", mode="fts"))
            self.assertFalse(index.search("ненайдено"))

    def test_relevant_title_wins_over_repeated_background_words(self):
        self.finding("article", "Сжатие картинок", meaning="Сэкономлено место.")
        self.finding("other", "Расчёт", limits="Сжатие картинок " * 300)
        self.finding("partial", "Сжатие кода")
        with Index(self, "demo") as index:
            self.assertEqual("article", index.search("Как работает сжатие картинок?")[0]["id"])

    def test_unicode_scripts(self):
        self.finding("zh", "快速检索文档")
        self.finding("ja", "コード品質の検査")
        self.finding("hi", "मशीन लर्निंग प्रयोग")
        for mode in ("fts", "ranked"):
            with Index(self, "demo") as index:
                for q, key in (("检索", "zh"), ("文", "zh"), ("品質", "ja"), ("コード", "ja"),
                               ("लर्निंग", "hi")):
                    with self.subTest(mode=mode, query=q):
                        self.assertEqual(key, index.search(q, mode=mode)[0]["id"])

    def test_fts_absent_uses_literal_fallback_without_execution(self):
        self.finding("entry", "Контекст документов 文档检索")
        with patch("research.retrieval.sqlite3.connect") as connect:
            connect.return_value.execute.side_effect = sqlite3.OperationalError("no such module: fts5")
            with Index(self, "demo") as index:
                self.assertFalse(index.has_fts)
                connect.return_value.close.assert_called_once()
                self.assertEqual("entry", index.search("контекст", mode="fts")[0]["id"])
                self.assertEqual("entry", index.search("检索", mode="fts")[0]["id"])
                self.assertEqual("entry", index.search("context")[0]["id"])
                self.assertFalse(index.search("context", mode="fts"))

    def test_invalid_input_and_operator_text(self):
        with Index(self, "demo") as index:
            self.assertEqual([], index.search("нет"))
            for kwargs in (dict(mode="unknown"), dict(limit=-1), dict(limit=0), dict(limit=True)):
                with self.assertRaises(Invalid):
                    index.search("данные", **kwargs)
            for q in ("", "!!!", " ".join(f"term{i}" for i in range(130))):
                with self.assertRaises(Invalid):
                    index.search(q)
        self.finding("good", "Статья")
        with Index(self, "demo") as index:
            for mode in ("fts", "ranked"):
                self.assertEqual("good", index.search('Статья" OR (NEAR (a*)) ; --', mode=mode)[0]["id"])
                self.assertFalse(index.search('NOT "nobody', mode=mode))
                self.assertTrue(index.search("Статья", mode=mode))

    def test_disputed_and_withdrawn_conclusions(self):
        self.trial()
        self.add(dict(kind="review", plan="p1", opinion="challenge", reason="Данные изменились"), actor="bob")
        with Index(self, "demo") as index:
            row = index.search("p1")[0]
            self.assertEqual("disputed", row["decision"])
            self.assertIn("возражения", row["summary"])
            self.assertEqual("p1", index.search("изменились")[0]["id"])
        self.add(dict(kind="withdraw", plan="p1", reason="Перемешаны строки"))
        with Index(self, "demo") as index:
            row = index.search("p1")[0]
            self.assertEqual("withdrawn", row["state"])
            self.assertIsNone(row["verdict"])
            self.assertIsNone(row["decision"])
            self.assertEqual("Перемешаны строки", row["lesson"])
            self.assertIn(row["lesson"], row["summary"])

    def test_find_different_methods_before_repeated_identical_outcomes(self):
        self.finding("other", "Память", method="other", outcome="positive")
        self.finding("drawback", "Память", method="small", outcome="negative")
        self.finding("first", "Память", method="small", outcome="positive")
        self.finding("repeat", "Память", method="small", outcome="positive")
        with Index(self, "demo") as index:
            found = index.search("память", limit=3)
            self.assertEqual({"other", "drawback", "repeat"}, {r["id"] for r in found})
            self.assertEqual(4, len(index.search("память", limit=4)))

    def test_current_lesson_prioritized_over_superseded(self):
        self.trial()
        item = dict(example("lesson"), plans=["p1"], claim="Компромисс для словарей")
        self.add(item)
        self.add(dict(item, id="revision", supersedes=item["id"]))
        with Index(self, "demo") as index:
            rows = index.search("Компромисс")
            self.assertEqual("revision", rows[0]["id"])
            self.assertTrue(rows[1]["state"].startswith("Заменено"))

    def test_short_semantic_content_without_technical_fields(self):
        self.trial()
        self.add(dict(example("source"), id="another", file=attachment("note", b"private_marker")))
        self.finding("long", "Справка", meaning="Длинный текст " * 500)
        with Index(self, "demo") as index:
            snippets = index.documents()
            self.assertTrue(all(set(r) == {"project", "id", "text"} and len(r["text"]) <= 900 for r in snippets))
            text = "".join(r["text"] for r in snippets)
            self.assertIn("ключах", text)
            self.assertNotIn("Проверочный маркер", text)
            self.assertNotIn(example("plan")["procedure"], text)
            self.assertNotIn(example("source")["ref"], text)
            self.assertFalse(index.search("private_marker"))
            self.assertFalse(index.search(attachment("note", b"private_marker")["data"]))
            self.assertLessEqual(len(index.search("long")[0]["summary"]), 240)

    def test_id_includes_stop_word(self):
        self.finding("a", "Пример")
        with Index(self, "demo") as index:
            self.assertFalse(index.search("DEMO/A")[0]["expanded"])

    def test_no_demote_explicit_method_and_avoid_unbounded_demotions(self):
        for k in ("start", "finish"):
            self.finding(k, "Сжатие атласов", method="encoder", outcome="positive")
        self.finding("tangent", "Обсуждение методов", limits="Обсуждали сжатие")
        with Index(self, "demo") as index:
            self.assertEqual(["finish", "start"], [r["id"] for r in index.search("сжатие атласов", limit=2)])
            scores = [r["score"] for r in index.search("encoder")]
            self.assertEqual(2, len(scores))
            self.assertEqual(scores[0], scores[1])

    def test_failed_measurement_remains_distinct_from_negative(self):
        self.finding("failed", "Повтор", outcome="failed", method="parser")
        self.finding("negative", "Повтор", outcome="negative", method="parser")
        with Index(self, "demo") as index:
            self.assertEqual(["failed"], [r["id"] for r in index.search("сбой")])
            self.assertEqual(["negative"], [r["id"] for r in index.search("negative")])
            self.assertEqual({"failed", "negative"}, {r["state"] for r in index.search("повтор")})

    def test_fts_unrelated_errors_propagate(self):
        with patch("research.retrieval.sqlite3.connect") as connect:
            connect.return_value.execute.side_effect = sqlite3.OperationalError("unrelated")
            with self.assertRaises(sqlite3.OperationalError):
                Index(self, "demo")
            connect.return_value.close.assert_called_once()
