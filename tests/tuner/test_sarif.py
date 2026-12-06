from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.tuner.evidence.sarif import (
    Baseline,
    BaselineEntry,
    Finding,
    SarifError,
    baseline_of,
    baseline_path,
    compare,
    load_baseline,
    parse_sarif,
    render_baseline,
)

PLACEHOLDER = {"matchBasedId/v1": "requires login"}
SOURCES = ["fingerprints", "partialFingerprints", "snippet"]


def result(
    rule: str = "no-print",
    uri: str = "a.py",
    line: object = 1,
    snippet: str | None = "print(1)",
    **extra: object,
) -> dict[str, object]:
    region: dict[str, object] = {"startLine": line}
    if snippet is not None:
        region["snippet"] = {"text": snippet}
    location = {"physicalLocation": {"artifactLocation": {"uri": uri}, "region": region}}
    return {"ruleId": rule, "locations": [location], **extra}


def sourced(source: str, line: int = 1, value: str = "abc") -> dict[str, object]:
    if source == "snippet":
        return result(line=line, snippet=value)
    return {**result(line=line), source: {"id/v1": value}}


def document(*runs: list[dict[str, object]]) -> str:
    return json.dumps({"version": "2.1.0", "runs": [{"results": results} for results in runs]})


def parsed(*results: dict[str, object]) -> tuple[Finding, ...]:
    findings = parse_sarif(document(list(results)))
    assert len(findings) == len(results)
    return findings


def prints(*results: dict[str, object]) -> list[str]:
    return [finding.fingerprint for finding in parsed(*results)]


def one(item: dict[str, object]) -> str:
    return prints(item)[0]


def test_fingerprint_parse_reports_rule_path_and_line() -> None:
    (finding,) = parsed(result(rule="r1", uri="pkg/a.py", line=7))
    assert (finding.rule, finding.path, finding.line) == ("r1", "pkg/a.py", 7)
    assert finding.fingerprint


@pytest.mark.parametrize("source", ["fingerprints", "partialFingerprints"])
def test_fingerprint_from_the_tool_ignores_the_snippet(source: str) -> None:
    def marked(snippet: str, value: str) -> str:
        return one({**result(snippet=snippet), source: {"id/v1": value}})

    before = marked("print(1)", "abc")
    assert marked("print(2)", "abc") == before
    assert marked("print(1)", "xyz") != before


def test_fingerprint_order_prefers_fingerprints_over_partial_fingerprints() -> None:
    def pair(full: str, partial: str) -> str:
        return one(result(fingerprints={"id": full}, partialFingerprints={"id": partial}))

    assert pair("abc", "p1") == pair("abc", "p2")
    assert pair("abc", "p1") != pair("xyz", "p1")


def test_fingerprint_fallback_normalizes_snippet_whitespace() -> None:
    assert one(result(snippet="  call( a,\n\t b )  ")) == one(result(snippet="call( a, b )"))


@pytest.mark.parametrize(
    "changed", [result(rule="other"), result(uri="b.py"), result(snippet="print(2)")]
)
def test_fingerprint_fallback_covers_rule_path_and_snippet(changed: dict[str, object]) -> None:
    assert one(changed) != one(result())


@pytest.mark.parametrize("source", ["fingerprints", "partialFingerprints"])
def test_fingerprint_placeholder_on_every_result_keeps_findings_distinct(source: str) -> None:
    snippets = ["print(1)", "print(2)", "print(3)"]
    marked = prints(
        *[
            {**result(line=line, snippet=text), source: PLACEHOLDER}
            for line, text in enumerate(snippets, 1)
        ]
    )
    assert len(set(marked)) == 3
    assert marked == prints(
        *[result(line=line, snippet=text) for line, text in enumerate(snippets, 1)]
    )


def test_fingerprint_placeholder_falls_through_to_partial_fingerprints() -> None:
    def marked(snippet: str) -> str:
        return one(
            result(snippet=snippet, fingerprints=PLACEHOLDER, partialFingerprints={"id": "abc"})
        )

    assert marked("print(1)") == marked("print(2)")


def test_fingerprint_placeholder_key_is_dropped_from_a_map() -> None:
    mixed = one(result(fingerprints={**PLACEHOLDER, "other/v1": "abc"}))
    assert mixed == one(result(fingerprints={"other/v1": "abc"}))
    assert mixed != one(result(fingerprints={"other/v1": "xyz"}))


