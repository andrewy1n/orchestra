"""Serve a seeded fixture dashboard for one tour scenario."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from typing import Literal, TypeGuard
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI, HTTPException, Request

_tree_root = Path(
    os.environ.get("ORCHESTRA_TOUR_TREE") or Path(__file__).resolve().parents[4]
).resolve()
_TREE_PATH = str(_tree_root)
if _TREE_PATH in sys.path:
    sys.path.remove(_TREE_PATH)
sys.path.insert(0, _TREE_PATH)
_cached_dashboard = sys.modules.get("dashboard")
_cached_file: object = getattr(_cached_dashboard, "__file__", None)
if _cached_dashboard is not None and (
    not isinstance(_cached_file, str) or not Path(_cached_file).resolve().is_relative_to(_tree_root)
):
    for _module_name in list(sys.modules):
        if _module_name == "dashboard" or _module_name.startswith("dashboard."):
            del sys.modules[_module_name]

from dashboard.dev.app import create_fixture_app, install_fakes  # noqa: E402
from dashboard.dev.clock import FixedDatetime, seed_clock  # noqa: E402
from dashboard.dev.fakes import write_fake_gh  # noqa: E402
from dashboard.dev.live import end_live_run, seed_live_run  # noqa: E402
from dashboard.dev.seeds import BP_BUILD as _default_bp_build  # noqa: E402
from dashboard.dev.seeds import REVIEW_PHASE as _default_review_phase  # noqa: E402
from dashboard.dev.seeds import REVIEW_STATE as _default_review_state  # noqa: E402
from dashboard.dev.seeds import REVIEW_STATES as _default_review_states  # noqa: E402
from dashboard.dev.seeds import SERVED_AT as _default_served_at  # noqa: E402
from dashboard.dev.seeds import (  # noqa: E402
    commit_fixture_dev_policy,
    seed,
    seed_runs,
)
from orchestra.canon.project import CANON_STORE_ENV, Project  # noqa: E402
from orchestra.canon.types import JsonObject, JsonValue  # noqa: E402
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV, Access, Workspace  # noqa: E402
from orchestra.config.project_config import is_string_mapping  # noqa: E402

_fixed_clock_patched = False
_current_tree = _tree_root
_bp_build = _default_bp_build
_review_phase = _default_review_phase
_review_state = _default_review_state
_review_states = _default_review_states
_served_at = _default_served_at


def _switch_tree(target: Path) -> None:
    global _current_tree, _fixed_clock_patched
    global _bp_build, _review_phase, _review_state, _review_states, _served_at
    global create_fixture_app, install_fakes, FixedDatetime, seed_clock
    global write_fake_gh, end_live_run, seed_live_run
    global commit_fixture_dev_policy, seed, seed_runs
    if target == _current_tree:
        return
    _current_tree = target
    path_text = str(target)
    if path_text in sys.path:
        sys.path.remove(path_text)
    sys.path.insert(0, path_text)
    for name in list(sys.modules):
        if name == "dashboard" or name.startswith("dashboard."):
            del sys.modules[name]
    from dashboard.dev.app import create_fixture_app as tree_create_fixture_app
    from dashboard.dev.app import install_fakes as tree_install_fakes
    from dashboard.dev.clock import FixedDatetime as tree_fixed_datetime
    from dashboard.dev.clock import seed_clock as tree_seed_clock
    from dashboard.dev.fakes import write_fake_gh as tree_write_fake_gh
    from dashboard.dev.live import end_live_run as tree_end_live_run
    from dashboard.dev.live import seed_live_run as tree_seed_live_run
    from dashboard.dev.seeds import BP_BUILD as tree_bp_build
    from dashboard.dev.seeds import REVIEW_PHASE as tree_review_phase
    from dashboard.dev.seeds import REVIEW_STATE as tree_review_state
    from dashboard.dev.seeds import REVIEW_STATES as tree_review_states
    from dashboard.dev.seeds import SERVED_AT as tree_served_at
    from dashboard.dev.seeds import commit_fixture_dev_policy as tree_commit_policy
    from dashboard.dev.seeds import seed as tree_seed
    from dashboard.dev.seeds import seed_runs as tree_seed_runs

    create_fixture_app = tree_create_fixture_app
    install_fakes = tree_install_fakes
    FixedDatetime = tree_fixed_datetime
    seed_clock = tree_seed_clock
    write_fake_gh = tree_write_fake_gh
    end_live_run = tree_end_live_run
    seed_live_run = tree_seed_live_run
    _bp_build = tree_bp_build
    _review_phase = tree_review_phase
    _review_state = tree_review_state
    _review_states = tree_review_states
    _served_at = tree_served_at
    commit_fixture_dev_policy = tree_commit_policy
    seed = tree_seed
    seed_runs = tree_seed_runs
    _fixed_clock_patched = False


def _refresh_tree() -> None:
    configured = os.environ.get("ORCHESTRA_TOUR_TREE")
    if configured:
        _switch_tree(Path(configured).resolve())


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _clean_environment() -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            ORCHESTRA_STORE_ENV,
            CANON_STORE_ENV,
            "ORCHESTRA_JOB",
            "ORCHESTRA_PINNED_CODE",
            "ORCHESTRA_PROCESS_TREE",
        }
        and not key.startswith("CANON_")
    }
    return env


def _clear_store_environment() -> None:
    for key in list(os.environ):
        if key in {ORCHESTRA_STORE_ENV, CANON_STORE_ENV, "ORCHESTRA_JOB"} or key.startswith(
            "CANON_"
        ):
            os.environ.pop(key, None)


def _fixed_clock() -> None:
    global _fixed_clock_patched
    if _fixed_clock_patched:
        return
    for module in ("dashboard.backend.server.service", "orchestra.views.read.snapshot"):
        importlib.import_module(module)
        patch(f"{module}.datetime", FixedDatetime).start()
    _fixed_clock_patched = True


def seed_store(
    store_root: Path,
    tree: Path | None = None,
    *,
    fixed_clock: bool = True,
) -> Project:
    """Seed one fresh fixture store with the evaluated tree's seed code."""
    if tree is not None:
        _switch_tree(tree.resolve())
    else:
        _refresh_tree()
    _clear_store_environment()
    store_root.mkdir(parents=True, exist_ok=True)
    env = _clean_environment()
    bin_dir = store_root.parent / f"{store_root.name}-bin"
    write_fake_gh(bin_dir, _served_at)
    env["PATH"] = os.pathsep.join(filter(None, [str(bin_dir), env.get("PATH", "")]))
    os.environ["PATH"] = env["PATH"]
    with seed_clock() if fixed_clock else nullcontext():
        seed(store_root, env, work_walkthrough=True, blueprints=True)
        seed_runs(store_root, _served_at)
        commit_fixture_dev_policy(store_root, env)
    return Workspace.resolve(store_root, access=Access.WRITE).open()


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not is_string_mapping(value):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _to_json(value: object, label: str) -> JsonValue:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if _list(value):
        items: list[JsonValue] = []
        for index, item in enumerate(value):
            items.append(_to_json(item, f"{label}[{index}]"))
        return items
    if is_string_mapping(value):
        result: JsonObject = {}
        for key, item in value.items():
            result[key] = _to_json(item, f"{label}.{key}")
        return result
    raise ValueError(f"{label} must contain only JSON values")


