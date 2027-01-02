"""Pin the flags accepted by every `orchestra` and `canon` subcommand."""

from __future__ import annotations

import contextlib
import io
import re
from pathlib import Path

import pytest
from deliver_support import PHASE, make_world

from orchestra import cli
from orchestra.stage import deliver
from tests.interfaces.interfaces_support import ENTRY_POINTS

ORCHESTRA_FLAGS: dict[str, tuple[str, ...]] = {
    "": (),
    "handoff": ("--effort",),
    "view": (
        "--area",
        "--component",
        "--delivered",
        "--dismissed",
        "--effort",
        "--interface",
        "--json",
        "--label",
        "--phase",
        "--revision",
    ),
    "brief": (),
    "dev": (),
    "dev up": ("--cwd", "--json"),
    "dev status": ("--cwd", "--json"),
    "dev logs": ("--cwd", "--json"),
    "dev reset": ("--cwd", "--json"),
    "dev down": ("--cwd", "--json"),
    "dev doctor": ("--cwd", "--json"),
    "deliver": (),
    "deliver cancel": ("--cwd", "--run-id"),
    "deliver poll": ("--cwd", "--run-id", "--wait"),
    "deliver resolve": ("--cwd",),
    "deliver merge": ("--cancel", "--cwd", "--head"),
    "deliver milestone": (
        "--cancel",
        "--cwd",
        "--exclude",
        "--foreground",
        "--parallel",
        "--poll",
        "--prefer",
        "--runner",
        "--wait",
    ),
    "deliver queue": (),
    "deliver queue add": ("--cwd", "--phase", "--position"),
    "deliver queue remove": ("--cwd", "--finished", "--phase"),
    "deliver queue list": ("--cwd",),
    "deliver queue start": ("--cwd", "--exclude", "--parallel", "--prefer", "--runner", "--until"),
    "deliver queue poll": ("--cwd", "--wait"),
    "deliver queue cancel": ("--cwd",),
    "deliver run": ("--cwd", "--exclude", "--prefer", "--refresh-settings", "--runner"),
    "deliver start": ("--cwd", "--exclude", "--prefer", "--refresh-settings", "--runner"),
    "hook-start": ("--claude", "--cursor"),
    "hook-stop": ("--claude", "--cursor"),
    "hook-edit": ("--claude", "--cursor", "--opencode"),
    "status": ("--count",),
    "metrics": (),
    "metrics phases": ("--effort", "--json"),
    "metrics repairs": ("--since",),
    "metrics compare": ("--first", "--json"),
    "plugins": (),
    "plugins list": ("--format", "--scope"),
    "workflow": (),
    "workflow brief": ("--cwd", "--json", "--skill", "--store"),
    "verify": (),
    "verify verdict": ("--at", "--base", "--cwd", "--provenance", "--require-trail"),
    "verify runner-template": (),
    "verify attest": (),
    "verify attest emit": ("--input", "--key"),
    "verify attest verify": ("--allowlist", "--commit", "--input", "--manifest-hash"),
    "verify lint": (),
    "verify lint no-assert": (),
    "verify lint new-skips": ("--base", "--cwd", "--head"),
    "verify lint claims": ("--cwd",),
    "verify claim": (),
    "verify claim add": ("--cwd", "--id", "--test", "--text"),
    "verify freeze": ("--cwd",),
    "verify audit": (
        "--base",
        "--cwd",
        "--head",
        "--max-mutants",
        "--mutants",
        "--probes",
        "--require-trail",
        "--test",
    ),
    "verify trail": ("--claim", "--cwd", "--technique"),
    "verify bind": ("--base", "--claim", "--cwd", "--head", "--observation"),
    "verify ingest": ("--bundle", "--commit", "--cwd", "--store"),
    "verify unbind": ("--cwd", "--id"),
    "verify recheck": ("--claim", "--cwd"),
    "verify assertion-red": (),
    "install": (
        "--all",
        "--copy",
        "--dry-run",
        "--global",
        "--home",
        "--interactive",
        "--list",
        "--non-interactive",
        "--only",
        "--scope",
        "--uninstall",
        "--yes",
        "-l",
        "-y",
    ),
    "sessions": (),
    "sessions report": ("--records",),
    "sessions aggregate": (),
    "settings": (),
    "settings describe": ("--cwd", "--revision"),
    "settings providers": ("--cwd", "--revision"),
    "settings validate": ("--changes-file", "--cwd", "--revision", "--scope"),
    "settings preview": ("--changes-file", "--cwd", "--revision", "--scope"),
    "settings apply": (
        "--changes-file",
        "--cwd",
        "--expected-revision",
        "--revision",
        "--scope",
    ),
    "settings reset": ("--cwd", "--expected-revision", "--revision", "--scope"),
    "review-brief": ("--base", "--cwd", "--out", "--phase", "--phase-head", "--store"),
    "repair-brief": (
        "--cwd",
        "--failures-file",
        "--lane",
        "--out",
        "--phase",
        "--requirements",
        "--store",
        "--touches",
    ),
    "repair": (),
    "repair approve-exception": ("--cwd", "--json", "--reason", "--store"),
    "repair open": (
        "--area",
        "--cause",
        "--cwd",
        "--effort",
        "--expected",
        "--json",
        "--observed",
        "--proof",
        "--regression-test",
        "--repro",
        "--slug",
        "--source",
        "--store",
    ),
    "repair prove": ("--cwd", "--json", "--phase", "--repair", "--store"),
    "repair reproduce": ("--command", "--cwd", "--json", "--store", "--test"),
    "repair resolve": ("--cwd", "--duplicate-of", "--json", "--reason", "--resolution", "--store"),
    "repair sign-off": ("--cwd", "--json", "--phase", "--reason", "--store"),
    "repair plan": (
        "--contract-contradiction",
        "--cwd",
        "--failures-file",
        "--json",
        "--max-rounds",
        "--phase",
        "--store",
    ),
    "repair start": (
        "--contract-contradiction",
        "--cwd",
        "--failures-file",
        "--json",
        "--max-rounds",
        "--phase",
        "--store",
    ),
    "repair end": (
        "--addressed",
        "--base-revision",
        "--cwd",
        "--duration-s",
        "--fingerprint",
        "--json",
        "--lane",
        "--outcome",
        "--phase",
        "--round",
        "--store",
        "--summary",
    ),
    "effort": (),
    "effort autonomy": ("--apply", "--cwd", "--json", "--migrate", "--store"),
    "wave": (),
    "wave start": ("--cwd", "--json", "--store"),
    "wave end": ("--cwd", "--json", "--store"),
    "wave resolve": ("--cwd", "--json", "--store"),
    "task": (),
    "task resume": ("--cwd", "--json", "--store"),
    "task land": ("--cwd", "--evidence", "--json", "--schema", "--store"),
    "test-times": (),
    "test-times seed": ("--cwd", "--log", "--store"),
    "artifact": (),
    "artifact publish": (
        "--cwd",
        "--effort",
        "--format",
        "--idea",
        "--phase",
        "--store",
        "--supersede",
        "--title",
    ),
    "artifact associate": ("--cwd", "--effort", "--idea", "--phase", "--store"),
    "artifact list": ("--cwd", "--store"),
    "artifact history": ("--cwd", "--store"),
    "artifact export": ("--cwd", "--id", "--output", "--store", "-o"),
    "blueprint": (),
    "blueprint check": ("--cwd", "--json", "--phase", "--store"),
    "blueprint-hash": ("--artifact", "--artifact-id", "--cwd", "--store"),
    "plan": (),
    "plan migrate-artifacts": ("--accept-unrecoverable", "--apply", "--cwd", "--json", "--store"),
    "plan migrate-template-v1": ("--cwd", "--store"),
    "plan check-outline": ("--cwd", "--store"),
    "plan write": ("--cwd", "--exclude", "--prefer", "--runner", "--store"),
    "plan review": ("--cwd", "--exclude", "--prefer", "--runner", "--store"),
    "plan scaffold": ("--cwd", "--full-replan", "--store"),
    "gate": ("--cwd", "--json", "--store"),
    "levels": (),
    "levels baseline": ("--cwd",),
    "levels quarantine": (
        "--approver",
        "--check",
        "--cwd",
        "--expires",
        "--key",
        "--reason",
        "--store",
    ),
    "levels run": (
        "--base",
        "--bundle",
        "--check",
        "--cwd",
        "--key",
        "--level",
        "--phase",
        "--revision",
        "--store",
        "--trigger",
    ),
    "levels start": ("--base", "--cwd", "--phase", "--revision", "--store", "--trigger"),
    "levels poll": ("--cwd", "--run-id"),
    "levels collect": ("--cwd", "--effort", "--phase", "--run-id", "--store"),
    "levels cancel": ("--cwd", "--run-id"),
    "levels record": (
        "--check",
        "--cwd",
        "--effort",
        "--input",
        "--phase",
        "--revision",
        "--store",
        "--trigger",
    ),
    "levels init": ("--cwd", "--write"),
    "levels parity": ("--cwd",),
    "levels stats": ("--cwd", "--store"),
    "levels tune": ("--cwd", "--store"),
    "land": (
        "--base",
        "--blocker-file",
        "--blocker-summary",
        "--contract-deviation",
        "--cwd",
        "--draft",
        "--phase",
        "--poll-interval",
        "--remote",
        "--store",
        "--timeout",
    ),
    "merge-evidence": ("--cwd", "--phase", "--store"),
    "close": ("--all", "--cwd", "--phase", "--store"),
    "store": (),
    "store path": ("--cwd", "--json"),
    "store scan": ("--cwd", "--json"),
    "store recover-evidence": ("--apply", "--cwd"),
    "store run": ("--cwd",),
    "store ensure": ("--cwd", "--json"),
    "project": (),
    "project add": ("--id", "--name"),
    "project list": ("--json",),
    "project remove": (),
    "idea": (),
    "idea open": (
        "--area",
        "--body-file",
        "--effort",
        "--label",
        "--problem",
        "--question",
        "--source",
        "--success",
    ),
    "idea research": ("--revision",),
    "idea answer": ("--text", "--text-file"),
    "idea promote": ("--milestone", "--phase"),
    "idea dismiss": ("--reason", "--replaced-by"),
    "place": (),
}

