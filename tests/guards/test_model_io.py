from __future__ import annotations

from pathlib import Path

import pytest

from tests.model_io_support import COMPONENTS, PACKAGE, io_violations, undeclared_packages

MODEL = "model"
OPERATION = "operation"

DECLARATIONS = {
    "score": MODEL,
    "score/cli.py": OPERATION,
    "score/facts": MODEL,
    "score/planning": MODEL,
    "score/planning/artifact_migration.py": OPERATION,
    "score/schemas": MODEL,
    "score/workflow": MODEL,
    "composer": MODEL,
    "composer/cli.py": OPERATION,
    "composer/schemas": MODEL,
    "tuner": MODEL,
    "tuner/cli.py": OPERATION,
    "tuner/authoring": OPERATION,
    "tuner/catalog": OPERATION,
    "tuner/evidence": OPERATION,
    "tuner/meta": OPERATION,
    "tuner/evidence/signing": OPERATION,
    "tuner/plugins": OPERATION,
    "tuner/profiles": OPERATION,
    "tuner/schemas": MODEL,
    "conductor": MODEL,
    "conductor/agents": OPERATION,
    "conductor/briefs": OPERATION,
    "conductor/cli": OPERATION,
    "conductor/dev": OPERATION,
    "conductor/landing": OPERATION,
    "conductor/phases": MODEL,
    "conductor/phases/progress": OPERATION,
    "conductor/phases/workflow": MODEL,
    "conductor/schemas": MODEL,
    "conductor/tasks": OPERATION,
    "conductor/tasks/close": OPERATION,
    "conductor/tasks/resume": OPERATION,
    "conductor/verification": OPERATION,
    "conductor/verification/evidence": OPERATION,
    "conductor/verification/review": MODEL,
    "conductor/verification/review/repeat_review.py": OPERATION,
    "conductor/verification/review/review_round.py": OPERATION,
    "conductor/verification/review/review_brief.py": OPERATION,
    "conductor/verification/review/visual_evidence.py": OPERATION,
    "conductor/verification/review/demo_evidence.py": OPERATION,
    "conductor/verification/review/demo_probe.py": OPERATION,
    "conductor/verification/review/tour_evidence.py": OPERATION,
    "conductor/verification/levels": OPERATION,
    "conductor/verification/runners": OPERATION,
}


def _write(root: Path, rel: str, text: str) -> None:
    for component in COMPONENTS:
        (root / component).mkdir(parents=True, exist_ok=True)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_every_package_is_declared_model_or_operation():
    declared = {**DECLARATIONS, "tuner/selection": OPERATION}
    assert (PACKAGE / "tuner" / "selection").is_dir()
    assert undeclared_packages(PACKAGE, declared) == []


def test_declarations_name_only_model_or_operation():
    assert set(DECLARATIONS.values()) <= {MODEL, OPERATION}


def test_model_packages_do_no_io():
    declared = {**DECLARATIONS, "tuner/selection": OPERATION}
    assert (PACKAGE / "tuner" / "selection").is_dir()
    assert io_violations(PACKAGE, declared) == []


def test_undeclared_package_is_reported(tmp_path: Path):
    _write(tmp_path, "score/new/__init__.py", "")
    assert undeclared_packages(tmp_path, {"score": MODEL}) == ["score/new"]


def test_model_package_io_is_reported(tmp_path: Path):
    _write(
        tmp_path,
        "score/leak.py",
        "import subprocess\n"
        "import os\n"
        "from pathlib import Path\n"
        "def f(p: Path):\n"
        "    open('x')\n"
        "    os.listdir('.')\n"
        "    return p.read_text()\n",
    )
    found = io_violations(tmp_path, {"score": MODEL})
    assert [v.split(": ", 1)[0] for v in found] == [
        "score/leak.py:1",
        "score/leak.py:5",
        "score/leak.py:6",
        "score/leak.py:7",
    ]


def test_operation_package_may_do_io(tmp_path: Path):
    _write(tmp_path, "conductor/landing/run.py", "import subprocess\nopen('x')\n")
    assert io_violations(tmp_path, {"conductor/landing": OPERATION}) == []


