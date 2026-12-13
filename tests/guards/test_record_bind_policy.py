"""Record versus bind is not a mode.

No aff work-kind, mode flag, or policy switch encodes that choice.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from conftest import REPO_ROOT

SKILLS = REPO_ROOT / "skills"
_AFF_SWITCH = re.compile(
    r"record-versus-bind|record_versus_bind|record-vs-bind|record_vs_bind|--mode\b|--policy\b"
)
_MODE_PATTERNS = (
    ("aff --mode", re.compile(r"(?<![\w.-])aff\s+--mode\b", re.I)),
    ("aff --mode", re.compile(r"(?<![\w.-])aff\s+\S+\s+--mode\b", re.I)),
    (
        "--record-versus-bind",
        re.compile(r"--record-versus-bind\b|--record-vs-bind\b", re.I),
    ),
    (
        "aff record-versus-bind",
        re.compile(r"(?<![\w.-])aff\s+record-versus-bind\b", re.I),
    ),
    (
        "aff record-versus-bind",
        re.compile(r"(?<![\w.-])aff\s+record-vs-bind\b", re.I),
    ),
    (
        "work-kind record-versus-bind",
        re.compile(r"work-kind\b[^\n]{0,160}record-versus-bind\b", re.I),
    ),
)

_FORBIDDEN_FIXTURE = """\
```bash
aff --mode record --cwd <repo-or-worktree>
orchestra verify verdict --mode bind --claim <claim-id>
aff record-versus-bind --cwd <repo-or-worktree>
```

The work-kind `record-versus-bind` selects record versus bind.
"""

_ALLOWED_FIXTURE = """\
## Record versus bind

Techniques and audit may record an unbound evidence-observation.
Earning a manifest claim requires `orchestra verify bind` (and `orchestra verify recheck` when
the binding must be judged again) before treating that manifest claim
as earned. Inspect what was recorded with `orchestra verify trail`.

claim → evidence-binding → evidence-observation
"""


def invented_tuner_mode_violations(text: str) -> list[str]:
    """Aff invocations that invent a record-versus-bind mode or work-kind."""
    found: list[str] = []
    seen: set[str] = set()
    for label, pattern in _MODE_PATTERNS:
        if label not in seen and pattern.search(text):
            seen.add(label)
            found.append(label)
    return found


def scan_skills(skills_root: Path) -> list[str]:
    violations: list[str] = []
    for path in sorted(skills_root.rglob("*.md")):
        for item in invented_tuner_mode_violations(path.read_text()):
            violations.append(f"{path.relative_to(skills_root)}: {item}")
    return violations


def _subparsers(help_text: str) -> list[str]:
    """Argparse subparsers render as ``{a,b} ...``. Positional choices do not."""
    names: list[str] = []
    for group in re.findall(r"\{([^}]+)\}\s+\.\.\.", help_text):
        for name in group.split(","):
            name = name.strip()
            if name and not name.startswith("-"):
                names.append(name)
    return names


def _collect_verify_help(binary: Path) -> str:
    seen: set[tuple[str, ...]] = set()
    chunks: list[str] = []

    def walk(args: tuple[str, ...]) -> None:
        if args in seen:
            return
        seen.add(args)
        result = subprocess.run(
            [sys.executable, str(binary), "verify", *args, "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        chunks.append(result.stdout)
        for name in _subparsers(result.stdout):
            walk((*args, name))

    walk(())
    return "\n".join(chunks)


def tuner_policy_switches() -> list[str]:
    """Work-kind, mode flag, or policy switch that encodes record-versus-bind."""
    hits: list[str] = []
    for rel in ("orchestra/tuner/cli.py", "orchestra/tuner/plugins/evidence_kind.py"):
        text = (REPO_ROOT / rel).read_text()
        for token in sorted(set(_AFF_SWITCH.findall(text))):
            hits.append(f"{rel}: {token}")
    help_text = _collect_verify_help(REPO_ROOT / "bin" / "orchestra")
    for token in sorted(set(_AFF_SWITCH.findall(help_text))):
        hits.append(f"orchestra verify --help: {token}")
    return hits


def test_tuner_and_skills_have_no_record_versus_bind_mode():
    problems = [f"aff encodes record-versus-bind via {item}" for item in tuner_policy_switches()]
    problems.extend(scan_skills(SKILLS))
    assert not problems, "\n".join(problems)


def test_fixture_skill_inventing_an_tuner_mode_fails_the_scanner(tmp_path: Path):
    bad_root = tmp_path / "bad"
    bad = bad_root / "skills" / "bad" / "SKILL.md"
    bad.parent.mkdir(parents=True)
    bad.write_text(_FORBIDDEN_FIXTURE)
    violations = scan_skills(bad_root / "skills")
    assert any("aff --mode" in item for item in violations)
    assert any("aff record-versus-bind" in item for item in violations)
    assert any("work-kind record-versus-bind" in item for item in violations)

    ok_root = tmp_path / "ok"
    ok = ok_root / "skills" / "ok" / "SKILL.md"
    ok.parent.mkdir(parents=True)
    ok.write_text(_ALLOWED_FIXTURE)
    assert scan_skills(ok_root / "skills") == []
