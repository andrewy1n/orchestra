import subprocess

from tests import test_layout_conductor_landing_tasks as landing_tasks
from tests import test_layout_conductor_phases as phases
from tests import test_layout_conductor_verification as verification
from tests import test_layout_score as score
from tests import test_layout_tuner as tuner
from tests.layout_support import (
    ROOT,
    moved_old_paths,
    old_path_imports,
    old_path_leftovers,
    old_path_text_hits,
)

MOVED = moved_old_paths(
    {
        "score": [score.SCORE],
        "tuner": [tuner.TUNER],
        "conductor": [
            verification.VERIFICATION,
            landing_tasks.SLICE,
            phases.SLICE,
        ],
    }
)


def test_old_path_moved_modules_leave_no_file_at_their_old_path():
    assert old_path_leftovers(ROOT, MOVED) == []


def test_old_path_imports_do_not_appear_anywhere_in_the_repository():
    assert old_path_imports(ROOT, MOVED) == []


def test_old_path_text_references_do_not_appear_in_any_tracked_file():
    assert old_path_text_hits(ROOT, MOVED) == []


def _tracked_tree(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)


def test_old_path_text_scan_flags_workflow_pyproject_and_string_paths(tmp_path):
    _tracked_tree(
        tmp_path,
        {
            ".github/workflows/ci.yml": "run: python -m orchestra.score.phase\n",
            "pyproject.toml": 'files = ["orchestra/score/phase.py"]\n',
            "skills/x/SKILL.md": "see orchestra/score/phase.py\n",
            "tests/test_a.py": 'MODULE = "orchestra.score.phase"\n',
            "tests/test_ok.py": "orchestra.score.phase_other\norchestra.score.planning.phase\n",
            "evals/seeded_defects/cases/c.txt": "orchestra.score.phase\n",
        },
    )
    assert old_path_text_hits(tmp_path, {"score": ["phase"]}) == [
        ".github/workflows/ci.yml:1: orchestra.score.phase",
        "pyproject.toml:1: orchestra/score/phase.py",
        "skills/x/SKILL.md:1: orchestra/score/phase.py",
        "tests/test_a.py:1: orchestra.score.phase",
    ]


def test_names_that_are_still_packages_are_not_treated_as_moved():
    assert "landing" not in MOVED["conductor"]
    assert "verification" not in MOVED["conductor"]


def _scan_roots_tree(root, files):
    from tests.layout_support import SCAN_DIRS

    for folder in SCAN_DIRS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_old_path_scan_flags_a_re_export_and_an_old_import_in_a_seeded_tree(tmp_path):
    _scan_roots_tree(
        tmp_path,
        {
            "orchestra/score/phase.py": "from orchestra.score.planning.phase import *\n",
            "tests/test_a.py": "import orchestra.score.phase\n",
            "tests/test_b.py": "from orchestra.score import phase, acceptance\n",
            "tests/test_c.py": "from orchestra.score.planning import phase\n",
        },
    )
    moved = {"score": ["phase"]}
    assert old_path_leftovers(tmp_path, moved) == ["orchestra/score/phase.py"]
    assert old_path_imports(tmp_path, moved) == [
        "tests/test_a.py:1: orchestra.score.phase",
        "tests/test_b.py:1: orchestra.score.phase",
    ]


def test_old_path_scan_skips_worktree_directories(tmp_path):
    _scan_roots_tree(
        tmp_path, {".worktrees/other/tests/test_a.py": "import orchestra.score.phase\n"}
    )
    assert old_path_imports(tmp_path, {"score": ["phase"]}) == []


def test_composer_flat_holds_only_its_modules():
    root = ROOT / "orchestra" / "composer"
    entries = {path.stem for path in root.iterdir() if path.name != "__pycache__"}
    assert entries == {
        "__init__",
        "architecture",
        "architecture_change",
        "cli",
        "idea",
        "idea_facts",
        "idea_source",
        "placement",
        "records",
        "schemas",
    }


def test_bypass_unparsable_file_fails_the_scan_instead_of_being_reported_or_skipped(tmp_path):
    import pytest

    from tests.guard_scan import GuardScanError

    _scan_roots_tree(tmp_path, {"scripts/broken.py": "def (:\n"})
    with pytest.raises(GuardScanError):
        old_path_imports(tmp_path, {"score": ["phase"]})


def test_bypass_old_import_under_github_is_caught_in_a_python_file(tmp_path):
    _scan_roots_tree(tmp_path, {".github/scripts/check.py": "import orchestra.score.phase\n"})
    assert old_path_imports(tmp_path, {"score": ["phase"]}) == [
        ".github/scripts/check.py:1: orchestra.score.phase"
    ]


def test_bypass_old_import_under_github_is_caught_in_a_markdown_file(tmp_path):
    _scan_roots_tree(
        tmp_path, {".github/docs/usage.md": "```\nfrom orchestra.score import phase\n```\n"}
    )
    assert old_path_imports(tmp_path, {"score": ["phase"]}) == [
        ".github/docs/usage.md:2: orchestra.score.phase"
    ]


def test_bypass_scan_directories_cover_every_default_root():
    from tests import layout_support
    from tests.guard_scan import DEFAULT_ROOTS

    assert set(DEFAULT_ROOTS) <= set(layout_support.SCAN_DIRS)


def test_old_path_imports_missing_root_and_skipped_parts_fail_on_missing_default_root(tmp_path):
    import shutil

    import pytest

    from tests.guard_scan import GuardScanError

    _scan_roots_tree(tmp_path, {})
    shutil.rmtree(tmp_path / "installer")
    with pytest.raises(GuardScanError):
        old_path_imports(tmp_path, {"score": ["phase"]})


def test_markdown_scan_missing_root_and_skipped_parts_fails_on_missing_root(tmp_path):
    import pytest

    from tests.guard_scan import GuardScanError
    from tests.layout_support import _markdown_files

    _scan_roots_tree(tmp_path, {})
    (tmp_path / "docs").rmdir()
    with pytest.raises(GuardScanError):
        _markdown_files(tmp_path)
