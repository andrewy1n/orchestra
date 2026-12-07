from __future__ import annotations

from orchestra.tuner.profiles.contract import (
    CheckKind,
    Detection,
    FirstLevel,
    ProposedCheck,
    Repository,
)

_CHECKS: tuple[tuple[str, FirstLevel, CheckKind, str], ...] = (
    # gofmt -l exits 0 when it lists files, and a bare $(...) test passes when gofmt fails.
    ("fmt", "commit", "static", 'out="$(gofmt -l .)" && test -z "$out"'),
    ("vet", "commit", "static", "go vet ./..."),
    ("test", "phase-verify", "dynamic", "go test ./..."),
)


class GoDetector:
    markers: tuple[str, ...] = ("go.mod",)

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        del repository
        return Detection(
            checks=tuple(
                ProposedCheck("go", name, directory, kind, command, level)
                for directory in directories
                for name, level, kind, command in _CHECKS
            )
        )
