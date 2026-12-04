from pathlib import Path

import pytest
from interfaces.test_cli_exit_codes import GROUPS, canon, orchestra

from tests.guards.brief_facts import (
    EXIT_CODES,
    SECTIONS_DIR,
    SKILL_TABLE,
    SKILLS_DIR,
    STEP_TABLE,
    Section,
    brace_findings,
    brief_selections,
    declaration_findings,
    declared_exit_codes,
    exit_case_findings,
    section_command_findings,
    section_declared_findings,
    section_exit_action_findings,
    section_exit_table_findings,
    section_exit_tables,
    section_payload_findings,
    skill_command_findings,
    skill_declared_findings,
    skill_exit_action_findings,
    skill_exit_table_findings,
    skill_exit_tables,
    skill_payload_findings,
    visited_sections,
    visited_skills,
)

ACTED_ON = frozenset(
    {
        "orchestra analyze",
        "orchestra check",
        "orchestra close",
        "orchestra close-batch",
        "orchestra gate",
        "orchestra land",
        "orchestra levels collect",
        "orchestra merge-evidence",
        "orchestra task land",
        "orchestra task redispatch",
        "orchestra task resume",
        "orchestra verify assertion-red",
        "orchestra verify recheck",
        "orchestra verify verdict",
        "orchestra wave end",
        "orchestra wave start",
    }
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


def section_payloads(root: Path, text: str) -> list[str]:
    (root / "seeded.md").write_text(text, encoding="utf-8")
    return section_payload_findings({"step": (Section("seeded"),)}, root)


def skill_payloads(root: Path, text: str) -> list[str]:
    skill = root / "seeded" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(text, encoding="utf-8")
    return skill_payload_findings(root)


def create(record_type: str, payload: str) -> str:
    return fenced(f"canon create --type {record_type} --subject s \\", f"  --payload '{payload}'")


def patch(verb: str, record_type: str, payload: str) -> str:
    return fenced(f"canon {verb} --type {record_type} --id <id> --payload '{payload}'")


def batch(*lines: str) -> str:
    return fenced("cat > batch.ndjson <<'EOF'", *lines, "EOF", "canon apply batch.ndjson")


def batch_create(record_type: str, payload: str) -> str:
    return batch(f'{{"op":"create","type":"{record_type}","subject":"<slug>","payload":{payload}}}')


def tree_payload_findings(kind: str) -> list[str]:
    found = [
        *section_payload_findings(STEP_TABLE, SECTIONS_DIR),
        *section_payload_findings(SKILL_TABLE, SECTIONS_DIR),
        *skill_payload_findings(SKILLS_DIR),
    ]
    return [finding for finding in found if kind in finding]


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


PHASE = '"title":"<title>","ordinal":<n>,"effort":"{effort}"'


def test_unknown_field_passes_on_the_tree() -> None:
    assert tree_payload_findings("") == []


def test_unknown_field_check_fails_on_an_unknown_record_type(tmp_path: Path) -> None:
    text = patch("update", "score:nosuch", '{"title":"<title>"}')
    assert "unknown record type 'score:nosuch'" in only(section_payloads(tmp_path, text))


@pytest.mark.parametrize(
    "text",
    [
        create("score:phase", f'{{{PHASE},"nonsense":"<x>"}}'),
        f"Run `canon create --type score:phase --subject s --payload '{{{PHASE},\"nonsense\":1}}'`.\n",
        patch("update", "score:phase", '{"nonsense":"<x>"}'),
        patch("supersede", "score:phase", '{"nonsense":"<x>"}'),
        patch("correct", "tuner:check-run", '{"nonsense":"<x>"}'),
        batch_create("score:phase", f'{{{PHASE},"nonsense":"<x>"}}'),
        batch('{"op":"update","type":"score:phase","id":"<id>","payload":{"nonsense":1}}'),
        fenced("canon update --type score:phase --id <id> -p nonsense=<x>"),
        fenced("canon update --type score:phase --id <id> --payload='{\"nonsense\":1}'"),
    ],
    ids=[
        "create",
        "inline",
        "update",
        "supersede",
        "correct",
        "batch-create",
        "batch-update",
        "payload-kv",
        "joined-flag",
    ],
)
def test_unknown_field_fails_in_a_brief(tmp_path: Path, text: str) -> None:
    assert "undeclared key(s) ['nonsense']" in only(section_payloads(tmp_path, text))


def test_unknown_field_fails_in_a_skill_file_at_the_command_line(tmp_path: Path) -> None:
    text = "intro\n\n" + create("score:phase", f'{{{PHASE},"nonsense":1}}')
    found = only(skill_payloads(tmp_path, text))
    assert f"{tmp_path / 'seeded' / 'SKILL.md'}:4:" in found
    assert "undeclared key(s) ['nonsense']" in found


def test_unknown_field_error_names_the_line_of_a_batch_line(tmp_path: Path) -> None:
    text = "\n\nintro\n\n" + batch_create("score:phase", f'{{{PHASE},"nonsense":1}}')
    assert f"{tmp_path / 'seeded.md'}:7:" in only(section_payloads(tmp_path, text))


@pytest.mark.parametrize(
    "text",
    [
        create("score:phase", '{"title": <phase title> oops}'),
        batch('{"op":"create","type":"score:phase","payload":{"title":}}'),
    ],
    ids=["command", "batch"],
)
def test_unknown_field_check_fails_on_a_payload_it_cannot_read(tmp_path: Path, text: str) -> None:
    assert "cannot read the payload" in only(section_payloads(tmp_path, text))


def test_required_field_passes_on_the_tree() -> None:
    assert tree_payload_findings("missing required field") == []


@pytest.mark.parametrize(
    "text",
    [
        create("score:phase", '{"title":"<title>","effort":"{effort}"}'),
        batch_create("score:phase", '{"title":"<title>","effort":"{effort}"}'),
        fenced("canon create --type score:phase --subject s -p title=<t> -p effort={effort}"),
    ],
    ids=["create", "batch-create", "payload-kv"],
)
def test_required_field_fails_when_a_create_example_lacks_it(tmp_path: Path, text: str) -> None:
    assert "missing required field(s) ['ordinal']" in only(section_payloads(tmp_path, text))


def test_required_field_fails_in_a_skill_file(tmp_path: Path) -> None:
    text = create("score:phase", '{"title":"<title>","effort":"<effort>"}')
    assert "missing required field(s) ['ordinal']" in only(skill_payloads(tmp_path, text))


def test_required_field_is_not_asked_of_a_patch_or_an_optional_field(tmp_path: Path) -> None:
    text = "".join(
        [
            create("score:phase", f"{{{PHASE}}}"),
            patch("update", "score:phase", '{"title":"<title>"}'),
            patch("supersede", "score:phase", '{"title":"<title>"}'),
            patch("correct", "tuner:check-run", '{"signed_by":"<signer>"}'),
            batch('{"op":"update","type":"score:phase","id":"<id>","payload":{}}'),
            create("score:phase", '{"title":"<title>","effort":"{effort}"}'),
        ]
    )
    assert "missing required field(s) ['ordinal']" in only(section_payloads(tmp_path, text))


def test_choice_values_passes_on_the_tree() -> None:
    assert tree_payload_findings("choice placeholder") == []


@pytest.mark.parametrize(
    "choices",
    ["deliver|repair", "deliver|repair|evaluate|bogus", "deliver|repair|bogus"],
    ids=["missing-value", "extra-value", "wrong-value"],
)
def test_choice_values_fails_on_a_wrong_list(tmp_path: Path, choices: str) -> None:
    text = patch("supersede", "composer:idea", f'{{"kind":"<{choices}>"}}')
    found = only(section_payloads(tmp_path, text))
    assert "choice placeholder" in found
    assert "kind" in found
    assert "deliver|repair|evaluate" in found


@pytest.mark.parametrize(
    "text",
    [
        patch("supersede", "composer:idea", '{"labels":["<flake|docs>"]}'),
        patch("update", "score:work-item", '{"kind":"<deliver|repair>"}'),
        patch("update", "score:work-item", '{"kind":<deliver|repair>}'),
        batch_create("score:phase", f'{{{PHASE},"weight":"<light|heavy>"}}'),
        fenced("canon update --type score:phase --id <id> -p weight=<light|heavy>"),
    ],
    ids=["list-item", "shared-enum", "unquoted", "batch", "payload-kv"],
)
def test_choice_values_fails_on_every_form_of_allowed_values(tmp_path: Path, text: str) -> None:
    assert "choice placeholder" in only(section_payloads(tmp_path, text))


def test_choice_values_fails_in_a_skill_file(tmp_path: Path) -> None:
    text = patch("supersede", "composer:idea", '{"kind":"<deliver|repair>"}')
    assert "choice placeholder" in only(skill_payloads(tmp_path, text))


def test_choice_values_accepts_every_allowed_value_in_any_order(tmp_path: Path) -> None:
    text = "".join(
        [
            patch("supersede", "composer:idea", '{"kind":"<evaluate|deliver|repair>"}'),
            patch("update", "score:work-item", '{"executor":"<subagent|inline>"}'),
            patch("update", "conductor:execution-report", '{"result":"<pass|fail>"}'),
            patch("supersede", "composer:idea", '{"kind":"<kind>"}'),
            patch("supersede", "composer:idea", '{"kind":"<deliver|repair>"}'),
        ]
    )
    assert "<deliver|repair>" in only(section_payloads(tmp_path, text))


def test_quoted_placeholder_passes_on_the_tree() -> None:
    assert tree_payload_findings("quoted placeholder") == []


@pytest.mark.parametrize(
    ("record_type", "payload", "field"),
    [
        ("score:work-item", '{"estimate_minutes":"<minutes>"}', "estimate_minutes"),
        ("score:work-item", '{"estimate_minutes":"about <minutes>"}', "estimate_minutes"),
        ("score:continuity-question", '{"blocking":"<blocking>"}', "blocking"),
        ("score:work-item", '{"requirements":"<ids>"}', "requirements"),
    ],
    ids=["integer", "inside-text", "boolean", "list"],
)
def test_quoted_placeholder_fails_for_a_field_that_is_not_text(
    tmp_path: Path, record_type: str, payload: str, field: str
) -> None:
    found = only(section_payloads(tmp_path, patch("update", record_type, payload)))
    assert "quoted placeholder" in found
    assert field in found


@pytest.mark.parametrize(
    "text",
    [
        batch_create("score:phase", '{"title":"<title>","ordinal":"<n>","effort":"<effort>"}'),
        fenced("canon update --type score:phase --id <id> -p ordinal='\"<n>\"'"),
    ],
    ids=["batch", "payload-kv"],
)
def test_quoted_placeholder_fails_in_every_payload_form(tmp_path: Path, text: str) -> None:
    assert "quoted placeholder" in only(section_payloads(tmp_path, text))


def test_quoted_placeholder_fails_in_a_skill_file(tmp_path: Path) -> None:
    text = create("score:phase", '{"title":"<title>","ordinal":"<n>","effort":"<effort>"}')
    assert "quoted placeholder" in only(skill_payloads(tmp_path, text))


def test_quoted_placeholder_stands_for_text_fields_and_unquoted_for_others(tmp_path: Path) -> None:
    text = "".join(
        [
            create(
                "score:work-item",
                '{"title":"Fix <area>","assignee":"<name>","effort":"<effort>",'
                '"kind":"<kind>","phase":"<phase>","decisions":["<a>","<b>"],'
                '"requirements":["<id>"],"estimate_minutes":<minutes>}',
            ),
            fenced("canon update --type score:phase --id <id> -p ordinal=<n> -p title=<t>"),
            patch("update", "score:work-item", '{"estimate_minutes":"<minutes>"}'),
        ]
    )
    assert "estimate_minutes" in only(section_payloads(tmp_path, text))


GATE_ONLY = '["orchestra gate"]\n0 = "the gate holds"\n'


def declarations(root: Path, text: str) -> Path:
    path = root / "exit_codes.toml"
    path.write_text(text, encoding="utf-8")
    return path


def section_declared(root: Path, text: str) -> list[str]:
    (root / "seeded.md").write_text(text, encoding="utf-8")
    table = {"step": (Section("seeded"),)}
    return section_declared_findings(table, root, declarations(root, GATE_ONLY))


def test_exit_declared_covers_every_acted_on_command() -> None:
    assert sorted(ACTED_ON - declared_exit_codes(EXIT_CODES).keys()) == []


def test_exit_declared_covers_every_command_with_exit_wording_on_the_tree() -> None:
    assert section_declared_findings(STEP_TABLE, SECTIONS_DIR, EXIT_CODES) == []
    assert section_declared_findings(SKILL_TABLE, SECTIONS_DIR, EXIT_CODES) == []
    assert skill_declared_findings(SKILLS_DIR, EXIT_CODES) == []


@pytest.mark.parametrize(
    "text",
    [
        "Run `orchestra land --phase <p>`. Exit 5 means the gate failed.\n",
        "Run `orchestra land --phase <p>`. On a non-zero result, stop.\n",
        fenced("orchestra land --phase <p>") + "\nRefuse to go on while it exits 1.\n",
        "- Run `orchestra land --phase <p>`.\n  On exit `1`, stop.\n",
    ],
    ids=["exit-code", "non-zero", "after-fence", "list-item"],
)
def test_exit_declared_fails_on_exit_wording_for_an_undeclared_command(
    tmp_path: Path, text: str
) -> None:
    found = only(section_declared(tmp_path, text))
    assert "seeded.md:" in found
    assert "orchestra land" in found


def test_exit_declared_fails_in_a_skill_file(tmp_path: Path) -> None:
    skill = tmp_path / "seeded" / "SKILL.md"
    skill.parent.mkdir()
    skill.write_text("Run `orchestra land --phase <p>` until it exits 0.\n", encoding="utf-8")
    found = only(skill_declared_findings(tmp_path, declarations(tmp_path, GATE_ONLY)))
    assert "SKILL.md:1" in found
    assert "orchestra land" in found


@pytest.mark.parametrize(
    "text",
    [
        "Run `orchestra gate <p>` until it exits 0.\n",
        "Run `orchestra view plan` and read each exit criterion.\n",
        "- Run `orchestra view plan`.\n- A non-zero count needs a note.\n",
        "Run `canon validate`. On a non-zero exit, stop.\n",
    ],
    ids=["declared", "exit-criterion", "other-list-item", "canon"],
)
def test_exit_declared_asks_nothing_of_other_wording(tmp_path: Path, text: str) -> None:
    assert section_declared(tmp_path, text) == []


@pytest.mark.parametrize("name", ["orchestra nosuch", "orchestra wave nosuch", "canon validate"])
def test_exit_declared_fails_on_a_name_that_is_not_an_orchestra_command(
    tmp_path: Path, name: str
) -> None:
    path = declarations(tmp_path, f'["{name}"]\n0 = "done"\n')
    assert name in only(declaration_findings(path))


def test_exit_meaning_is_given_for_each_declared_code_on_the_tree() -> None:
    assert declared_exit_codes(EXIT_CODES)
    assert declaration_findings(EXIT_CODES) == []


def test_exit_meaning_reads_each_code_with_its_meaning(tmp_path: Path) -> None:
    path = declarations(tmp_path, GATE_ONLY + '1 = "a term is missing"\n')
    assert declared_exit_codes(path) == {
        "orchestra gate": {0: "the gate holds", 1: "a term is missing"}
    }
    assert declaration_findings(path) == []


@pytest.mark.parametrize(
    "body",
    ['1 = ""', '1 = "  "', "1 = 3", 'other = "anything else"', ""],
    ids=["empty", "blank", "not-text", "not-a-code", "no-codes"],
)
def test_exit_meaning_fails_on_a_declaration_without_a_meaning_per_code(
    tmp_path: Path, body: str
) -> None:
    path = declarations(tmp_path, f'["orchestra gate"]\n{body}\n')
    assert "orchestra gate" in only(declaration_findings(path))


def test_exit_cases_use_only_declared_codes_on_the_tree() -> None:
    assert "orchestra gate" in declared_exit_codes(EXIT_CODES)
    cases = [case for group in GROUPS.values() for case in group]
    assert exit_case_findings(cases, EXIT_CODES) == []


@pytest.mark.parametrize(
    ("command", "argv"),
    [
        ("orchestra gate", ("gate", "p1")),
        ("orchestra verify verdict", ("verify", "verdict", "--at", "HEAD", "X")),
    ],
    ids=["one-word", "two-words"],
)
def test_exit_cases_fail_on_an_undeclared_code(
    tmp_path: Path, command: str, argv: tuple[str, ...]
) -> None:
    path = declarations(tmp_path, f'["{command}"]\n0 = "done"\n')
    found = only(exit_case_findings([orchestra("seeded", "bare", 7, *argv)], path))
    assert "seeded" in found
    assert command in found
    assert "7" in found


def test_exit_cases_fail_on_an_undeclared_code_in_a_setup_step(tmp_path: Path) -> None:
    case = orchestra("seeded", "bare", 0, "gate", "p1", before=(("exit", "9", "gate", "p1"),))
    found = only(exit_case_findings([case], declarations(tmp_path, GATE_ONLY)))
    assert "seeded" in found
    assert "9" in found


def test_exit_cases_ignore_undeclared_commands_and_canon(tmp_path: Path) -> None:
    cases = [
        orchestra("view", "bare", 7, "view", "plan"),
        canon("validate", "bare", 7, "validate"),
        orchestra("held", "bare", 0, "gate", "p1"),
        orchestra("refused", "bare", 3, "gate", "p1"),
    ]
    assert "refused" in only(exit_case_findings(cases, declarations(tmp_path, GATE_ONLY)))


GATE_ALL = GATE_ONLY + '1 = "a term is missing"\n2 = "usage error"\n'
GATE_HEADER = "| Exit code of `orchestra gate` | Action |"

STEP_TABLE_COMMANDS = frozenset(
    {
        "orchestra analyze",
        "orchestra close",
        "orchestra close-batch",
        "orchestra gate",
        "orchestra land",
        "orchestra merge-evidence",
        "orchestra task resume",
        "orchestra verify verdict",
    }
)
SKILL_BRIEF_COMMANDS = frozenset(
    {"orchestra close-batch", "orchestra task resume", "orchestra verify verdict"}
)
SKILL_FILE_COMMANDS = frozenset({"orchestra task land"})


def code_table(*rows: str, header: str = GATE_HEADER) -> str:
    return "\n".join([header, "| --- | --- |", *rows, ""])


GOOD_TABLE = code_table("| 1 | Fix the term. |", "| other | Stop and ask. |")


def seeded_section(root: Path, text: str) -> dict[str, tuple[Section, ...]]:
    (root / "seeded.md").write_text(text, encoding="utf-8")
    return {"step": (Section("seeded"),)}


def seeded_skill(root: Path, text: str) -> Path:
    skill = root / "seeded" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(text, encoding="utf-8")
    return skill


def section_actions(root: Path, text: str) -> list[str]:
    table = seeded_section(root, text)
    return section_exit_action_findings(table, root, declarations(root, GATE_ALL))


def section_forms(root: Path, text: str) -> list[str]:
    return section_exit_table_findings(seeded_section(root, text), root)


TREE_BRIEFS = pytest.mark.parametrize(
    ("table", "commands"),
    [(STEP_TABLE, STEP_TABLE_COMMANDS), (SKILL_TABLE, SKILL_BRIEF_COMMANDS)],
    ids=["steps", "skill-briefs"],
)


@TREE_BRIEFS
def test_exit_action_is_given_for_every_declared_code_in_the_tree_briefs(
    table: dict[str, tuple[Section, ...]], commands: frozenset[str]
) -> None:
    assert sorted(commands - set(section_exit_tables(table, SECTIONS_DIR))) == []
    assert section_exit_action_findings(table, SECTIONS_DIR, EXIT_CODES) == []


def test_exit_action_is_given_for_every_declared_code_in_the_tree_skill_files() -> None:
    assert sorted(SKILL_FILE_COMMANDS - set(skill_exit_tables(SKILLS_DIR))) == []
    assert skill_exit_action_findings(SKILLS_DIR, EXIT_CODES) == []


def test_exit_action_fails_on_a_declared_code_without_a_row_or_catch_all(tmp_path: Path) -> None:
    text = "intro\n\n" + code_table("| 1 | Fix the term. |")
    found = only(section_actions(tmp_path, text))
    assert f"{tmp_path / 'seeded.md'}:3:" in found
    assert "orchestra gate" in found
    assert "exit code 2 has no action" in found


def test_exit_action_accepts_a_row_per_code_or_a_catch_all(tmp_path: Path) -> None:
    text = "\n".join(
        [
            GOOD_TABLE,
            code_table("| 1 | Fix the term. |", "| 2 | Stop and ask. |"),
            code_table("| 2 | Stop and ask. |"),
        ]
    )
    assert "exit code 1 has no action" in only(section_actions(tmp_path, text))


@pytest.mark.parametrize(
    "rows",
    [("| 1 |  |", "| 2 | Stop. |"), ("| 1 | Fix. |", "| 2 | Stop. |", "| other |  |")],
    ids=["code", "catch-all"],
)
def test_exit_action_fails_on_an_empty_action(tmp_path: Path, rows: tuple[str, ...]) -> None:
    assert "empty action" in only(section_actions(tmp_path, code_table(*rows)))


def test_exit_action_fails_on_a_row_for_an_undeclared_code(tmp_path: Path) -> None:
    text = code_table("| 7 | Stop. |", "| other | Stop and ask. |")
    assert "exit code 7 is not declared" in only(section_actions(tmp_path, text))


def test_exit_action_fails_on_a_command_without_declared_codes(tmp_path: Path) -> None:
    header = "| Exit code of `orchestra land` | Action |"
    text = code_table("| other | Stop and ask. |", header=header)
    found = only(section_actions(tmp_path, text))
    assert "orchestra land" in found
    assert "no exit-code declaration" in found


def test_exit_action_fails_in_a_skill_file(tmp_path: Path) -> None:
    path = seeded_skill(tmp_path, code_table("| 1 | Fix the term. |"))
    found = only(skill_exit_action_findings(tmp_path, declarations(tmp_path, GATE_ALL)))
    assert f"{path}:1:" in found
    assert "exit code 2 has no action" in found


@TREE_BRIEFS
def test_exit_table_is_the_only_non_zero_exit_wording_in_the_tree_briefs(
    table: dict[str, tuple[Section, ...]], commands: frozenset[str]
) -> None:
    assert sorted(commands - set(section_exit_tables(table, SECTIONS_DIR))) == []
    assert section_exit_table_findings(table, SECTIONS_DIR) == []


def test_exit_table_is_the_only_non_zero_exit_wording_in_the_tree_skill_files() -> None:
    assert sorted(SKILL_FILE_COMMANDS - set(skill_exit_tables(SKILLS_DIR))) == []
    assert skill_exit_table_findings(SKILLS_DIR) == []


@pytest.mark.parametrize(
    "text",
    [
        "Exit 5 means the gate failed.\n",
        "On exit `1`, stop.\n",
        "Refuse to go on while it exits 1.\n",
        "On exit code 2, stop.\n",
        "The command is refused (exit 2).\n",
        "On a non-zero result, stop.\n",
        "A nonzero result stops the task.\n",
        "Refuse to go on while it exits\nnon-zero.\n",
        "Refuse to go on while it exits\n2 times.\n",
        "```text\nA non-zero exit means the work is not done.\n```\n",
        "| Result | Next |\n|---|---|\n| exit 1 | stop |\n",
        GOOD_TABLE + "\nOn exit 2, stop.\n",
    ],
    ids=[
        "number",
        "backtick",
        "verb",
        "code-word",
        "parentheses",
        "non-zero",
        "nonzero",
        "wrapped-word",
        "wrapped-number",
        "fenced",
        "other-table",
        "after-good-table",
    ],
)
def test_exit_table_check_fails_on_non_zero_wording_outside_a_table(
    tmp_path: Path, text: str
) -> None:
    found = only(section_forms(tmp_path, text))
    assert "seeded.md:" in found
    assert "outside an exit table" in found


def test_exit_table_check_names_the_line_of_the_wording_in_a_skill_file(tmp_path: Path) -> None:
    path = seeded_skill(tmp_path, "intro\n\nRun the gate. It stops\nwhen it exits 1.\n")
    assert f"{path}:4:" in only(skill_exit_table_findings(tmp_path))


def test_exit_table_check_allows_exit_zero_wording_and_table_rows(tmp_path: Path) -> None:
    text = "\n".join(
        [
            "Run `orchestra gate <p>` until it exits 0. Exit `0` means the gate holds.",
            "",
            "Read each exit criterion. A merge exit is human.",
            "",
            code_table("| 0 | Go on. |", "| 1 | Wait while it exits 1. |", "| other | Stop. |"),
            "On exit 2, stop.",
        ]
    )
    assert "seeded.md:11:" in only(section_forms(tmp_path, text))


def test_exit_table_reads_the_command_of_each_table(tmp_path: Path) -> None:
    indented = "".join(
        f"   {line}\n"
        for line in code_table(
            "| other | Stop. |", header="| Exit code of `orchestra verify verdict` | Action |"
        ).splitlines()
    )
    compact = f"{GATE_HEADER}\n|---|---|\n| other | Stop. |\n"
    table = seeded_section(tmp_path, f"{compact}\ntext\n\n{indented}")
    assert section_exit_tables(table, tmp_path) == ["orchestra gate", "orchestra verify verdict"]
    assert section_exit_table_findings(table, tmp_path) == []


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (code_table("| 1 | Fix. |"), "no `other` row"),
        (code_table("| other | Stop. |", header="| Exit code | Action |"), "header"),
        (code_table("| other | Stop. |", header="| Exit | `orchestra gate` |"), "header"),
        (
            code_table("| other | Stop. |", header="| Exit code of `canon validate` | Action |"),
            "header",
        ),
        (code_table("| `1` | Fix. |", "| other | Stop. |"), "not an exit code"),
        (code_table("| 1, 2 | Fix. |", "| other | Stop. |"), "not an exit code"),
        (code_table("| non-zero | Fix. |", "| other | Stop. |"), "not an exit code"),
        (code_table("| 1 | Fix. |", "| 1 | Stop. |", "| other | Stop. |"), "repeated"),
        (code_table("| 1 | Fix. | Now. |", "| other | Stop. |"), "two cells"),
    ],
    ids=[
        "no-catch-all",
        "no-command",
        "other-header",
        "not-orchestra",
        "backtick-code",
        "two-codes",
        "word-code",
        "repeated-row",
        "extra-cell",
    ],
)
def test_exit_table_check_fails_on_a_table_in_another_form(
    tmp_path: Path, text: str, error: str
) -> None:
    assert error in only(section_forms(tmp_path, text))


