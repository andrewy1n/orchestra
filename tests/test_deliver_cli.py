from __future__ import annotations

import json
from pathlib import Path

import pytest
from deliver_support import PHASE, make_world

from orchestra import cli
from orchestra.score.planning.artifacts import ArtifactError
from orchestra.stage import deliver
from orchestra.stage.deliver.routing import RunnerFlags


def test_a_pinned_artifact_that_changed_mid_run_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = make_world(tmp_path)
    monkeypatch.chdir(repo)

    def stop(*args: object, **kwargs: object) -> deliver.Delivered:
        raise ArtifactError("blueprint contract_sha256 mismatch")

    monkeypatch.setattr(deliver, "deliver", stop)

    assert cli.main(["deliver", "run", PHASE]) == 2
    assert f"{PHASE}: blueprint contract_sha256 mismatch" in capsys.readouterr().err


@pytest.mark.parametrize(("draft", "code"), [(False, 0), (True, 1), (None, 2)])
def test_respond_cli_flags_and_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    draft: bool | None,
    code: int,
) -> None:
    _, repo = make_world(tmp_path)
    monkeypatch.chdir(repo)
    runner_args = ["--runner", "forced"] if draft else ["--prefer", "first", "--exclude", "last"]

    def respond(*args: object, **kwargs: object) -> deliver.Delivered:
        assert args[2] == PHASE
        assert kwargs["only"] == [4, 5]
        assert kwargs["skip"] == [5]
        assert kwargs["flags"] == (
            RunnerFlags((), (), "forced") if draft else RunnerFlags(("first",), ("last",), None)
        )
        if draft is None:
            raise RuntimeError("pull request is closed")
        return deliver.Delivered("https://example.test/pull/1", draft)

    monkeypatch.setattr(deliver, "respond_to_reviews", respond)
    assert (
        cli.main(
            ["deliver", "respond", PHASE, "--only", "4", "--only", "5", "--skip", "5", *runner_args]
        )
        == code
    )
    captured = capsys.readouterr()
    if draft is None:
        assert "pull request is closed" in captured.err
    else:
        result = json.loads(captured.out)
        assert result["op"] == "deliver-respond"
        assert result["result"] == ("draft" if draft else "ready")
