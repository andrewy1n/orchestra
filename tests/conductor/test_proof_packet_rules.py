from __future__ import annotations

import re
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.types import JsonObject
from orchestra.canon.validation import ValidationError
from orchestra.conductor.landing.packet_rules import PROOF_SECTIONS, conductor_rules

SECTIONS = ("Summary", "Verified (Block)", "Surface (Human Eyes)", "Advisory", "Diff")


def test_the_packet_contract_names_the_five_sections() -> None:
    assert PROOF_SECTIONS == SECTIONS


@pytest.mark.parametrize("missing", SECTIONS)
def test_a_new_proof_packet_needs_every_section(tmp_path: Path, missing: str) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    body = "\n\n".join(f"## {name}\n\ntext" for name in SECTIONS if name != missing)
    payload = {"phase": "p1", "effort": "alpha", "revision": "a", "base": "main", "kind": "claims"}

    with pytest.raises(ValidationError, match=re.escape(f"missing required section {missing!r}")):
        create(project, "conductor:proof-packet", "p1", payload, body)


def test_a_stored_packet_of_the_older_shape_still_validates() -> None:
    record: JsonObject = {"record_type": "conductor:proof-packet", "body": "## Look\n\nl\n"}

    assert (
        conductor_rules(record, lambda _type, _subject: None, lambda _type, _field, _value: [])
        == []
    )
