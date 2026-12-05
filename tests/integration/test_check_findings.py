from __future__ import annotations

import contextlib
import json
import os
import pty
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import make_project
from quarantine_support import signed, temporary_key, trust

from orchestra.canon.project import open_store
from orchestra.tools import Git

CHECK = "lint"
APPROVER = "ada"
REASON = "upstream outage"
TIMEOUT_SECONDS = 60
QUARANTINE_TYPE = "tuner:quarantine"
ORCHESTRA = (sys.executable, "-c", "from orchestra.cli import main; raise SystemExit(main())")


def _report(*lines: int) -> str:
    results = [
        {
            "ruleId": "no-print",
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": "a.py"},
                        "region": {"startLine": line, "snippet": {"text": f"print({index})"}},
                    }
                }
            ],
        }
        for index, line in enumerate(lines)
    ]
    return json.dumps({"version": "2.1.0", "runs": [{"results": results}]})


def _commit(root: Path) -> None:
    git = Git(root)
    git.text("add", "-A")
    git.text("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "step")


def _seed(root: Path, report: Path) -> None:
    make_project(root)
    command = f"cp {shlex.quote(str(report))} {{sarif}}; exit 1"
    with (root / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write(
            f'\n[checks.{CHECK}]\nkind = "static"\ncommand = """{command}"""\nsarif = true\nok_exit_codes = [0, 1]\n'
            f'\n[levels.landing]\ntrigger = "land"\nbudget = 60\nchecks = ["{CHECK}"]\n'
        )
    (root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    _commit(root)


def _cli(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*ORCHESTRA, *argv],
        cwd=root,
        input="",
        capture_output=True,
        text=True,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )


def _run(root: Path) -> tuple[int, str, str, int]:
    done = _cli(
        root, "levels", "run", "--cwd", str(root), "--store", str(root), "--trigger", "land"
    )
    (result,) = json.loads(done.stdout)["results"]
    return done.returncode, result["status"], result["gate"], result["new_findings"]


def _accept_findings(root: Path) -> None:
    _cli(root, "levels", "run", "--cwd", str(root), "--check", CHECK)
    done = _cli(root, "levels", "baseline", CHECK, "--cwd", str(root))
    assert done.returncode == 0, done.stderr
    _commit(root)


def _quarantine(root: Path, key: Path) -> None:
    argv = [
        *ORCHESTRA,
        "levels",
        "quarantine",
        "--cwd",
        str(root),
        "--store",
        str(root),
        "--check",
        CHECK,
        "--reason",
        REASON,
        "--approver",
        APPROVER,
        "--expires",
        "2999-01-01",
        "--key",
        str(key),
    ]
    leader, follower = pty.openpty()
    try:
        process = subprocess.Popen(argv, cwd=root, stdin=follower, stdout=follower, stderr=follower)
        os.close(follower)
        os.write(leader, f"{CHECK}\n".encode())
        with contextlib.suppress(OSError):
            while os.read(leader, 4096):
                pass
        assert process.wait(TIMEOUT_SECONDS) == 0
    finally:
        os.close(leader)


def _expire(root: Path, key: Path) -> None:
    store = open_store(root)
    (held,) = store.list(QUARANTINE_TYPE)
    store.supersede(held["id"], payload=signed({**held["payload"], "expires": "2000-01-01"}, key))


def test_findings_ratchet_and_quarantine_through_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    key = temporary_key(tmp_path / "keys")
    root = tmp_path / "repo"
    report = tmp_path / "report.sarif"
    report.write_text(_report(1), encoding="utf-8")
    _seed(root, report)
    trust(root, key)

    assert _run(root) == (1, "fail", "block", 1)
    _accept_findings(root)
    assert _run(root) == (0, "pass", "block", 0)

    report.write_text(_report(40), encoding="utf-8")
    assert _run(root) == (0, "pass", "block", 0)

    report.write_text(_report(40, 41), encoding="utf-8")
    assert _run(root) == (1, "fail", "block", 1)

    _quarantine(root, key)
    assert _run(root) == (0, "fail", "advise", 1)

    _expire(root, key)
    assert _run(root) == (1, "fail", "block", 1)

    _accept_findings(root)
    assert _run(root) == (0, "pass", "block", 0)
