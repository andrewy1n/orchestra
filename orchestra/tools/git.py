from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from orchestra.tools.cli_tool import CliTool, RunFn, run_subprocess
from orchestra.tools.errors import ToolError, ToolNotFoundError
from orchestra.tools.version import Version


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class MergeResult:
    clean: bool
    unmerged: tuple[str, ...]
    output: str = ""


@dataclass(frozen=True)
class ListedWorktree:
    path: Path
    head: str
    branch: str | None
    detached: bool
    locked: bool
    prunable: bool


@dataclass(frozen=True)
class Merged:
    head: str


@dataclass(frozen=True)
class Unmerged:
    head: str
    ahead: int


@dataclass(frozen=True)
class Absent:
    pass


@dataclass(frozen=True)
class ReadFailed:
    reason: str
    base_missing: bool = False
    outside_repository: bool = False


BranchState = Merged | Unmerged | Absent | ReadFailed

_NO_REPOSITORY = "fatal: not a git repository (or any"
_NO_WORK_TREE = "fatal: this operation must be run in a work tree"


def _outside_repository(result: GitResult) -> bool:
    return result.returncode == 128 and result.stderr.startswith(_NO_REPOSITORY)


def _outside_work_tree(result: GitResult) -> bool:
    return result.returncode == 128 and result.stderr.startswith(_NO_WORK_TREE)


