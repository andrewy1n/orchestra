from __future__ import annotations

from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.composer.architecture import (
    ArchitectureMatch,
    match_architecture_for_paths,
    path_matches_prefix,
)
from orchestra.composer.records import ARCHITECTURE_DECISION, COMPONENT, INTERFACE
from orchestra.score.planning.standing_constraint import (
    StandingConstraint,
    read_standing_constraint,
    render_standing_constraint,
)
from orchestra.views.architecture import (
    render_architecture_context,
    render_architecture_context_with_constraints,
)

CONSTRAINT = "score:standing-constraint"
MATCHED_PATHS = ("./orchestra/canon/schema.py", "dashboard\\frontend\\src\\App.svelte")


def _names(values: list[str]) -> list[JsonValue]:
    return list(values)


def _record(
    record_type: str,
    subject: str,
    payload: JsonObject,
    body: str,
    record_id: str,
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "body": body,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "r",
        "recorded_at": "2026-01-01T00:00:00Z",
    }


def _component(
    name: str,
    prefixes: list[str],
    area: str = "composer",
    responsibility: str = "",
) -> Record:
    text = responsibility or f"Owns {name}."
    return _record(
        COMPONENT,
        name,
        {"area": area, "module_prefixes": _names(prefixes)},
        f"## Responsibility\n{text}",
        f"component-{name}",
    )


def _interface(name: str, connects: list[str], provides: str) -> Record:
    return _record(
        INTERFACE,
        name,
        {"connects": _names(connects)},
        f"## Provides\n{provides}",
        f"interface-{name}",
    )


def _decision(
    title: str,
    affects: list[str],
    rationale: str,
    status: str = "accepted",
    enforced_by: list[str] | None = None,
) -> Record:
    payload: JsonObject = {"status": status, "affects": _names(affects)}
    if enforced_by is not None:
        payload["enforced_by"] = _names(enforced_by)
    return _record(
        ARCHITECTURE_DECISION,
        title,
        payload,
        f"## Rationale\n{rationale}",
        f"decision-{title}",
    )


def _constraint(
    name: str,
    targets: list[str],
    rule: str,
    check: str,
    area: str = "composer",
    retired: bool = False,
) -> Record:
    payload: JsonObject = {
        "area": area,
        "rule": rule,
        "check": check,
        "targets": _names(targets),
    }
    if retired:
        payload["retired"] = True
    return _record(CONSTRAINT, name, payload, "## Basis\nWhy.", f"constraint-{name}")


def _architecture_records() -> list[Record]:
    return [
        _component(
            "canon",
            ["orchestra.canon", "orchestra.canon.store"],
            responsibility="Store records.",
        ),
        _component("views", ["orchestra.views"], responsibility="Render views."),
        _component(
            "dashboard",
            ["dashboard/frontend"],
            area="dashboard",
            responsibility="Render the UI.",
        ),
        _component("score", ["orchestra.score"], area="score", responsibility="Plan work."),
        _component("extra", ["orchestra.canon_extra"], responsibility="Nearby name."),
        _interface("read-api", ["canon", "views"], "Typed reads."),
        _interface("ui-api", ["dashboard"], "Browser UI."),
        _interface("plan-api", ["score"], "Planning."),
        _decision(
            "Typed records",
            ["canon", "read-api"],
            "Shape errors early.",
            enforced_by=["typed-reads"],
        ),
        _decision(
            "Prefix ownership",
            ["canon", "dashboard"],
            "Paths name owners.",
            status="proposed",
        ),
        _decision("UI stays thin", ["ui-api"], "The browser is a client."),
        _decision("Score stays separate", ["score"], "Different package."),
        _decision("Extra rule", ["extra"], "Not this one."),
        _constraint(
            "typed-reads",
            ["canon"],
            "Reads stay typed.",
            "pytest tests/canon",
        ),
        _constraint(
            "ui-boundary",
            ["dashboard", "ui-api"],
            "UI stays in frontend.",
            "lint-imports",
            area="dashboard",
        ),
        _constraint("old-rule", ["canon"], "Gone.", "false", retired=True),
        _constraint(
            "score-rule",
            ["score"],
            "Plans stay small.",
            "true",
            area="score",
        ),
    ]


