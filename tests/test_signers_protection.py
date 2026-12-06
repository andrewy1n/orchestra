from __future__ import annotations

from pathlib import Path

import pytest
from test_baseline_protection import (
    LIST_REL,
    build_repo,
    denial_reason,
    matcher,
    undeclared_orchestra,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SIGNERS = ".tuner/allowed_signers"


def test_signer_file_matches_the_protected_list() -> None:
    path_match = matcher()
    patterns = path_match.load_patterns((REPO_ROOT / LIST_REL).read_text())
    assert path_match.is_protected(SIGNERS, patterns)


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_signer_file_edit_is_refused_without_declaration(tmp_path: Path, tool: str) -> None:
    root = build_repo(tmp_path / "repo", "phase/stripe")
    reason = denial_reason(
        root, tool, {"file_path": SIGNERS}, undeclared_orchestra(tmp_path / "bin")
    )
    assert reason is not None, "hook allowed the edit"
    assert f"{SIGNERS} is a protected gate file" in reason
