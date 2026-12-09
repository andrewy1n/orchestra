from __future__ import annotations

import json
import os
import signal
from pathlib import Path

from orchestra.conductor.verification.levels import worker
from orchestra.tools import Git

CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.lint]
kind = "static"
command = 'true'
scope = ["**/*.py"]
gate = "block"

[levels.lvl]
trigger = "phase-verify"
budget = 60
checks = ["lint"]
"""


def _commit(root: Path, message: str) -> None:
    git = Git(root)
    git.text("add", "-A")
    git.text("commit", "-q", "-m", message)


def _prepare(root: Path) -> None:
    git = Git(root)
    git.text("init", "-q", "-b", "main")
    git.text("config", "user.email", "t@example.com")
    git.text("config", "user.name", "t")
    (root / "seed.txt").write_text("seed", encoding="utf-8")
    _commit(root, "seed")
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    git.text("checkout", "-q", "-b", "feature")
    (root / "a.py").write_text("x", encoding="utf-8")
    _commit(root, "change")


def test_worker_treats_a_request_without_a_store_key_as_no_store(tmp_path: Path) -> None:
    _prepare(tmp_path)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    request = {
        "run_id": "r1",
        "root": str(tmp_path),
        "trigger": "phase-verify",
        "revision": "rev1",
        "base": "main",
        "kind": "deliver",
        "domain": "general",
    }
    (run_dir / "request.json").write_text(json.dumps(request), encoding="utf-8")
    read_end, write_end = os.pipe()
    handler = signal.getsignal(signal.SIGTERM)
    try:
        worker.run(run_dir, write_end)
    finally:
        signal.signal(signal.SIGTERM, handler)
        os.close(read_end)

    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    log = run_dir / "worker.log"
    assert result["reason"] == "completed", log.read_text() if log.exists() else ""
    assert [item["status"] for item in result["results"]] == ["pass"]
