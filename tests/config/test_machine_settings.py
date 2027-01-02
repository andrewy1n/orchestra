"""Machine defaults, allowlists, inherited waits and HOME isolation."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfigError
from orchestra.config.resolve import resolve_revision, resolve_worktree
from orchestra.config.settings import preview, reset
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'


def _repo(tmp_path: Path, text: str = BASE, name: str = "repo") -> Path:
    root = tmp_path / name
    root.mkdir(parents=True)
    Git(root).text("init", "-q")
    Git(root).text("config", "user.email", "test@example.com")
    Git(root).text("config", "user.name", "test")
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "config")
    return root


def _global(text: str) -> Path:
    path = Path.home() / ".canon" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_layers_resolve_in_precedence_order(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 10\nfix_retries = 1\n")
    missing = resolve_worktree(root, root)
    assert missing.deliver.job_timeout_s == 10
    assert missing.origins["deliver.job_timeout_s"].layer == "project"
    _global("[deliver]\njob_timeout_s = 20\npoll_interval_s = 4\n")
    (root / "orchestra.local.toml").write_text("[deliver]\njob_timeout_s = 30\n", encoding="utf-8")
    resolved = resolve_worktree(root, root)
    assert resolved.deliver.job_timeout_s == 30
    assert resolved.origins["deliver.job_timeout_s"].layer == "local"
    assert resolved.deliver.poll_interval_s == 4
    assert resolved.origins["deliver.poll_interval_s"].layer == "global"
    assert resolved.origins["deliver.poll_interval_s"].file is not None
    assert resolved.origins["deliver.fix_retries"].layer == "project"
    revision = resolve_revision(root, "HEAD")
    assert revision.origins["deliver.job_timeout_s"].layer == "local"
    assert revision.origins["deliver.job_timeout_s"].commit is None
    assert revision.origins["deliver.fix_retries"].commit == revision.commit
    run = resolve_worktree(root, root, overrides={"queue.parallel": 2})
    assert run.queue_parallel == 2
    origin = run.origins["queue.parallel"]
    assert (origin.layer, origin.file, origin.commit, origin.key) == (
        "run",
        None,
        None,
        "queue.parallel",
    )


def test_each_source_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path)
    _global("[deliver]\njob_timeout_s = 12\n")
    (root / "orchestra.local.toml").write_text("[queue]\nparallel = 2\n", encoding="utf-8")
    reads: list[str] = []
    original = Path.read_text

    def counted(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        reads.append(str(self))
        return original(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", counted)
    resolve_worktree(root, root)
    assert reads.count(str(root / "orchestra.toml")) == 1
    assert reads.count(str(Path.home() / ".canon" / "config.toml")) == 1
    assert reads.count(str(root / "orchestra.local.toml")) == 1


def test_invalid_machine_files_name_the_path(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    path = _global("[deliver\n")
    with pytest.raises(ProjectConfigError, match=str(path)):
        resolve_worktree(root, root)
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ProjectConfigError, match=str(path)):
        resolve_worktree(root, root)
    path.unlink()
    local = root / "orchestra.local.toml"
    local.write_text("[queue\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=r"orchestra\.local\.toml"):
        resolve_worktree(root, root)


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ('[deliver]\nsandbox = "off"\n', "deliver.sandbox"),
        ('[deliver]\nadapter = "codex"\n', "deliver.adapter"),
        ("[deliver]\nbuilder_checks = []\n", "deliver.builder_checks"),
        ('[land]\nmerge = "auto"\n', "land.merge"),
        ("[review]\n", "review"),
        ("[checks]\n", "checks"),
        ('[land]\nconfig = { token = "x" }\n', "land.config"),
    ],
)
def test_forbidden_machine_keys_name_file_and_path(tmp_path: Path, text: str, named: str) -> None:
    root = _repo(tmp_path)
    path = _global(text)
    with pytest.raises(ProjectConfigError, match=rf"{path}.*{named}|{named}"):
        resolve_worktree(root, root)
    path.unlink()
    (root / "orchestra.local.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=named):
        resolve_worktree(root, root)


def test_global_dashboard_keys_are_rejected(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    path = _global('[dashboard]\nmerge_users = ["a@example.com"]\n')
    with pytest.raises(ProjectConfigError, match=r"dashboard\.merge_users"):
        resolve_worktree(root, root)
    path.write_text("[dashboard]\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=r"dashboard\.merge_users"):
        resolve_worktree(root, root)
    path.write_text("[dashboard]\nother = 1\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=r"dashboard\.other"):
        resolve_worktree(root, root)


def test_inherited_waits_ignore_machine_job_timeout(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 10\n")
    _global("[deliver]\njob_timeout_s = 20\n")
    resolved = resolve_worktree(root, root)
    assert resolved.deliver.job_timeout_s == 20
    assert resolved.origins["deliver.job_timeout_s"].layer == "global"
    assert resolved.merge_timeout_s == 10
    assert resolved.shutdown_timeout_s == 10
    assert resolved.origins["land.merge_timeout_s"].layer == "project"
    assert resolved.origins["land.merge_timeout_s"].key == "deliver.job_timeout_s"
    _global("[deliver]\njob_timeout_s = 20\n\n[land]\nmerge_timeout_s = 4\n")
    updated = resolve_worktree(root, root)
    assert updated.merge_timeout_s == 4
    assert updated.origins["land.merge_timeout_s"].layer == "global"
    assert updated.shutdown_timeout_s == 10


@pytest.mark.parametrize("value", ["0", "5", '"2"'])
def test_queue_parallel_rejects_invalid_values(tmp_path: Path, value: str) -> None:
    root = _repo(tmp_path)
    _global(f"[queue]\nparallel = {value}\n")
    with pytest.raises(ProjectConfigError, match=r"queue\.parallel.*1 to 4"):
        resolve_worktree(root, root)


@pytest.mark.parametrize("parallel", [1, 2, 3, 4])
def test_queue_parallel_accepts_range_in_every_scope(tmp_path: Path, parallel: int) -> None:
    root = _repo(tmp_path, BASE + f"\n[queue]\nparallel = {parallel}\n")
    assert resolve_worktree(root, root).queue_parallel == parallel
    (root / "orchestra.toml").write_text(BASE, encoding="utf-8")
    _global(f"[queue]\nparallel = {parallel}\n")
    assert resolve_worktree(root, root).queue_parallel == parallel
    (root / "orchestra.local.toml").write_text(
        f"[queue]\nparallel = {parallel}\n", encoding="utf-8"
    )
    assert resolve_worktree(root, root).queue_parallel == parallel


def test_queue_parallel_defaults_to_one(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert resolve_worktree(root, root).queue_parallel == 1


def test_two_repositories_share_global_and_isolate_reset(tmp_path: Path) -> None:
    first = _repo(tmp_path, name="one")
    second = _repo(tmp_path, name="two")
    path = _global("[deliver]\njob_timeout_s = 18\n")
    before = path.read_bytes()
    assert resolve_worktree(first, first).deliver.job_timeout_s == 18
    assert resolve_worktree(second, second).deliver.job_timeout_s == 18
    previewed = preview(first, "project", {"deliver.job_timeout_s": 9})
    from orchestra.config.settings import apply

    apply(first, "project", {"deliver.job_timeout_s": 9}, previewed.expected_revision)
    reset_preview = preview(first, "project", {})
    reset(first, "project", ["deliver.job_timeout_s"], reset_preview.expected_revision)
    assert resolve_worktree(second, second).deliver.job_timeout_s == 18
    assert path.read_bytes() == before


def test_docs_drop_the_runners_only_claim() -> None:
    root = Path(__file__).resolve().parents[2]
    deliver = (root / "docs" / "deliver.md").read_text(encoding="utf-8")
    cli = (root / "docs" / "cli.md").read_text(encoding="utf-8")
    assert "changes runners only" not in deliver
    assert "changes runners only" not in cli
    assert "~/.canon/config.toml" in deliver
    assert "orchestra settings" in cli
    assert "queue.parallel" in deliver


def test_home_isolation_keeps_the_real_config(real_home: Path, tmp_path: Path) -> None:
    assert Path.home() != real_home
    real = real_home / ".canon" / "config.toml"
    before = real.read_bytes() if real.exists() else None
    _global("[deliver]\nfix_retries = 1\n")
    after = real.read_bytes() if real.exists() else None
    assert after == before
    _ = tmp_path
