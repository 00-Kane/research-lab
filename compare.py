"""Самопроверка на тех же входах. Запуск из корня — python compare.py."""
import csv
from io import StringIO
from pathlib import Path
import tempfile

from demo import demo
from research.journal import open_lab
from research.model import Invalid, canonical


def compare(folder):
    demo(folder)
    with open_lab(folder / "lab.sqlite") as source:
        events = source.history
        trials = source.projects["archive"]["plans"]
        reference = {key: t["verdict"] for key, t in trials.items()}

    # Та же история в обычной таблице. Даже ссылки и первичные данные
    # сохраняем целиком, чтобы сравнивать только автоматические проверки.
    table = StringIO()
    writer = csv.writer(table, delimiter="\t")
    writer.writerow(["project", "actor", "kind", "record"])
    manual_path = folder / "manual.sqlite"
    with open_lab(manual_path, create=True) as manual:
        for e in events:
            r = e["record"].copy()
            if r["kind"] == "start":
                continue
            r.pop("runner_sha256", None)
            r.pop("run", None)
            manual.add(e["project"], e["actor"], r)
            writer.writerow([e["project"], e["actor"], r["kind"], canonical(r)])
        measured = {key: t["verdict"] for key, t in manual.projects["archive"]["plans"].items()}
    if reference != measured:
        raise RuntimeError("Итоги ручного и автоматического режимов разошлись")
    print("Ручные пары без запуска скрипта и автоматический режим совпадают", measured)

    cases = [
        ("Повтор с новым ID", "archive", "new", {**trials["p1"]["plan"], "id": "p4"}),
        ("Ссылка на отсутствующую идею", "archive", "new", {**trials["p1"]["plan"], "id": "p5", "idea": "oops"}),
        ("Саморецензия", "archive", "demo-checker",
         {"kind": "review", "plan": "p2", "opinion": "support", "reason": "Повторил расчёт"}),
        ("Принятие пилота", "archive", "demo-owner",
         {"kind": "decide", "plan": "p1", "action": "adopt", "reason": "Вырос показатель"}),
        ("Два исполнителя на одном плане", "orders", "new", {"kind": "claim", "plan": "repeat"}),
        ("Неполный результат со статусом ok", "orders", "demo-observer",
         {"kind": "observe", "plan": "repeat", "status": "ok", "baseline": "Видно", "evidence": "Маршрут C"}),
    ]
    rejected = 0
    accepted = 0
    for name, project, actor, r in cases:
        record = {k: v for k, v in r.items() if k != "runner_sha256"}
        row = StringIO()
        csv.writer(row, delimiter="\t").writerow([project, actor, r["kind"], canonical(record)])
        if list(csv.reader(StringIO(table.getvalue() + row.getvalue()), delimiter="\t"))[-1][-1] == canonical(record):
            accepted += 1
        try:
            with open_lab(manual_path, write=True, preview=True) as lab:
                lab.add(project, actor, record)
        except Invalid as e:
            print(name, "—", str(e))
            rejected += 1
    print(f"Обычный TSV принял {accepted}/{len(cases)}. Журнал остановил {rejected}/{len(cases)}.")
    if (accepted, rejected) != (len(cases), len(cases)):
        raise RuntimeError("Есть необнаруженная ошибка или разные входы")
    print("Одинаковые итоги на корректных входах, в ручном режиме нет журнала запуска.")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent / ".test-data"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        compare(Path(tmp))
