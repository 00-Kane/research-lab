"""The same source fingerprint is used in CLI receipts and Critic snapshots."""
from pathlib import Path

from .model import digest


def fingerprint(engine=None):
    engine = engine or Path(__file__).resolve().parents[1]
    files = [engine / "project.py", engine / "lab.py", *sorted((engine / "research").glob("*.py")),
             engine / "distribution/research-lab/SKILL.md"]
    return digest(b"".join(p.name.encode() + b":" + digest(p.read_bytes()).encode() for p in files))
