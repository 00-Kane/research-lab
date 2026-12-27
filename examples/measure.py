"""Проверяем правило на двух группах из снимка pairs.json."""
import json
from pathlib import Path

groups = json.loads(Path("pairs.json").read_text(encoding="utf8"))
result = {"baseline": {}, "candidate": {}, "evidence": "Три размеченные пары в каждой группе"}
for name, pairs in groups.items():
    for mode in ("baseline", "candidate"):
        correct = 0
        for left, right, match in pairs:
            a, b = left.casefold(), right.casefold()
            if mode == "candidate":
                a, b = a.replace("ё", "е"), b.replace("ё", "е")
            correct += (a == b) == match
        result[mode][name] = correct
print(json.dumps(result, ensure_ascii=False))
