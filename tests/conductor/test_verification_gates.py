"""Guard the phase verification-gate rules in the skills against drift."""

from __future__ import annotations

import re

import pytest
from conftest import REPO_ROOT
from helpers import skill_text

SKILLS_ROOT = REPO_ROOT / "skills"


def _skill(name: str) -> str:
    return skill_text(name)


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


@pytest.mark.parametrize(
    "phrase",
    [
        "Each exit criterion states how it is verified",
        "propose a final end-to-end verification phase",
    ],
)
def test_init_requires_verifiable_exit_criteria(phrase):
    assert phrase in _normalized(_skill("init"))