def test_fingerprint_map_serializes_in_sorted_key_order() -> None:
    forward = one(result(fingerprints={"a": "1", "b": "2"}))
    assert one(result(fingerprints={"b": "2", "a": "1"})) == forward
    assert one(result(fingerprints={"a": "2", "b": "1"})) != forward


@pytest.mark.parametrize("source", SOURCES)
def test_fingerprint_survives_a_line_move(source: str) -> None:
    before = prints(sourced(source, line=3), sourced(source, line=9))
    assert prints(sourced(source, line=40), sourced(source, line=90)) == before


@pytest.mark.parametrize("source", SOURCES)
def test_fingerprint_numbers_identical_findings_so_an_added_copy_is_new(source: str) -> None:
    old = parsed(sourced(source, line=1), sourced(source, line=5))
    assert len({finding.fingerprint for finding in old}) == 2
    grown = parsed(sourced(source, line=1), sourced(source, line=5), sourced(source, line=9))
    assert len({finding.fingerprint for finding in grown}) == 3
    comparison = compare(grown, baseline_of("lint", old))
    assert [finding.line for finding in comparison.new] == [9]
    assert comparison.stale == ()


def test_fingerprint_occurrence_follows_line_order_not_report_order() -> None:
    ordered = parsed(result(line=1), result(line=5))
    reversed_report = parsed(result(line=5), result(line=1))
    assert {f.line: f.fingerprint for f in reversed_report} == {
        f.line: f.fingerprint for f in ordered
    }


@pytest.mark.parametrize("other", [result(uri="b.py"), result(rule="other")])
def test_fingerprint_equal_tool_values_stay_distinct_across_file_and_rule(
    other: dict[str, object],
) -> None:
    shared = {"fingerprints": {"id": "abc"}}
    first, second = prints({**result(), **shared}, {**other, **shared})
    assert first != second
    assert second == one({**other, **shared})


def test_fingerprint_parse_reads_every_run_and_numbers_across_runs() -> None:
    findings = parse_sarif(document([result(line=1)], [result(line=5), result(uri="b.py")]))
    assert len(findings) == 3
    assert len({finding.fingerprint for finding in findings}) == 3


def test_fingerprint_from_the_tool_needs_no_location() -> None:
    (finding,) = parsed({"ruleId": "r1", "fingerprints": {"id": "abc"}})
    assert (finding.path, finding.line) == ("", 0)


def test_fingerprint_parse_accepts_a_successful_empty_run() -> None:
    run = {"invocations": [{"executionSuccessful": True}], "results": []}
    assert parse_sarif(json.dumps({"version": "2.1.0", "runs": [run]})) == ()


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"fingerprints": {"id": "abc"}}, "rule"),
        (result(rule=""), "rule"),
        (result(snippet=None), "fingerprint"),
        (result(snippet="  \n "), "fingerprint"),
        (result(snippet=None, fingerprints=PLACEHOLDER), "fingerprint"),
        (result(uri=""), "fingerprint"),
        ({"ruleId": "r1"}, "fingerprint"),
        (result(fingerprints={"id": 3}), "fingerprints"),
        (result(fingerprints=["abc"]), "fingerprints"),
        (result(line="3"), "startLine"),
    ],
)
def test_fingerprint_parse_rejects_a_bad_result(item: dict[str, object], message: str) -> None:
    with pytest.raises(SarifError, match=message):
        parse_sarif(document([item]))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "object"),
        ('{"version": "2.1.0"}', "runs"),
        ('{"version": "2.1.0", "runs": {}}', "runs"),
        ('{"version": "2.1.0", "runs": []}', "runs is empty"),
        ('{"runs": []}', "version"),
        ('{"version": "2.0.0", "runs": []}', "version"),
        ('{"version": "2.1.0", "runs": [1]}', "run"),
        ('{"version": "2.1.0", "runs": [{}]}', "results"),
        ('{"version": "2.1.0", "runs": [{"results": {}}]}', "results"),
        ('{"version": "2.1.0", "runs": [{"results": [1]}]}', "result"),
        ('{"version": "2.1.0", "runs": [{"results": [], "invocations": {}}]}', "invocations"),
        (
            '{"version": "2.1.0", "runs": [{"results": []},'
            ' {"results": [], "invocations": [{"executionSuccessful": false}]}]}',
            "executionSuccessful",
        ),
    ],
)
def test_fingerprint_parse_rejects_bad_sarif(text: str, message: str) -> None:
    with pytest.raises(SarifError, match=message):
        parse_sarif(text)