class Git(CliTool):
    executable: ClassVar[str] = "git"
    min_version: ClassVar[Version] = Version(2, 17)

    def __init__(
        self,
        cwd: Path,
        *,
        run: RunFn = run_subprocess,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(cwd, run=run, timeout=timeout, env=env)

    def run(self, *args: str, input: str | None = None) -> GitResult:
        return self._invoke(args, input, self._env)

    def _run_in_c_locale(self, *args: str) -> GitResult:
        env = {**(os.environ if self._env is None else self._env), "LC_ALL": "C"}
        return self._invoke(args, None, env)

    def _invoke(
        self, args: Sequence[str], input: str | None, env: Mapping[str, str] | None
    ) -> GitResult:
        self._check_version()
        argv = [self.executable, *args]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=input,
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        return GitResult(result.returncode, result.stdout, result.stderr)

    def _failure(self, args: Sequence[str], result: GitResult) -> ToolError:
        message = f"{self.executable} {' '.join(args)} failed with code {result.returncode}"
        detail = result.stderr.strip()
        if detail:
            message = f"{message}: {detail}"
        return ToolError(message, [self.executable, *args], result.returncode, result.stderr)

    def _checked(self, *args: str, input: str | None = None) -> GitResult:
        result = self.run(*args, input=input)
        if result.returncode != 0:
            raise self._failure(args, result)
        return result

    def text(self, *args: str, input: str | None = None) -> str:
        return self._checked(*args, input=input).stdout.strip()

    def root(self) -> Path:
        return Path(self.text("rev-parse", "--show-toplevel"))

    def primary_checkout(self) -> Path:
        return self._checkout_of(self.text("rev-parse", "--git-common-dir"))

    def find_root(self) -> Path | None:
        found = self._find_in_repository("--show-toplevel")
        return None if found is None else Path(found)

    def find_primary_checkout(self) -> Path | None:
        found = self._find_in_repository("--git-common-dir")
        return None if found is None else self._checkout_of(found)

    def _checkout_of(self, common: str) -> Path:
        return Path(os.path.normpath(self._cwd / common)).parent

    def common_dir(self) -> Path:
        return (self._cwd / self.text("rev-parse", "--git-common-dir")).resolve()

    def _find_in_repository(self, query: str) -> str | None:
        args = ("rev-parse", query)
        result = self._run_in_c_locale(*args)
        if _outside_repository(result) or _outside_work_tree(result):
            return None
        if result.returncode != 0:
            raise self._failure(args, result)
        return result.stdout.strip()

    def head(self) -> str:
        return self.text("rev-parse", "HEAD")

    def resolve(self, rev: str) -> str | None:
        args = ("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        result = self._run_in_c_locale(*args)
        if result.returncode == 1 or _outside_repository(result):
            return None
        if result.returncode != 0:
            raise self._failure(args, result)
        return result.stdout.strip()

    def find_ref(self, ref: str, *, outside_is_missing: bool = False) -> str | None:
        args = ("rev-parse", "--verify", "--quiet", ref)
        result = self._run_in_c_locale(*args)
        if result.returncode == 1 and not result.stderr.strip():
            return None
        if outside_is_missing and _outside_repository(result):
            return None
        if result.returncode != 0:
            raise self._failure(args, result)
        return result.stdout.strip()

    def resolve_refs(self, *refs: str) -> str | None:
        result = self.run("rev-parse", *refs)
        if result.returncode != 0:
            return None
        return result.stdout

    def ref_names(self, *patterns: str) -> dict[str, str]:
        args = ("for-each-ref", "--format=%(refname) %(objectname)", *patterns)
        result = self.run(*args)
        if result.returncode != 0:
            raise self._failure(args, result)
        names: dict[str, str] = {}
        for line in result.stdout.splitlines():
            name, _, object_name = line.rpartition(" ")
            names[name] = object_name
        return names

    def is_repository(self) -> bool:
        return self.run("rev-parse", "--git-dir").returncode == 0

    def write_tree(self) -> str:
        return self.text("write-tree")

    def tree_of(self, tree_ish: str) -> str:
        return self.text("rev-parse", "--verify", f"{tree_ish}^{{tree}}")

    def ls_tree(self, tree_ish: str, *, include_trees: bool = False) -> str:
        flags = ("-r", "-t", "-z") if include_trees else ("-r", "-z")
        return self._checked("ls-tree", *flags, tree_ish).stdout

    def hooks_dir(self) -> Path | None:
        result = self.run("rev-parse", "--git-path", "hooks")
        if result.returncode != 0:
            return None
        return Path(result.stdout.strip())

    def current_branch(self) -> str:
        return self.text("symbolic-ref", "--short", "HEAD")

    def branch_or_none(self) -> str | None:
        return self.symbolic_target("HEAD")

    def symbolic_target(self, ref: str) -> str | None:
        """The short name a symbolic ref points at; None when the ref is not symbolic."""
        args = ("symbolic-ref", "--short", "--quiet", ref)
        result = self.run(*args)
        if result.returncode == 1:
            return None
        if result.returncode != 0:
            raise self._failure(args, result)
        return result.stdout.strip()

    def differing_paths(self, revision: str) -> tuple[str, ...]:
        """Tracked paths whose work tree or index differs from a revision."""
        out = self._checked("diff", "--name-only", "--no-renames", "-z", revision, "--").stdout
        return tuple(path for path in out.split("\0") if path)

    def untracked_paths(self, *, include_ignored: bool = False) -> tuple[str, ...]:
        exclusions = () if include_ignored else ("--exclude-standard",)
        out = self._checked("ls-files", "--others", *exclusions, "-z").stdout
        return tuple(path for path in out.split("\0") if path)

    def unmerged_paths(self) -> tuple[str, ...]:
        out = self._checked("diff", "--name-only", "--diff-filter=U", "-z").stdout
        return tuple(path for path in out.split("\0") if path)

    def tracked_paths(self, revision: str) -> tuple[str, ...]:
        out = self._checked("ls-tree", "-r", "--name-only", "-z", revision).stdout
        return tuple(path for path in out.split("\0") if path)

    def rev_list(self, *args: str) -> tuple[str, ...]:
        out = self._checked("rev-list", *args).stdout
        return tuple(line for line in out.splitlines() if line)

    def rev_list_objects(self, *args: str) -> tuple[tuple[str, str], ...]:
        out = self._checked("rev-list", "--objects", *args).stdout
        entries: list[tuple[str, str]] = []
        for line in out.splitlines():
            object_id, separator, path = line.partition(" ")
            if object_id:
                entries.append((object_id, path if separator else ""))
        return tuple(entries)

    def log_messages(self, *args: str) -> tuple[str, ...]:
        out = self._checked("log", "--format=%B%x00", *args).stdout
        return tuple(part.strip("\n") for part in out.split("\0") if part.strip("\n"))

    def object_types(self, object_ids: Sequence[str]) -> dict[str, str]:
        if not object_ids:
            return {}
        self._check_version()
        argv = [
            self.executable,
            "cat-file",
            "--batch-check=%(objectname) %(objecttype)",
        ]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input="\n".join(object_ids) + "\n",
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        if result.returncode != 0:
            raise self._failure(
                tuple(argv[1:]), GitResult(result.returncode, result.stdout, result.stderr)
            )
        types: dict[str, str] = {}
        for line in result.stdout.splitlines():
            object_id, _, object_type = line.partition(" ")
            if object_id and object_type:
                types[object_id] = object_type
        return types

    def status_porcelain(self) -> str:
        return self._checked("status", "--porcelain").stdout.removesuffix("\n")

    def is_ancestor(self, a: str, b: str) -> bool:
        result = self.run("merge-base", "--is-ancestor", a, b)
        if result.returncode == 0:
            return True
        if result.returncode == 1:
            return False
        raise self._failure(("merge-base", "--is-ancestor", a, b), result)

    def merge_base(self, a: str, b: str) -> str:
        return self.text("merge-base", a, b)

    def try_merge_base(self, a: str, b: str) -> str | None:
        result = self.run("merge-base", a, b)
        if result.returncode != 0:
            return None
        return result.stdout.strip() or None

    def changed_paths(self, a: str, b: str) -> tuple[str, ...]:
        out = self._checked("diff", "--name-only", "--no-renames", "-z", f"{a}..{b}").stdout
        return tuple(path for path in out.split("\0") if path)

    def diff_name_status(self, base: str, head: str) -> str:
        return self._checked(
            "diff", "--name-status", "--no-renames", "-z", f"{base}...{head}"
        ).stdout

    def diff_zero_context(self, base: str, head: str, paths: Sequence[str] = ()) -> str:
        args = ["-c", "core.quotepath=off", "diff", "-U0", "--no-color", "--no-renames"]
        args.append(f"{base}...{head}")
        if paths:
            args.extend(["--", *paths])
        return self._checked(*args).stdout

    def show_text(self, revision: str, path: str) -> str:
        return self._checked("show", f"{revision}:{path}").stdout

    def merge(self, ref: str) -> MergeResult:
        merged = self.run("merge", "--no-edit", ref)
        if merged.returncode == 0:
            return MergeResult(True, ())
        listing = self._checked("ls-files", "--unmerged", "-z").stdout
        paths = (entry.split("\t", 1)[1] for entry in listing.split("\0") if "\t" in entry)
        return MergeResult(False, tuple(dict.fromkeys(paths)), merged.stderr or merged.stdout)

    def push(self, remote: str, branch: str) -> None:
        self._checked("push", "--set-upstream", remote, branch)

    def delete_remote_branch(self, remote: str, branch: str) -> None:
        self._checked("push", remote, "--delete", branch)

    def remote_branches(self, remote: str, prefix: str) -> tuple[str, ...]:
        pattern = f"refs/heads/{prefix}*"
        result = self.run("ls-remote", "--heads", remote, pattern)
        if result.returncode != 0:
            raise self._failure(("ls-remote", "--heads", remote, pattern), result)
        names: list[str] = []
        for line in result.stdout.splitlines():
            _object, _, ref = line.partition("\t")
            if ref.startswith("refs/heads/"):
                names.append(ref.removeprefix("refs/heads/"))
        return tuple(names)

    def create_branch(self, name: str, start: str) -> None:
        self._checked("branch", name, start)

    def commit_tree(self, tree: str, parent: str, message: str) -> str:
        args = (
            "-c",
            "user.name=Orchestra",
            "-c",
            "user.email=orchestra@example.invalid",
            "commit-tree",
            tree,
            "-p",
            parent,
            "-F",
            "-",
        )
        result = self.run(*args, input=message)
        if result.returncode != 0:
            raise self._failure(args, result)
        return result.stdout.strip()

    def add_worktree(self, path: Path | str, branch: str) -> None:
        self._checked("worktree", "add", str(path), branch)

    def add_detached_worktree(self, path: Path | str, revision: str) -> None:
        self._checked("worktree", "add", "--detach", str(path), revision)

    def worktrees(self) -> tuple[ListedWorktree, ...]:
        return parse_worktree_list(self._checked("worktree", "list", "--porcelain").stdout)

    def branches(self, prefix: str) -> tuple[str, ...]:
        listing = self._checked(
            "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}"
        ).stdout
        return tuple(line for line in listing.splitlines() if line)

    def remove_worktree(self, path: Path | str) -> None:
        self._checked("worktree", "remove", str(path))

    def delete_branch(self, name: str) -> None:
        self._checked("branch", "-D", name)

    def branch_tip(self, name: str) -> str | None:
        return self.resolve(f"refs/heads/{name}")

    def read_blobs(self, object_ids: Sequence[str]) -> dict[str, bytes]:
        if not object_ids:
            return {}
        self._check_version()
        if any(
            len(oid) not in (40, 64) or set(oid) - set("0123456789abcdef") for oid in object_ids
        ):
            raise ValueError("Expected full Git object IDs")
        argv = [self.executable, "cat-file", "--batch"]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=("\n".join(object_ids) + "\n").encode("ascii"),
                timeout=self._timeout,
                capture_output=True,
                text=False,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolError(f"cannot read Git blobs: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolError("reading Git blobs timed out", argv, None, "") from error
        if result.returncode != 0:
            raise ToolError(
                "cannot read Git blobs",
                argv,
                result.returncode,
                result.stderr.decode(errors="replace"),
            )
        blobs: dict[str, bytes] = {}
        offset = 0
        for oid in object_ids:
            end = result.stdout.find(b"\n", offset)
            header = result.stdout[offset:end].split()
            if (
                end < 0
                or len(header) != 3
                or header[:2] != [oid.encode("ascii"), b"blob"]
                or not header[2].isdigit()
            ):
                raise ValueError(f"Git did not return blob {oid}")
            offset = end + 1
            end = offset + int(header[2])
            if result.stdout[end : end + 1] != b"\n":
                raise ValueError(f"Git returned a truncated blob {oid}")
            blobs[oid] = result.stdout[offset:end]
            offset = end + 1
        return blobs

    def show_bytes(self, revision: str, path: str) -> bytes | None:
        self._check_version()
        argv: Sequence[str] = [self.executable, "show", f"{revision}:{path}"]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=None,
                timeout=self._timeout,
                capture_output=True,
                text=False,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        if result.returncode == 0:
            return result.stdout
        if self._tree_lacks(revision, path):
            return None
        stderr = result.stderr.decode(errors="replace")
        raise self._failure(argv[1:], GitResult(result.returncode, "", stderr))

    def _tree_lacks(self, revision: str, path: str) -> bool:
        listing = self.run("ls-tree", "--full-tree", "--name-only", revision, "--", path)
        return listing.returncode == 0 and not listing.stdout


def parse_worktree_list(text: str) -> tuple[ListedWorktree, ...]:
    entries: list[ListedWorktree] = []
    path: Path | None = None
    head = ""
    branch: str | None = None
    detached = False
    locked = False
    prunable = False

    def flush() -> None:
        nonlocal path, head, branch, detached, locked, prunable
        if path is None:
            return
        entries.append(
            ListedWorktree(
                path=path,
                head=head,
                branch=branch,
                detached=detached,
                locked=locked,
                prunable=prunable,
            )
        )
        path = None
        head = ""
        branch = None
        detached = False
        locked = False
        prunable = False

    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if not line:
            flush()
            continue
        if line.startswith("worktree "):
            flush()
            path = Path(line.removeprefix("worktree "))
            continue
        if path is None:
            continue
        if line.startswith("HEAD "):
            head = line.removeprefix("HEAD ")
        elif line.startswith("branch "):
            ref = line.removeprefix("branch ")
            branch = ref.removeprefix("refs/heads/")
        elif line == "detached":
            detached = True
        elif line == "locked" or line.startswith("locked "):
            locked = True
        elif line == "prunable" or line.startswith("prunable "):
            prunable = True
    flush()
    return tuple(entries)


def _read_failure(args: Sequence[str], result: GitResult, base_missing: bool) -> ReadFailed:
    detail = result.stderr.strip() or f"exit code {result.returncode}"
    return ReadFailed(f"git {' '.join(args)}: {detail}", base_missing)


def branch_state(
    root: Path, branch: str, base: str, *, timeout: float | None = None
) -> BranchState:
    git = Git(root, timeout=timeout)
    ref = f"refs/heads/{branch}"
    cherry_args = ("cherry", base, ref)
    try:
        head = git.find_ref(ref)
        if head is None:
            return Absent()
        cherry = git.run(*cherry_args)
        if cherry.returncode != 0:
            return _read_failure(cherry_args, cherry, git.find_ref(base) is None)
    except ToolError as error:
        outside = error.stderr.startswith(_NO_REPOSITORY)
        return ReadFailed(str(error), outside_repository=outside)
    ahead = sum(1 for line in cherry.stdout.splitlines() if line.startswith("+"))
    if ahead == 0:
        return Merged(head)
    return Unmerged(head, ahead)