def test_dotted_python_prefix_matches_package_files() -> None:
    prefix = "orchestra.canon"
    assert path_matches_prefix("orchestra/canon/schema.py", prefix)
    assert path_matches_prefix("orchestra/canon/__init__.py", prefix)
    assert path_matches_prefix("src/orchestra/canon/validation.py", prefix)
    assert path_matches_prefix("./orchestra/canon/cli.py", prefix)
    assert not path_matches_prefix("orchestra/canon_extra/x.py", prefix)
    assert not path_matches_prefix("orchestra/score/x.py", prefix)


def test_path_prefix_matches_directory_and_exact_path() -> None:
    prefix = "dashboard/frontend"
    assert path_matches_prefix("dashboard/frontend/src/App.svelte", prefix)
    assert path_matches_prefix("dashboard/frontend", prefix)
    assert not path_matches_prefix("dashboard/frontend2/x.ts", prefix)


def test_empty_path_or_prefix_does_not_match() -> None:
    assert not path_matches_prefix("", "orchestra.canon")
    assert not path_matches_prefix("orchestra/canon/schema.py", "")
    assert not path_matches_prefix("", "")
    assert not path_matches_prefix("/", "orchestra.canon")
    assert not path_matches_prefix("orchestra/canon/schema.py", "/")
    assert not path_matches_prefix("./", "./")


def test_slashes_are_normalized_before_matching() -> None:
    assert path_matches_prefix("orchestra\\canon\\schema.py", ".\\orchestra.canon")
    assert path_matches_prefix("/dashboard/frontend/src/App.svelte", "/dashboard/frontend/")
    assert path_matches_prefix("dashboard/frontend/", "dashboard/frontend")


def test_match_architecture_for_paths_selects_connected_records() -> None:
    records = _architecture_records()
    match = match_architecture_for_paths(records, MATCHED_PATHS)

    by_component = {component.name: component for component in match.components}
    assert list(by_component) == ["canon", "dashboard"]
    assert by_component["canon"].area == "composer"
    assert by_component["canon"].module_prefixes == ("orchestra.canon", "orchestra.canon.store")
    assert by_component["canon"].responsibility == "Store records."
    assert by_component["dashboard"].area == "dashboard"
    assert by_component["dashboard"].module_prefixes == ("dashboard/frontend",)
    assert by_component["dashboard"].responsibility == "Render the UI."

    by_interface = {interface.name: interface for interface in match.interfaces}
    assert list(by_interface) == ["read-api", "ui-api"]
    assert by_interface["read-api"].connects == ("canon", "views")
    assert by_interface["read-api"].provides == "Typed reads."
    assert by_interface["ui-api"].connects == ("dashboard",)
    assert by_interface["ui-api"].provides == "Browser UI."

    by_title = {decision.title: decision for decision in match.decisions}
    assert list(by_title) == ["Prefix ownership", "Typed records", "UI stays thin"]
    assert by_title["Prefix ownership"].status == "proposed"
    assert by_title["Prefix ownership"].rationale == "Paths name owners."
    assert by_title["Typed records"].status == "accepted"
    assert by_title["Typed records"].rationale == "Shape errors early."
    assert by_title["UI stays thin"].status == "accepted"
    assert by_title["UI stays thin"].rationale == "The browser is a client."

    assert [record["subject"] for record in match.constraints] == ["typed-reads", "ui-boundary"]
    assert all(record["payload"].get("retired") is not True for record in match.constraints)
    assert any(
        record["subject"] == "old-rule" and record["payload"].get("retired") is True
        for record in records
    )


def test_match_architecture_for_paths_is_empty_without_a_match() -> None:
    records = _architecture_records()
    empty = ArchitectureMatch((), (), (), ())
    assert match_architecture_for_paths(records, []) == empty
    assert match_architecture_for_paths(records, ["orchestra/tuner/x.py"]) == empty
    assert match_architecture_for_paths(records, ["dashboard/frontend2/x.ts"]) == empty
    broken = _record(COMPONENT, "broken", {}, "", "broken")
    assert match_architecture_for_paths([broken], []) == empty


