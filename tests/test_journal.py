from copy import deepcopy
import sqlite3
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

from research.journal import open_lab, restore
from research.model import Invalid, attachment, file_bytes
from research.search import scan
from tests.helpers import LocalTest, ROOT, example


class Persistence(LocalTest):
    def setUp(self):
        super().setUp()
        with open_lab(self.db, create=True) as j:
            j.add("search", "owner", {"kind": "project", "goal": "Учебный проект"})
            j.add("search", "v", {**example("source"), "file": attachment("sample", b"123")})
            j.add("search", "v", example("idea"))
            j.add("search", "v", example("plan"))
            self.dump = j.export()

    def test_atomic_rollback(self):
        with self.assertRaises(Invalid), open_lab(self.db, write=True) as j:
            j.add("search", "a", {"kind": "claim", "plan": "p1"})
            j.add("search", "b", {"kind": "claim", "plan": "p1"})
        with open_lab(self.db) as lab:
            self.assertEqual(self.dump, lab.export())

    def test_two_writers_one_reservation(self):
        barrier = Barrier(2)

        def attempt(actor):
            barrier.wait(timeout=10)
            try:
                with open_lab(self.db, write=True) as j:
                    j.add("search", actor, {"kind": "claim", "plan": "p1"})
                return actor
            except Invalid:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(attempt, ["one", "two"])))
        self.assertEqual(1, len(winners))
        with open_lab(self.db) as lab:
            self.assertEqual(winners[0], lab.projects["search"]["plans"]["p1"]["owner"])
            self.assertEqual(5, len(lab.history))

    def test_archive_round_trip(self):
        target = self.path / "Новая база.sqlite"
        restore(target, self.dump)
        with open_lab(target) as lab:
            self.assertEqual(self.dump, lab.export())
            file = lab.history[1]["record"]["file"]
            self.assertEqual(b"123", file_bytes(file))
            with self.assertRaises(Invalid):
                file_bytes({**file, "data": "MTIzNA=="})
        with self.assertRaises(FileExistsError):
            restore(self.db, self.dump)
        with open_lab(self.db) as lab:
            self.assertEqual(self.dump, lab.export())

    def test_fails_closed_on_broken_archive(self):
        target = self.path / "restore.sqlite"
        bad = deepcopy(self.dump)
        bad["events"][0]["record"]["goal"] += "?"
        for dump in (bad, {**self.dump, "format": "2"}, {**self.dump, "events": self.dump["events"][:-1]},
                     {**self.dump, "events": self.dump["events"][::-1]}):
            with self.assertRaises(Invalid):
                restore(target, dump)
            self.assertFalse(target.exists())

    def test_altered_history_is_not_silently_replaced(self):
        for sql in ("UPDATE events SET body=replace(body, 'Учебный', 'Реальный') WHERE seq=1",
                    "DELETE FROM events WHERE seq=4", "UPDATE head SET format='2'"):
            target = self.path / f"copy-{sql[:2] + str(len(sql))}.sqlite"
            restore(target, self.dump)
            conn = sqlite3.connect(target)
            conn.execute(sql)
            conn.commit()
            conn.close()
            with self.assertRaises(Invalid), open_lab(target, write=True):
                self.fail("Открыт повреждённый журнал")

    def test_read_only_and_no_implicit_creation(self):
        bad = self.path / "typo.sqlite"
        with self.assertRaises(Invalid), open_lab(bad):
            self.fail("Пустая база не должна создаваться")
        self.assertFalse(bad.exists())
        with self.assertRaises(sqlite3.OperationalError), open_lab(self.db) as lab:
            lab.add("search", "a", {"kind": "claim", "plan": "p1"})

    def test_search_real_markdown_docs(self):
        names = {"acceptance.md", "guide.md", "protocol.md", "design.md", "sources.md"}
        result = scan(ROOT / "docs", "отчет")
        matches = {item["path"]: item["text"] for item in result["hits"]}
        for name in names:
            self.assertIn("отчет", matches[name].casefold().replace("ё", "е"))
        literal = [name for name in names if "отчет" in (ROOT / "docs" / name).read_text(encoding="utf-8").casefold()]
        self.assertLess(len(literal), len(names))

    def test_scan_local_sources_and_exclusions(self):
        root = self.path / "Материалы"
        root.mkdir()
        (root / ".git").mkdir()
        for name in ("a.py", ".git/log.md", ".hidden.md", "secrets.txt"):
            (root / name).write_text("pass\n# Точный отчёт\n", encoding="utf-8")
        (root / "binary.md").write_bytes(b"\xff\xff\x00")
        result = scan(root, "ОТЧЕТ")
        self.assertEqual(1, result["matching"])
        self.assertEqual(2, result["hits"][0]["line"])
        self.assertEqual("a.py", result["hits"][0]["path"])
        self.assertEqual(64, len(result["hits"][0]["sha256"]))
