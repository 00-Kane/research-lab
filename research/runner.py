"""Явный локальный запуск закреплённого скрипта. Не является песочницей."""
from pathlib import Path
from contextlib import contextmanager
from tempfile import TemporaryDirectory
import subprocess
import sys

from .journal import open_lab
from .model import (Invalid, attachment, canonical, digest, fields, file_bytes, get_trial,
                    require, strict_json, shape, validate_observation)


@contextmanager
def work_copy(script, data, plan):
    if "inputs" not in plan:
        yield script, plan
        return
    with TemporaryDirectory(prefix="research-lab-") as temp:
        root = Path(temp)
        target = root / "runner.py"
        target.write_bytes(data)
        manifest = []
        for item in plan["inputs"]:
            with (root / item["name"]).open("xb") as out:
                out.write(file_bytes(item))
            manifest.append({"name": item["name"], "sha256": item["sha256"]})
        yield target, {**plan, "inputs": manifest}


def run_local(path, project, actor, key, script, timeout, *, guard=None, after_commit=None):
    script = Path(script).resolve()
    require(script.is_file() and script.suffix == ".py", "Нужен локальный скрипт Python (.py)")
    data = script.read_bytes()
    sha = digest(data)
    with open_lab(path, write=True, guard=guard, after_commit=after_commit) as lab:
        project = lab.choose(project)
        plan = get_trial(lab.projects[project], key)["plan"]
        lease = lab.add(project, actor, {
            "kind": "start", "plan": key, "sha256": sha, "timeout": timeout,
            "script": attachment(script.name, data),
        })

    # Никаких команд из БД, shell, установок пакетов или блокировки БД на время вычислений.
    run = {"sha256": sha, "stdout": "", "stderr": "", "returncode": None, "timeout": False}
    record = {"kind": "observe", "plan": key, "status": "failed", "run": run}
    try:
        with work_copy(script, data, plan) as (target, request):
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", str(target)],
                cwd=target.parent, timeout=timeout, capture_output=True, check=False,
                input=canonical(request).encode("utf-8"),
            )
            require(digest(target.read_bytes()) == sha, "Скрипт изменился во время запуска")
        run.update(returncode=result.returncode, stdout=result.stdout[:64000].decode("utf-8", "replace"),
                   stderr=result.stderr[:64000].decode("utf-8", "replace"))
        require(result.returncode == 0, f"Скрипт завершён с кодом {result.returncode}")
        require(len(result.stdout) <= 64000, "Слишком длинный stdout")
        payload = strict_json(result.stdout.decode("utf-8"))
        fields(payload, "baseline candidate evidence")
        obs = {**record, **payload, "status": "ok"}
        shape(obs)
        validate_observation(plan, obs)
        record = obs
    except subprocess.TimeoutExpired as e:
        run.update(timeout=True, stdout=(e.stdout or b"")[:64000].decode("utf-8", "replace"),
                   stderr=(e.stderr or b"")[:64000].decode("utf-8", "replace"))
        record["evidence"] = f"Превышено время {timeout} с"
    except (OSError, ValueError, RecursionError) as e:
        record["evidence"] = f"Сбой проверки. {' '.join(str(e).split())[:1000]}"
    with open_lab(path, write=True, guard=guard, after_commit=after_commit) as lab:
        trial = get_trial(lab.projects[project], key)
        if trial["state"] != "running" or trial["lease"] != lease:
            raise Invalid("Во время запуска изменился исполнитель или статус. Устаревший результат не записан")
        lab.add(project, actor, record)
    return trial
