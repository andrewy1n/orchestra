from pathlib import Path

import pytest

from tests.guards.brief_facts import (
    SECTIONS_DIR,
    SKILL_TABLE,
    SKILLS_DIR,
    STEP_TABLE,
    Section,
    section_command_findings,
    skill_command_findings,
)


def fenced(*lines: str) -> str:
    return "\n".join(["```bash", *lines, "```", ""])


def section_findings(root: Path, text: str) -> list[str]:
    (root / "seeded.md").write_text(text, encoding="utf-8")
    return section_command_findings({"step": (Section("seeded"),)}, root)


def skill_findings(root: Path, text: str) -> list[str]:
    skill = root / "seeded" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(text, encoding="utf-8")
    return skill_command_findings(root)


def only(findings: list[str]) -> str:
    assert len(findings) == 1, findings
    return findings[0]


@pytest.mark.parametrize("table", [STEP_TABLE, SKILL_TABLE], ids=["steps", "skill-briefs"])
def test_command_parse_passes_on_the_tree_briefs(table: dict[str, tuple[Section, ...]]) -> None:
    assert section_command_findings(table, SECTIONS_DIR) == []


def test_command_parse_passes_on_the_tree_skill_files() -> None:
    assert skill_command_findings(SKILLS_DIR) == []


@pytest.mark.parametrize(
    "command",
    [
        "orchestra nosuch",
        "orchestra wave nosuch",
        "orchestra gate demo --bogus",
        "canon nosuch",
        "canon validate --bogus",
    ],
)
@pytest.mark.parametrize("form", ["inline", "fenced"])
def test_command_parse_fails_on_an_unknown_name_or_flag_in_a_brief(
    tmp_path: Path, command: str, form: str
) -> None:
    text = f"Run `{command}`.\n" if form == "inline" else fenced(command)
    assert command in only(section_findings(tmp_path, text))


@pytest.mark.parametrize("command", ["orchestra nosuch", "canon validate --bogus"])
def test_command_parse_fails_on_an_unknown_name_or_flag_in_a_skill_file(
    tmp_path: Path, command: str
) -> None:
    assert command in only(skill_findings(tmp_path, fenced(command)))


def test_command_parse_reads_a_section_used_only_by_a_skill_brief(tmp_path: Path) -> None:
    (tmp_path / "shared.md").write_text("Run `canon validate`.\n", encoding="utf-8")
    (tmp_path / "extra.md").write_text("Run `canon nosuch`.\n", encoding="utf-8")
    table = {"skill": (Section("shared"), Section("extra"))}
    assert "canon nosuch" in only(section_command_findings(table, tmp_path))


@pytest.mark.parametrize("stage", ["land", "close"])
def test_command_parse_reads_every_stage_and_adapter_section(tmp_path: Path, stage: str) -> None:
    (tmp_path / "gated.md").write_text("Run `canon nosuch`.\n", encoding="utf-8")
    table = {"step": (Section("gated", stage=stage, when=lambda ctx: ctx.adapter == "none"),)}
    assert "canon nosuch" in only(section_command_findings(table, tmp_path))


@pytest.mark.parametrize("name", ["canon", "orchestra", "canon create", "orchestra gate"])
def test_command_parse_allows_an_inline_command_name_without_arguments(
    tmp_path: Path, name: str
) -> None:
    assert section_findings(tmp_path, f"Use `{name}`.\n") == []
    assert only(section_findings(tmp_path, fenced("canon nosuch")))


def test_command_parse_requires_arguments_in_a_fenced_command(tmp_path: Path) -> None:
    assert "orchestra gate" in only(section_findings(tmp_path, fenced("orchestra gate")))


@pytest.mark.parametrize(
    "command", ["canon get --type score:phase", "orchestra levels collect --store <path>"]
)
def test_command_parse_requires_arguments_in_an_inline_span_with_arguments(
    tmp_path: Path, command: str
) -> None:
    found = only(section_findings(tmp_path, f"Run `{command}`.\n"))
    assert "the following arguments are required" in found


