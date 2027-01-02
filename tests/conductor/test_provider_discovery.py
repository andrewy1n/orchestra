from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestra.canon.extensions import PluginCatalogError
from orchestra.conductor.agents import AgentJob, AgentResult, load_adapter
from orchestra.conductor.agents.antigravity import AntigravityAdapter
from orchestra.conductor.agents.claude_cli import ClaudeCliAdapter
from orchestra.conductor.agents.codex import CodexAdapter
from orchestra.conductor.agents.cursor import CursorAdapter
from orchestra.conductor.agents.opencode import OpenCodeAdapter
from orchestra.config.providers import ModelCatalog, discover_providers

_STUB = """#!{python}
import json, sys, time
from pathlib import Path
config = json.loads(Path({config!r}).read_text())
record = Path({record!r})
seen = json.loads(record.read_text()) if record.exists() else []
seen.append(sys.argv[1:])
record.write_text(json.dumps(seen))
key = " ".join(sys.argv[1:])
spec = config.get(key) or {{"stdout": "", "stderr": "unknown command " + key, "code": 2}}
time.sleep(spec.get("sleep", 0))
sys.stdout.write(spec.get("stdout", ""))
sys.stderr.write(spec.get("stderr", ""))
sys.exit(spec.get("code", 0))
"""


def _write_stub(
    bin_dir: Path,
    executable: str,
    commands: Mapping[str, Mapping[str, object]],
    record: Path,
) -> None:
    config = bin_dir / f"{executable}.json"
    config.write_text(json.dumps(commands), encoding="utf-8")
    script = bin_dir / executable
    script.write_text(
        _STUB.format(
            python=sys.executable,
            config=str(config),
            record=str(record),
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)


def _install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    executable: str,
    commands: Mapping[str, Mapping[str, object]],
) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    record = tmp_path / f"{executable}.seen.json"
    _write_stub(bin_dir, executable, commands, record)
    monkeypatch.setenv("PATH", str(bin_dir))
    return record


def _ok(stdout: str = "", stderr: str = "", code: int = 0, sleep: float = 0) -> dict[str, object]:
    return {"stdout": stdout, "stderr": stderr, "code": code, "sleep": sleep}


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    cwd = tmp_path / "tree"
    cwd.mkdir()
    return cwd


def test_claude_reports_signed_in_and_unavailable_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "claude",
        {"auth status --json": _ok(json.dumps({"loggedIn": True}))},
    )

    found = ClaudeCliAdapter().discover(tree)

    assert found.installed is True
    assert found.sign_in == "signed-in"
    assert found.sign_in_reason is None
    assert found.login_instruction == "claude auth login"
    assert found.models == ModelCatalog.unavailable("claude-cli does not support model discovery")


def test_claude_accepts_logged_out_json_on_exit_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "claude",
        {"auth status --json": _ok(json.dumps({"loggedIn": False}), code=1)},
    )

    found = ClaudeCliAdapter().discover(tree)

    assert found.sign_in == "signed-out"
    assert found.sign_in_reason is None


def test_codex_parses_sign_in_and_visible_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "codex",
        {
            "login status": _ok("Logged in"),
            "debug models": _ok(
                json.dumps(
                    {
                        "models": [
                            {"slug": "gpt-5", "visibility": "list"},
                            {"slug": "hidden", "visibility": "hide"},
                            {"slug": "gpt-5", "visibility": "list"},
                            {"slug": "o3"},
                        ]
                    }
                )
            ),
        },
    )

    found = CodexAdapter().discover(tree)

    assert found.installed is True
    assert found.sign_in == "signed-in"
    assert found.login_instruction == "codex login"
    assert found.models == ModelCatalog.available(("gpt-5", "o3"))


def test_codex_signed_out_and_hidden_only_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "codex",
        {
            "login status": _ok("", "Not Logged In", code=1),
            "debug models": _ok(json.dumps({"models": [{"slug": "hidden", "visibility": "hide"}]})),
        },
    )

    found = CodexAdapter().discover(tree)

    assert found.sign_in == "signed-out"
    assert found.models == ModelCatalog.available(())


