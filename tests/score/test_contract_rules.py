from __future__ import annotations

import pytest

from orchestra.score.planning.contract_rules import (
    CONTROLLED_LANGUAGE,
    ProofForms,
    RepoFacts,
    command_programs,
    contract_rule_problems,
)

PROOF_FORMS = ProofForms(
    test_paths=("tests/**/*.py",),
    check_ids=frozenset({"unit", "review"}),
    programs=frozenset({"npm", "uv"}),
)
FACTS = RepoFacts(
    base="main",
    merge_base="a" * 40,
    files=frozenset({"tests/score/test_old.py", "a.py"}),
    directories=frozenset({"tests/", "tests/score/"}),
    batch_directories=("tests/score",),
    proof_forms=PROOF_FORMS,
)


def _facts(
    *,
    files: frozenset[str] = FACTS.files,
    directories: frozenset[str] = FACTS.directories,
    proof_forms: ProofForms = PROOF_FORMS,
) -> RepoFacts:
    return RepoFacts(
        FACTS.base,
        FACTS.merge_base,
        files,
        directories,
        FACTS.batch_directories,
        proof_forms=proof_forms,
    )


def _refusal(
    requirement: str = "R1",
    name: str = "Post",
    spans: str = "the line has no code span",
    *,
    patterns: str = "tests/**/*.py",
    programs: str = "allowed programs: npm, uv",
) -> str:
    return (
        f"blueprint: {requirement} Proof intent {name}: {spans}; "
        f"test path patterns: {patterns}; {programs}; "
        "a check ID from [checks] is also allowed"
    )


def _body(
    requirement: str = (
        "- **R1:** The module returns one.\n"
        "  - Pre: none\n"
        "  - Post: It returns 1.\n"
        "  - On-violation: It raises."
    ),
    proof: str = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_old.py` passes.\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    ),
    touchpoints: str = "- edit `a.py`",
    questions: str = "none",
) -> str:
    return (
        f"## Contract\n\n### Requirements\n\n{requirement}\n\n"
        f"### Proof intent\n\n{proof}\n\n### Non-goals\n\n- none\n\n"
        f"## Implementation Plan\n\n### Touchpoints\n\n{touchpoints}\n\n"
        f"### Open questions\n\n{questions}\n"
    )


def test_a_complete_contract_has_no_problem() -> None:
    assert contract_rule_problems(_body(), FACTS) == []


def test_a_missing_on_violation_line_names_the_requirement_and_line() -> None:
    requirement = "- **R1:** Returns one.\n  - Pre: none\n  - Post: It returns 1."

    assert contract_rule_problems(_body(requirement), FACTS) == [
        "blueprint: R1 is missing the On-violation: line"
    ]


def test_each_missing_line_gets_its_own_problem() -> None:
    problems = contract_rule_problems(_body("- **R1:** Returns one."), FACTS)

    assert problems == [
        "blueprint: R1 is missing the Pre: line",
        "blueprint: R1 is missing the Post: line",
        "blueprint: R1 is missing the On-violation: line",
    ]


def test_post_none_is_refused() -> None:
    requirement = "- **R1:** Returns one.\n  - Pre: none\n  - Post: none\n  - On-violation: none"

    assert contract_rule_problems(_body(requirement), FACTS) == [
        "blueprint: R1 has Post: none; state a postcondition"
    ]


def test_pre_and_on_violation_may_be_none_and_need_no_on_violation_proof() -> None:
    requirement = (
        "- **R1:** Returns one.\n  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == []


def test_a_missing_on_violation_proof_is_named() -> None:
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(proof=proof), FACTS) == [
        "blueprint: R1 Proof intent is missing the On-violation: proof"
    ]


def test_a_requirement_without_a_proof_entry_misses_both_proofs() -> None:
    assert contract_rule_problems(_body(proof="- R9: other."), FACTS) == [
        "blueprint: R1 Proof intent is missing the Post: proof",
        "blueprint: R1 Proof intent is missing the On-violation: proof",
    ]


def test_a_proof_line_with_no_test_file_or_command_is_refused() -> None:
    proof = (
        "- R1: tests.\n  - Post: it works.\n  - On-violation: `tests/score/test_old.py::test_x`."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == [_refusal()]


def test_an_absent_test_file_is_named_with_the_merge_base() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_gone.py::test_x` passes.\n"
        "  - On-violation: `tests/score/test_old.py` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == [
        "blueprint: R1 Proof intent Post: test file tests/score/test_gone.py::test_x "
        f"is not at merge base {'a' * 12} and is not a new touchpoint"
    ]


