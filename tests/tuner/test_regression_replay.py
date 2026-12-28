from __future__ import annotations

import sys
from pathlib import Path

import pytest

from orchestra.tools import Git
from orchestra.tuner.meta.regression_replay import RegressionReplay, replay_regression

BUG = "def add(a, b):\n    return a - b\n"
FIX = "def add(a, b):\n    return a + b\n"
RUNNER = [
    sys.executable,
    "-m",
    "pytest",
    "-p",
    "no:rerunfailures",
    "-p",
    "no:cacheprovider",
    "-o",
    "pythonpath=.",
    "-o",
    "junit_family=xunit1",
    "{tests}",
    "--junitxml={report}",
]
TEST_ADD = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def _git(root: Path, *args: str) -> None:
    result = Git(root).run("-c", "user.name=proof", "-c", "user.email=proof@example.com", *args)
    assert result.returncode == 0, result.stderr


def _repo(tmp_path: Path, files: dict[str, str], *, head_app: str = FIX) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text(BUG, encoding="utf-8")
    (root / "tests" / "test_existing.py").write_text("def test_existing():\n    pass\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "app.py").write_text(head_app, encoding="utf-8")
    for name, body in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fix")
    return root


def _replay(root: Path, test_id: str, timeout: float = 120.0) -> RegressionReplay:
    return replay_regression(root, "main", "feature", test_id, RUNNER, timeout=timeout)


def test_a_test_that_fails_on_base_and_passes_on_head_proves_the_fix(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD})

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.proved
    assert replay.reason is None
    assert (replay.base.outcome, replay.on_head.outcome) == ("failed", "passed")
    assert replay.base_commit == Git(root).resolve("main")
    assert replay.head == Git(root).resolve("feature")
    assert "assert" in replay.base.output
    assert "1 passed" in replay.on_head.output


def test_a_runner_that_selects_a_different_test_cannot_prove_the_fix(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD + "\n\ndef test_other():\n    pass\n"})
    runner = [arg if arg != "{tests}" else "tests/test_add.py::test_add" for arg in RUNNER]

    replay = replay_regression(root, "main", "feature", "tests/test_add.py::test_other", runner)

    assert replay.reason == "not-collected"
    assert replay.base.outcome == replay.on_head.outcome == "not-collected"


def test_a_test_that_passes_on_base_proves_nothing(tmp_path: Path) -> None:
    body = "from app import add\n\n\ndef test_runs():\n    assert callable(add)\n"
    root = _repo(tmp_path, {"tests/test_add.py": body})

    replay = _replay(root, "tests/test_add.py::test_runs")

    assert replay.reason == "passes-on-base"
    assert (replay.base.outcome, replay.on_head.outcome) == ("passed", "passed")


def test_a_test_that_fails_on_head_is_not_proved(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD}, head_app=BUG)

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.reason == "fails-on-head"
    assert replay.on_head.outcome == "failed"


def test_a_missing_test_is_not_collected(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD})

    replay = _replay(root, "tests/test_add.py::test_gone")

    assert replay.reason == "not-collected"
    assert replay.base.outcome == replay.on_head.outcome == "not-collected"


def test_a_skipped_test_is_not_proved(tmp_path: Path) -> None:
    body = "import pytest\nfrom app import add\n\n\n@pytest.mark.skip\ndef test_add():\n    assert add(1, 2) == 3\n"
    root = _repo(tmp_path, {"tests/test_add.py": body})

    assert _replay(root, "tests/test_add.py::test_add").reason == "skipped"


def test_an_expected_failure_counts_as_skipped(tmp_path: Path) -> None:
    body = "import pytest\nfrom app import add\n\n\n@pytest.mark.xfail\ndef test_add():\n    assert add(1, 2) == 3\n"
    root = _repo(tmp_path, {"tests/test_add.py": body})

    assert _replay(root, "tests/test_add.py::test_add").reason == "skipped"


def test_a_test_that_outlasts_the_timeout_is_not_proved(tmp_path: Path) -> None:
    body = "import time\n\n\ndef test_add():\n    time.sleep(60)\n"
    root = _repo(tmp_path, {"tests/test_add.py": body})

    replay = _replay(root, "tests/test_add.py::test_add", timeout=3.0)

    assert replay.reason == "timeout"
    assert replay.timed_out


def test_a_setup_error_is_not_proved(tmp_path: Path) -> None:
    body = (
        "import pytest\n\n\n@pytest.fixture\ndef broken():\n    raise RuntimeError('setup')\n\n\n"
        "def test_add(broken):\n    pass\n"
    )
    root = _repo(tmp_path, {"tests/test_add.py": body})

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.reason == "setup-error"