def _json_object(value: object, label: str) -> JsonObject:
    if not is_string_mapping(value):
        raise ValueError(f"{label} must be an object")
    result: JsonObject = {}
    for key, item in value.items():
        result[key] = _to_json(item, f"{label}.{key}")
    return result


def _sections_body(sections: object) -> str | None:
    if is_string_mapping(sections):
        return "\n\n".join(f"## {key}\n\n{value}" for key, value in sections.items())
    if _list(sections):
        parts: list[str] = []
        for item in sections:
            if isinstance(item, str):
                parts.append(f"## {item}\n\n{item}.")
            elif is_string_mapping(item):
                name = item.get("name") or item.get("title")
                body = item.get("body") or item.get("text") or ""
                if isinstance(name, str):
                    parts.append(f"## {name}\n\n{body}")
        return "\n\n".join(parts)
    return None


def _operation(item: object, label: str) -> JsonObject:
    raw = _mapping(item, label)
    op = raw.get("op") or raw.get("action") or raw.get("operation")
    record_type = raw.get("type") or raw.get("record_type") or raw.get("kind")
    payload_value = raw.get("payload")
    if payload_value is None:
        payload: Mapping[str, object] = {}
    elif is_string_mapping(payload_value):
        payload = payload_value
    else:
        raise ValueError(f"{label}.payload must be an object")
    body = raw.get("body")
    if body is None and "sections" in raw:
        body = _sections_body(raw["sections"])
    operation: JsonObject = {}
    verb = op if isinstance(op, str) else ("update" if "id" in raw else "create")
    operation["op"] = verb
    if isinstance(record_type, str):
        operation["type"] = record_type
    if "subject" in raw and isinstance(raw["subject"], str):
        operation["subject"] = raw["subject"]
    operation["payload"] = _json_object(payload, f"{label}.payload")
    if isinstance(body, str):
        operation["body"] = body
    for key in ("id", "transition", "expected_revision", "time", "provenance"):
        if key in raw and raw[key] is not None:
            operation[key] = _to_json(raw[key], f"{label}.{key}")
    return operation


