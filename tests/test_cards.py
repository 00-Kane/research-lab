import copy
import json
import posixpath
import re
import unittest
from urllib.parse import unquote

from research.cards import method_path, record_path, render
from research.model import Invalid, apply


def finding(key="lesson1", **extra):
    return dict(dict(kind="finding", id=key, method="nested", date="2026-03-01",
                     title="Сравнение ветвей", outcome="negative", fact="Прирост 0",
                     meaning="Сравнения мало", limits="Одна выборка", next="Сменить порядок",
                     ref="docs/example.md#facts", visibility="project"), **extra)


def metadata(text):
    head = text.split("---\n", 2)[1]
    return {k: json.loads(v) for line in head.splitlines() for k, v in [line.split(": ", 1)]}


class Cards(unittest.TestCase):
    """Use only the event projection in memory, including for clone scenarios."""

    def setUp(self):
        self.projects, self.seq = {}, 0
        self.add(dict(kind="project", goal="Найти полезное правило"), "owner")

    def add(self, record, actor="alice", project="lab"):
        self.seq += 1
        apply(self.projects, project, actor, record, self.seq)

    def source(self, key="src", **kw):
        source = dict(kind="source", id=key, ref="https://example.org/issue/42#change",
                      version="v1", location="tests.py 44", domain="Совпадение",
                      observation="Как работала проверка", why="Сравнить границы")
        self.add(dict(source, **kw))

    def idea(self, key="new", sources=None):
        self.add(dict(kind="idea", id=key, sources=sources or ["src"],
                      mechanism="Проверять структуру", transfer="Перенести на вложенные поля",
                      risk="Потеря ключа", hypothesis="Лучше прочитаем суммы",
                      falsifier="Прирост меньше трёх", tags=["поля", "числа"]))

    def plan(self, key="first", **kw):
        p = dict(kind="plan", id=key, idea="new", method="nested",
                 baseline="Плоский список", candidate="Обход дерева", dataset="Деревья",
                 conditions="Три уровня", procedure="Единая процедура", budget="1 мин",
                 metric="Количество", direction="max", split="pilot", threshold=3)
        self.add(dict(p, **kw))

    def finish(self, key="first", value=5, actor="alice"):
        self.add(dict(kind="claim", plan=key), actor)
        self.add(dict(kind="observe", plan=key, status="ok", baseline=2, candidate=value,
                      evidence="docs/table.md#examples"), actor)
        self.add(dict(kind="conclude", plan=key, facts=f"Найдено {value}",
                      explanation="Свойства в глубине", limits="Короткие деревья",
                      next="Проверить на ином материале", revisit="Если изменится метрика"), actor)

    def lesson(self, key, **extra):
        self.add(dict(kind="lesson", id=key, plans=["first"], claim="Итог по обходу",
                      scope="Суммы", caveat="Два измерения", revisit="С новыми ключами", **extra))

    def path(self, key):
        return record_path(self, "lab", key)

    def graph(self, files):
        """Every page must be reachable, with every intra-bundle link valid."""
        todo = ["index.md"]
        visited = set()
        while todo:
            path = todo.pop()
            if path in visited:
                continue
            visited.add(path)
            self.assertIn(path, files)
            self.assertRegex(path, r"^[a-z0-9_./-]+\.md$")
            text = files[path]
            self.assertTrue(text.endswith("\n"))
            self.assertNotIn("\r", text)
            if path.endswith("/index.md") or path == "index.md":
                self.assertLessEqual(text.count("\n- "), 25)
            else:
                self.assertTrue(metadata(text)["type"])
            for ref in re.findall(r"(?<!\\)\]\(([^)]*)\)", text):
                if ref.startswith(("http://", "https://")):
                    continue
                dst = posixpath.normpath(posixpath.join(posixpath.dirname(path),
                                                       unquote(ref.split("#")[0])))
                if not dst.startswith("../"):
                    todo.append(dst)
        self.assertEqual(set(files), visited)

    def test_empty_then_unplanned_idea(self):
        self.assertEqual(list(render(self, "lab")), ["index.md"])
        self.source()
        self.idea()
        files = render(self, "lab")
        self.assertEqual(metadata(files["index.md"])["okf_version"], "0.3")
        idea = files[self.path("new")]
        self.assertIn("https://example.org/issue/42#change", idea)
        self.assertIn("../sources/s-src.md", idea)
        self.assertIn("../items/i-new.md", files[self.path("src")])
        self.assertIn("Потеря ключа", idea)
        self.assertIn("tests.py 44", files[self.path("src")])
        self.assertIn("v1", files[self.path("src")])
        self.assertNotIn("Незавершённые проверки", files["index.md"])
        self.graph(files)

    def test_merged_and_summary_only(self):
        self.source()
        self.idea()
        self.plan()
        self.finish()
        self.add(finding())
        previous = copy.deepcopy(self.projects)
        files = render(self, "lab")
        self.assertEqual(previous, self.projects)
        self.assertEqual(files, render(self, "lab"))
        path = method_path("nested")
        self.assertEqual({self.path(k) for k in ["first", "lesson1", "new"]}, {path})
        text = files[path]
        for term in ("show first", "show lesson1", "show new", "Измерил alice", "Порог пройден",
                     "Отрицательный результат", "Три уровня", "Обход дерева",
                     "../../../docs/example.md#facts", "../../../docs/table.md#examples", "Если изменится метрика"):
            self.assertIn(term, text)
        self.assertIn("cautions/index.md", files["index.md"])
        self.assertIn("Отрицательный результат", files["cautions/index.md"])
        self.graph(files)
        # Project clones contain only shareable summaries. No invented plan.
        self.setUp()
        entry = finding()
        self.add(entry, "import")
        clone = render(self, "lab")
        self.assertEqual(self.path(entry["id"]), path)
        for key in ("title", "fact", "meaning", "limits", "next", "date", "id"):
            self.assertIn(entry[key], clone[path])
        self.assertNotIn("show first", clone[path])
        self.graph(clone)

    def test_active_uses_candidate_and_note_and_drops_cancelled(self):
        self.source()
        self.idea()
        self.plan()
        self.add(dict(kind="claim", plan="first"))
        self.add(dict(kind="note", plan="first", fact="Учтено", next="Продолжить в пятницу"))
        root = render(self, "lab")["index.md"]
        self.assertIn("Обход дерева", root)
        self.assertIn("Продолжить в пятницу", root)
        self.assertNotIn("Единая процедура", root)
        self.add(dict(kind="cancel", plan="first", reason="Устарело"))
        files = render(self, "lab")
        self.assertNotIn("Незавершённые проверки", files["index.md"])
        self.assertIn("Устарело", files[self.path("first")])
        self.assertIn("Отменено", files[self.path("first")])

    def test_disputes_withdrawals_and_supersession(self):
        self.source()
        self.idea()
        self.plan()
        self.finish()
        self.lesson("early")
        self.lesson("later", supersedes="early")
        self.add(dict(kind="review", plan="first", opinion="challenge",
                      reason="Смещение выборки"), "boris")
        files = render(self, "lab")
        self.assertIn("Есть возражения", files[self.path("first")])
        self.assertIn("Смещение выборки", files[self.path("first")])
        self.assertIn("Заменено", files[self.path("early")])
        self.assertIn("Требует сверки", files[self.path("later")])
        self.graph(files)
        self.add(dict(kind="withdraw", plan="first", reason="Ошибка эталона"))
        files = render(self, "lab")
        self.assertIn("Отозвано", files[self.path("first")])
        self.assertNotIn("Порог пройден", files[self.path("first")])
        self.assertNotIn("Незавершённые проверки", files["index.md"])

    def test_retest_and_different_method(self):
        self.source()
        self.idea()
        self.plan()
        self.finish(value=1)
        self.plan("second", candidate="Другой порядок", method="breadth",
                  retest_of="first", reason="Очередь вместо стека")
        files = render(self, "lab")
        self.assertIn("m-breadth.md", files[self.path("first")])
        self.assertIn("m-nested.md", files[self.path("second")])
        self.assertIn("Очередь вместо стека", files[self.path("second")])
        self.assertIn("https://example.org/issue/42#change", files[self.path("second")])
        self.assertIn("Без улучшения", files[self.path("first")])
        self.graph(files)

    def test_wide_source_list_and_backlinks(self):
        sources = [f"r{i}" for i in range(39)]
        for k in sources:
            self.source(k, ref="https://example.org/" + k)
        self.idea(sources=["lab/" + k for k in sources])
        self.add(finding(ref="r1"))
        files = render(self, "lab")
        self.assertIn("Все связи · 39", files[self.path("new")])
        self.assertIn("../methods/m-nested.md", files[self.path("r1")])
        self.assertIn("../sources/s-r1.md", files[self.path("lesson1")])
        for k in sources:
            self.assertIn("https://example.org/" + k, files[self.path(k)])
        self.graph(files)

    def test_pending_failed_measurement(self):
        self.source()
        self.idea()
        self.plan()
        self.add(dict(kind="claim", plan="first"))
        self.add(dict(kind="observe", plan="first", status="failed", evidence="Нет данных"))
        files = render(self, "lab")
        text = files[self.path("first")]
        self.assertIn("Сбой", text)
        self.assertNotIn("Без улучшения", text)
        self.assertIn("Нужен вывод", files["index.md"])
        self.graph(files)

    def test_late_challenge_is_visible(self):
        self.source()
        self.idea()
        self.plan(split="validation")
        self.finish()
        for i in range(7):
            self.add(dict(kind="review", plan="first", opinion="support", reason="Проверено"), "x" + str(i))
        self.add(dict(kind="decide", plan="first", action="adopt", reason="Была проверка"), "owner")
        self.add(dict(kind="review", plan="first", opinion="challenge", reason="Иной результат"), "another")
        files = render(self, "lab")
        self.assertIn("Есть возражения", files["methods/index.md"])
        self.assertIn("Иной результат", files[self.path("first")])
        self.assertIn("Решение в истории", files[self.path("first")])
        self.graph(files)

    def test_unsafe_content_is_data(self):
        self.source(ref="https://example.com/item(3)?a=1&b=2#test", location="<script>alert(1)</script>")
        self.idea()
        tag = "!?[](\n---\nbody: text\u2028)"
        title = "![x](javascript:run())\n---\n# X <svg onload=bad> [link](//example.com)"
        self.add(finding(title=title, visibility="local", tags=[tag],
                         fact=r"Открыть C:\groups\secret file.md",
                         limits="См. /home/alice/private.txt",
                         next="Необязательно\n<iframe src='x'>",
                         ref="javascript:alert(3)"))
        files = render(self, "lab")
        safe_title = metadata(files[self.path("lesson1")])["title"]
        self.assertEqual(safe_title, " ".join(title.split()).split("//")[0] + "…")
        all_text = "".join(files.values())
        self.assertIn("https://example.com/item%283%29?a=1&amp;b=2#test", all_text)
        for token in ("<script>", "<svg", "<iframe", "](javascript:", "](//example", "private.txt",
                      "secret file", "\nbody: text", "\n# X", "\u2028"):
            self.assertNotIn(token, all_text)
        self.graph(files)

    def test_malformed_and_private_refs(self):
        refs = ["file:///C:/dir/secret", r"\\server\share\private", "/opt/private.key",
                "data:text/html,<svg>", "https://user:secret@example.com/link.md",
                "https://example.org/x?token=secret", "javascript:run()", "//evil", "../data.md",
                "a/../../x.md", "docs/%2e%2e/f.md", "https://[broken]", "https://\nexample.org/",
                "https://localhost:broken/file", ".git/private.md", "file://doc.md"]
        for i, ref in enumerate(refs):
            self.source(f"r{i}", ref=ref)
        files = render(self, "lab")
        for i, ref in enumerate(refs):
            page = files[self.path(f"r{i}")]
            self.assertNotIn("](" + ref, page)
            self.assertNotIn("Первоисточник](", page)
            self.assertNotIn("secret", page)
        self.graph(files)

    def test_other_projects_never_appear(self):
        self.add(dict(kind="project", goal="Другая задача"), project="other")
        self.add(dict(kind="source", id="hidden", ref="https://private.example.org/",
                      version="v1", location="Раздел", domain="Проверка",
                      observation="Скрытая строка", why="Нужна"), project="other")
        self.idea(sources=["other/hidden"])
        result = "".join(render(self, "lab").values())
        for token in ("Другая задача", "private.example.org", "Скрытая строка", "other/hidden"):
            self.assertNotIn(token, result)

    def test_pagination_and_safe_ids(self):
        for i in range(240):
            self.add(finding(f"x-{i}", method=f"item-{i}", title=f"Первый шаг {i}",
                             tags=["知識", "知识", "हिन्दी"]))
        self.assertEqual(method_path("con"), "methods/m-con.md")
        for bad in ("", "0/../f", "a:b", ".hidden", "oops\\foo", "X", "x" * 65):
            with self.assertRaises(Invalid):
                method_path(bad)
        files = render(self, "lab")
        self.assertLess(len(files["index.md"]), 1900)
        self.graph(files)

    def test_pathological_escaping_does_not_explode_pages(self):
        for i in range(16):
            self.add(finding("x" + str(i), method="m" + str(i), visibility="local",
                             title="@" * 1099, fact="!" * 5000, meaning="&" * 4500))
        files = render(self, "lab")
        for path, text in files.items():
            self.assertLess(len(text), 5000, path)
        self.graph(files)

    def test_standalone_and_large_history(self):
        entry = finding("aux", ref="docs/Новая папка/метод.md#отчёт")
        del entry["method"]
        self.add(entry)
        for i in range(44):
            self.add(finding(f"long-{i}", title=f"Опыт {i}", limits="границы " * 80))
        files = render(self, "lab")
        self.assertEqual(self.path("aux"), "items/i-aux.md")
        self.assertIn("../../../docs/Новая папка/метод.md#отчёт", unquote(files[self.path("aux")]))
        self.assertLess(len(files[method_path("nested")]), 6200)
        found = re.findall(r"(?<!\\)`show (long-\d+)`", "".join(files.values()))
        self.assertCountEqual(found, [f"long-{i}" for i in range(44)])
        self.graph(files)