def test_cursor_parses_status_and_model_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "cursor-agent",
        {
            "status --format json": _ok(json.dumps({"isAuthenticated": True})),
            "models": _ok("gpt-5 - Fast\n\u200bgpt-5 - Fast again\nsonnet-4\n"),
        },
    )

    found = CursorAdapter().discover(tree)

    assert found.sign_in == "signed-in"
    assert found.login_instruction == "cursor-agent login"
    assert found.models == ModelCatalog.available(("gpt-5", "sonnet-4"))


def test_cursor_skips_the_heading_and_tip_around_the_model_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "cursor-agent",
        {
            "status --format json": _ok(json.dumps({"isAuthenticated": True})),
            "models": _ok(
                "Available models\n\n"
                "auto - Auto (default)\n"
                "gpt-5.3-codex-low - Codex 5.3 Low\n\n"
                "Tip: use --model <id> (or /model <id> in interactive mode) to switch. "
                "Parameterized models also accept quoted overrides, "
                "e.g. --model 'claude-opus-4-8[context=1m,effort=high,fast=false]'.\n"
            ),
        },
    )

    found = CursorAdapter().discover(tree)

    assert found.models == ModelCatalog.available(("auto", "gpt-5.3-codex-low"))


def test_cursor_signed_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "cursor-agent",
        {
            "status --format json": _ok(json.dumps({"isAuthenticated": False})),
            "models": _ok(""),
        },
    )

    found = CursorAdapter().discover(tree)

    assert found.sign_in == "signed-out"
    assert found.models == ModelCatalog.available(())


def test_antigravity_exit_codes_and_model_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "agy",
        {
            "login --status": _ok(code=0),
            "models": _ok("gemini-2.5\tflash\ngemini-2.5 extra\n", stderr="noise"),
        },
    )

    found = AntigravityAdapter().discover(tree)

    assert found.sign_in == "signed-in"
    assert found.login_instruction == "agy login"
    assert found.models == ModelCatalog.available(("gemini-2.5",))


def test_antigravity_exit_1_is_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "agy",
        {"login --status": _ok(code=1), "models": _ok("")},
    )

    found = AntigravityAdapter().discover(tree)

    assert found.sign_in == "signed-out"
    assert found.models == ModelCatalog.available(())


def test_opencode_auth_list_and_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "opencode",
        {
            "auth list --format json --standalone": _ok(json.dumps([{"id": "anthropic"}])),
            "models --standalone": _ok("openai/gpt-5 high\nopenai/gpt-5 low\n"),
        },
    )

    found = OpenCodeAdapter().discover(tree)

    assert found.sign_in == "signed-in"
    assert found.login_instruction == "opencode auth login"
    assert found.models == ModelCatalog.available(("openai/gpt-5",))


def test_opencode_empty_auth_list_is_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "opencode",
        {
            "auth list --format json --standalone": _ok("[]"),
            "models --standalone": _ok(""),
        },
    )

    found = OpenCodeAdapter().discover(tree)

    assert found.sign_in == "signed-out"
    assert found.models == ModelCatalog.available(())


@pytest.mark.parametrize(
    ("adapter_cls", "executable"),
    [
        (ClaudeCliAdapter, "claude"),
        (CodexAdapter, "codex"),
        (CursorAdapter, "cursor-agent"),
        (AntigravityAdapter, "agy"),
        (OpenCodeAdapter, "opencode"),
    ],
)
def test_missing_executable_runs_no_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[ClaudeCliAdapter],
    executable: str,
) -> None:
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    marker = tmp_path / "ran"
    marker.write_text("no", encoding="utf-8")

    found = adapter_cls().discover(tree)

    assert found.installed is False
    assert found.sign_in == "unavailable"
    assert found.sign_in_reason == f"{executable} is not installed"
    assert found.login_instruction is None
    assert found.models == ModelCatalog.unavailable(f"{executable} is not installed")
    assert marker.read_text(encoding="utf-8") == "no"


