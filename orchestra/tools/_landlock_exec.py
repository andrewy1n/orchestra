"""Apply a Linux Landlock write-restriction ruleset and exec a target command."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

# Linux uapi/linux/landlock.h syscall numbers (unified across x86_64, aarch64, riscv64).
_SYS_LANDLOCK_CREATE_RULESET = 444
_SYS_LANDLOCK_ADD_RULE = 445
_SYS_LANDLOCK_RESTRICT_SELF = 446
_LANDLOCK_CREATE_RULESET_VERSION = 1 << 0
_LANDLOCK_RULE_PATH_BENEATH = 1
_PR_SET_NO_NEW_PRIVS = 38

_FS_WRITE_FILE = 1 << 1
_FS_REMOVE_DIR = 1 << 4
_FS_REMOVE_FILE = 1 << 5
_FS_MAKE_CHAR = 1 << 6
_FS_MAKE_DIR = 1 << 7
_FS_MAKE_REG = 1 << 8
_FS_MAKE_SOCK = 1 << 9
_FS_MAKE_FIFO = 1 << 10
_FS_MAKE_BLOCK = 1 << 11
_FS_MAKE_SYM = 1 << 12
_FS_REFER = 1 << 13
_FS_TRUNCATE = 1 << 14

_BASE_DIR_WRITE_RIGHTS = (
    _FS_WRITE_FILE
    | _FS_REMOVE_DIR
    | _FS_REMOVE_FILE
    | _FS_MAKE_CHAR
    | _FS_MAKE_DIR
    | _FS_MAKE_REG
    | _FS_MAKE_SOCK
    | _FS_MAKE_FIFO
    | _FS_MAKE_BLOCK
    | _FS_MAKE_SYM
)


class _RulesetAttr(ctypes.Structure):
    _fields_ = (("handled_access_fs", ctypes.c_uint64),)


class _PathBeneathAttr(ctypes.Structure):
    # Kernel struct landlock_path_beneath_attr is __attribute__((packed)).
    _pack_ = 1
    _fields_ = (
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int32),
    )


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _syscall(libc: ctypes.CDLL, number: int, *args: object) -> int:
    fn: Callable[..., int] = libc.syscall
    return int(fn(ctypes.c_long(number), *args))


def _prctl_no_new_privs(libc: ctypes.CDLL) -> int:
    fn: Callable[..., int] = libc.prctl
    return int(fn(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))


def _check(ret: int, operation: str) -> int:
    if ret < 0:
        err = ctypes.get_errno()
        raise OSError(err, f"{operation}: {os.strerror(err)}")
    return ret


def landlock_abi() -> int | None:
    """Return the kernel's Landlock ABI version, or None when Landlock is unavailable."""
    if not sys.platform.startswith("linux"):
        return None
    libc = _libc()
    ret = _syscall(
        libc,
        _SYS_LANDLOCK_CREATE_RULESET,
        None,
        ctypes.c_size_t(0),
        ctypes.c_uint32(_LANDLOCK_CREATE_RULESET_VERSION),
    )
    if ret < 0:
        err = ctypes.get_errno()
        if err in (errno.ENOSYS, errno.EOPNOTSUPP):
            return None
        raise OSError(err, f"landlock_create_ruleset(VERSION): {os.strerror(err)}")
    return ret


def _rights_for(abi: int) -> tuple[int, int]:
    dir_rights = _BASE_DIR_WRITE_RIGHTS
    file_rights = _FS_WRITE_FILE
    if abi >= 2:
        dir_rights |= _FS_REFER
    if abi >= 3:
        dir_rights |= _FS_TRUNCATE
        file_rights |= _FS_TRUNCATE
    return dir_rights, file_rights


def apply_landlock(writable_paths: Sequence[Path]) -> None:
    """Restrict the current process so only `writable_paths` may be modified."""
    abi = landlock_abi()
    if abi is None:
        raise OSError(errno.ENOSYS, "Linux Landlock is unavailable on this kernel")
    libc = _libc()
    dir_rights, file_rights = _rights_for(abi)
    attr = _RulesetAttr(handled_access_fs=dir_rights)
    ruleset_fd = _check(
        _syscall(
            libc,
            _SYS_LANDLOCK_CREATE_RULESET,
            ctypes.byref(attr),
            ctypes.c_size_t(ctypes.sizeof(attr)),
            ctypes.c_uint32(0),
        ),
        "landlock_create_ruleset",
    )
    o_path = getattr(os, "O_PATH", 0)
    try:
        for path in writable_paths:
            if not path.exists():
                continue
            flags = o_path | os.O_CLOEXEC
            parent_fd = os.open(str(path), flags)
            try:
                rights = dir_rights if path.is_dir() else file_rights
                rule = _PathBeneathAttr(allowed_access=rights, parent_fd=parent_fd)
                _check(
                    _syscall(
                        libc,
                        _SYS_LANDLOCK_ADD_RULE,
                        ctypes.c_int(ruleset_fd),
                        ctypes.c_int(_LANDLOCK_RULE_PATH_BENEATH),
                        ctypes.byref(rule),
                        ctypes.c_uint32(0),
                    ),
                    f"landlock_add_rule({path})",
                )
            finally:
                os.close(parent_fd)
        _check(_prctl_no_new_privs(libc), "prctl(PR_SET_NO_NEW_PRIVS)")
        _check(
            _syscall(
                libc,
                _SYS_LANDLOCK_RESTRICT_SELF,
                ctypes.c_int(ruleset_fd),
                ctypes.c_uint32(0),
            ),
            "landlock_restrict_self",
        )
    finally:
        os.close(ruleset_fd)


def _parse_writable(raw: str) -> list[Path]:
    parsed: object = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("sandbox policy must be a JSON object")
    writable: object = parsed.get("writable")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]  # JSON dict values are dynamic until validated.
    if not isinstance(writable, list):
        raise ValueError("sandbox policy must contain a writable path list")
    paths: list[Path] = []
    for item in writable:  # pyright: ignore[reportUnknownVariableType]  # JSON list elements are validated below.
        if not isinstance(item, str):
            raise ValueError("sandbox writable path must be a string")
        paths.append(Path(item))
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 3 or args[1] != "--":
        print("usage: _landlock_exec <policy-json> -- <command> [args...]", file=sys.stderr)
        return 2
    writable = _parse_writable(args[0])
    target = args[2:]
    apply_landlock(writable)
    os.execvp(target[0], target)


if __name__ == "__main__":
    raise SystemExit(main())
