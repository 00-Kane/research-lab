import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


class LocalTest(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".test-data"
        root.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix="Тест пробел ", dir=root)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.db = self.path / "Архив #1.sqlite"
