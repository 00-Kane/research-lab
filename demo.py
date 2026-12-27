"""Проходит по публичным командам, не изменяя рабочую базу."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parent


def demo(folder):
    db = folder / "lab.sqlite"
    script = "examples/search_pair.py"

    def call(*args, project="archive", actor="demo-author"):
        command = [sys.executable, "lab.py", "--json", "--db", str(db), "-p", project, "-a", actor, *args]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
        if result.returncode:
            raise RuntimeError(f"{args}\n{result.stdout}\n{result.stderr}")
        return json.loads(result.stdout)

    def submit(record, project="archive", actor="demo-author", runner=False):
        path = folder / f"{project}-{record['kind']}-{record.get('plan', record.get('id'))}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return call("add", str(path), *(["--runner", script] if runner else []), project=project, actor=actor)

    def execute(key, expected, actor="demo-author"):
        call("claim", key, actor=actor)
        result = call("run", key, script, "--timeout", "10", actor=actor)
        if result["verdict"] != expected:
            raise RuntimeError(result)
        print(f"{key} · {result['comparison']}")

    call("new", "archive", "Как найти отчёт без лишних совпадений?", actor="demo-owner")
    call("add", "examples/source.json", "--attach", script)
    call("add", "examples/idea.json")
    call("add", "examples/plan.json", "--runner", script)
    execute("p1", "positive")
    call("add", "examples/conclusion.json")
    call("decide", "p1", "defer", "Учебный пилот, нужна проверка на неоднозначных словах.", actor="demo-owner")
    call("add", "examples/retest.json", "--runner", script)
    execute("p2", "negative", actor="demo-checker")
    call("add", "examples/retest-conclusion.json", actor="demo-checker")
    call("review", "p2", "support", "Обнаружены разные значения «все» и «всё».", actor="demo-reviewer")
    call("decide", "p2", "reject", "Ложные совпадения неприемлемы для этих ключей.", actor="demo-owner")

    r = json.loads((ROOT / "examples/retest.json").read_text(encoding="utf-8"))
    r.update(id="p3", retest_of="p2", candidate="Заменять ё только в отчёт и счёт",
             dataset="catalog-v2", reason="Доступен небольшой словарь, проверяем перенос на терминах каталога.")
    submit(r, runner=True)
    execute("p3", "positive")
    submit({"kind": "conclude", "plan": "p3", "facts": "На шести парах каталога 3 → 6, новых ошибок нет.",
            "explanation": "Словарь, вероятно, допустим для однозначных названий.",
            "limits": "Менялись и набор, и правило. Разница с p2 не доказывает причину улучшения.",
            "next": "Проверить на независимой выборке из архива.",
            "revisit": "При изменении словаря или языка."})
    call("review", "p3", "unsure", "Слишком узкий словарь, охват не измерен.", actor="demo-reviewer")
    call("decide", "p3", "defer", "Дождаться оценки на реальных заголовках.", actor="demo-owner")

    call("add", "examples/lesson.json")
    call("new", "orders", "Поможет ли карточка передать заказ без переписки?", project="orders", actor="demo-owner")
    call("add", "examples/product.json", project="orders")
    call("claim", "handover", project="orders")
    call("add", "examples/product-result.json", project="orders")
    call("add", "examples/product-conclusion.json", project="orders")
    submit({"kind": "plan", "id": "repeat", "idea": "owner", "baseline": "Обычная карточка",
            "candidate": "Плашка с именем и следующим шагом", "dataset": "Два новых маршрута C и D",
            "conditions": "Нужны полные записи для обеих версий", "procedure": "Повторить по единой рубрике",
            "budget": "Два макета", "metric": "Видны оба ответа без чата в C и D, в исходнике нужен чат.",
            "direction": "qualitative", "split": "pilot", "retest_of": "handover",
            "reason": "Новые сценарии и обязательная проверка полноты до оценки."}, project="orders")
    call("claim", "repeat", project="orders", actor="demo-observer")
    call("note", "repeat", "Макеты пока не получены.", "Согласовать доступ к двум макетам.",
         project="orders", actor="demo-observer")
    for project in ("archive", "orders"):
        call("report", project=project)
        text = call("brief", project=project)["brief"]
        (folder / f"{project}.md").write_text(text + "\n", encoding="utf-8")
    check = call("verify")
    print(f"Проверено записей · {check['events']}")
    print(f"Два обзора и две сводки · {folder}")
    print(f'python lab.py --db "{db}" -p archive brief')
    return folder / "report-archive.html"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Пример Research Lab на локальных учебных данных")
    parser.add_argument("--open", action="store_true", help="открыть первый отчёт")
    parser.add_argument("--folder", type=Path, help="новый каталог для примера")
    args = parser.parse_args()
    if args.folder:
        folder = args.folder.resolve()
        folder.mkdir(parents=True, exist_ok=False)
    else:
        (ROOT / ".demo").mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="run-", dir=ROOT / ".demo"))
    page = demo(folder)
    if args.open:
        webbrowser.open(page.as_uri())