@pytest.mark.parametrize(
    ("adapter_cls", "executable", "sign_in_key", "models_key"),
    [
        (ClaudeCliAdapter, "claude", "auth status --json", None),
        (CodexAdapter, "codex", "login status", "debug models"),
        (CursorAdapter, "cursor-agent", "status --format json", "models"),
        (AntigravityAdapter, "agy", "login --status", "models"),
        (
            OpenCodeAdapter,
            "opencode",
            "auth list --format json --standalone",
            "models --standalone",
        ),
    ],
)
def test_sign_in_failures_are_unavailable_with_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[ClaudeCliAdapter],
    executable: str,
    sign_in_key: str,
    models_key: str | None,
) -> None:
    commands: dict[str, dict[str, object]] = {sign_in_key: _ok("nope", "boom", code=2)}
    if models_key is not None:
        commands[models_key] = _ok("")
    _install(tmp_path, monkeypatch, executable, commands)

    found = adapter_cls().discover(tree)

    assert found.sign_in == "unavailable"
    assert found.sign_in_reason
    assert executable in found.sign_in_reason


@pytest.mark.parametrize(
    ("adapter_cls", "executable", "sign_in_key", "models_key", "bad_stdout"),
    [
        (ClaudeCliAdapter, "claude", "auth status --json", None, "{"),
        (CursorAdapter, "cursor-agent", "status --format json", "models", "[]"),
        (
            OpenCodeAdapter,
            "opencode",
            "auth list --format json --standalone",
            "models --standalone",
            "{}",
        ),
    ],
)
def test_invalid_sign_in_json_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[ClaudeCliAdapter],
    executable: str,
    sign_in_key: str,
    models_key: str | None,
    bad_stdout: str,
) -> None:
    commands: dict[str, dict[str, object]] = {sign_in_key: _ok(bad_stdout)}
    if models_key is not None:
        commands[models_key] = _ok("")
    _install(tmp_path, monkeypatch, executable, commands)

    found = adapter_cls().discover(tree)

    assert found.sign_in == "unavailable"
    assert found.sign_in_reason


@pytest.mark.parametrize(
    ("adapter_cls", "executable", "sign_in_commands", "models_key"),
    [
        (
            CodexAdapter,
            "codex",
            {"login status": _ok("Logged in")},
            "debug models",
        ),
        (
            CursorAdapter,
            "cursor-agent",
            {"status --format json": _ok(json.dumps({"isAuthenticated": True}))},
            "models",
        ),
        (
            AntigravityAdapter,
            "agy",
            {"login --status": _ok()},
            "models",
        ),
        (
            OpenCodeAdapter,
            "opencode",
            {"auth list --format json --standalone": _ok("[]")},
            "models --standalone",
        ),
    ],
)
def test_invalid_model_output_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[CodexAdapter],
    executable: str,
    sign_in_commands: dict[str, dict[str, object]],
    models_key: str,
) -> None:
    stdout = "{" if executable == "codex" else "Error: service offline\n"
    commands = {**sign_in_commands, models_key: _ok(stdout)}
    _install(tmp_path, monkeypatch, executable, commands)

    found = adapter_cls().discover(tree)

    assert found.models.status == "unavailable"
    assert found.models.reason
    assert found.models.models == ()


def test_cursor_rejects_empty_description_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "cursor-agent",
        {
            "status --format json": _ok(json.dumps({"isAuthenticated": True})),
            "models": _ok("gpt-5 - \n"),
        },
    )

    found = CursorAdapter().discover(tree)

    assert found.models.status == "unavailable"
    assert found.models.reason is not None
    assert "cursor-agent models" in found.models.reason
    assert "gpt-5 -" in found.models.reason


