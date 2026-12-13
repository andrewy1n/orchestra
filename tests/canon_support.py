"""Temp canon stores for the view and hook tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROJECT_CONFIG = (
    "[verify.unit]\n"
    'runner = ["python3", "-m", "pytest", "-o", "junit_family=xunit1", "{tests}", "--junitxml={report}"]\n'
)
SCHEMA_PATH = os.pathsep.join(
    [
        str(REPO / "orchestra" / "score" / "schemas" / "score.json"),
        str(REPO / "orchestra" / "conductor" / "schemas" / "conductor.json"),
        str(REPO / "orchestra" / "tuner" / "schemas" / "tuner.json"),
        str(REPO / "orchestra" / "composer" / "schemas" / "composer.json"),
    ]
)

if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
os.environ["CANON_SCHEMA_PATH"] = SCHEMA_PATH

from orchestra.canon.backend import open_backend  # noqa: E402
from orchestra.canon.project import Project, open_store  # noqa: E402
from orchestra.canon.sync import init_store  # noqa: E402
from orchestra.canon.types import get_object  # noqa: E402
from orchestra.conductor.landing.packet_rules import PROOF_PACKET, PROOF_SECTIONS  # noqa: E402


def make_project(root: Path) -> Project:
    root.mkdir(parents=True, exist_ok=True)
    git_init = subprocess.run(
        ["git", "-C", str(root), "init", "-q"], capture_output=True, text=True
    )
    if git_init.returncode:
        raise RuntimeError(git_init.stdout + git_init.stderr)
    for key, value in (("user.email", "test@example.com"), ("user.name", "test")):
        configured = subprocess.run(
            ["git", "-C", str(root), "config", key, value], capture_output=True, text=True
        )
        if configured.returncode:
            raise RuntimeError(configured.stdout + configured.stderr)
    write_project_config(root)
    store = root / ".canon"
    init_store(open_backend(store), ["score", "conductor", "tuner", "composer"])
    return open_store(root, store=store)


def use_legacy_planning_schema(project: Project, version: str = "2.9.0") -> None:
    backend = open_backend(project.store_path)
    schemas = project.schemas()
    legacy = schemas.modules["score"]
    config = backend.load_config()
    versions = get_object(config, "schemas")
    types = get_object(legacy, "types")
    assert versions is not None and types is not None
    milestone = get_object(types, "milestone")
    blueprint = get_object(types, "blueprint")
    assert milestone is not None and blueprint is not None
    fields = get_object(blueprint, "fields")
    assert fields is not None
    milestone["sections"] = ["Outcome", "Exit criteria"]
    del milestone["superseded_section_aliases"]
    del milestone["supersede_preserve_state"]
    if version == "2.9.0":
        del fields["template_version"]
    else:
        fields["template_version"] = {"type": "integer", "optional": True}
    legacy["version"] = versions["score"] = version
    backend.write_snapshot("score", json.dumps(legacy))
    backend.write_config(config)


def write_project_config(root: Path) -> None:
    (root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    for command in (("add", "orchestra.toml"), ("commit", "-qm", "Add project config")):
        result = subprocess.run(["git", "-C", str(root), *command], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)


def create(project, record_type: str, subject: str, payload: dict, body: str | None = None):
    if body is None:
        sections = (
            PROOF_SECTIONS
            if record_type == PROOF_PACKET
            else project.schemas().types[record_type].sections
        )
        body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    return project.create(record_type=record_type, subject=subject, payload=payload, body=body)


def seed_effort(project, effort: str = "alpha", phase: str = "p1") -> None:
    create(project, "score:effort", effort, {"goal": f"Goal of {effort}", "kind": "deliver"})
    create(
        project,
        "score:phase",
        phase,
        {"title": "Phase one", "ordinal": 1, "effort": effort},
    )
