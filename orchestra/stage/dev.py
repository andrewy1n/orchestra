from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.tools.command_kit import CommandError, emit_json


def configure_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Directory inside the worktree (default: cwd)")
    parser.add_argument("--json", action="store_true", help="Print JSON")


def configure_logs(parser: argparse.ArgumentParser) -> None:
    configure_common(parser)
    parser.add_argument("service", nargs="?", default=None, help="Service name")


def run_up(args: argparse.Namespace) -> int:
    return _run(args, "up")


def run_status(args: argparse.Namespace) -> int:
    return _run(args, "status")


def run_logs(args: argparse.Namespace) -> int:
    return _run(args, "logs")


def run_reset(args: argparse.Namespace) -> int:
    return _run(args, "reset")


def run_down(args: argparse.Namespace) -> int:
    return _run(args, "down")


def run_doctor(args: argparse.Namespace) -> int:
    return _run(args, "doctor")


def _cwd(args: argparse.Namespace) -> Path:
    if not args.cwd:
        raise CommandError("dev commands require a resolved --cwd")
    return Path(args.cwd).expanduser()


def _run(args: argparse.Namespace, action: str) -> int:
    from orchestra.conductor.dev import DevRuntime

    runtime = DevRuntime(_cwd(args))
    if action == "up":
        status = runtime.up()
        _emit_status(status, json_mode=args.json, verb="up")
        return 0
    if action == "status":
        status = runtime.status()
        _emit_status(status, json_mode=args.json, verb="status")
        return 0
    if action == "logs":
        chunks = runtime.logs(args.service)
        if args.json:
            emit_json({"logs": [chunk.as_json() for chunk in chunks]})
        else:
            for chunk in chunks:
                print(f"== {chunk.service} ==")
                if chunk.text:
                    print(chunk.text)
        return 0
    if action == "reset":
        status = runtime.reset()
        _emit_status(status, json_mode=args.json, verb="reset")
        return 0
    if action == "down":
        status = runtime.down()
        _emit_status(status, json_mode=args.json, verb="down")
        return 0
    report = runtime.doctor()
    if args.json:
        emit_json(report.as_json())
    else:
        for name, ok, detail in report.checks:
            mark = "ok" if ok else "fail"
            print(f"{mark} {name}: {detail}")
    return 0 if report.ok else 1


def _emit_status(status: object, *, json_mode: bool, verb: str) -> None:
    from orchestra.conductor.dev.types import EnvironmentStatus

    if not isinstance(status, EnvironmentStatus):
        raise CommandError("invalid runtime status", 1)
    if json_mode:
        payload = status.as_json()
        payload["ok"] = True
        payload["command"] = verb
        emit_json(payload)
        return
    print(f"{status.state} {status.identity} owner={status.owner} seed={status.seed}")
    if status.preview_url:
        print(f"preview {status.preview_url}")
    for service in status.services:
        print(f"{service.name} {service.health} {service.url}")
    for item in status.unresolved:
        print(f"unresolved {item}")
