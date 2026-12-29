"""Connect one Research Lab checkout to local AI clients. No network or packages."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "distribution/research-lab"
CLIENTS = {
    "codex": (".codex/AGENTS.md", ".agents/skills/research-lab"),
    "claude": (".claude/CLAUDE.md", ".claude/skills/research-lab"),
    "dsh": (".dsh/AGENTS.md", ".agents/skills/research-lab"),
}
BEGIN = "<!-- research-lab:begin -->"
END = "<!-- research-lab:end -->"


def rule():
    return navigation_rule().replace(
        "Start with guide and show ID --short.",
        "Start each session with project.py ROOT guide before reading cards.\n"
        "Use --read-only guide for read-only tasks. Stop writes on version conflicts.")


def navigation_rule():
    """Exact managed block before mandatory entry checks."""
    return f"""{BEGIN}
## Research Lab
Use the research-lab skill before difficult design choices, when progress stalls,
and for experiments, comparisons and significant engineering findings. Read the skill at
{SKILL.as_posix()}/SKILL.md
Use this installation's engine: {ROOT.as_posix()}/project.py
Keep data in .research/ in the actual project repository. On first use, import
recent verified findings with sources. Start with guide and show ID --short.
Before difficult engineering work, when permitted, research existing solutions and
failure reports via omnisearch in relevant languages. Use approved search if unavailable.
Save verified links and reusable lessons. Compare methods, data and conditions before
repeating. Record successes, failures, limits and next steps.
Skip casual discussion and routine tests without new findings. Never write on
read-only requests. Follow project privacy rules and respond in the user's language.
{END}"""


def previous_rule():
    """Exact managed block shipped before navigation support."""
    return f"""{BEGIN}
## Research Lab
Use the research-lab skill by default for agreed experiment plans, hypothesis tests,
comparisons and significant engineering findings. Read the skill at
{SKILL.as_posix()}/SKILL.md
Use this installation's engine: {ROOT.as_posix()}/project.py
Keep data in .research/ in the actual project repository. On first use, import
recent verified findings with sources. Check earlier attempts by method, data
and conditions before repeating. Record successes, failures, limits and next steps.
Skip casual discussion and routine tests without new findings. Never write on
read-only requests. Follow project privacy rules and respond in the user's language.
{END}"""


def linked(path):
    return path.is_symlink() or (path.exists() and bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # Keep user paths out of the PowerShell program.
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
                        "-Path $env:RL_LINK -Target $env:RL_SOURCE | Out-Null"],
                       env={**os.environ, "RL_LINK": str(path), "RL_SOURCE": str(SKILL)}, check=True)
    else:
        path.symlink_to(SKILL, target_is_directory=True)


def disconnect(path):
    if not linked(path) or path.resolve() != SKILL:
        raise ValueError(f"Link changed, leaving it alone: {path}")
    if path.is_symlink():
        path.unlink()
    else:
        path.rmdir()  # Windows junction only, never recurse.


def replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(data)
        if path.is_file():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def edit(path, remove):
    if linked(path) or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError(f"Refusing to replace a shared or special file: {path}")
    old = path.read_bytes() if path.exists() else None
    text = (old or b"").decode("utf8")
    nl = "\r\n" if "\r\n" in text else "\n"
    block = rule().replace("\n", nl)
    if BEGIN in text or END in text:
        known = (block, navigation_rule().replace("\n", nl), previous_rule().replace("\n", nl))
        installed = next((version for version in known if version in text), None)
        if text.count(BEGIN) != 1 or text.count(END) != 1 or installed is None:
            raise ValueError(f"Edited block or another installation in {path}. Review it manually.")
        if not remove:
            return old, text.replace(installed, block).encode("utf8")
        left, right = text.split(installed)
        return old, (left.removesuffix(nl * 2) + right.removeprefix(nl)).encode("utf8")
    if remove:
        return old, old
    if "research-lab" in text.lower() or "## Research Lab" in text:
        raise ValueError(f"Manual Research Lab instructions found in {path}. Kept unchanged.")
    return old, (text + (nl * 2 if text else "") + block + nl).encode("utf8")


def configure(home, clients, *, remove=False, dry=False):
    if not remove:
        if not (SKILL / "SKILL.md").is_file() or not (ROOT / "project.py").is_file():
            raise ValueError("Run this from a complete Research Lab checkout.")
        if not shutil.which("git"):
            raise ValueError("Install Git first.")
    edits, links = {}, set()
    for client in clients:
        config, location = CLIENTS[client]
        path, link = home / config, home / location
        before, after = edit(path, remove)
        if before != after:
            edits[path] = (before, after)
        present = linked(link) or link.exists()
        ours = linked(link) and link.resolve() == SKILL
        if remove:
            if ours and before != after:
                links.add(link)
        elif present and not ours:
            raise ValueError(f"Existing skill left unchanged: {link}. Check its source before installing.")
        elif not present:
            links.add(link)
    # Codex and DSH share discovery. Never disconnect a remaining client.
    if remove:
        for config, location in CLIENTS.values():
            path = home / config
            if home / location in links and path not in edits and path.is_file():
                if "research-lab" in path.read_text("utf8").lower():
                    links.discard(home / location)
    for path in sorted(links):
        print("Unlink" if remove else "Link", path)
    for path in edits:
        print("Remove rule" if remove else "Install or update rule", path)
    if not links and not edits:
        print("No changes.")
        return
    if dry:
        print("Preview only. No files changed.")
        return
    if any(old for old, _ in edits.values()):
        backups = home / ".research-lab/install-backups"
        backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=backups))
        for path, (old, _) in edits.items():
            if old:
                (folder / (path.parent.name + "-" + path.name)).write_bytes(old)
        print("Backups:", folder)
    changed, attached = [], []
    try:
        for path in sorted(links):
            (disconnect if remove else connect)(path)
            attached.append(path)
        for path, (old, new) in edits.items():
            if linked(path) or (path.read_bytes() if path.exists() else None) != old:
                raise ValueError(f"File changed during installation: {path}")
            replace(path, new)
            changed.append(path)
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt):
        for path in reversed(changed):
            old = edits[path][0]
            if old is None:
                path.unlink()
            else:
                replace(path, old)
        for path in reversed(attached):
            (connect if remove else disconnect)(path)
        raise
    print("Done. Start a new session in the selected clients.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", choices=list(CLIENTS), nargs="+", default=list(CLIENTS))
    parser.add_argument("--dry-run", action="store_true", help="preview without writing")
    parser.add_argument("--uninstall", action="store_true", help="remove matching rules and links")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required.")
    try:
        configure(Path.home(), args.clients, remove=args.uninstall, dry=args.dry_run)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Stopped: {error}\n")


if __name__ == "__main__":
    main()
