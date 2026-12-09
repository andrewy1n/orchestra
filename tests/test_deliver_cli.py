from __future__ import annotations

from pathlib import Path

import pytest
from deliver_support import PHASE, make_world

from orchestra import cli
from orchestra.score.planning.artifacts import ArtifactError
from orchestra.stage import deliver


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
