from __future__ import annotations

import subprocess
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.quarantine import sign_quarantine
from orchestra.tools import Git

PRINCIPAL = "ada"
SIGNERS = ".tuner/allowed_signers"


def temporary_key(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    key = directory / "quarantine_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
        capture_output=True,
    )
    return key


def trust(root: Path, key: Path) -> None:
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    path = root / SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{PRINCIPAL} namespaces="tuner-quarantine" {kind} {blob}\n', encoding="utf-8")
    git = Git(root)
    git.text("add", "-f", SIGNERS)
    git.text("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "signers")
    git.text("update-ref", "refs/heads/main", git.head())


def signed(payload: JsonObject, key: Path) -> JsonObject:
    return sign_quarantine(payload, key)