def test_codex_rejects_model_entry_without_slug(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    _install(
        tmp_path,
        monkeypatch,
        "codex",
        {
            "login status": _ok("Logged in"),
            "debug models": _ok(json.dumps({"models": [{"visibility": "list"}]})),
        },
    )

    found = CodexAdapter().discover(tree)

    assert found.models.status == "unavailable"
    assert found.models.reason


@pytest.mark.parametrize(
    ("adapter_cls", "executable", "commands"),
    [
        (
            ClaudeCliAdapter,
            "claude",
            {"auth status --json": _ok(json.dumps({"loggedIn": True}), sleep=2)},
        ),
        (
            CodexAdapter,
            "codex",
            {"login status": _ok("Logged in", sleep=2), "debug models": _ok("{}", sleep=2)},
        ),
        (
            CursorAdapter,
            "cursor-agent",
            {
                "status --format json": _ok(json.dumps({"isAuthenticated": True}), sleep=2),
                "models": _ok("gpt-5\n", sleep=2),
            },
        ),
        (
            AntigravityAdapter,
            "agy",
            {"login --status": _ok(sleep=2), "models": _ok("gemini\n", sleep=2)},
        ),
        (
            OpenCodeAdapter,
            "opencode",
            {
                "auth list --format json --standalone": _ok("[]", sleep=2),
                "models --standalone": _ok("openai/gpt-5\n", sleep=2),
            },
        ),
    ],
)
def test_timeouts_are_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[ClaudeCliAdapter],
    executable: str,
    commands: dict[str, dict[str, object]],
) -> None:
    monkeypatch.setattr(adapter_cls, "discovery_timeout_s", 0.2)
    _install(tmp_path, monkeypatch, executable, commands)

    found = adapter_cls().discover(tree)

    if adapter_cls is ClaudeCliAdapter:
        assert found.sign_in == "unavailable"
        assert found.sign_in_reason is not None
        assert "timed out" in found.sign_in_reason
        assert executable in found.sign_in_reason
    else:
        assert found.sign_in == "unavailable"
        assert found.sign_in_reason is not None
        assert "timed out" in found.sign_in_reason
        assert found.models.status == "unavailable"
        assert found.models.reason is not None
        assert "timed out" in found.models.reason


@pytest.mark.parametrize(
    ("adapter_cls", "executable", "sign_in_commands", "models_key"),
    [
        (CodexAdapter, "codex", {"login status": _ok("Logged in")}, "debug models"),
        (
            CursorAdapter,
            "cursor-agent",
            {"status --format json": _ok(json.dumps({"isAuthenticated": True}))},
            "models",
        ),
        (AntigravityAdapter, "agy", {"login --status": _ok()}, "models"),
        (
            OpenCodeAdapter,
            "opencode",
            {"auth list --format json --standalone": _ok("[]")},
            "models --standalone",
        ),
    ],
)
def test_model_command_nonzero_exit_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    adapter_cls: type[CodexAdapter],
    executable: str,
    sign_in_commands: dict[str, dict[str, object]],
    models_key: str,
) -> None:
    commands = {**sign_in_commands, models_key: _ok("", "failed", code=3)}
    _install(tmp_path, monkeypatch, executable, commands)

    found = adapter_cls().discover(tree)

    assert found.models.status == "unavailable"
    assert found.models.reason is not None
    assert executable in found.models.reason
    assert found.models.models == ()


class _RunOnly:
    def run(self, job: AgentJob) -> AgentResult:
        return AgentResult(
            status="ok",
            error_kind="none",
            final_text="ran",
            runner="acme",
            model=job.model,
        )


