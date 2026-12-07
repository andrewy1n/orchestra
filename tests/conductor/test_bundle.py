from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from quarantine_support import temporary_key
from test_levels_cli import BASE, _run

from orchestra.tuner.evidence.check_signing import verify_result


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


def _check(check_id: str, command: str) -> str:
    return f"[checks.{check_id}]\nkind = \"static\"\ncommand = '{command}'\n\n"


def _level(checks: tuple[str, ...]) -> str:
    listed = ", ".join(f'"{check}"' for check in checks)
    return f'[levels.nightly]\ntrigger = "schedule"\narea = "levels"\nbudget = 60\nchecks = [{listed}]\n\n'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _commit(root: Path) -> str:
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    return _git(root, "rev-parse", "HEAD")


def _repo(root: Path, *blocks: str) -> str:
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "orchestra.toml").write_text(BASE + "".join(blocks), encoding="utf-8")
    return _commit(root)


def _signers(key: Path) -> bytes:
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    return f'ci namespaces="tuner-check" {kind} {blob}\n'.encode()


def _bundle_run(
    root: Path, out: Path, key: Path, capsys: pytest.CaptureFixture[str], *extra: str
) -> tuple[int, dict, str]:
    argv = ["levels", "run", "--cwd", str(root), "--level", "nightly"]
    return _run([*argv, "--bundle", str(out), "--key", str(key), *extra], capsys)


@pytest.fixture
def key(tmp_path: Path) -> Path:
    return temporary_key(tmp_path / "keys")


def test_writes_one_signed_check_run_payload_per_result(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    head = _repo(root, _check("good", "true"), _check("bad", "false"), _level(("good", "bad")))
    out = tmp_path / "bundle.json"
    code, doc, err = _bundle_run(root, out, key, capsys)
    assert code == 1, (doc, err)
    assert doc["bundle"] == str(out)
    results = json.loads(out.read_text(encoding="utf-8"))
    assert [(r["check"], r["result"]) for r in results] == [("good", "pass"), ("bad", "fail")]
    for result in results:
        assert result["criterion_id"] == f"nightly-{result['check']}"
        assert result["effort"] == ""
        assert "phase" not in result
        assert result["trigger"] == "schedule"
        assert result["levels"] == ["nightly"]
        assert result["revision"] == head
        assert result["execution_digest"]
        assert result["scope_digest"]
        assert verify_result(result, _signers(key))


def test_a_changed_result_no_longer_verifies(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("bad", "false"), _level(("bad",)))
    out = tmp_path / "bundle.json"
    _bundle_run(root, out, key, capsys)
    result = json.loads(out.read_text(encoding="utf-8"))[0]
    assert not verify_result({**result, "result": "pass"}, _signers(key))


def test_a_short_revision_of_head_is_stamped_in_full(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    head = _repo(root, _check("good", "true"), _level(("good",)))
    out = tmp_path / "bundle.json"
    code, doc, err = _bundle_run(root, out, key, capsys, "--revision", head[:10])
    assert code == 0, (doc, err)
    assert json.loads(out.read_text(encoding="utf-8"))[0]["revision"] == head


@pytest.mark.parametrize("missing", ["--bundle", "--key"])
def test_bundle_and_key_go_together(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str], missing: str
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("good", "touch ran"), _level(("good",)))
    given = ["--key", str(key)] if missing == "--bundle" else ["--bundle", str(tmp_path / "b")]
    code, _, err = _run(["levels", "run", "--cwd", str(root), "--level", "nightly", *given], capsys)
    assert code == 2
    assert "--bundle and --key" in err
    assert not (root / "ran").exists()


@pytest.mark.parametrize("selection", [["--trigger", "schedule"], ["--check", "good"]])
def test_bundle_needs_a_level(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str], selection: list[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("good", "true"), _level(("good",)))
    out = tmp_path / "bundle.json"
    argv = ["levels", "run", "--cwd", str(root), *selection]
    code, _, err = _run([*argv, "--bundle", str(out), "--key", str(key)], capsys)
    assert code == 2
    assert "--level" in err
    assert not out.exists()


def test_refuses_a_dirty_worktree_before_running(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("good", "touch ../ran"), _level(("good",)))
    (root / "stray").write_text("x", encoding="utf-8")
    out = tmp_path / "bundle.json"
    code, _, err = _bundle_run(root, out, key, capsys)
    assert code == 2
    assert "clean" in err
    assert not out.exists()
    assert not (tmp_path / "ran").exists()


def test_ignored_setuptools_metadata_leaves_the_worktree_clean(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("good", "true"), _level(("good",)))
    (root / ".gitignore").write_text("*.egg-info/\n", encoding="utf-8")
    _commit(root)
    metadata = root / "orchestra.egg-info"
    metadata.mkdir()
    (metadata / "PKG-INFO").write_text("Metadata-Version: 2.1\n", encoding="utf-8")
    out = tmp_path / "bundle.json"
    code, doc, err = _bundle_run(root, out, key, capsys)
    assert code == 0, (doc, err)
    assert out.is_file()


def test_refuses_a_revision_that_is_not_head(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    first = _repo(root, _check("good", "true"), _level(("good",)))
    (root / "more").write_text("x", encoding="utf-8")
    _commit(root)
    out = tmp_path / "bundle.json"
    code, _, err = _bundle_run(root, out, key, capsys, "--revision", first)
    assert code == 2
    assert "HEAD" in err
    assert not out.exists()


def test_refuses_when_a_check_changes_the_tree(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("writes", "touch left-behind"), _level(("writes",)))
    out = tmp_path / "bundle.json"
    code, _, err = _bundle_run(root, out, key, capsys)
    assert code == 2
    assert "clean" in err
    assert not out.exists()


def test_a_signing_failure_writes_no_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _repo(root, _check("good", "true"), _level(("good",)))
    out = tmp_path / "bundle.json"
    code, _, err = _bundle_run(root, out, tmp_path / "no-such-key", capsys)
    assert code == 2
    assert "sign" in err
    assert list(tmp_path.glob("bundle*")) == []


def test_a_level_with_no_signable_result_writes_no_bundle(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    review = '[checks.sign-off]\nkind = "review"\nplugin = "review"\n\n'
    _repo(root, review, _level(("sign-off",)))
    out = tmp_path / "bundle.json"
    code, _, err = _bundle_run(root, out, key, capsys)
    assert code == 2
    assert "no result" in err
    assert not out.exists()