def _apply_operations(store_root: Path, raw_operations: object) -> None:
    if not _list(raw_operations):
        raise ValueError("seed operations must be a list")
    operations: list[JsonObject] = []
    for index, item in enumerate(raw_operations):
        operations.append(_operation(item, f"operations[{index}]"))
    if not operations:
        return
    project = Workspace.resolve(store_root, access=Access.WRITE).open()
    results = project.apply(operations)
    failures = [
        f"line {result.get('line')}: {result.get('message') or result.get('error') or 'failed'}"
        for result in results
        if result.get("ok") is not True
    ]
    if failures:
        raise ValueError("seed operation failed: " + "; ".join(failures))


def _write_file(store_root: Path, raw_path: object, content: object) -> None:
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError("seed file path must be a non-empty string")
    pure = PurePosixPath(raw_path)
    if pure.is_absolute() or ".." in pure.parts or "\\" in raw_path or "\x00" in raw_path:
        raise ValueError(f"seed file path must stay inside the fixture store root: {raw_path!r}")
    root = store_root.resolve()
    target = (root / pure.as_posix()).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"seed file path must stay inside the fixture store root: {raw_path!r}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    elif isinstance(content, str):
        target.write_text(content, encoding="utf-8")
    else:
        raise ValueError(f"seed file content for {raw_path!r} must be a string")


def _apply_files(store_root: Path, data: Mapping[str, object]) -> None:
    file_value = (
        data.get("file")
        if "file" in data
        else data.get("write_file")
        if "write_file" in data
        else data.get("write")
    )
    if is_string_mapping(file_value):
        path = file_value.get("path") or file_value.get("name")
        content = file_value.get("content")
        if content is None:
            content = file_value.get("text")
        if content is None:
            content = file_value.get("body")
        _write_file(store_root, path, content)
    files_value = data.get("files", data.get("write_files", data.get("fixture_files")))
    if is_string_mapping(files_value):
        for path, content in files_value.items():
            _write_file(store_root, path, content)
    elif _list(files_value):
        for index, item in enumerate(files_value):
            item_map = _mapping(item, f"files[{index}]")
            path = item_map.get("path") or item_map.get("name")
            content = item_map.get("content")
            if content is None:
                content = item_map.get("text")
            if content is None:
                content = item_map.get("body")
            _write_file(store_root, path, content)


def _apply_live(store_root: Path, data: Mapping[str, object]) -> None:
    key = "live" if "live" in data else "live_run" if "live_run" in data else None
    if key is None and "live_mode" not in data and "live_state" not in data:
        return
    mode_value = data.get(
        key if key is not None else ("live_mode" if "live_mode" in data else "live_state")
    )
    phase_value = data.get("live_phase") or data.get("phase") or _bp_build
    if is_string_mapping(mode_value):
        phase_value = mode_value.get("phase") or phase_value
        mode_value = mode_value.get("mode")
    phase = phase_value if isinstance(phase_value, str) and phase_value else _bp_build
    if mode_value in (None, False, "", "off", "none"):
        end_live_run(store_root, phase)
        return
    if mode_value not in ("agent", "checks"):
        raise ValueError("seed live mode must be agent, checks or null")
    mode: Literal["agent", "checks"] = "agent" if mode_value == "agent" else "checks"
    seed_live_run(store_root, phase, _served_at, mode)


