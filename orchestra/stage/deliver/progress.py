"""One line per event on the stream, and everything in the run log."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import TextIO

from orchestra.canon.types import JsonObject
from orchestra.tools.git import Git

LOG_NAME = "run.log"
JOBS_NAME = "jobs.jsonl"


def log_directory(repo: Path, phase: str) -> Path:
    return Git(repo).common_dir() / "orchestra" / "deliver" / phase


def recent_events(directory: Path, limit: int = 10) -> list[str]:
    path = directory / LOG_NAME
    if limit <= 0 or not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-limit:]


class Progress:
    def __init__(self, directory: Path, stream: TextIO) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory: Path = directory
        self._stream: TextIO = stream
        self._lock: threading.Lock = threading.Lock()

    def _append(self, text: str) -> None:
        with (self.directory / LOG_NAME).open("a", encoding="utf-8") as log:
            log.write(text.rstrip() + "\n")

    def event(self, line: str) -> None:
        with self._lock:
            print(line, file=self._stream, flush=True)
            self._append(line)

    def detail(self, title: str, text: str) -> None:
        with self._lock:
            self._append(f"--- {title}\n{text}")

    def job(self, entry: JsonObject) -> None:
        with self._lock, (self.directory / JOBS_NAME).open("a", encoding="utf-8") as jobs:
            jobs.write(json.dumps(entry) + "\n")

    def file(self, name: str, text: str) -> Path:
        with self._lock:
            number = sum(1 for _ in self.directory.glob("[0-9]*")) + 1
            path = self.directory / f"{number:04d}-{name}"
            path.write_text(text, encoding="utf-8")
            return path
