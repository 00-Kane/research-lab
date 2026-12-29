"""Read size, portable clone, integrity and file ownership regressions."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project
from benchmarks.navigation import predict, score
from research.journal import open_lab
from research.model import Invalid
from research.navigation import guide, preview
from research.projection import INVENTORY, refresh
from tests.navigation_cases import build


class NavigationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lab, self.key, self.cases = build()

    def test_shortcuts_are_bounded(self):
        view, text = guide(self.lab, self.key, None)
        self.assertEqual(view["head"], self.lab.top)
        self.assertLess(len(text), 1800)
        with self.assertRaises(Invalid):
            guide(self.lab, self.key, "SDK", limit=0)
        with self.assertRaises(Invalid):
            guide(self.lab, self.key, None, kind="source")
        with self.assertRaises(Invalid):
            preview(self.lab, self.key, "no-such-id")
        with self.assertRaises(Invalid):
            guide(self.lab, self.key, None, limit=21)
        for name in self.lab.projects[self.key]["origins"]:
            card, body = preview(self.lab, self.key, name)
            self.assertEqual(card["id"], name)
            self.assertNotIn("history", card)
            self.assertIn("show " + name, body)
            self.assertLess(len(body), 3600)
        self.assertIn("Отозван", preview(self.lab, self.key, "clock-revisit")[1])

    def test_benchmark_uses_real_display_sizes_and_preserves_missing_cases(self):
        queries = [v["query"] for v in self.cases]
        p = predict(self.lab, self.key, queries)
        for q, row in zip(queries, p["rankings"]["ranked"]):
            view, text = guide(self.lab, self.key, q)
            self.assertEqual(row['ids'], [r["id"] for r in view['hits']])
            self.assertEqual(row["chars"], len(text))
        self.assertEqual(score(p, self.cases)["ranked"]["n"], len(queries))
        with self.assertRaises(Invalid):
            score(p, self.cases[::-1])

    def test_unrelated_lower_ranked_plan_is_not_the_topic(self):
        data, _ = guide(self.lab, self.key, "Как убрали N+1 при выдаче истории заказов?")
        self.assertTrue(any(row["kind"] == "plan" for row in data["hits"]))
        self.assertNotIn("lastCompleted", data)
        self.assertNotIn("repeatHint", data)
        data, _ = guide(self.lab, self.key, "Какой TTL сейчас действует для остатков на складе?")
        self.assertEqual(data["lastCompleted"]["id"], "ttl-check-2")

    def test_retry_first_initialization_after_manual_file_conflict(self):
        folder = self.root / ".research"
        folder.mkdir()
        (folder / ".gitignore").write_text(project.IGNORE, encoding="utf8")
        old = folder / "index.md"
        old.write_text("user index", encoding="utf8")
        args = [str(self.root), "init", "--standalone", "example", "Example"]
        with self.assertRaises(Invalid):
            project.main(args)
        self.assertEqual(old.read_text("utf8"), "user index")
        old.rename(folder / "my-index.md")
        with redirect_stdout(StringIO()):
            project.main(args)
            project.main([str(self.root), "check-index"])

    def test_idempotent_independent_pages(self):
        total = refresh(self.root, self.lab, self.key)
        self.assertGreater(total, 10)
        pages = list(self.root.rglob("*.md"))
        self.assertEqual(len(pages), total)
        times = [p.stat().st_mtime_ns for p in pages]
        self.assertEqual(total, refresh(self.root, self.lab, self.key, check=True))
        self.assertEqual(total, refresh(self.root, self.lab, self.key))
        self.assertEqual(times, [p.stat().st_mtime_ns for p in pages])
        old = pages[-1].read_bytes()
        pages[-1].unlink()
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key, check=True)
        self.assertFalse(pages[-1].exists())
        refresh(self.root, self.lab, self.key)
        self.assertEqual(pages[-1].read_bytes(), old)

    def test_edited_pages_and_foreign_files_survive(self):
        f = self.root / "index.md"
        f.write_text("user", encoding="utf8")
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key)
        self.assertEqual(f.read_bytes(), b"user")
        f.unlink()
        refresh(self.root, self.lab, self.key)
        page = self.root / "knowledge/index.md"
        page.write_text("manual", encoding="utf8")
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key)
        self.assertEqual(page.read_bytes(), b"manual")

    def test_inventory_cannot_escape(self):
        refresh(self.root, self.lab, self.key)
        f = self.root / INVENTORY
        original = json.loads(f.read_text("utf8"))
        for path in ("../escape.md", "knowledge/../hidden.md", "knowledge/NUL.md",
                     "knowledge/z:stream", "knowledge/a\\b.md", "/evil.md"):
            bad = {**original, "files": {path: "0" * 64}}
            f.write_text(json.dumps(bad), encoding="utf8")
            with self.assertRaises(Invalid, msg=path):
                refresh(self.root, self.lab, self.key)

    def test_rejects_hardlinked_file(self):
        f = self.root / "notes.md"
        f.write_bytes(b"untouched")
        try:
            os.link(f, self.root / "index.md")
        except OSError:
            self.skipTest("Hard links unavailable")
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key)
        self.assertEqual(f.read_bytes(), b"untouched")

    def test_rejects_redirected_directory(self):
        folder = self.root / "notes"
        folder.mkdir()
        try:
            (self.root / "knowledge").symlink_to(folder, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("Directory symlinks unavailable")
            # A Windows junction exercises the same guard without symlink privileges.
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "New-Item -ItemType Junction -Path $env:TEST_JUNCTION "
                            "-Target $env:TEST_DEST -ErrorAction Stop | Out-Null"],
                           env={**os.environ, "TEST_JUNCTION": str(self.root / "knowledge"),
                                "TEST_DEST": str(folder)}, check=True)
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key)
        self.assertEqual(list(folder.iterdir()), [])

    def test_no_success_before_conclusion_and_early_objection_visible(self):
        p = self.lab.projects[self.key]
        key = next(k for k, row in p["plans"].items() if row["state"] == "concluded")
        trial = p["plans"][key]
        trial["reviews"] = [dict(opinion="challenge", reason="проверить контроль")] + [
            dict(opinion="support", reason="за") for _ in range(3)]
        trial["decision"] = dict(action="adopt", reason="первая проверка")
        self.assertIn("возражения", preview(self.lab, self.key, key)[0]["status"])
        self.assertIn("проверить контроль", preview(self.lab, self.key, key)[1])
        trial["state"] = "observed"
        self.assertIn("Нужен вывод", preview(self.lab, self.key, key)[0]["status"])

    def test_generated_readme_is_not_a_dump(self):
        row = dict(id="long-test", title="x" * 16000, date="2026-12-09", outcome="positive",
                   fact="y" * 16000, meaning="[" * 16000, ref="fake.md · " * 1400)
        body = project.markdown(dict(project="demo", findings=[row] * 10))
        self.assertLess(len(body), 9000)
        self.assertIn("show long-test --short", body)

    def test_failed_write_repair(self):
        import research.projection as projection
        original = projection._store
        def stop_first_manifest(path, data):
            if path.name == INVENTORY:
                raise OSError("interrupted")
            original(path, data)
        with patch.object(projection, "_store", stop_first_manifest):
            with self.assertRaises(OSError):
                refresh(self.root, self.lab, self.key)
        refresh(self.root, self.lab, self.key)
        refresh(self.root, self.lab, self.key, check=True)

    def test_interrupted_sync_with_new_pages_and_user_edit(self):
        import research.projection as projection
        original = projection._store

        def stop(path, data):
            if path.name == INVENTORY:
                raise OSError("interrupted")
            original(path, data)

        refresh(self.root, self.lab, self.key)
        for version in ["one", "two"]:
            with patch.object(projection, "HOME", version), patch.object(projection, "_store", stop):
                with self.assertRaises(OSError):
                    refresh(self.root, self.lab, self.key)
        page = self.root / "index.md"
        expected = page.read_bytes()
        self.assertTrue(expected.startswith(b"two"))
        page.write_bytes(b"hand edit " + expected)
        with self.assertRaises(Invalid):
            refresh(self.root, self.lab, self.key)
        self.assertEqual(page.read_bytes(), b"hand edit " + expected)
        page.write_bytes(expected)
        refresh(self.root, self.lab, self.key)
        refresh(self.root, self.lab, self.key, check=True)
        self.assertFalse((self.root / projection.PENDING).exists())

    def test_tracking_private_pages_in_git_prevents_writes(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        git("init", "-q")
        folder = self.root / ".research"
        folder.mkdir()
        (folder / "knowledge").mkdir()
        for name in ("index.md", "knowledge/index.md", ".navigation-pending-v1.json"):
            (folder / name).write_bytes(b"private")
            git("add", "-f", "--", ".research/" + name)
            with self.assertRaisesRegex(Invalid, "Git"):
                project.paths(self.root)
            git("rm", "--cached", "-f", "--", ".research/" + name)
        self.assertEqual(project.paths(self.root)[0], folder.resolve())

    def test_existing_project_and_portable_recovery(self):
        root = self.root
        folder = root / ".research"
        def call(*args):
            out = StringIO()
            with redirect_stdout(out):
                project.main([str(root), *args])
            return out.getvalue()
        call("init", "--standalone", "demo", "Пример")
        data = dict(kind="finding", id="a", date="2026-12-20", title="Склад",
                    outcome="negative", fact="Нет прироста", meaning="Ошибка",
                    limits="Малый набор", next="Проверить метод", ref="docs/log.md#case",
                    visibility="project", method="baseline", tags=["корзина"])
        src = folder / "input.json"
        src.write_text(json.dumps([data, dict(data, id="b", title="Секретная запись",
                                            visibility="local", method="local")]), encoding="utf8")
        call("-a", "t", "add", str(src))
        self.assertIn("OK", call("check-index"))
        self.assertIn("m-baseline.md", call("show", "a", "--short"))
        self.assertIn("Секретная", call("guide", "Секретная"))
        call("sync")
        self.assertIn("OK", call("check-index"))
        short = json.loads(call("--json", "show", "a", "--short"))
        self.assertEqual(short["card"], ".research/knowledge/methods/m-baseline.md")
        self.assertEqual("a", json.loads(call("--json", "guide", "склад",
                                          "--topic", "корзина"))["hits"][0]["id"])
        top = call("verify")
        self.assertIn("docs/log.md#case", (folder / "README.md").read_text("utf8"))
        portable = (folder / "knowledge.json").read_bytes()
        self.assertNotIn("Секретная", portable.decode("utf8"))
        call("sync")
        self.assertEqual(top, call("verify"))
        self.assertEqual(portable, (folder / "knowledge.json").read_bytes())
        clone = self.root / "clone/.research"
        clone.mkdir(parents=True)
        for f in (".gitignore", "README.md", "knowledge.json"):
            (clone / f).write_bytes((folder / f).read_bytes())
        root = clone.parent
        call("init", "--standalone")
        self.assertIn("OK", call("check-index"))
        with open_lab(clone / "lab.sqlite") as m:
            self.assertEqual(set(m.projects["demo"]["findings"]), {"a"})
        self.assertNotIn("Секретная", "".join(f.read_text("utf8") for f in clone.rglob("*.md")))
