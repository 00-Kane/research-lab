"""Демонстрационная оценка тождества двух русских ключей. Данные включены в скрипт."""
import json
import sys

# Третье значение — ручная разметка конкретных смыслов в подборке.
DATA = {
    "pilot-v1": [
        ("отчет", "отчёт", True), ("елка", "ёлка", True), ("Срок", "срок", True),
        ("Счет", "счёт", True), ("выбор", "поиск", False), ("ёж", "еж", True),
    ],
    "ambiguity-v1": [
        ("отчет", "отчёт", True), ("все", "всё", False), ("осел", "осёл", False),
        ("ведро", "вёдро", False), ("ключ", "ключ", True), ("лёт", "лет", False),
    ],
    "catalog-v2": [
        ("Отчёт", "отчет", True), ("ПОЧТА", "почта", True), ("НЕБО", "нёбо", False),
        ("счет", "счёт", True), ("отчёт", "счёт", False), ("СЧЁТ", "счет", True),
    ],
}


def normalize(word, limited):
    key = word.casefold()
    if limited and key not in {"счёт", "отчёт"}:
        return key
    return key.replace("ё", "е")


def measure(plan):
    data = DATA[plan["dataset"]]
    candidate = plan["candidate"]
    assert candidate in ("Заменять ё во всех ключах", "Заменять ё только в отчёт и счёт")
    limited = candidate.endswith("и счёт")
    mismatches = [[], []]
    for left, right, same in data:
        checks = [left.casefold() == right.casefold(), normalize(left, limited) == normalize(right, limited)]
        for i, observed in enumerate(checks):
            if observed != same:
                mismatches[i].append(f"{left}/{right}")
    base, new = mismatches
    return {
        "baseline": len(data) - len(base), "candidate": len(data) - len(new),
        "evidence": f"Проверено {len(data)} пар. Ошибки базы {base}. Ошибки кандидата {new}.",
    }


if __name__ == "__main__":
    print(json.dumps(measure(json.load(sys.stdin)), ensure_ascii=False))