def test_a_syntax_error_in_the_test_file_stops_on_collection(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": "def test_add(:\n"})

    assert _replay(root, "tests/test_add.py::test_add").reason == "setup-error"


def test_a_lazy_import_that_fails_in_the_test_body_fails_the_proof(tmp_path: Path) -> None:
    body = "def test_new_api():\n    from app import new_api\n\n    assert new_api() == 1\n"
    head_app = FIX + "\n\ndef new_api():\n    return 1\n"
    root = _repo(tmp_path, {"tests/test_add.py": body}, head_app=head_app)

    replay = _replay(root, "tests/test_add.py::test_new_api")

    assert replay.reason == "import-error"
    assert replay.base.outcome == "import-error"
    assert replay.on_head.outcome == "passed"


def test_a_top_level_import_that_fails_on_base_fails_the_proof(tmp_path: Path) -> None:
    body = "from app import new_api\n\n\ndef test_new_api():\n    assert new_api() == 1\n"
    head_app = FIX + "\n\ndef new_api():\n    return 1\n"
    root = _repo(tmp_path, {"tests/test_add.py": body}, head_app=head_app)

    assert _replay(root, "tests/test_add.py::test_new_api").reason == "import-error"


def test_a_missing_module_inside_the_product_code_fails_the_proof(tmp_path: Path) -> None:
    head_app = FIX
    body = "def test_add():\n    import vanished_module\n"
    root = _repo(tmp_path, {"tests/test_add.py": body}, head_app=head_app)

    assert _replay(root, "tests/test_add.py::test_add").reason == "import-error"


PARAMETRIZED = (
    "import pytest\nfrom app import add\n\n\n"
    "@pytest.mark.parametrize('a, b, total', [(1, 2, 3), (0, 0, 0)])\n"
    "def test_add(a, b, total):\n    assert add(a, b) == total\n"
)


def test_a_parametrized_test_must_name_its_case(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": PARAMETRIZED})

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.reason == "ambiguous"


def test_a_parametrized_case_is_proved_by_its_own_id(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": PARAMETRIZED})

    replay = _replay(root, "tests/test_add.py::test_add[1-2-3]")

    assert replay.proved
    assert (replay.base.outcome, replay.on_head.outcome) == ("failed", "passed")


def test_a_class_test_is_found_by_its_node_id(tmp_path: Path) -> None:
    body = "from app import add\n\n\nclass TestAdd:\n    def test_add(self):\n        assert add(1, 2) == 3\n"
    root = _repo(tmp_path, {"tests/test_add.py": body})

    assert _replay(root, "tests/test_add.py::TestAdd::test_add").proved


def test_the_base_run_uses_the_changed_conftest_of_the_head(tmp_path: Path) -> None:
    conftest = "import pytest\n\n\n@pytest.fixture\ndef pair():\n    return (1, 2)\n"
    body = "from app import add\n\n\ndef test_add(pair):\n    assert add(*pair) == 3\n"
    root = _repo(tmp_path, {"tests/conftest.py": conftest, "tests/test_add.py": body})

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.proved
    assert replay.base.outcome == "failed"


def test_a_changed_helper_under_the_test_root_reaches_the_base_run(tmp_path: Path) -> None:
    helper = "def expected():\n    return 3\n"
    body = (
        "from app import add\nfrom tests.helper import expected\n\n\n"
        "def test_add():\n    assert add(1, 2) == expected()\n"
    )
    root = _repo(
        tmp_path,
        {"tests/__init__.py": "", "tests/helper.py": helper, "tests/test_add.py": body},
    )

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.proved


def test_the_base_run_does_not_use_the_product_code_of_the_head(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD})

    replay = _replay(root, "tests/test_add.py::test_add")

    assert replay.base.outcome == "failed"
    assert replay.on_head.outcome == "passed"


def test_the_replay_leaves_no_worktree_behind(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD})

    _replay(root, "tests/test_add.py::test_add")

    worktrees = Git(root).text("worktree", "list", "--porcelain")
    assert worktrees.count("worktree ") == 1


@pytest.mark.parametrize("revision", ["missing-branch"])
def test_an_unknown_head_is_refused(tmp_path: Path, revision: str) -> None:
    root = _repo(tmp_path, {"tests/test_add.py": TEST_ADD})

    with pytest.raises(ValueError, match="cannot resolve revision"):
        replay_regression(root, "main", revision, "tests/test_add.py::test_add", RUNNER)