def test_pure_model_module_passes(tmp_path: Path):
    _write(tmp_path, "score/pure.py", "import json\nimport os\nx = os.path.join('a', 'b')\n")
    assert io_violations(tmp_path, {"score": MODEL}) == []


def test_module_declaration_overrides_package(tmp_path: Path):
    _write(tmp_path, "score/cli.py", "open('x')\n")
    _write(tmp_path, "score/other.py", "open('x')\n")
    found = io_violations(tmp_path, {"score": MODEL, "score/cli.py": OPERATION})
    assert found == ["score/other.py:1: calls open()"]


@pytest.mark.parametrize(
    "source",
    [
        "p.exists()",
        "p.is_file()",
        "p.is_dir()",
        "p.stat()",
        "p.resolve()",
        "p.samefile(q)",
        "Path.cwd()",
        "Path.home()",
        "os.path.exists(p)",
        "os.path.isfile(p)",
        "os.path.getsize(p)",
        "os.path.realpath(p)",
        "from os import listdir",
        "from os.path import exists",
        "import io",
        "import tempfile",
        "import sqlite3",
        "import glob",
        "import fcntl",
        "from io import StringIO",
        "from tempfile import mkdtemp",
    ],
)
def test_model_package_io_forms_are_reported(tmp_path: Path, source: str):
    _write(tmp_path, "score/leak.py", f"import os\nfrom pathlib import Path\n{source}\n")
    found = io_violations(tmp_path, {"score": MODEL})
    assert [v.split(": ", 1)[0] for v in found] == ["score/leak.py:3"]


def test_pure_os_path_string_functions_still_pass(tmp_path: Path):
    _write(tmp_path, "score/pure.py", "import os\nx = os.path.join('a', os.path.basename('b'))\n")
    assert io_violations(tmp_path, {"score": MODEL}) == []


def test_store_resolve_with_arguments_is_not_path_resolve(tmp_path: Path):
    _write(
        tmp_path, "score/pure.py", "def f(project):\n    return project.resolve('score:run', 's')\n"
    )
    assert io_violations(tmp_path, {"score": MODEL}) == []


@pytest.mark.parametrize(
    ("source", "call"),
    [
        ("Path('x').exists()", "exists"),
        ("Path('x').is_file()", "is_file"),
        ("Path('x').stat()", "stat"),
    ],
)
def test_bypass_path_probe_in_a_non_operation_package_is_reported(
    tmp_path: Path, source: str, call: str
):
    _write(
        tmp_path,
        "conductor/phases/workflow/probe.py",
        f"from pathlib import Path\nvalue = {source}\n",
    )
    found = io_violations(tmp_path, {"conductor/phases/workflow": MODEL})
    assert found == [f"conductor/phases/workflow/probe.py:2: calls .{call}()"]


def test_bypass_unparsable_file_in_a_model_package_fails_the_scan(tmp_path: Path):
    from tests.guard_scan import GuardScanError

    _write(tmp_path, "score/broken.py", "def (:\n")
    with pytest.raises(GuardScanError):
        io_violations(tmp_path, {"score": MODEL})


def test_io_violations_fail_on_missing_component(tmp_path: Path):
    from tests.guard_scan import GuardScanError

    (tmp_path / "score").mkdir()
    with pytest.raises(GuardScanError):
        io_violations(tmp_path, {"score": MODEL, "composer": MODEL})


def test_stale_model_io_declaration_missing_package_is_reported(tmp_path: Path):
    _write(tmp_path, "score/ok.py", "x = 1\n")
    result = io_violations(tmp_path, {"score": MODEL, "score/gone": MODEL})
    assert "stale declaration: score/gone" in result


def test_matching_model_io_declarations_report_nothing(tmp_path: Path):
    _write(tmp_path, "score/ok.py", "x = 1\n")
    _write(tmp_path, "score/cli.py", "x = 1\n")
    result = io_violations(tmp_path, {"score": MODEL, "score/cli.py": OPERATION})
    assert result == []