def test_unrendered_brace_is_absent_from_every_step_brief() -> None:
    assert list(brief_selections(STEP_TABLE))
    assert brace_findings(STEP_TABLE, SECTIONS_DIR) == []


def test_unrendered_brace_is_found_in_a_seeded_brief(tmp_path: Path) -> None:
    (tmp_path / "seeded.md").write_text("Run it for {phase} and {unfilled}.\n", encoding="utf-8")
    findings = brace_findings({"step": (Section("seeded"),)}, tmp_path)
    assert len(findings) == 1
    assert "{unfilled}" in findings[0]


def test_unrendered_brace_is_found_in_a_stage_only_section(tmp_path: Path) -> None:
    (tmp_path / "plain.md").write_text("Plain.\n", encoding="utf-8")
    (tmp_path / "staged.md").write_text("Use {unfilled}.\n", encoding="utf-8")
    table = {"step": (Section("plain", stage="first"), Section("staged", stage="second"))}
    findings = brace_findings(table, tmp_path)
    assert len(findings) == 1
    assert "step/second" in findings[0]


def test_visits_steps_with_every_stage_selection() -> None:
    expected = {
        (step, stage)
        for step, sections in STEP_TABLE.items()
        for stage in (None, *(section.stage for section in sections))
    }
    assert {(ctx.step, ctx.stage) for ctx in brief_selections(STEP_TABLE)} == expected


def test_visits_steps_reads_every_section_of_the_step_table() -> None:
    expected = {
        SECTIONS_DIR / f"{section.name}.md"
        for sections in STEP_TABLE.values()
        for section in sections
    }
    assert visited_sections(STEP_TABLE, SECTIONS_DIR) == expected


def test_visits_skills_reads_every_skill_file() -> None:
    expected = set(SKILLS_DIR.rglob("SKILL.md"))
    assert expected
    assert visited_skills(SKILLS_DIR) == expected
