"""Reject fail-loud suppressions that give no reason."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orchestra.tools.git import Git

_NOQA = re.compile(
    r"#\s*(?P<file>(?:ruff|flake8):\s*)?noqa:\s*(?P<codes>[A-Z]+\d+(?:[,\s]+[A-Z]+\d+)*)",
    re.IGNORECASE,
)
_NOSEM = re.compile(r"(?:#|//)\s*nosem(?:grep)?\b(?::\s*(?P<ids>.*?))?(?=\s--|$)", re.IGNORECASE)
_REASON = re.compile(r"\s--\s+\S")
_GUARDED_CODE = re.compile(r"BLE001|S110|S112|TRY\d+")


def problem(line: str) -> str | None:
    noqa = _NOQA.search(line)
    if noqa is not None and _GUARDED_CODE.search(noqa["codes"].upper()):
        if noqa["file"]:
            return "suppresses a fail-loud rule for the whole file"
        if not _REASON.search(line, noqa.end()):
            return "needs `# noqa: <code> -- <reason>`"
    nosem = _NOSEM.search(line)
    if nosem is not None:
        if not nosem["ids"]:
            return "names no rule, so it suppresses the fail-loud rules too"
        if "fail-loud" in nosem["ids"] and not _REASON.search(line, nosem.end()):
            return "needs `# nosemgrep: <rule-id> -- <reason>`"
    return None


def _sources(root: Path) -> Iterator[Path]:
    listed = Git(root).run("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if listed.returncode != 0:
        raise ValueError(f"cannot list files in {root}: {listed.stderr.strip()}")
    for name in listed.stdout.split("\0"):
        path = root / name
        if path.suffix in {".py", ".pyi"} and path.is_file() and not path.is_symlink():
            yield path


def check(root: Path) -> list[str]:
    failures: list[str] = []
    for path in _sources(root):
        relative = path.relative_to(root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            found = problem(line)
            if found is not None:
                failures.append(f"{relative}:{number} {found}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    failures = check(parser.parse_args().root)
    for failure in failures:
        print(failure)
    if failures:
        return 1
    print("Every fail-loud suppression gives a reason.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
