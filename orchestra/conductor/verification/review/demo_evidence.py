"""Capture, retain, and seal paired probe observations."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from orchestra.canon.job import JOB_ENV
from orchestra.canon.project import CANON_STORE_ENV
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.conductor.landing.demo_media import DemoManifest, read_demo_media
from orchestra.conductor.verification.review import demo_probe
from orchestra.score.planning.blueprint import DemoSpec
from orchestra.tools import CliTool, Git
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import OrchestraError

_REVIEW = "demo-review.json"
_TEXT_FIELDS = ("id", "title", "short", "trigger", "summary", "kind", "output")


class DemoEvidenceError(OrchestraError, ValueError):
    """The probe or its retained evidence cannot be used."""


class _Python(CliTool):
    executable = sys.executable


def _json(data: JsonValue) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _atomic_write(path: Path, data: JsonValue) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_text(_json(data), encoding="utf-8")
        staged.replace(path)


def _read(path: Path) -> JsonValue:
    try:
        data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise DemoEvidenceError(f"cannot read {path}: {error}") from error
    return data


def _snapshots(data: JsonValue, revision: str) -> dict[str, JsonObject]:
    if not isinstance(data, list) or not 1 <= len(data) <= 20:
        raise DemoEvidenceError(f"{revision} probe must emit an array of 1 to 20 scenarios")
    snapshots: dict[str, JsonObject] = {}
    for entry in data:
        if not isinstance(entry, dict):
            raise DemoEvidenceError(f"{revision} probe scenario must be an object")
        for field in _TEXT_FIELDS:
            if not isinstance(entry.get(field), str):
                raise DemoEvidenceError(f"{revision} probe scenario requires a string {field}")
        identifier = entry["id"]
        if not isinstance(identifier, str) or identifier in snapshots:
            raise DemoEvidenceError(f"{revision} probe has invalid or duplicate ID {identifier!r}")
        if entry["kind"] not in ("http", "text", "diff", "html"):
            raise DemoEvidenceError(f"{revision} probe scenario {identifier!r} has invalid kind")
        if not isinstance(entry.get("files"), list):
            raise DemoEvidenceError(
                f"{revision} probe scenario {identifier!r} requires a files list"
            )
        snapshots[identifier] = entry
    return snapshots


def _run(probe: Path, tree: Path, revision: str, timeout: float) -> JsonValue:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        store = root / "store"
        store.mkdir()
        out = root / "snapshot.json"
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            not in {
                "VIRTUAL_ENV",
                "UV_PROJECT_ENVIRONMENT",
                JOB_ENV,
                ORCHESTRA_STORE_ENV,
            }
        }
        env.update(
            PYTHONPATH=f"{tree}{os.pathsep}{Path(demo_probe.__file__).resolve().parent}",
            PYTHONSAFEPATH="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        env[CANON_STORE_ENV] = str(store)
        attempt = _Python(tree, env=env, timeout=timeout).attempt_tree(
            [str(probe), "--revision", revision, "--out", str(out)], None
        )
        if attempt.timed_out:
            raise DemoEvidenceError(f"{revision} probe timed out after {timeout}s")
        if attempt.returncode != 0:
            detail = (attempt.stderr.strip() or attempt.stdout.strip())[-2000:]
            raise DemoEvidenceError(
                f"{revision} probe failed (exit {attempt.returncode}): {detail}"
            )
        try:
            return _read(out)
        except (OSError, ValueError) as error:
            raise DemoEvidenceError(f"{revision} probe snapshot: {error}") from error


def _base_snapshots(
    git: Git, revision: str, cache: Path, probe: Path, timeout: float
) -> dict[str, JsonObject]:
    cache.parent.mkdir(parents=True, exist_ok=True)
    with ProcessLock.open(cache.parent) as lock:
        lock.acquire()
        if cache.exists():
            return _snapshots(_read(cache), "base cache")
        with TemporaryDirectory() as directory:
            tree = Path(directory) / "checkout"
            try:
                git.add_detached_worktree(tree, revision)
                data = _run(probe, tree, "base", timeout)
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
        snapshots = _snapshots(data, "base")
        _atomic_write(cache, data)
        return snapshots


def _pair(
    spec: DemoSpec, before: dict[str, JsonObject], after: dict[str, JsonObject]
) -> list[JsonValue]:
    planned = {identifier for identifier, _ in spec.scenarios}
    for revision, snapshots in (("base", before), ("head", after)):
        missing = planned - snapshots.keys()
        if missing:
            raise DemoEvidenceError(
                f"{revision} probe is missing scenarios: {', '.join(sorted(missing))}"
            )
    if before.keys() != after.keys():
        raise DemoEvidenceError("base and head probe scenario sets differ")
    identifiers = [identifier for identifier, _ in spec.scenarios]
    identifiers.extend(sorted(after.keys() - planned))
    pairs: list[JsonValue] = []
    for identifier in identifiers:
        old, new = before[identifier], after[identifier]
        old_files, new_files = old["files"], new["files"]
        assert isinstance(old_files, list) and isinstance(new_files, list)
        files: list[JsonValue] = list(
            dict.fromkeys(_file_names(old_files) + _file_names(new_files))
        )
        pairs.append(
            {
                "id": identifier,
                "title": new["title"],
                "short": new["short"],
                "trigger": new["trigger"],
                "summary_before": old["summary"],
                "summary_after": new["summary"],
                "kind": new["kind"],
                "changed": old["output"] != new["output"] or old["summary"] != new["summary"],
                "before": old["output"],
                "after": new["output"],
                "files": files,
            }
        )
    return pairs


def _file_names(files: list[JsonValue]) -> list[str]:
    names: list[str] = []
    for name in files:
        if not isinstance(name, str):
            raise DemoEvidenceError("demo scenario files entries must be strings")
        names.append(name)
    return names


def capture_demo_evidence(
    worktree: Path, *, base: str, log_dir: Path, spec: DemoSpec, timeout: float = 120
) -> DemoManifest:
    """Run the HEAD probe against the merge base and HEAD and retain the paired manifest."""
    try:
        worktree = worktree.resolve()
        probe = (worktree / spec.probe).resolve()
        if not probe.is_relative_to(worktree) or not probe.is_file():
            raise DemoEvidenceError(f"probe must be a file inside the worktree: {spec.probe!r}")
        source = probe.read_bytes()
        git = Git(worktree)
        head = git.head()
        revision = git.merge_base(base, head)
        cache = (
            log_dir / "demo-base" / revision / hashlib.sha256(source).hexdigest()[:16] / "base.json"
        )
        before = _base_snapshots(git, revision, cache, probe, timeout)
        after = _snapshots(_run(probe, worktree, "head", timeout), "head")
        pairs = _pair(spec, before, after)
        digest = hashlib.sha256()
        for part in (source, revision.encode(), _json(pairs).encode()):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
        data: JsonObject = {
            "base": revision,
            "revision": head,
            "probe": spec.probe,
            "digest": digest.hexdigest(),
            "scenarios": pairs,
        }
        log_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=log_dir) as directory:
            staging = Path(directory)
            staged = staging / "demo" / head / "manifest.json"
            staged.parent.mkdir(parents=True)
            staged.write_text(_json(data), encoding="utf-8")
            manifest = _require_manifest(staging, head)
            destination = log_dir / "demo" / head / "manifest.json"
            for path in (destination.parent.parent, destination.parent, destination):
                if path.is_symlink():
                    raise DemoEvidenceError(f"demo path must not be a symlink: {path}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            staged.replace(destination)
        return manifest
    except DemoEvidenceError:
        raise
    except (OSError, OrchestraError, ValueError, RuntimeError) as error:
        raise DemoEvidenceError(f"cannot capture demo evidence: {error}") from error


def _require_manifest(log_dir: Path, revision: str) -> DemoManifest:
    manifest = read_demo_media(log_dir, revision)
    if manifest is None:
        raise DemoEvidenceError(f"missing demo manifest for {revision}")
    return manifest


def _review_digests(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data = _read(path)
    if not isinstance(data, dict):
        raise DemoEvidenceError("demo review must be an object keyed by revision")
    digests: dict[str, str] = {}
    for revision, digest in data.items():
        if not isinstance(digest, str) or not digest:
            raise DemoEvidenceError(f"invalid reviewed demo digest for {revision}")
        digests[revision] = digest
    return digests


def record_reviewed_demo(log_dir: Path, revision: str, digest: str | None) -> None:
    """Record the reviewed digest, or clear the entry for this revision."""
    path = log_dir / _REVIEW
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        with ProcessLock.open(log_dir) as lock:
            lock.acquire()
            digests = _review_digests(path)
            if digest is None:
                digests.pop(revision, None)
            elif not digest:
                raise DemoEvidenceError("reviewed demo digest is empty")
            else:
                digests[revision] = digest
            _atomic_write(path, dict(digests))
    except (OSError, ValueError) as error:
        raise DemoEvidenceError(f"cannot record reviewed demo: {error}") from error


def reviewed_demo(log_dir: Path, revision: str) -> str | None:
    try:
        return _review_digests(log_dir / _REVIEW).get(revision)
    except (OSError, ValueError) as error:
        raise DemoEvidenceError(f"cannot read reviewed demo: {error}") from error


def verify_demo_seal(log_dir: Path, reviewed: str) -> None:
    try:
        manifest = _require_manifest(log_dir, reviewed)
    except (OSError, ValueError, RecursionError) as error:
        raise DemoEvidenceError(f"cannot verify demo seal: {error}") from error
    if not manifest.digest or manifest.digest != reviewed_demo(log_dir, reviewed):
        raise DemoEvidenceError(f"demo digest does not match the review of {reviewed}")
