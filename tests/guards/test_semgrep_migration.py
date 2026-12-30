from __future__ import annotations

import json
from pathlib import Path

from orchestra.config.project_config import load_project_config

ROOT = Path(__file__).resolve().parents[2]
CHECK = "semgrep-assertion-baseline"


def test_the_old_baseline_script_is_gone() -> None:
    assert not (ROOT / "scripts" / "check_semgrep_baseline.py").exists()
    assert not (ROOT / ".semgrep" / "assertions-baseline.json").exists()


def test_the_assertion_baseline_is_a_sarif_check() -> None:
    check = load_project_config(ROOT).checks[CHECK]
    assert check.sarif
    assert check.command is not None
    assert "--config .semgrep/assertions --sarif-output={sarif} tests" in check.command
    assert "semgrep@1.186.0" in check.command


def test_the_committed_baseline_holds_distinct_findings() -> None:
    stored = json.loads((ROOT / ".tuner" / "baselines" / f"{CHECK}.json").read_text())
    assert stored["check"] == CHECK
    assert len(stored["fingerprints"]) == 13
    assert all(entry["path"].startswith("tests/") for entry in stored["fingerprints"].values())