CANON_FLAGS: dict[str, tuple[str, ...]] = {
    "": ("--read-only", "--root", "--store"),
    "init": ("--schemas",),
    "create": (
        "--body",
        "--body-file",
        "--content-file",
        "--payload",
        "--payload-file",
        "--set",
        "--subject",
        "--type",
        "-p",
    ),
    "update": (
        "--body",
        "--body-file",
        "--expected-revision",
        "--id",
        "--payload",
        "--payload-file",
        "--set",
        "--subject",
        "--transition",
        "--type",
        "-p",
    ),
    "supersede": (
        "--body",
        "--body-file",
        "--content-file",
        "--expected-revision",
        "--id",
        "--payload",
        "--payload-file",
        "--set",
        "--subject",
        "--type",
        "-p",
    ),
    "correct": (
        "--body",
        "--body-file",
        "--expected-revision",
        "--id",
        "--payload",
        "--payload-file",
        "--set",
        "--subject",
        "--type",
        "-p",
    ),
    "apply": ("--file",),
    "get": ("--body-only", "--content-field", "--field", "--id", "--type"),
    "list": (
        "--desc",
        "--exact-subject",
        "--fields",
        "--format",
        "--full",
        "--grep",
        "--has-inbound",
        "--limit",
        "--order-by",
        "--since",
        "--state",
        "--subject",
        "--type",
        "--until",
        "--where",
    ),
    "validate": ("--format",),
    "backup": ("--keep",),
    "sync": ("--migrate",),
    "export": ("--out", "--store"),
    "import": ("--store",),
    "schemas": (),
    "schemas sync": (),
    "schemas add": (),
    "schemas show": ("--type",),
    "merge": ("--format", "--namespace", "--rename-subject"),
}

