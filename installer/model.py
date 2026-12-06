"""Data types shared by the installer, its adapters, and the CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: Skill directory names orchestra used to ship. Install removes one only when a
#: prior marker, a symlink into the orchestra source, or this frontmatter shows
#: orchestra owns it.
RETIRED_SKILLS: tuple[str, ...] = (
    "engage",
    "spec",
    "design",
    "tasks",
    "execute",
    "verify",
    "land",
    "run",
)

RETIRED_FRONTMATTER: dict[str, str] = {
    "engage": """---
name: engage
description: >-
  Classifies a software-engineering ask as deliver, repair, evaluate,
  or incidental, names the focus subject, and hands off to init,
  spec, tasks, execute, or verify. The ask may
  name a triaged `composer:idea` subject. Use when the user has work
  but has not named a phase skill, when the work is a bug, one-off,
  integration test, or metric comparison.
---""",
    "spec": """---
name: spec
description: >-
  Define a phase's observable behavior and acceptance criteria. Use when
  the user asks to specify a phase or when the workflow routes to spec.
---""",
    "design": """---
name: design
description: >-
  Choose a viable technical approach for an approved phase specification.
  Use when the user asks for design or the workflow routes to design.
---""",
    "tasks": """---
name: tasks
description: >-
  Turn the approved phase contract into requirement-linked work-items and
  acceptance records. Use when the workflow routes to tasks.
---""",
    "execute": """---
name: execute
description: >-
  Dispatch ready work-items within the selected phase scope and land their
  evidence. Use when the workflow routes to execute.
---""",
    "verify": """---
name: verify
description: >-
  Assess recorded task or phase evidence and report the next required step.
  Use when the workflow routes to verification.
---""",
    "land": """---
name: land
description: >-
  Commit a verified phase branch, push it, and open or update its pull
  request. Use when the workflow routes to land.
---""",
    "run": """---
name: run
description: >-
  Preview and compose a built-in phase workflow or one selected step. Use when
  the user asks to run a phase, prepare, deliver, or a direct step.
---""",
}


def skill_frontmatter(text: str) -> str | None:
    """Return the opening frontmatter block, without the trailing newline."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        return None
    return text[: end + len("\n---")]


@dataclass(frozen=True)
class Provider:
    """One row of the provider matrix (``installer/providers.json``)."""

    id: str
    name: str
    kind: str
    project_root: str
    global_root: str
    skills_subdir: str = "skills"
    profile: str | None = None
    detect: tuple[str, ...] = ()

    @property
    def native(self) -> bool:
        return self.kind == "native"


@dataclass(frozen=True)
class Action:
    """One filesystem step in a plan."""

    kind: str  # link | copy | write | remove | register | delegate | tool
    destination: Path
    source: Path | None = None
    unchanged: bool = False
    content: str | None = None

    def render(self) -> str:
        if self.kind == "tool":
            command = self.content or ""
            return f"tool-install {command}".rstrip()
        prefix = {
            "link": "link",
            "copy": "copy",
            "write": "write",
            "remove": "remove",
            "register": "register",
            "delegate": "delegate",
        }.get(self.kind, self.kind)
        if self.unchanged:
            prefix = f"{prefix} (unchanged)"
        if self.source is not None:
            return f"{prefix} {self.source} -> {self.destination}"
        return f"{prefix} {self.destination}"


@dataclass(frozen=True)
class Plan:
    """What an adapter would do for one provider at one scope."""

    provider: Provider
    scope: str
    mode: str
    root: Path
    actions: tuple[Action, ...] = ()
    entries: tuple[str, ...] = ()
    uninstall: bool = False
    note: str = ""

    @property
    def has_changes(self) -> bool:
        return any(not action.unchanged for action in self.actions)


@dataclass(frozen=True)
class ApplyResult:
    provider: Provider
    root: Path
    applied: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class VerifyResult:
    provider: Provider
    root: Path
    ok: bool
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemoveResult:
    provider: Provider
    root: Path
    removed: tuple[str, ...] = ()
    skipped: bool = False
    note: str = ""


@dataclass(frozen=True)
class InstallRequest:
    only: tuple[str, ...] = ()
    all_providers: bool = False
    scope: str | None = None
    copy: bool = False
    dry_run: bool = False
    uninstall: bool = False
    home: Path | None = None
    source_root: Path | None = None
    cwd: Path | None = None
    list_only: bool = False
    interactive: bool = False
    non_interactive: bool = False


@dataclass
class InstallReport:
    """Aggregate outcome for ``orchestra install``."""

    plans: list[Plan] = field(default_factory=list)
    applied: list[ApplyResult] = field(default_factory=list)
    verified: list[VerifyResult] = field(default_factory=list)
    removed: list[RemoveResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and all(result.ok for result in self.verified)