def test_render_architecture_context_includes_matched_sections() -> None:
    text = render_architecture_context(_architecture_records(), MATCHED_PATHS)
    assert text == (
        "### Components\n"
        "\n"
        "- **canon** (area: composer; prefixes: orchestra.canon, orchestra.canon.store): "
        "Store records.\n"
        "- **dashboard** (area: dashboard; prefixes: dashboard/frontend): Render the UI.\n"
        "\n"
        "### Interfaces\n"
        "\n"
        "- **read-api** (connects: canon, views): Typed reads.\n"
        "- **ui-api** (connects: dashboard): Browser UI.\n"
        "\n"
        "### Architectural Decisions\n"
        "\n"
        "- **Prefix ownership** (proposed): Paths name owners.\n"
        "- **Typed records** (accepted): Shape errors early.\n"
        "- **UI stays thin** (accepted): The browser is a client.\n"
        "\n"
        "### Standing Constraints\n"
        "\n"
        "- **typed-reads** (area: composer): Reads stay typed.\n"
        "  Check: pytest tests/canon\n"
        "  Basis: Why.\n"
        "- **ui-boundary** (area: dashboard): UI stays in frontend.\n"
        "  Check: lint-imports\n"
        "  Basis: Why."
    )


def test_render_architecture_context_omits_empty_sections() -> None:
    records = [_component("solo", ["pkg.solo"])]
    text = render_architecture_context(records, ["pkg/solo/mod.py"])
    assert text == "### Components\n\n- **solo** (area: composer; prefixes: pkg.solo): Owns solo."
    assert "### Interfaces" not in text
    assert "### Architectural Decisions" not in text
    assert "### Standing Constraints" not in text


def test_render_architecture_context_is_empty_when_nothing_matches() -> None:
    records = _architecture_records()
    assert render_architecture_context(records, []) == ""
    assert render_architecture_context(records, ["orchestra/tuner/x.py"]) == ""


def test_render_architecture_context_with_constraints_returns_matched_ids() -> None:
    records = _architecture_records()
    text, ids = render_architecture_context_with_constraints(records, MATCHED_PATHS)
    assert text == render_architecture_context(records, MATCHED_PATHS)
    assert ids == frozenset({"constraint-typed-reads", "constraint-ui-boundary"})
    empty_text, empty_ids = render_architecture_context_with_constraints(records, [])
    assert empty_text == ""
    assert empty_ids == frozenset()
    solo = [_component("solo", ["pkg.solo"])]
    solo_text, solo_ids = render_architecture_context_with_constraints(solo, ["pkg/solo/mod.py"])
    assert solo_text == render_architecture_context(solo, ["pkg/solo/mod.py"])
    assert solo_ids == frozenset()


def test_render_standing_constraint_formats_rule_check_and_basis() -> None:
    rendered = render_standing_constraint(
        read_standing_constraint(
            _constraint("typed-reads", ["canon"], "Reads stay typed.", "pytest tests/canon")
        )
    )
    assert rendered == "\n".join(
        [
            "- **typed-reads** (area: composer): Reads stay typed.",
            "  Check: pytest tests/canon",
            "  Basis: Why.",
        ]
    )
    multiline = _record(
        CONSTRAINT,
        "wrapped",
        {
            "area": "composer",
            "rule": "Stay narrow.",
            "check": "ruff",
            "targets": _names(["canon"]),
        },
        "## Basis\n\nFirst reason.\nSecond reason.\n",
        "constraint-wrapped",
    )
    assert render_standing_constraint(read_standing_constraint(multiline)) == "\n".join(
        [
            "- **wrapped** (area: composer): Stay narrow.",
            "  Check: ruff",
            "  Basis: First reason.",
            "  Second reason.",
        ]
    )
    plain = StandingConstraint(
        id="constraint-plain",
        name="plain",
        area="composer",
        rule="No basis.",
        check="true",
        basis="",
    )
    assert render_standing_constraint(plain) == "\n".join(
        [
            "- **plain** (area: composer): No basis.",
            "  Check: true",
        ]
    )