@pytest.mark.parametrize("text", ["", "{", "not json"])
def test_fingerprint_parse_rejects_text_that_is_not_json(text: str) -> None:
    with pytest.raises(ValueError):
        parse_sarif(text)


def store(root: Path, text: str, check: str = "lint") -> None:
    directory = root / ".tuner" / "baselines"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{check}.json").write_text(text, encoding="utf-8")


ENTRIES = {"bbb:1": BaselineEntry("r2", "b.py"), "aaa:1": BaselineEntry("r1", "a.py")}
RENDERED = """{
  "check": "lint",
  "fingerprints": {
    "aaa:1": {
      "path": "a.py",
      "rule": "r1"
    },
    "bbb:1": {
      "path": "b.py",
      "rule": "r2"
    }
  },
  "version": 1
}
"""


def test_baseline_lives_under_tuner_baselines(tmp_path: Path) -> None:
    assert baseline_path(tmp_path, "lint") == tmp_path / ".tuner" / "baselines" / "lint.json"


@pytest.mark.parametrize("check", ["", ".", "..", "../lint", "a/b", "/etc/lint", "a\\b", "a\0b"])
def test_baseline_check_id_cannot_escape_the_directory(tmp_path: Path, check: str) -> None:
    with pytest.raises(SarifError, match="check id"):
        baseline_path(tmp_path, check)
    with pytest.raises(SarifError, match="check id"):
        load_baseline(tmp_path, check)


def test_baseline_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_baseline(tmp_path, "lint") == Baseline("lint", {})


def test_baseline_renders_sorted_stable_bytes() -> None:
    assert render_baseline(Baseline("lint", ENTRIES)) == RENDERED
    assert render_baseline(Baseline("lint", dict(sorted(ENTRIES.items())))) == RENDERED


def test_baseline_loads_what_it_renders(tmp_path: Path) -> None:
    store(tmp_path, RENDERED)
    assert load_baseline(tmp_path, "lint") == Baseline("lint", ENTRIES)


def test_baseline_of_findings_records_rule_and_path() -> None:
    findings = [Finding("aaa:1", "r1", "a.py", 3), Finding("bbb:1", "r2", "b.py", 8)]
    assert baseline_of("lint", findings) == Baseline("lint", ENTRIES)


def test_baseline_of_another_check_is_an_error(tmp_path: Path) -> None:
    store(tmp_path, RENDERED, check="types")
    with pytest.raises(SarifError, match="lint"):
        load_baseline(tmp_path, "types")


def baseline_text(**changes: object) -> str:
    return json.dumps({"version": 1, "check": "lint", "fingerprints": {}, **changes})


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "object"),
        ('{"check": "lint", "fingerprints": {}}', "version"),
        (baseline_text(version=2), "version"),
        (baseline_text(version=True), "version"),
        (baseline_text(check=None), "check"),
        ('{"version": 1, "check": "lint"}', "fingerprints"),
        (baseline_text(fingerprints=[]), "fingerprints"),
        (baseline_text(fingerprints={"a": "r1"}), "object"),
        (baseline_text(fingerprints={"a": {"rule": "r1"}}), "path"),
        (baseline_text(fingerprints={"a": {"path": "a.py"}}), "rule"),
        (baseline_text(fingerprints={"a": {"rule": 1, "path": "a.py"}}), "rule"),
    ],
)
def test_baseline_malformed_file_is_an_error(tmp_path: Path, text: str, message: str) -> None:
    store(tmp_path, text)
    with pytest.raises(SarifError, match=message):
        load_baseline(tmp_path, "lint")


@pytest.mark.parametrize("text", ["", "{"])
def test_baseline_file_that_is_not_json_is_an_error(tmp_path: Path, text: str) -> None:
    store(tmp_path, text)
    with pytest.raises(ValueError):
        load_baseline(tmp_path, "lint")


def test_baseline_compare_returns_new_findings_and_stale_entries() -> None:
    kept = Finding("aaa:1", "r1", "a.py", 30)
    added = Finding("ccc:1", "r3", "c.py", 2)
    comparison = compare([kept, added], Baseline("lint", ENTRIES))
    assert comparison.new == (added,)
    assert comparison.stale == ("bbb:1",)


def test_baseline_compare_against_an_empty_baseline_makes_all_findings_new() -> None:
    findings = (Finding("aaa:1", "r1", "a.py", 3),)
    assert compare(findings, Baseline("lint", {})).new == findings