HIDDEN_ORCHESTRA_PATHS: tuple[str, ...] = ()

GROUP_PREFIXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("conductor_suite_gate", ("gate", "review-brief", "repair-brief", "repair")),
    ("conductor_wave_task", ("wave", "task")),
    ("conductor_land_close", ("land", "close", "merge-evidence")),
    ("conductor_workflow", ("workflow",)),
    ("views", ("handoff", "view", "brief", "status")),
    (
        "light_components",
        (
            "hook-start",
            "hook-stop",
            "hook-edit",
            "metrics",
            "effort",
            "plan",
            "idea",
            "place",
        ),
    ),
)

_SUBCOMMANDS = re.compile(r"^  \{([^}\s]+)\}\n    (\S+)", re.MULTILINE)
_OPTION_LINE = re.compile(r"^  (-.*)$", re.MULTILINE)
_OPTION_NAME = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*")


def group_of(tool: str, path: str) -> str:
    if tool == "canon":
        return "tuner_canon_stage"
    head = path.split(" ")[0]
    for group, prefixes in GROUP_PREFIXES:
        if head in prefixes:
            return group
    return "tuner_canon_stage"


def help_text(tool: str, path: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as stop:
        ENTRY_POINTS[tool]([*path.split(), "--help"])
    assert stop.value.code == 0
    return out.getvalue()


def accepted_flags(text: str) -> tuple[str, ...]:
    names = {
        name
        for line in _OPTION_LINE.findall(text)
        for name in _OPTION_NAME.findall(re.split(r"\s{2,}", line)[0])
    }
    return tuple(sorted(names - {"-h", "--help"}))


def walk(tool: str, path: str = "") -> dict[str, tuple[str, ...]]:
    text = help_text(tool, path)
    found = {path: accepted_flags(text)}
    listing = _SUBCOMMANDS.search(text)
    if listing:
        for name in listing.group(1).split(","):
            found.update(walk(tool, f"{path} {name}".strip()))
    return found


def _params() -> list[object]:
    params: list[object] = []
    for tool, table in (("orchestra", ORCHESTRA_FLAGS), ("canon", CANON_FLAGS)):
        for path, flags in table.items():
            slug = "_".join([tool, *path.split()]).replace("-", "_")
            params.append(pytest.param(tool, path, flags, id=f"{group_of(tool, path)}-{slug}"))
    return params


@pytest.mark.parametrize(("tool", "path", "flags"), _params())
def test_subcommand_accepts_recorded_flags(tool: str, path: str, flags: tuple[str, ...]) -> None:
    assert accepted_flags(help_text(tool, path)) == tuple(sorted(flags))


def test_orchestra_walk_finds_exactly_the_recorded_subcommands() -> None:
    found = walk("orchestra")
    for hidden in HIDDEN_ORCHESTRA_PATHS:
        found[hidden] = accepted_flags(help_text("orchestra", hidden))
    expected = {path: tuple(sorted(flags)) for path, flags in ORCHESTRA_FLAGS.items()}
    expected["coverage-map"] = ()
    expected["coverage-map build"] = ("--cwd", "--out")
    expected["coverage-map fetch"] = ("--cwd", "--store")
    expected["deliver respond"] = (
        "--cwd",
        "--exclude",
        "--only",
        "--prefer",
        "--refresh-settings",
        "--runner",
        "--skip",
    )
    assert found == expected


def test_coverage_map_commands_accept_recorded_flags() -> None:
    assert accepted_flags(help_text("orchestra", "coverage-map")) == ()
    assert accepted_flags(help_text("orchestra", "coverage-map build")) == ("--cwd", "--out")
    assert accepted_flags(help_text("orchestra", "coverage-map fetch")) == ("--cwd", "--store")


def test_deliver_respond_accepts_the_recorded_flags() -> None:
    assert accepted_flags(help_text("orchestra", "deliver respond")) == (
        "--cwd",
        "--exclude",
        "--only",
        "--prefer",
        "--refresh-settings",
        "--runner",
        "--skip",
    )


def test_deliver_respond_calls_the_response_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo = make_world(tmp_path)
    monkeypatch.chdir(repo)

    def respond(*args: object, **kwargs: object) -> deliver.Delivered:
        assert args[2] == PHASE
        assert kwargs["only"] == [4]
        assert kwargs["skip"] == [9]
        return deliver.Delivered("https://example.test/pull/1", False)

    def run_deliver(*args: object, **kwargs: object) -> deliver.Delivered:
        raise AssertionError("deliver run")

    monkeypatch.setattr(deliver, "respond_to_reviews", respond)
    monkeypatch.setattr(deliver, "deliver", run_deliver)

    assert cli.main(["deliver", "respond", PHASE, "--only", "4", "--skip", "9"]) == 0


def test_canon_walk_finds_exactly_the_recorded_subcommands() -> None:
    found = walk("canon")
    assert found == {path: tuple(sorted(flags)) for path, flags in CANON_FLAGS.items()}
