from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSERTIONS_CONFIG = REPO_ROOT / ".semgrep" / "assertions"
SEMGREP_VERSION = "1.186.0"


def rule_ids(snippet: str, tmp_path: Path) -> set[str]:
    uvx = shutil.which("uvx")
    if uvx is None:
        raise RuntimeError("uvx is required to run semgrep rule tests")
    target = tmp_path / "test_seeded.py"
    target.write_text(snippet, encoding="utf-8")
    result = subprocess.run(
        [
            uvx,
            f"semgrep@{SEMGREP_VERSION}",
            "scan",
            "--metrics=off",
            "--disable-version-check",
            "--strict",
            "--json",
            "--config",
            str(ASSERTIONS_CONFIG),
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"semgrep exited {result.returncode}: {result.stderr}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"semgrep output is not JSON: {result.stderr}") from error
    return {str(item["check_id"]) for item in payload["results"]}


def fires(rule: str, snippet: str, tmp_path: Path) -> bool:
    return any(found == rule or found.endswith(f".{rule}") for found in rule_ids(snippet, tmp_path))
