from __future__ import annotations

import json
import tempfile
import uuid
from pathlib import Path

from canon_support import make_project

from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.tools import Git
from orchestra.tuner.plugins.manifest import DEFAULT_RUNNER


def project_holding(records: list[Record]) -> Project:
    project = make_project(Path(tempfile.mkdtemp(prefix="close-store-")))
    backend = open_backend(project.store_path)
    for record in records:
        backend.create_record(record)
    return project


def store_id(name: str) -> str:
    return f"rec-{uuid.uuid5(uuid.NAMESPACE_OID, name)}"


def commit_claim_manifest(repo: Path, claim_ids: tuple[str, ...]) -> None:
    git = Git(repo)
    git.run("init", "-q")
    claims = [
        {
            "id": claim_id,
            "text": "widget works",
            "tests": ["tests/test_widget.py::test_widget"],
            "oracle_hashes": {},
        }
        for claim_id in claim_ids
    ]
    toml = f"[verify.unit]\nrunner = {json.dumps(DEFAULT_RUNNER)}\n"
    (repo / "orchestra.toml").write_text(toml, encoding="utf-8")
    (repo / ".tuner").mkdir(exist_ok=True)
    (repo / ".tuner" / "manifest.json").write_text(
        json.dumps({"claims": claims, "amendments": []}), encoding="utf-8"
    )
    git.run("add", "orchestra.toml", ".tuner/manifest.json")
    result = git.run(
        "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "manifest"
    )
    assert result.returncode == 0, result.stderr
