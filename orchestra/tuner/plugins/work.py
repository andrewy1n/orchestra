"""Work and reports shared by verification plugins and check runners."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, TypeGuard

from orchestra.canon.types import JsonObject, JsonValue


@dataclass(frozen=True)
class TestGroup:
    """One pytest invocation: its files and argv with a `{report}` placeholder."""

    __test__: ClassVar[bool] = False

    files: tuple[str, ...]
    argv: tuple[str, ...]

    def to_json(self) -> JsonObject:
        return {"files": list(self.files), "argv": list(self.argv)}

    @classmethod
    def from_json(cls, value: JsonValue) -> TestGroup:
        if not isinstance(value, dict):
            raise ValueError("test group must be a JSON object")
        files = _strings(value.get("files"), "files")
        argv = _strings(value.get("argv"), "argv")
        return cls(files, argv)


@dataclass(frozen=True)
class ReducedPath:
    path: str
    reason: str
    tests: int

    def to_json(self) -> JsonObject:
        return {"path": self.path, "reason": self.reason, "tests": self.tests}

    @classmethod
    def from_json(cls, value: JsonValue) -> ReducedPath:
        if not isinstance(value, dict):
            raise ValueError("reduced path must be a JSON object")
        path = value.get("path")
        reason = value.get("reason")
        tests = value.get("tests")
        if not isinstance(path, str) or not isinstance(reason, str):
            raise ValueError("reduced path needs text path and reason")
        if type(tests) is not int:
            raise ValueError("reduced path needs an integer test count")
        return cls(path, reason, tests)


@dataclass(frozen=True)
class TestWork:
    """The selected test files, their grouped commands, and output metadata."""

    __test__: ClassVar[bool] = False

    files: tuple[str, ...]
    groups: tuple[TestGroup, ...]
    reduced: tuple[ReducedPath, ...] = ()
    merge_base: str = ""
    definition_digest: str = ""
    earlier_revision: str | None = None
    earlier_record_id: str | None = None
    note: str = ""
    times_path: str | None = None

    def to_json(self) -> JsonObject:
        return {
            "files": list(self.files),
            "groups": [group.to_json() for group in self.groups],
            "reduced": [item.to_json() for item in self.reduced],
            "merge_base": self.merge_base,
            "definition_digest": self.definition_digest,
            "earlier_revision": self.earlier_revision,
            "earlier_record_id": self.earlier_record_id,
            "note": self.note,
            "times_path": self.times_path,
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> TestWork:
        if not isinstance(value, dict):
            raise ValueError("test work must be a JSON object")
        raw_groups = value.get("groups")
        raw_reduced = value.get("reduced", [])
        if not isinstance(raw_groups, list):
            raise ValueError("test work groups must be a list")
        if not isinstance(raw_reduced, list):
            raise ValueError("test work reduced must be a list")
        return cls(
            files=_strings(value.get("files"), "files"),
            groups=tuple(TestGroup.from_json(item) for item in raw_groups),
            reduced=tuple(ReducedPath.from_json(item) for item in raw_reduced),
            merge_base=_optional_text(value.get("merge_base"), "merge_base") or "",
            definition_digest=_optional_text(value.get("definition_digest"), "definition_digest")
            or "",
            earlier_revision=_optional_text(value.get("earlier_revision"), "earlier_revision"),
            earlier_record_id=_optional_text(value.get("earlier_record_id"), "earlier_record_id"),
            note=_optional_text(value.get("note"), "note") or "",
            times_path=_optional_text(value.get("times_path"), "times_path"),
        )


@dataclass(frozen=True)
class GroupReport:
    """What one group produced: its exit code, output and JUnit report."""

    files: tuple[str, ...]
    exit_code: int
    output: str = ""
    junit: str = ""

    @property
    def junit_report(self) -> str:
        return self.junit

    def to_json(self) -> JsonObject:
        return {
            "files": list(self.files),
            "exit_code": self.exit_code,
            "output": self.output,
            "junit": self.junit,
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> GroupReport:
        if not isinstance(value, dict):
            raise ValueError("group report must be a JSON object")
        exit_code = value.get("exit_code")
        if type(exit_code) is not int:
            raise ValueError("group report needs an integer exit code")
        return cls(
            files=_strings(value.get("files"), "files"),
            exit_code=exit_code,
            output=_optional_text(value.get("output"), "output") or "",
            junit=_optional_text(value.get("junit"), "junit") or "",
        )


@dataclass(frozen=True)
class RunnerReport:
    """The reports of the groups that a check runner ran."""

    groups: tuple[GroupReport, ...] = ()
    run_s: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    address: str | None = None
    warnings: tuple[str, ...] = ()

    @property
    def reports(self) -> tuple[GroupReport, ...]:
        return self.groups

    def to_json(self) -> JsonObject:
        return {
            "groups": [group.to_json() for group in self.groups],
            "run_s": self.run_s,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "address": self.address,
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> RunnerReport:
        if not isinstance(value, dict):
            raise ValueError("runner report must be a JSON object")
        raw_groups = value.get("groups", [])
        if not isinstance(raw_groups, list):
            raise ValueError("runner report groups must be a list")
        run_s = value.get("run_s", 0.0)
        if isinstance(run_s, bool) or not isinstance(run_s, (int, float)):
            raise ValueError("runner report run_s must be a number")
        address = value.get("address")
        if address is not None and not isinstance(address, str):
            raise ValueError("runner report address must be a string")
        return cls(
            groups=tuple(GroupReport.from_json(item) for item in raw_groups),
            run_s=float(run_s),
            timed_out=value.get("timed_out") is True,
            cancelled=value.get("cancelled") is True,
            address=address,
            warnings=_strings(value.get("warnings", []), "warnings"),
        )


def _strings(value: object, field: str) -> tuple[str, ...]:
    if not _is_string_list(value):
        raise ValueError(f"{field} must be a list of strings")
    return tuple(value)


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    return value


def _is_string_list(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(
        isinstance(item, str)
        for item in value  # pyright: ignore[reportUnknownVariableType]  # JSON values are dynamic until this guard validates them.
    )
