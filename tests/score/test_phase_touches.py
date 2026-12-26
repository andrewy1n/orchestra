from copy import deepcopy
from pathlib import Path

import pytest
from deliver_support import PHASE, add_blueprint, add_item, make_world

from orchestra.score.planning.phase_touches import phase_patterns


@pytest.mark.parametrize(
    ("touchpoints", "touches", "expected"),
    [
        (
            "- edit `src/main.py`\n- edit `src/sub/`\n- new `docs/`\n- new `README.md`",
            ["other/*.py"],
            {"src/main.py", "src/main.py/**", "src/sub/**", "docs/**", "README.md", "other/*.py"},
        ),
        ("- new `README.md`", ["../outside"], {"**"}),
        ("- unknown `README.md`", [], {"**"}),
        (None, [], {"**"}),
    ],
)
def test_phase_patterns(
    tmp_path: Path,
    touchpoints: str | None,
    touches: list[str],
    expected: set[str],
) -> None:
    project, _ = make_world(tmp_path, blueprint=False, items={})
    add_item(project, "one", routing={"touches": ["valid.py"]})
    add_blueprint(project)
    records = deepcopy(project.records())
    item = next(record for record in records if record["record_type"] == "score:work-item")
    item["payload"]["touches"] = list(touches)
    blueprint = next(record for record in records if record["record_type"] == "score:blueprint")
    body = "## Implementation Plan\n"
    if touchpoints is not None:
        body += f"\n### Touchpoints\n\n{touchpoints}\n"
    blueprint["body"] = body
    assert {pattern.declaration for pattern in phase_patterns(PHASE, records)} == expected
