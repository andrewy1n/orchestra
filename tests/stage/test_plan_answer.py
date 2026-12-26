from __future__ import annotations

import pytest

from orchestra.stage.plan_answer import GapStatus, InvalidAnswer, Plan, Stop, parse

ITEM = (
    '<<< WORK ITEM >>>\n{"slug":"task","title":"Task","size":"M","requirements":["R1"],'
    '"touches":["base.txt"],"depends_on":[],"profile":"default","needs":["python"]}\n'
    "## Description\n\nWork.\n## Approach\n\nDo the work.\n"
)
BLUEPRINT = '<<< BLUEPRINT >>>\n{"domain":"general"}\n## Contract\n\nText\n'
END = "<<< END >>>"
ANSWER = BLUEPRINT + ITEM + END


def test_plan_blocks_preserve_markdown_and_parse_gap_answers() -> None:
    reply = (
        "<<< OUTLINE >>>\nPreface\n## Problem\n\np\n"
        + BLUEPRINT
        + ITEM
        + '<<< GAPS >>>\n[{"number":2,"status":"rejected","reason":"The code handles it."},'
        '{"number":1,"status":"corrected"}]\n' + END
    )
    answer = parse(reply, gap_count=2)
    assert isinstance(answer, Plan)
    assert answer.outline == "Preface\n## Problem\n\np\n"
    assert answer.blueprint == "## Contract\n\nText\n"
    assert answer.items[0].slug == "task"
    assert answer.items[0].fields["needs"] == ["python"]
    assert [gap.status for gap in answer.gaps] == [GapStatus.CORRECTED, GapStatus.REJECTED]


@pytest.mark.parametrize(
    ("reply", "gap_count", "message"),
    [
        (ANSWER.removesuffix(END), 0, "missing <<< END >>>"),
        ("preamble\n" + ANSWER, 0, "outside"),
        (ANSWER.replace("<<< BLUEPRINT >>>", "<<< UNKNOWN >>>"), 0, "unknown block"),
        (
            ANSWER.replace('"domain":"general"', '"domain":"general","phase":"wrong"'),
            0,
            "unknown fields",
        ),
        (
            ANSWER.replace('"domain":"general"', '"domain":"general","domain":"ui"'),
            0,
            "duplicate field",
        ),
        (BLUEPRINT + ITEM * 2 + END, 0, "duplicate work item"),
        (ANSWER.replace('"task"', '"fix-task"'), 0, "fix-"),
        (ANSWER.replace('"task"', '"verify-task"'), 0, "verify-"),
        (ANSWER.replace('"depends_on":[]', '"depends_on":3'), 0, "must be a list"),
        (ANSWER, 1, "missing gap answers"),
        (BLUEPRINT + ITEM + "<<< GAPS >>>\n[]\n" + END, 0, "before review"),
        (BLUEPRINT + ITEM + "<<< GAPS >>>\n[]\n" + END, 1, "unanswered gaps: 1"),
        (
            BLUEPRINT + ITEM + '<<< GAPS >>>\n[{"number":2,"status":"corrected"}]\n' + END,
            1,
            "unknown gap",
        ),
        (
            BLUEPRINT + ITEM + '<<< GAPS >>>\n[{"number":1,"status":"rejected"}]\n' + END,
            1,
            "needs a reason",
        ),
    ],
)
def test_invalid_answers(reply: str, gap_count: int, message: str) -> None:
    with pytest.raises(InvalidAnswer, match=message):
        parse(reply, gap_count=gap_count)


def test_stop_can_answer_a_review() -> None:
    assert parse(
        '<<< STOP >>>\n{"reason":"open-decision","question":"Which interface?"}\n' + END,
        gap_count=2,
    ) == Stop("open-decision", "Which interface?")
