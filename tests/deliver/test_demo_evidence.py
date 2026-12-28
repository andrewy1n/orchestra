import json
import sys
from pathlib import Path

import pytest

from orchestra.conductor.landing.demo_media import read_demo_media
from orchestra.conductor.verification.review.demo_evidence import (
    DemoEvidenceError,
    capture_demo_evidence,
    record_reviewed_demo,
    reviewed_demo,
    verify_demo_seal,
)
from orchestra.conductor.verification.review.demo_probe import (
    capture_cli,
    capture_diff,
    capture_http,
    run_probe,
)
from orchestra.score.planning.blueprint import DemoSpec
from orchestra.tools import Git

_SPEC = DemoSpec("probe.py", (("sample", "Observed response"),))
_PROBE = """\
import os
from pathlib import Path

from demo_probe import capture_http, run_probe
from product import BODY

def sample(revision):
    assert all(name not in os.environ for name in (
        "ORCHESTRA_STORE", "ORCHESTRA_JOB", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"
    ))
    assert not list(Path(os.environ["CANON_STORE"]).iterdir())
    with Path(os.environ["DEMO_TEST_RUNS"]).open("a") as runs:
        runs.write(revision + "\\n")
    return dict(title="Sample", short="Example", trigger="GET /", summary=BODY,
                files=["product.py"], **capture_http("GET", "/", 200, BODY))

run_probe({"sample": sample})
"""


def test_demo_probe_helpers_capture_http_cli_and_diff(tmp_path: Path) -> None:
    assert capture_http("GET", "/items", 202, "queued") == {
        "kind": "http",
        "output": "GET /items\nHTTP 202\n\nqueued",
    }
    cli = capture_cli(
        [
            sys.executable,
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)",
        ],
        tmp_path,
    )
    assert cli == {"kind": "text", "output": "Exit code: 3\nstdout:\nout\n\nstderr:\nerr\n"}
    diff = capture_diff("old\n", "new\n")
    assert diff == {
        "kind": "diff",
        "output": "--- before\n+++ after\n@@ -1 +1 @@\n-old\n+new\n",
    }


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--revision", "base"], "--out"),
        (["--revision", "other", "--out", "unused"], "invalid choice"),
        (["--revision", "head", "--out", "unused"], "missing title"),
    ],
)
def test_demo_probe_cli_rejects_missing_args(
    arguments: list[str],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["probe.py", *arguments])
    with pytest.raises(SystemExit) as raised:
        run_probe({"sample": lambda revision: {}})
    assert raised.value.code != 0
    assert message in capsys.readouterr().err


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str, Path]:
    tree = tmp_path / "repo"
    tree.mkdir()
    git = Git(tree)
    git.text("init")
    git.text("config", "user.name", "Demo Tests")
    git.text("config", "user.email", "demo@example.test")
    (tree / "product.py").write_text("BODY = 'base response'\n", encoding="utf-8")
    git.text("add", ".")
    git.text("commit", "-m", "base")
    base = git.head()
    (tree / "product.py").write_text("BODY = 'head response'\n", encoding="utf-8")
    (tree / "probe.py").write_text(_PROBE, encoding="utf-8")
    git.text("add", ".")
    git.text("commit", "-m", "head")
    for key in ("ORCHESTRA_STORE", "ORCHESTRA_JOB", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
        monkeypatch.setenv(key, str(tmp_path / "forbidden"))
    monkeypatch.setenv("DEMO_TEST_RUNS", str(tmp_path / "runs"))
    return tree, base, tmp_path / "log"


def test_capture_demo_evidence_runs_base_and_head_isolates_store_and_is_deterministic(
    repo: tuple[Path, str, Path],
) -> None:
    tree, base, logs = repo
    first = capture_demo_evidence(tree, base=base, log_dir=logs, spec=_SPEC)
    second = capture_demo_evidence(tree, base=base, log_dir=logs, spec=_SPEC)
    assert first == second == read_demo_media(logs, Git(tree).head())
    assert first.base == base
    (scenario,) = first.scenarios
    assert scenario.changed
    assert scenario.before.endswith("base response")
    assert scenario.after.endswith("head response")
    assert (logs.parent / "runs").read_text(encoding="utf-8") == "base\nhead\nhead\n"
    assert len(list(logs.glob(f"demo-base/{base}/*/base.json"))) == 1
    assert Git(tree).text("worktree", "list", "--porcelain").count("worktree ") == 1


def test_capture_demo_evidence_and_seal_reject_invalid_probes_and_drift(
    repo: tuple[Path, str, Path],
) -> None:
    tree, base, logs = repo
    manifest = capture_demo_evidence(tree, base=base, log_dir=logs, spec=_SPEC)
    with pytest.raises(DemoEvidenceError, match="digest"):
        verify_demo_seal(logs, manifest.revision)
    record_reviewed_demo(logs, manifest.revision, manifest.digest)
    record_reviewed_demo(logs, base, "other revision")
    assert reviewed_demo(logs, manifest.revision) == manifest.digest
    verify_demo_seal(logs, manifest.revision)
    path = logs / "demo" / manifest.revision / "manifest.json"
    data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    data["digest"] = "drift"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DemoEvidenceError, match="digest"):
        verify_demo_seal(logs, manifest.revision)
    with pytest.raises(DemoEvidenceError, match="inside the worktree"):
        capture_demo_evidence(
            tree, base=base, log_dir=logs, spec=DemoSpec("../probe.py", _SPEC.scenarios)
        )
    probe = tree / "probe.py"
    probe.write_text("import time; time.sleep(30)", encoding="utf-8")
    with pytest.raises(DemoEvidenceError, match="timed out"):
        capture_demo_evidence(tree, base=base, log_dir=logs, spec=_SPEC, timeout=0.2)
    for source, message in (
        ("raise SystemExit('probe failure')", "probe failure"),
        ("import sys; from pathlib import Path; Path(sys.argv[-1]).write_text('{')", "snapshot"),
        (_PROBE.replace('"sample": sample', '"other": sample'), "missing scenarios"),
        (
            _PROBE.replace(
                'run_probe({"sample": sample})',
                'run_probe({"sample": sample, "extra": sample} if BODY.startswith("head") '
                'else {"sample": sample})',
            ),
            "scenario sets differ",
        ),
        (_PROBE.replace("200, BODY", "200, 'x' * 65536"), "exceeds 65536"),
    ):
        probe.write_text(source, encoding="utf-8")
        with pytest.raises(DemoEvidenceError, match=message):
            capture_demo_evidence(tree, base=base, log_dir=logs, spec=_SPEC)
    assert path.read_text(encoding="utf-8") == json.dumps(data)