def test_a_parent_segment_does_not_sit_under_a_new_directory() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/fresh/../missing.py` passes.\n"
        "  - On-violation: `tests/score/test_old.py` fails."
    )
    touchpoints = "- edit `a.py`\n- new `tests/fresh/`"

    assert contract_rule_problems(_body(proof=proof, touchpoints=touchpoints), FACTS) == [
        _refusal(
            spans="code spans `tests/fresh/../missing.py` match no proof form",
        )
    ]


def test_an_existing_directory_declared_new_does_not_qualify_a_proof() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_new.py` passes.\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(
        _body(proof=proof, touchpoints="- edit `a.py`\n- new `tests/score/`"), FACTS
    ) == [
        "blueprint: R1 Proof intent Post: test file tests/score/test_new.py "
        f"is not at merge base {'a' * 12} and is not a new touchpoint",
        'blueprint: touchpoint "- new `tests/score/`": new path already exists at merge base '
        f"{'a' * 12}; use edit",
    ]


def test_a_command_span_split_across_proof_lines_is_not_a_proof() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `pytest\n"
        "    tests/score`\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == [_refusal()]


def test_a_command_span_on_an_indented_proof_continuation_passes() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post:\n"
        "    `uv run pytest tests/score`\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == []


def test_a_touchpoint_with_an_embedded_nul_is_refused() -> None:
    path = "tests/score/test_new\x00.py"

    [problem] = contract_rule_problems(_body(touchpoints=f"- new `{path}`"), FACTS)

    assert problem == f'blueprint: touchpoint "- new `{path}`": NUL is not supported'