def test_command_parse_fills_placeholders_with_typed_samples(tmp_path: Path) -> None:
    text = fenced(
        "canon list --type <type> --limit <n> --format <format>",
        "orchestra idea <title> --kind <kind>",
        "orchestra workflow brief <phase> <step>",
        "canon get --id <record id>",
        "canon list --limit <n> --bogus",
    )
    assert "--bogus" in only(section_findings(tmp_path, text))


@pytest.mark.parametrize("choices", ["json|yaml", "yaml|json"])
def test_command_parse_tries_each_choice_value(tmp_path: Path, choices: str) -> None:
    found = only(section_findings(tmp_path, fenced(f"canon list --format <{choices}>")))
    assert "invalid choice: 'yaml'" in found


def test_command_parse_accepts_valid_choice_values(tmp_path: Path) -> None:
    text = fenced("canon list --format <json|table>", "canon list --format <json|yaml>")
    assert "yaml" in only(section_findings(tmp_path, text))


def test_command_parse_ignores_shell_redirections(tmp_path: Path) -> None:
    text = fenced(
        "orchestra sessions report --records > $TMP/report.jsonl",
        "orchestra sessions aggregate $TMP/report.jsonl > $TMP/aggregate.json",
        "canon validate --bogus > out.json",
    )
    assert "--bogus" in only(section_findings(tmp_path, text))


def test_command_parse_reads_a_command_inside_a_quoted_substitution(tmp_path: Path) -> None:
    text = fenced('revision="$(canon get --id <id> --bogus)"')
    assert "--bogus" in only(section_findings(tmp_path, text))


def test_command_parse_fails_on_a_command_that_cannot_be_split(tmp_path: Path) -> None:
    assert only(section_findings(tmp_path, fenced('canon get --id "open')))


def test_error_line_is_the_line_of_the_brief_section_file(tmp_path: Path) -> None:
    text = "\n\n# Title\n\nRun `canon nosuch`.\n"
    assert f"{tmp_path / 'seeded.md'}:5:" in only(section_findings(tmp_path, text))


def test_error_line_counts_from_the_section_file_not_the_whole_brief(tmp_path: Path) -> None:
    (tmp_path / "first.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "second.md").write_text("intro\n" + fenced("canon nosuch"), encoding="utf-8")
    table = {"step": (Section("first"), Section("second"))}
    found = only(section_command_findings(table, tmp_path))
    assert f"{tmp_path / 'second.md'}:3:" in found


def test_error_line_is_the_line_of_the_skill_file(tmp_path: Path) -> None:
    text = "---\nname: seeded\n---\n\n" + fenced("canon validate", "canon nosuch")
    path = tmp_path / "seeded" / "SKILL.md"
    assert f"{path}:7:" in only(skill_findings(tmp_path, text))


def test_error_line_is_the_first_line_of_a_continued_command(tmp_path: Path) -> None:
    text = "intro\n\n" + fenced("canon list \\", "  --limit 1 \\", "  --bogus")
    assert f"{tmp_path / 'seeded.md'}:4:" in only(section_findings(tmp_path, text))


@pytest.mark.parametrize(
    ("command", "error"),
    [
        ("orchestra nosuch", "invalid choice: 'nosuch'"),
        ("orchestra gate demo --bogus", "unrecognized arguments: --bogus"),
        ("orchestra levels run", "the following arguments are required: --trigger"),
        ("canon validate --bogus", "unrecognized arguments: --bogus"),
        ("canon list --limit many", "argument --limit: invalid int value: 'many'"),
    ],
)
def test_parser_error_is_in_the_finding(tmp_path: Path, command: str, error: str) -> None:
    assert error in only(section_findings(tmp_path, fenced(command)))


def test_parser_error_is_in_a_skill_file_finding(tmp_path: Path) -> None:
    found = only(skill_findings(tmp_path, "Run `canon validate --bogus`.\n"))
    assert "unrecognized arguments: --bogus" in found