def _apply_review(data: Mapping[str, object]) -> None:
    if "review" not in data and "review_state" not in data:
        return
    state = data.get("review", data.get("review_state"))
    subject_value = data.get("review_subject") or data.get("subject") or _review_phase
    if is_string_mapping(state):
        subject_value = state.get("subject") or subject_value
        state = state.get("state")
    subject = subject_value if isinstance(subject_value, str) and subject_value else _review_phase
    if state in (None, "", "default", "off", "none"):
        _review_state.pop(subject, None)
        return
    if not isinstance(state, str) or state not in _review_states:
        raise ValueError(f"unknown review state: {state!r}")
    _review_state[subject] = state


def apply_seed(store_root: Path, payload: object, tree: Path | None = None) -> None:
    """Apply Canon operations, files, live run and review state to one store."""
    if tree is not None:
        _switch_tree(tree.resolve())
    else:
        _refresh_tree()
    _clear_store_environment()
    if _list(payload):
        data: Mapping[str, object] = {"operations": payload}
    else:
        data = _mapping(payload, "seed payload")
    operations = (
        data.get("operations")
        if "operations" in data
        else data.get("ops")
        if "ops" in data
        else data.get("records")
        if "records" in data
        else data.get("canon")
        if "canon" in data
        else data.get("batch")
    )
    if operations is None and ("type" in data or "record_type" in data):
        operations = [data]
    if operations is not None:
        _apply_operations(store_root, operations)
    _apply_files(store_root, data)
    _apply_live(store_root, data)
    _apply_review(data)


seed_scenario = apply_seed
seed_fixture = apply_seed
apply_fixture = apply_seed


def create_tour_app(
    store_root: Path,
    tree: Path | None = None,
    *,
    seed_store_first: bool = True,
    fixed_clock: bool = True,
) -> FastAPI:
    """Build one seeded dashboard app with the tour seed routes."""
    if tree is not None:
        _switch_tree(tree.resolve())
    else:
        _refresh_tree()
    if seed_store_first:
        project = seed_store(store_root, tree=tree, fixed_clock=fixed_clock)
    else:
        _clear_store_environment()
        project = Workspace.resolve(store_root, access=Access.WRITE).open()
    if fixed_clock:
        _fixed_clock()
    install_fakes()
    app = create_fixture_app(project, environment_controls=True)
    outer = FastAPI()

    @outer.post("/__tour__/seed")
    @outer.post("/__e2e__/seed")
    @outer.post("/__tour__/data")
    @outer.post("/__e2e__/fixture")
    async def seed_route(request: Request) -> dict[str, bool]:
        raw = await request.body()
        data: JsonValue = json.loads(raw.decode("utf-8"))
        apply_seed(store_root, data)
        return {"ok": True}

    @outer.post("/__e2e__/live/{phase}")
    def live_route(phase: str, mode: str | None = None) -> dict[str, str]:
        if phase != _bp_build:
            raise HTTPException(status_code=404)
        apply_seed(store_root, {"live": mode, "live_phase": phase})
        return {"mode": mode or "off"}

    @outer.post("/__e2e__/review/{subject}")
    def review_route(subject: str, state: str = "default") -> dict[str, str]:
        if state != "default" and state not in _review_states:
            raise HTTPException(status_code=404)
        apply_seed(store_root, {"review": state, "review_subject": subject})
        return {"state": state}

    outer.mount("/", app)
    return outer


create_app = create_tour_app


def serve(
    port: int,
    store_root: Path,
    tree: Path | None = None,
    *,
    fixed_clock: bool = True,
) -> None:
    app = create_tour_app(store_root, tree=tree, fixed_clock=fixed_clock)
    print(f"http://127.0.0.1:{port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


serve_tour = serve
serve_scenario = serve


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve one seeded dashboard for a tour")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--store", type=Path, default=None)
    parser.add_argument("--tree", type=Path, default=None)
    parser.add_argument("--fixed-clock", action="store_true", default=True)
    parser.add_argument("--no-fixed-clock", dest="fixed_clock", action="store_false")
    args = parser.parse_args(argv)
    if args.tree is not None:
        os.environ["ORCHESTRA_TOUR_TREE"] = str(args.tree)
        _refresh_tree()
    if args.store is not None:
        serve(
            args.port,
            args.store,
            tree=args.tree,
            fixed_clock=args.fixed_clock,
        )
        return 0
    with tempfile.TemporaryDirectory(prefix="orchestra-tour-") as directory:
        serve(
            args.port,
            Path(directory),
            tree=args.tree,
            fixed_clock=args.fixed_clock,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
