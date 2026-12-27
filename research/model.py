"""Единые правила записи и повторного чтения журнала. Здесь нет ввода-вывода."""
import base64
import hashlib
import json
import math
import re
import unicodedata
from decimal import Decimal, localcontext

MAX_FILE = 1024 * 1024
STATUS = {
    "planned": "Свободно", "claimed": "В работе", "running": "Запущено",
    "observed": "Нужен вывод", "concluded": "Вывод записан",
    "cancelled": "Отменено", "withdrawn": "Отозвано",
}
VERDICT = {"positive": "Порог пройден", "negative": "Без улучшения",
           "uncertain": "Неопределённо"}
ACTIONS = {"adopt": "Принято", "reject": "Отклонено", "defer": "Отложено"}
REVIEWS = {"support": "Поддерживаю", "challenge": "Возражаю", "unsure": "Сомневаюсь"}
OBS = {"ok": "Есть сравнение", "failed": "Сбой", "incomplete": "Неполные данные",
       "incomparable": "Несопоставимо"}
SCHEMA = {
    # Обязательные поля, затем необязательные. Строки проверяются по умолчанию.
    "project": ("goal", ""),
    "lesson": ("id plans claim scope caveat revisit", "supersedes tags"),
    "source": ("id ref version location domain observation why", "tags file"),
    "idea": ("id sources mechanism transfer risk hypothesis falsifier", "tags"),
    "plan": ("id idea baseline candidate dataset conditions procedure budget metric direction split",
             "threshold runner_sha256 retest_of replicate_of reason"),
    "claim": ("plan", ""),
    "release": ("plan reason", ""),
    "takeover": ("plan reason", ""),
    "cancel": ("plan reason", ""),
    "note": ("plan fact next", ""),
    "start": ("plan sha256 timeout script", ""),
    "observe": ("plan status evidence", "baseline candidate judgment file run"),
    "conclude": ("plan facts explanation limits next revisit", ""),
    "review": ("plan opinion reason", ""),
    "decide": ("plan action reason", ""),
    "withdraw": ("plan reason", ""),
}
OBJECTS = {"file", "run", "threshold", "timeout", "script", "sources", "plans", "tags"}
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class Invalid(ValueError):
    """Ошибка входа, которую пользователь может исправить."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def strict_json(text):
    def object_fields(items):
        obj = dict(items)
        require(len(obj) == len(items), "Два одинаковых ключа JSON")
        return obj

    def invalid_number(value):
        raise Invalid(f"Недопустимое число {value}")

    return json.loads(text, object_pairs_hook=object_fields, parse_constant=invalid_number)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def clean(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def words(s):
    return re.findall(r"[^\W_]+", clean(s).replace("ё", "е"))


def string(s, field):
    require(isinstance(s, str) and s.strip() and len(s) <= 16000 and
            all(c >= " " or c in "\t\r\n" for c in s), f"{field} — нужен непустой текст до 16 000 знаков")
    s.encode("utf-8")


def identifier(s):
    require(isinstance(s, str) and IDENTIFIER.fullmatch(s),
            f"Недопустимый ID {s!r}. Используйте a-z, цифры, -_. до 64 символов, начните с буквы или цифры.")


def check_number(n, field):
    require(type(n) in (int, float) and abs(n) <= 1e100 and math.isfinite(n),
            f"{field} — нужно конечное число до 1e100 по модулю")


def fields(obj, mandatory, optional=""):
    require(isinstance(obj, dict), "Ожидается объект JSON")
    missing = set(mandatory.split()) - obj.keys()
    extra = obj.keys() - set((mandatory + " " + optional).split())
    require(not missing, f"Не хватает полей {', '.join(sorted(missing))}")
    require(not extra, f"Неизвестные поля {', '.join(sorted(extra))}")


def attachment(name, data):
    require(0 < len(data) <= MAX_FILE, "Размер вложения от 1 байта до 1 МиБ")
    return {"name": name, "sha256": digest(data), "data": base64.b64encode(data).decode("ascii")}


def file_bytes(obj):
    fields(obj, "name sha256 data")
    string(obj["name"], "name")
    require(isinstance(obj["data"], str) and len(obj["data"]) <= 1400000, "Недопустимое вложение")
    raw = base64.b64decode(obj["data"], validate=True)
    require(attachment(obj["name"], raw) == obj, "Вложение повреждено")
    return raw


def shape(r):
    require(isinstance(r, dict) and isinstance(r.get("kind"), str), "Нужен объект с полем kind")
    kind = r["kind"]
    require(kind in SCHEMA, f"Неизвестное действие {kind}")
    mandatory, optional = SCHEMA[kind]
    fields(r, "kind " + mandatory, optional)
    for key, value in r.items():
        if key in OBJECTS or (kind == "observe" and key in ("baseline", "candidate")):
            continue
        string(value, key)
        if key in ("id", "plan", "idea", "retest_of", "replicate_of", "supersedes"):
            identifier(value)
    if "file" in r:
        file_bytes(r["file"])
    for key in ("tags", "sources", "plans"):
        if key in r:
            items = r[key]
            require(isinstance(items, list) and 1 <= len(items) <= 100, f"{key} — нужен список")
            for item in items:
                string(item, key)
            require(len(set(items)) == len(items), f"Повтор элемента {key}")
    return kind


def validate_observation(plan, obs):
    status = obs["status"]
    require(status in OBS, f"status должен быть одним из {', '.join(OBS)}")
    measures = {"baseline", "candidate", "judgment"} & obs.keys()
    if status != "ok":
        require(not measures, "При неполном сравнении сохраните частичные числа только в evidence")
        return
    require({"baseline", "candidate"} <= measures, "Нужны результаты и базы, и кандидата")
    if plan["direction"] == "qualitative":
        for key in ("baseline", "candidate"):
            string(obs[key], key)
        require(obs.get("judgment") in VERDICT, "Для качественного сравнения нужен judgment")
    else:
        require("judgment" not in measures, "Численный итог рассчитывается по плану")
        for key in measures:
            check_number(obs[key], key)


def score(plan, obs):
    """Знак разности всегда направлен в сторону улучшения."""
    if obs["status"] != "ok":
        return {"verdict": "uncertain"}
    if plan["direction"] == "qualitative":
        return {"verdict": obs["judgment"]}
    with localcontext() as ctx:
        ctx.prec = 450
        delta = Decimal(str(obs["candidate"])) - Decimal(str(obs["baseline"]))
        if plan["direction"] == "min":
            delta = -delta
        verdict = ("positive" if delta >= Decimal(str(plan["threshold"])) else
                   "negative" if delta <= 0 else "uncertain")
        return {"gain": str(delta), "verdict": verdict}


def signatures(plan):
    # Не включаем название идеи, автора, порог и split. Одно переименование не создаёт опыт.
    return tuple(clean(plan[k]) for k in ("baseline", "candidate", "dataset", "conditions", "procedure"))


def check_plan(r, project):
    require(r["idea"] in project["ideas"], f"Неизвестная идея {r['idea']}")
    require(r["direction"] in ("max", "min", "qualitative"), "direction — max, min или qualitative")
    require(r["split"] in ("pilot", "validation"), "split — pilot или validation")
    if r["direction"] == "qualitative":
        require("threshold" not in r and "runner_sha256" not in r,
                "Качественное сравнение требует рубрики в metric и ручного наблюдения")
    else:
        check_number(r.get("threshold"), "threshold")
        require(r["threshold"] > 0, "threshold — минимальный положительный выигрыш")
    if "runner_sha256" in r:
        require(DIGEST.fullmatch(r["runner_sha256"]), "runner_sha256 — SHA-256 в нижнем регистре")
    key = signatures(r)
    require(key[0] != key[1], "Одинаковые база и кандидат")
    plans = project["plans"]
    exact = [k for k, v in plans.items() if signatures(v["plan"]) == key]
    similar = [k for k, v in plans.items() if v["plan"]["idea"] == r["idea"]
               or signatures(v["plan"])[:2] == key[:2]]
    repeat = r.get("retest_of") or r.get("replicate_of")
    require(not ("retest_of" in r and "replicate_of" in r), "Выберите только один вид повтора")
    require(bool(repeat) == ("reason" in r), "Укажите родителя и причину повтора reason вместе")
    # Отменённый до начала опыт можно заново поставить с явным объяснением.
    if exact and "replicate_of" not in r and not (
        r.get("retest_of") in exact and all(plans[k]["state"] == "cancelled" for k in exact)
    ):
        raise Invalid(f"Дубль {', '.join(exact)}. Изучите show. Для повтора нужны изменённые условия и retest_of.")
    if repeat:
        require(repeat in plans, f"Неизвестный исходный опыт {repeat}")
        old = plans[repeat]
        require(old["state"] in ("concluded", "withdrawn", "cancelled"),
                "Сначала завершите или отмените исходный опыт")
        if "replicate_of" in r:
            require("conclusion" in old and old["state"] == "concluded", "Для репликации нужен действующий вывод")
            required = {k: v for k, v in old["plan"].items()
                        if k not in ("id", "retest_of", "replicate_of", "reason")}
            require(all(r.get(k) == v for k, v in required.items()) and
                    r.get("runner_sha256") == required.get("runner_sha256"),
                    "Репликация требует тех же полей плана")
            require(not any(plans[k]["state"] in ("planned", "claimed", "running", "observed") for k in exact),
                    "Уже есть открытая репликация")
        else:
            require(repeat in similar, "Повтор должен продолжать ту же идею или пару решений")
    elif similar:
        raise Invalid(f"Такую идею или пару проверяли в {', '.join(similar)}. Укажите retest_of и reason.")


def source_record(projects, project, ref):
    parts = ref.split("/")
    require(len(parts) <= 2, f"Неверная ссылка {ref}")
    p, key = parts if len(parts) == 2 else (project, ref)
    identifier(p)
    identifier(key)
    found = projects.get(p, {}).get("sources", {}).get(key)
    require(found, f"Источник не найден {ref}")
    return found


def lesson_state(p, item):
    for other in p["lessons"].values():
        if other.get("supersedes") == item["id"]:
            return "Заменено · " + other["id"]
    seq = p["origins"][item["id"]]["seq"]
    ideas = {p["plans"][key]["plan"]["idea"] for key in item["plans"]}
    if any(t["plan"]["idea"] in ideas and t["updated"] > seq and t["state"] in ("concluded", "withdrawn")
           for t in p["plans"].values()):
        return "Требует сверки"
    return "Сводка"


def get_trial(project, name):
    require(name in project["plans"], f"Неизвестный план {name}")
    return project["plans"][name]


def check_run(r, start):
    run = r["run"]
    fields(run, "sha256 returncode stdout stderr timeout")
    require(run["sha256"] == start["sha256"], "Изменился исполнительный файл")
    require(type(run["returncode"]) is int or run["returncode"] is None, "Неверный код выхода")
    require(type(run["timeout"]) is bool, "Неверный признак тайм-аута")
    for key in ("stdout", "stderr"):
        require(isinstance(run[key], str) and len(run[key]) <= 64000, "Слишком большой журнал запуска")
    if r["status"] == "ok":
        require(run["returncode"] == 0 and not run["timeout"], "Неуспешный запуск не даёт оценки")
        payload = strict_json(run["stdout"])
        fields(payload, "baseline candidate evidence")
        require(canonical(payload) == canonical({k: r[k] for k in payload}),
                "Числа или основания расходятся с журналом запуска")


def refresh_conflicts(project, plan):
    family = [t for t in project["plans"].values() if signatures(t["plan"]) == signatures(plan)]
    for trial in family:
        trial["conflicts"] = [
            other["plan"]["id"] for other in family
            if trial["state"] == other["state"] == "concluded"
            and trial["verdict"] != other["verdict"]
        ]


def disputed(trial):
    return bool(trial.get("conflicts")) or any(v["opinion"] != "support" for v in trial["reviews"])


def effective(trial):
    if trial["state"] != "concluded":
        return None
    if disputed(trial) and trial.get("decision", {}).get("action") != "defer":
        return "disputed"
    return trial.get("decision", {}).get("action")


def step(t, project, r, actor, seq):
    kind, state = r["kind"], t["state"]
    owner, plan = t["owner"], t["plan"]
    require(state not in ("withdrawn", "cancelled"), "Опыт уже отозван или отменён")
    if kind in ("claim", "takeover"):
        if kind == "claim":
            require(state == "planned", f"План занят или закрыт ({STATUS[state]}), исполнитель {owner}")
        else:
            require(state in ("claimed", "running", "observed") and actor != owner,
                    "Перехват возможен только у другого исполнителя незавершённого опыта")
        if "replicate_of" in plan:
            old = project["plans"][plan["replicate_of"]]
            require(actor not in (old["owner"], old.get("observer")), "Репликацию проводит другой исполнитель")
        t["owner"] = actor
        t["lease"] = seq
        if state != "observed":
            if state == "running":
                t["interrupted"] = t.pop("start")
            t["state"] = "claimed"
    elif kind in ("release", "cancel"):
        require((kind == "cancel" and state == "planned") or
                (state == "claimed" and actor == owner), "Можно закрыть только свободный или свой взятый план")
        t["state"] = "planned" if kind == "release" else "cancelled"
        t["owner"] = None
    elif kind == "note":
        require(state in ("claimed", "running", "observed") and actor == owner,
                "Записывать ход работы может текущий исполнитель")
        t["note"] = r
    elif kind == "start":
        require(state == "claimed" and owner == actor, "Сначала возьмите план командой claim")
        require(plan.get("runner_sha256") == r["sha256"], "Скрипт не совпадает с закреплённой версией")
        require(type(r["timeout"]) is int and 1 <= r["timeout"] <= 86400, "Тайм-аут от 1 до 86400 секунд")
        require(digest(file_bytes(r["script"])) == r["sha256"], "Неверная версия скрипта")
        t.update(state="running", start=r, lease=seq)
    elif kind == "observe":
        require(state in ("claimed", "running") and actor == owner, "Требуется свой план в работе")
        validate_observation(plan, r)
        if "run" in r:
            require(state == "running", "Нет соответствующего запуска")
            check_run(r, t["start"])
        elif "runner_sha256" in plan:
            require(r["status"] != "ok", "Для этого плана нужен проверяемый запуск run")
        t.update(state="observed", observation=r, observer=actor, **score(plan, r))
    elif kind == "conclude":
        require(state == "observed" and actor == owner, "Нужно наблюдение и его текущий исполнитель")
        t.update(state="concluded", conclusion=r)
    elif kind == "review":
        require(state == "concluded" and actor not in (owner, t["observer"]),
                "Заключение проверяет другой исполнитель")
        require(r["opinion"] in REVIEWS, "opinion — support, challenge или unsure")
        require(all(v["actor"] != actor for v in t["reviews"]), "Повторный отзыв того же исполнителя")
        t["reviews"].append({**r, "actor": actor})
    elif kind == "decide":
        require(actor == project["owner"], f"Решение записывает владелец проекта {project['owner']}")
        require(state == "concluded", "Нет действующего заключения")
        require(r["action"] in ACTIONS, "action — adopt, reject или defer")
        if r["action"] == "adopt":
            require(t["verdict"] == "positive" and plan["split"] == "validation",
                    "Для принятия нужна успешная проверка на validation")
            require(t["reviews"] and not disputed(t), "Нужен независимый положительный отзыв без возражений")
        t["decision"] = {**r, "actor": actor}
    elif kind == "withdraw":
        require(actor in (owner, project["owner"]), "Отозвать вывод может его автор или владелец проекта")
        require(state in ("concluded", "observed"), "Отзыв возможен после измерения")
        t["state"] = "withdrawn"
    else:
        raise Invalid(f"Не поддерживается {kind}")
    if kind in ("takeover", "release", "cancel", "withdraw"):
        t["change"] = {**r, "actor": actor}
    t["updated"] = seq
    if kind in ("conclude", "withdraw"):
        refresh_conflicts(project, plan)


def apply(projects, project, actor, r, seq):
    """Добавляет одну проверенную запись к проекции в памяти."""
    identifier(project)
    string(actor, "actor")
    require(len(actor) <= 80 and actor == clean(actor) and not any(c.isspace() for c in actor),
            "Имя исполнителя должно быть коротким, в нижнем регистре, без пробелов")
    kind = shape(r)
    if kind == "project":
        require(project not in projects, f"Проект {project} уже есть")
        projects[project] = {"goal": r["goal"], "owner": actor, "sources": {}, "ideas": {}, "plans": {}, "lessons": {}, "origins": {}}
        return
    require(project in projects, f"Нет проекта {project}. Начните с команды new")
    p = projects[project]
    if kind in ("source", "idea", "plan", "lesson"):
        key = r["id"]
        require(key not in p["origins"], f"ID {key} уже занят в {project}")
        if kind == "source":
            p["sources"][key] = r
        elif kind == "lesson":
            for ref in r["plans"]:
                require(get_trial(p, ref)["state"] == "concluded", "Сводка требует действующих завершённых опытов")
            if "supersedes" in r:
                require(r["supersedes"] in p["lessons"], "Предыдущая сводка не найдена")
                require(not any(item.get("supersedes") == r["supersedes"] for item in p["lessons"].values()),
                        "Сводка уже обновлена. Выпустите новую редакцию от последней версии")
            p["lessons"][key] = r
        elif kind == "idea":
            for ref in r["sources"]:
                source_record(projects, project, ref)
            p["ideas"][key] = r
        else:
            check_plan(r, p)
            p["plans"][key] = {"plan": r, "owner": None, "state": "planned", "updated": seq, "reviews": []}
        p["origins"][key] = {"kind": kind, "actor": actor, "seq": seq}
    else:
        step(get_trial(p, r["plan"]), p, r, actor, seq)
