"""Меню владельца для рабочей базы по умолчанию."""
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
import webbrowser

from lab import dispatch, parser
from research.journal import open_lab
from research.views import brief, counts

DB = Path(__file__).resolve().parent / ".lab" / "lab.sqlite"


def call(*args):
    result, text = dispatch(parser().parse_args(["--db", str(DB), "-a", "owner", *args]))
    print(text)
    return result


def choose():
    print("\nRESEARCH LAB · Рабочая база")
    projects = []
    if DB.exists():
        with open_lab(DB) as lab:
            projects = list(lab.projects)
            for index, key in enumerate(projects, 1):
                p = lab.projects[key]
                print(f"{index}   {key} · {p['goal']} · открыто {counts(p)['open']}")
    print("Н   Новый проект     А   Архив всех проектов     Enter   Выход")
    cmd = input("Выберите номер или букву > ").strip().lower()
    if not cmd:
        return False
    if cmd in ("н", "n"):
        name = input("Короткое имя латиницей, например archive > ").strip().lower()
        goal = input("Что вы хотите проверить? > ").strip()
        call("new", name, goal)
        project = name
    elif cmd in ("а", "a"):
        path = DB.parent / f"backup-{datetime.now():%Y%m%d-%H%M%S}.json"
        call("export", str(path))
        print("Сохраните копию в отдельной защищённой папке.")
        return True
    elif cmd.isdecimal() and 0 < int(cmd) <= len(projects):
        project = projects[int(cmd) - 1]
    else:
        print("Такого пункта нет.")
        return True
    print("О   Открыть обзор     И   Инструкция для ИИ     Р   Записать решение     Enter   Назад")
    action = input("> ").strip().lower()
    if action in ("о", "o"):
        page = call("-p", project, "report")
        webbrowser.open(Path(page["path"]).as_uri())
    elif action in ("и", "i"):
        print("\nПередайте это сообщение ИИ, которому доступна папка проекта.\n")
        print(f'Открой локальную папку «{DB.parent.parent}» и прочитай AGENTS.md. '
              f'Выполни python lab.py -p {project} brief. Сверь решения и предложи один следующий шаг. '
              'Пока ничего не меняй и не запускай опыты.\n')
    elif action in ("р", "r"):
        with open_lab(DB) as lab:
            print(brief(lab, project))
        key = input("\nID опыта > ").strip()
        number = input("1   Принять     2   Отклонить     3   Отложить     Enter   Назад > ").strip()
        if number in ("1", "2", "3"):
            decision = {"1": "adopt", "2": "reject", "3": "defer"}[number]
            reason = input("Основание решения > ").strip()
            call("-p", project, "decide", key, decision, reason)
    return True


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    while True:
        try:
            if not choose():
                break
        except (EOFError, KeyboardInterrupt):
            break
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(f"Не получилось. {exc}")