def test_a_new_test_touchpoint_and_a_file_under_a_new_directory_exist() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_new.py` passes.\n"
        "  - On-violation: `tests/fresh/test_deep.py` fails."
    )
    touchpoints = "- new `tests/score/test_new.py`\n- new `tests/fresh/`"

    assert contract_rule_problems(_body(proof=proof, touchpoints=touchpoints), FACTS) == []


def test_a_test_file_inside_a_command_is_not_looked_up() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `uv run pytest tests/score/test_gone.py` passes.\n"
        "  - On-violation: `tests/score/test_old.py` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == []


def test_without_repo_facts_test_files_are_not_looked_up() -> None:
    proof = "- R1: tests.\n  - Post: `tests/x/test_gone.py`.\n  - On-violation: `tests/y.py`."

    assert contract_rule_problems(_body(proof=proof), None) == []


def test_a_requirement_that_fails_the_contract_rule_gets_no_proof_problem() -> None:
    assert contract_rule_problems(_body("- **R1:** Returns one.", proof="- R9: x."), FACTS) == [
        "blueprint: R1 is missing the Pre: line",
        "blueprint: R1 is missing the Post: line",
        "blueprint: R1 is missing the On-violation: line",
    ]


@pytest.mark.parametrize("word", sorted(CONTROLLED_LANGUAGE))
def test_each_listed_word_gets_a_problem_with_its_bad_and_good_pair(word: str) -> None:
    bad, good = CONTROLLED_LANGUAGE[word]
    requirement = (
        f"- **R1:** The module has {word} here.\n"
        "  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == [
        f'blueprint: ## Contract uses "{word}". Bad: "{bad}" Good: "{good}"'
    ]


def test_lone_backticks_in_separate_paragraphs_do_not_hide_a_listed_word() -> None:
    requirement = (
        "- **R1:** First paragraph has a lone ` tick.\n\n"
        "  The parser should reject bad input with another lone `.\n"
        "  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_a_code_span_closes_on_its_own_line() -> None:
    requirement = (
        "- **R1:** Returns `should\n  reject` as a name.\n"
        "  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_lone_backticks_across_a_setext_heading_do_not_pair() -> None:
    body = _body().replace(
        "- none\n\n## Implementation Plan",
        "A lone ` title\n===\nThe parser should reject `.\n\n## Implementation Plan",
    )

    assert contract_rule_problems(body, FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_lone_backticks_across_a_thematic_break_do_not_pair() -> None:
    body = _body().replace(
        "- none\n\n## Implementation Plan",
        "A lone `.\n***\nThe parser should reject `.\n\n## Implementation Plan",
    )

    assert contract_rule_problems(body, FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_lone_backticks_in_a_paragraph_and_following_quote_do_not_pair() -> None:
    body = _body().replace(
        "- none\n\n## Implementation Plan",
        "A lone `.\n> The parser should reject `.\n\n## Implementation Plan",
    )

    assert contract_rule_problems(body, FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_a_code_span_does_not_cross_marked_lines_in_a_block_quote() -> None:
    body = _body().replace(
        "- none\n\n## Implementation Plan",
        "> Returns `should\n> reject`.\n\n## Implementation Plan",
    )

    assert contract_rule_problems(body, FACTS) == [
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."'
    ]


def test_listed_words_inside_code_spans_pass() -> None:
    requirement = (
        "- **R1:** Returns `should` and ``literal ` as needed``.\n"
        "  - Pre: none\n  - Post: Returns `etc`.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == []


@pytest.mark.parametrize("text", ["as`token`needed", "as `token`needed", "sh`token`ould"])
def test_a_code_span_does_not_join_text_on_either_side(text: str) -> None:
    body = _body().replace("It returns 1.", f"It returns {text}.")

    assert contract_rule_problems(body, FACTS) == []


def test_a_whole_listed_word_can_border_a_code_span() -> None:
    body = _body().replace("It returns 1.", "It should`token`work.")

    assert [p.split('"')[1] for p in contract_rule_problems(body, FACTS)] == ["should"]


def test_an_invalid_new_directory_does_not_qualify_a_proof() -> None:
    body = _body(touchpoints="- new `tests/`").replace(
        "`tests/score/test_old.py`", "`tests/score/test_new.py`"
    )

    assert contract_rule_problems(body, FACTS) == [
        "blueprint: R1 Proof intent Post: test file tests/score/test_new.py "
        f"is not at merge base {'a' * 12} and is not a new touchpoint",
        'blueprint: touchpoint "- new `tests/`": new path already exists at merge base '
        f"{'a' * 12}; use edit",
    ]


def test_a_new_touchpoint_with_trailing_prose_does_not_qualify_a_proof() -> None:
    proof = "- R1: tests.\n  - Post: `tests/score/test_new.py` passes.\n  - On-violation: `uv run pytest` fails."
    problems = contract_rule_problems(
        _body(proof=proof, touchpoints="- edit `a.py`\n- new `tests/score/test_new.py` soon"),
        FACTS,
    )

    assert any("R1 Proof intent Post: test file tests/score/test_new.py" in p for p in problems)


def test_slashes_separate_controlled_words() -> None:
    body = _body().replace("It returns 1.", "It returns should/appropriate.")

    assert [problem.split('"')[1] for problem in contract_rule_problems(body, FACTS)] == [
        "should",
        "appropriate",
    ]


@pytest.mark.parametrize("reference", ["`README.md`", "`docs/Proof notes.md`"])
def test_a_document_reference_is_not_a_command(reference: str) -> None:
    body = _body().replace("`uv run pytest tests/score`", reference)

    assert contract_rule_problems(body, FACTS) == [
        _refusal(
            name="On-violation",
            spans=f"code spans {reference} match no proof form",
        )
    ]


def test_a_supplied_optional_proof_checks_its_test_file_when_on_violation_is_none() -> None:
    body = _body().replace("On-violation: It raises.", "On-violation: none")
    body = body.replace("`uv run pytest tests/score`", "`tests/score/test_missing.py::test_case`")

    assert contract_rule_problems(body, FACTS) == [
        "blueprint: R1 Proof intent On-violation: test file tests/score/test_missing.py::test_case "
        f"is not at merge base {'a' * 12} and is not a new touchpoint"
    ]


def test_a_test_path_with_whitespace_is_not_a_proof_reference() -> None:
    body = _body().replace("`uv run pytest tests/score`", "`tests/score/test missing.py`")

    assert contract_rule_problems(body, FACTS) == [
        _refusal(
            name="On-violation",
            spans="code spans `tests/score/test missing.py` match no proof form",
        )
    ]


def test_a_bare_test_path_outside_a_span_is_not_a_proof_reference() -> None:
    body = _body().replace("`uv run pytest tests/score`", "tests/score/test_old.py")

    assert contract_rule_problems(body, FACTS) == [_refusal(name="On-violation")]


@pytest.mark.parametrize("word", ["uv", "npm"])
def test_each_configured_command_program_is_a_proof_reference(word: str) -> None:
    body = _body().replace("`uv run pytest tests/score`", f"`{word} run x`")

    assert contract_rule_problems(body, FACTS) == []


@pytest.mark.parametrize(
    "span", ["`uvicorn app`", "`make test`", "`./run.sh`", "`uvx ruff`", "`orchestra x`"]
)
def test_a_span_that_starts_with_an_unlisted_word_is_not_a_command(span: str) -> None:
    body = _body().replace("`uv run pytest tests/score`", span)

    assert contract_rule_problems(body, FACTS) == [
        _refusal(name="On-violation", spans=f"code spans {span} match no proof form")
    ]


def test_a_backslash_escaped_backtick_opens_no_code_span() -> None:
    body = _body().replace("The module returns one.", "The module \\`should\\` return one.")

    assert [p.split('"')[1] for p in contract_rule_problems(body, FACTS)] == ["should"]


def test_a_double_backtick_span_holds_a_single_backtick() -> None:
    body = _body().replace("The module returns one.", "The module ``a ` should`` returns one.")

    assert contract_rule_problems(body, FACTS) == []


def test_an_escaped_backslash_allows_a_code_span() -> None:
    body = _body().replace("The module returns one.", r"The module \\`should` return one.")

    assert contract_rule_problems(body, FACTS) == []


def test_a_free_text_dependents_line_does_not_hide_a_later_absent_path() -> None:
    body = _body().replace(
        "### Open questions", "### Dependents\n\n- the docs\n- `gone.md`\n\n### Open questions"
    )

    problems = contract_rule_problems(body, FACTS)

    assert len(problems) == 2
    assert 'bad line: "- the docs"' in problems[0]
    assert "path gone.md is not at merge base" in problems[1]


def test_a_listed_word_inside_another_word_passes() -> None:
    requirement = (
        "- **R1:** Reads etcetera and shoulder.\n"
        "  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = "- R1: tests.\n  - Post: `tests/score/test_old.py` passes."

    assert contract_rule_problems(_body(requirement, proof), FACTS) == []


def test_open_questions_quote_the_first_open_line() -> None:
    questions = "- Which store?\n- Which base?"

    assert contract_rule_problems(_body(questions=questions), FACTS) == [
        'blueprint: ### Open questions must be none; first open line: "- Which store?"'
    ]


def test_a_longer_filename_does_not_match_a_test_file_prefix() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_old.py.bak` passes.\n"
        "  - On-violation: `tests/score/test_old.py` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == [
        _refusal(spans="code spans `tests/score/test_old.py.bak` match no proof form")
    ]


def test_a_single_word_backticked_command_is_a_proof() -> None:
    proof = "- R1: tests.\n  - Post: `npm` passes.\n  - On-violation: `npm` fails."

    assert contract_rule_problems(_body(proof=proof), FACTS) == []


def test_a_marker_in_the_entry_summary_is_not_a_nested_line() -> None:
    requirement = "- **R1:** - Pre: none\n  - Post: It returns 1.\n  - On-violation: It raises."

    assert contract_rule_problems(_body(requirement=requirement), FACTS) == [
        "blueprint: R1 is missing the Pre: line"
    ]


def test_a_new_directory_needs_its_own_parent() -> None:
    [problem] = contract_rule_problems(_body(touchpoints="- new `pkg/sub/`"), FACTS)

    assert "parent pkg/ is not at merge base" in problem


def test_a_new_file_needs_its_immediate_parent_declared() -> None:
    touchpoints = "- new `tests/fresh/`\n- new `tests/fresh/deeper/mod.py`"

    problems = contract_rule_problems(_body(touchpoints=touchpoints), FACTS)

    assert any("parent tests/fresh/deeper/ is not at merge base" in p for p in problems)


def test_a_new_directory_at_an_existing_file_is_refused() -> None:
    [problem] = contract_rule_problems(_body(touchpoints="- new `tests/score/test_old.py/`"), FACTS)

    assert "new path already exists" in problem


def test_a_directory_path_with_extra_trailing_slashes_is_refused() -> None:
    [problem] = contract_rule_problems(_body(touchpoints="- new `tests/score//`"), FACTS)

    assert "no empty, '.' or '..' segment" in problem


def test_a_dot_batch_target_covers_a_new_test_file() -> None:
    facts = RepoFacts(
        base=FACTS.base,
        merge_base=FACTS.merge_base,
        files=FACTS.files,
        directories=FACTS.directories,
        batch_directories=(".",),
        proof_forms=PROOF_FORMS,
    )

    assert contract_rule_problems(_body(touchpoints="- new `tests/score/test_new.py`"), facts) == []


def test_prose_around_a_backticked_path_is_not_a_dependents_list() -> None:
    body = _body().replace(
        "### Open questions", "### Dependents\n\nKeep `a.py` passing\n\n### Open questions"
    )

    assert any("### Dependents must be none" in p for p in contract_rule_problems(body, FACTS))


def test_every_repeated_on_violation_proof_line_is_checked() -> None:
    requirement = (
        "- **R1:** Returns one.\n  - Pre: none\n  - Post: Returns 1.\n  - On-violation: none"
    )
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_old.py` passes.\n"
        "  - On-violation: `uv run pytest tests/score` fails.\n"
        "  - On-violation: `tests/score/test_gone.py` fails."
    )

    assert contract_rule_problems(_body(requirement, proof), FACTS) == [
        "blueprint: R1 Proof intent On-violation: test file tests/score/test_gone.py "
        "is not at merge base aaaaaaaaaaaa and is not a new touchpoint"
    ]


def test_a_new_directory_with_an_absent_parent_does_not_credit_a_proof() -> None:
    proof = "- R1: tests.\n  - Post: `tests/missing/sub/test_x.py` passes."
    problems = contract_rule_problems(
        _body(proof=proof, touchpoints="- new `tests/missing/sub/`"), FACTS
    )

    assert (
        "blueprint: R1 Proof intent Post: test file tests/missing/sub/test_x.py "
        "is not at merge base aaaaaaaaaaaa and is not a new touchpoint"
    ) in problems


def test_a_dependent_directory_without_a_trailing_slash_exists() -> None:
    body = _body().replace(
        "### Open questions", "### Dependents\n\n- `tests/score`\n\n### Open questions"
    )

    assert contract_rule_problems(body, FACTS) == []


def test_a_custom_test_path_pattern_accepts_a_matching_test_file() -> None:
    facts = _facts(
        files=frozenset({"src/foo.test.ts", "a.py"}),
        proof_forms=ProofForms(test_paths=("src/**/*.test.ts",)),
    )
    proof = (
        "- R1: tests.\n"
        "  - Post: `src/foo.test.ts` passes.\n"
        "  - On-violation: `src/foo.test.ts::case` fails."
    )

    assert contract_rule_problems(_body(proof=proof), facts) == []


def test_a_default_test_path_accepts_a_node_and_a_file_under_a_new_directory() -> None:
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/fresh/test_deep.py::test_case` passes.\n"
        "  - On-violation: `tests/score/test_old.py` fails."
    )

    assert (
        contract_rule_problems(_body(proof=proof, touchpoints="- new `tests/fresh/`"), FACTS) == []
    )


def test_a_path_outside_the_configured_test_patterns_is_refused() -> None:
    facts = _facts(
        proof_forms=ProofForms(
            test_paths=("src/**/*.test.ts",),
            check_ids=PROOF_FORMS.check_ids,
            programs=PROOF_FORMS.programs,
        )
    )
    proof = (
        "- R1: tests.\n"
        "  - Post: `tests/score/test_old.py` passes.\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(_body(proof=proof), facts) == [
        _refusal(
            spans="code spans `tests/score/test_old.py` match no proof form",
            patterns="src/**/*.test.ts",
        )
    ]


def test_go_test_proof_matches_a_go_test_check() -> None:
    facts = _facts(
        proof_forms=ProofForms(
            programs=frozenset(command_programs("go test ./...")),
        )
    )
    body = _body().replace("`uv run pytest tests/score`", "`go test ./pkg/...`")

    assert contract_rule_problems(body, facts) == []


def test_command_programs_reads_parts_and_skips_cd_and_assignments() -> None:
    assert command_programs("go test ./... && cd web && FOO=bar pnpm test") == ("go", "pnpm")
    assert command_programs("cd web && pnpm test") == ("pnpm",)
    assert command_programs("FOO=1 BAR=2 go test ./...") == ("go",)
    assert command_programs('echo "a && b" && go test') == ("echo", "go")
    assert command_programs('x "unbalanced') == ()


def test_a_proof_command_reads_assignment_and_cd_parts_like_a_check() -> None:
    facts = _facts(
        proof_forms=ProofForms(programs=frozenset(command_programs("cd web && pnpm test")))
    )
    for command in ("pnpm test -- x", "cd web && pnpm test -- x", "FOO=1 pnpm test"):
        body = _body().replace("`uv run pytest tests/score`", f"`{command}`")
        assert contract_rule_problems(body, facts) == []


def test_a_command_with_an_unlisted_program_or_broken_quotes_is_refused() -> None:
    facts = _facts(proof_forms=ProofForms(programs=frozenset({"go"})))
    for command in ("cargo test", 'npm "test'):
        body = _body().replace("`uv run pytest tests/score`", f"`{command}`")
        assert contract_rule_problems(body, facts) == [
            _refusal(
                name="On-violation",
                spans=f"code spans `{command}` match no proof form",
                programs="allowed programs: go",
            )
        ]


def test_pytest_is_refused_when_no_check_uses_it() -> None:
    facts = _facts(proof_forms=ProofForms(programs=frozenset()))
    body = _body().replace("`uv run pytest tests/score`", "`pytest tests/score`")

    assert contract_rule_problems(body, facts) == [
        _refusal(
            name="On-violation",
            spans="code spans `pytest tests/score` match no proof form",
            programs="no check runs a command",
        )
    ]


def test_a_check_id_is_a_proof_and_an_unknown_id_is_refused() -> None:
    wide = _facts(
        proof_forms=ProofForms(
            test_paths=("**",),
            check_ids=frozenset({"unit"}),
            programs=frozenset({"uv"}),
        )
    )
    accepted = _body().replace("`uv run pytest tests/score`", "`unit`")
    assert contract_rule_problems(accepted, wide) == []
    facts = _facts(
        proof_forms=ProofForms(
            check_ids=frozenset({"unit"}),
            programs=frozenset({"uv"}),
        )
    )
    refused = _body().replace("`uv run pytest tests/score`", "`other`")
    assert contract_rule_problems(refused, facts) == [
        _refusal(
            name="On-violation",
            spans="code spans `other` match no proof form",
            programs="allowed programs: uv",
        )
    ]


def test_refusal_text_names_every_code_span_patterns_and_sorted_programs() -> None:
    facts = _facts(
        proof_forms=ProofForms(
            test_paths=("src/**/*.test.ts", "tests/**/*.py"),
            check_ids=frozenset({"unit"}),
            programs=frozenset({"uv", "npm"}),
        )
    )
    proof = (
        "- R1: tests.\n"
        "  - Post: `README.md` and `make test` fail.\n"
        "  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(_body(proof=proof), facts) == [
        "blueprint: R1 Proof intent Post: code spans `README.md`, `make test` match no "
        "proof form; test path patterns: src/**/*.test.ts, tests/**/*.py; "
        "allowed programs: npm, uv; a check ID from [checks] is also allowed"
    ]


def test_refusal_for_a_line_without_a_code_span_names_the_allowed_forms() -> None:
    proof = (
        "- R1: tests.\n  - Post: it works.\n  - On-violation: `uv run pytest tests/score` fails."
    )

    assert contract_rule_problems(_body(proof=proof), FACTS) == [
        "blueprint: R1 Proof intent Post: the line has no code span; "
        "test path patterns: tests/**/*.py; allowed programs: npm, uv; "
        "a check ID from [checks] is also allowed"
    ]