def test_run_only_adapter_loads_runs_and_reports_unavailable_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    prompt = tmp_path / "prompt.md"
    prompt.write_text("do the task\n", encoding="utf-8")
    job = AgentJob(
        role="build",
        prompt_file=prompt,
        cwd=tree,
        extra_dirs=(),
        allowed_paths=("**",),
        tools="edit",
        model=None,
        timeout_s=5,
        transcript_file=tmp_path / "job.transcript",
    )
    monkeypatch.setattr(
        "orchestra.conductor.agents.resolve_plugin",
        lambda *_args, **_kwargs: SimpleNamespace(load=lambda: _RunOnly),
    )
    monkeypatch.setattr(
        "orchestra.config.providers.scope_registrations",
        lambda _scope: (
            SimpleNamespace(
                descriptor=SimpleNamespace(plugin_id="acme"),
                load=lambda: _RunOnly,
            ),
        ),
    )

    result = load_adapter("acme").run(job)
    found = discover_providers(tree)

    assert result.final_text == "ran"
    assert found[0].id == "acme"
    assert found[0].installed is None
    assert found[0].sign_in == "unavailable"
    assert found[0].sign_in_reason == "provider does not support discovery"
    assert found[0].models.reason == "provider does not support discovery"


def test_discover_providers_keeps_other_adapters_when_one_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    class Healthy:
        def discover(self, cwd: Path) -> object:
            del cwd
            from orchestra.config.providers import ProviderDiscovery

            return ProviderDiscovery(
                installed=True,
                sign_in="signed-in",
                login_instruction="ok login",
                models=ModelCatalog.available(("m1",)),
            )

    class Exploding:
        def discover(self, cwd: Path) -> object:
            del cwd
            raise RuntimeError("nope")

    def load_broken() -> object:
        raise ImportError("missing")

    monkeypatch.setattr(
        "orchestra.config.providers.scope_registrations",
        lambda _scope: (
            SimpleNamespace(descriptor=SimpleNamespace(plugin_id="broken"), load=load_broken),
            SimpleNamespace(
                descriptor=SimpleNamespace(plugin_id="exploding"),
                load=lambda: Exploding,
            ),
            SimpleNamespace(
                descriptor=SimpleNamespace(plugin_id="healthy"),
                load=lambda: Healthy,
            ),
        ),
    )

    found = {item.id: item for item in discover_providers(tree)}

    assert found["healthy"].models.models == ("m1",)
    assert found["broken"].sign_in_reason == "provider load failed: missing"
    assert found["exploding"].sign_in_reason == "discovery failed: nope"


def test_malformed_plugin_catalog_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    def boom(_scope: str) -> tuple[()]:
        raise PluginCatalogError("duplicate plugin id 'codex'")

    monkeypatch.setattr("orchestra.config.providers.scope_registrations", boom)

    with pytest.raises(PluginCatalogError, match="duplicate plugin id"):
        discover_providers(tree)


def test_discover_providers_uses_real_registrations_with_stubs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    catalogs = {
        "claude": {"auth status --json": _ok(json.dumps({"loggedIn": True}))},
        "codex": {
            "login status": _ok("Logged in"),
            "debug models": _ok(json.dumps({"models": [{"slug": "gpt-5"}]})),
        },
        "cursor-agent": {
            "status --format json": _ok(json.dumps({"isAuthenticated": True})),
            "models": _ok("gpt-5\n"),
        },
        "agy": {"login --status": _ok(), "models": _ok("gemini-2.5\n")},
        "opencode": {
            "auth list --format json --standalone": _ok("[]"),
            "models --standalone": _ok("openai/gpt-5\n"),
        },
    }
    for executable, commands in catalogs.items():
        _write_stub(bin_dir, executable, commands, tmp_path / f"{executable}.seen.json")
    monkeypatch.setenv("PATH", str(bin_dir))

    found = {item.id: item for item in discover_providers(tree, enabled=("codex",))}

    assert set(found) >= {"claude-cli", "codex", "cursor", "antigravity", "opencode"}
    assert found["claude-cli"].models.status == "unavailable"
    assert found["codex"].enabled is True
    assert found["codex"].models.models == ("gpt-5",)
    assert found["cursor"].models.models == ("gpt-5",)
    assert found["antigravity"].sign_in == "signed-in"
    assert found["opencode"].sign_in == "signed-out"
    assert found["cursor"].enabled is False
