from __future__ import annotations

import random
from pathlib import Path

import pytest

from orchestra.conductor.agents.selection import route_for, select_runner
from orchestra.config.agent_config import (
    AgentSettings,
    ModelSpec,
    Quota,
    RunnerSpec,
    TierSpec,
    enabled_provider_names,
    load_agent_settings,
)
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
POOLS = """
[agents]
tier_order = ["light"]

[agents.runners.small]
adapter = "claude-cli"
model = "s"

[agents.tiers.light]
pool = ["small"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
"""
MODELS = """
[agents]
enabled_providers = ["codex"]
tier_order = ["light"]

[agents.tiers.light]
models = ["codex:gpt-5"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
"""


@pytest.fixture
def primary(tmp_path: Path) -> Path:
    root = tmp_path / "primary"
    root.mkdir()
    Git(root).text("init", "-q")
    return root


def _load(primary: Path, section: str, local: str | None = None) -> AgentSettings:
    worktree = primary.parent / "worktree"
    worktree.mkdir(exist_ok=True)
    (worktree / "orchestra.toml").write_text(BASE + section)
    if local is not None:
        (primary / "orchestra.local.toml").write_text(local)
    return load_agent_settings(worktree, primary)


def test_explicit_enablement_and_explicit_runners_count_as_enabled(primary: Path) -> None:
    enabled = _load(primary, MODELS)
    via_runner = _load(
        primary,
        MODELS.replace('enabled_providers = ["codex"]\n', "").replace(
            "[agents.tiers.light]",
            '[agents.runners.local]\nadapter = "codex"\nmodel = "other"\n\n[agents.tiers.light]',
        ),
    )

    assert enabled.enabled_providers == ("codex",)
    assert enabled_provider_names(enabled) == frozenset({"codex"})
    assert via_runner.enabled_providers == ()
    assert enabled_provider_names(via_runner) == frozenset({"codex"})
    assert via_runner.runners["codex:gpt-5"].generated is True
    assert via_runner.runners["local"].generated is False


def test_disabled_provider_error_names_the_provider_and_enabled_providers(primary: Path) -> None:
    with pytest.raises(ProjectConfigError, match="codex") as excinfo:
        _load(primary, MODELS.replace('enabled_providers = ["codex"]\n', ""))
    message = str(excinfo.value)
    assert "codex" in message
    assert "agents.enabled_providers" in message


def test_unknown_and_duplicate_enabled_providers_fail(primary: Path) -> None:
    with pytest.raises(ProjectConfigError, match=r"unknown conductor\.agent plugin"):
        _load(primary, MODELS.replace('["codex"]', '["nope"]'))
    with pytest.raises(ProjectConfigError, match="lists a provider twice: codex"):
        _load(primary, MODELS.replace('["codex"]', '["codex", "codex"]'))


def test_discovery_alone_creates_no_runners(primary: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> tuple[()]:
        raise AssertionError("config load must not discover providers")

    monkeypatch.setattr("orchestra.config.providers.discover_providers", boom)
    settings = _load(
        primary,
        POOLS.replace("[agents]\n", '[agents]\nenabled_providers = ["codex", "cursor"]\n'),
    )

    assert set(settings.runners) == {"small"}
    assert all(not runner.generated for runner in settings.runners.values())


def test_explicit_runner_stays_valid_when_its_provider_is_not_listed(primary: Path) -> None:
    settings = _load(primary, POOLS)

    assert settings.runners["small"].adapter == "claude-cli"
    assert settings.enabled_providers == ()
    assert enabled_provider_names(settings) == frozenset({"claude-cli"})


def test_tier_models_generate_stable_runner_names(primary: Path) -> None:
    first = _load(primary, MODELS)
    second = _load(primary, MODELS)
    generated = first.runners["codex:gpt-5"]

    assert generated == RunnerSpec(
        name="codex:gpt-5",
        adapter="codex",
        model="gpt-5",
        generated=True,
    )
    assert first.tiers["light"] == TierSpec(
        pool=("codex:gpt-5",),
        policy="preference",
        models=("codex:gpt-5",),
    )
    assert second.runners["codex:gpt-5"].name == generated.name
    assert first.models == ()


def test_pool_and_models_are_exclusive(primary: Path) -> None:
    with pytest.raises(ProjectConfigError, match="exactly one of pool or models"):
        _load(
            primary,
            MODELS.replace(
                'models = ["codex:gpt-5"]',
                'pool = ["codex:gpt-5"]\nmodels = ["codex:gpt-5"]',
            ),
        )
    with pytest.raises(ProjectConfigError, match="exactly one of pool or models"):
        _load(primary, MODELS.replace('models = ["codex:gpt-5"]\n', ""))


def test_duplicate_model_references_and_explicit_name_collisions_fail(primary: Path) -> None:
    with pytest.raises(ProjectConfigError, match="lists a model twice: codex:gpt-5"):
        _load(primary, MODELS.replace('["codex:gpt-5"]', '["codex:gpt-5", "codex:gpt-5"]'))
    collision = MODELS.replace(
        "[agents.tiers.light]",
        '[agents.runners."codex:gpt-5"]\nadapter = "codex"\nmodel = "gpt-5"\n\n[agents.tiers.light]',
    )
    with pytest.raises(ProjectConfigError, match="already exists: codex:gpt-5"):
        _load(primary, collision)


def test_model_metadata_is_validated_and_applied(primary: Path) -> None:
    settings = _load(
        primary,
        MODELS
        + """
[[agents.models]]
provider = "codex"
model = "gpt-5"
tags = ["python"]
context = 200000
weight = 3
quota = { window = "1h", max_jobs = 2 }
""",
    )
    generated = settings.runners["codex:gpt-5"]

    assert settings.models == (
        ModelSpec(
            "codex",
            "gpt-5",
            frozenset({"python"}),
            200000,
            3,
            Quota(3600, 2),
        ),
    )
    assert generated.tags == frozenset({"python"})
    assert generated.context == 200000
    assert generated.weight == 3
    assert generated.quota == Quota(3600, 2)

    with pytest.raises(ProjectConfigError, match="unknown key: extra"):
        _load(
            primary,
            MODELS + '\n[[agents.models]]\nprovider = "codex"\nmodel = "gpt-5"\nextra = 1\n',
        )
    with pytest.raises(ProjectConfigError, match="lists a model twice: codex:gpt-5"):
        _load(
            primary,
            MODELS
            + '\n[[agents.models]]\nprovider = "codex"\nmodel = "gpt-5"\n'
            + '\n[[agents.models]]\nprovider = "codex"\nmodel = "gpt-5"\n',
        )
    with pytest.raises(ProjectConfigError, match=r"unknown conductor\.agent plugin"):
        _load(
            primary,
            MODELS + '\n[[agents.models]]\nprovider = "nope"\nmodel = "gpt-5"\n',
        )
    with pytest.raises(ProjectConfigError, match="provider is required"):
        _load(primary, MODELS + '\n[[agents.models]]\nmodel = "gpt-5"\n')
    with pytest.raises(ProjectConfigError, match="weight must be a positive integer"):
        _load(
            primary,
            MODELS + '\n[[agents.models]]\nprovider = "codex"\nmodel = "gpt-5"\nweight = 0\n',
        )


def test_tier_weights_are_parsed_and_validated(primary: Path) -> None:
    settings = _load(
        primary,
        MODELS.replace(
            'policy = "preference"',
            'policy = "weighted"\nweights = { "codex:gpt-5" = 4 }',
        ),
    )

    assert dict(settings.tiers["light"].weights) == {"codex:gpt-5": 4}
    with pytest.raises(ProjectConfigError, match="outside the pool: ghost"):
        _load(
            primary,
            MODELS.replace(
                'policy = "preference"',
                'policy = "weighted"\nweights = { ghost = 1 }',
            ),
        )
    with pytest.raises(ProjectConfigError, match="must be a positive integer"):
        _load(
            primary,
            MODELS.replace(
                'policy = "preference"',
                'policy = "weighted"\nweights = { "codex:gpt-5" = 0 }',
            ),
        )


def test_existing_agents_config_keeps_runners_tiers_and_selection(primary: Path) -> None:
    settings = _load(primary, POOLS)
    route = route_for(settings, "light")
    picked = select_runner(settings, route, (), lambda: 1.0, random.Random(1))

    assert settings.runners == {"small": RunnerSpec("small", "claude-cli", "s")}
    assert settings.tiers == {"light": TierSpec(("small",), "preference")}
    assert settings.enabled_providers == ()
    assert settings.models == ()
    assert route.pool == ("small",)
    assert route.weights == {}
    assert picked.runner is not None
    assert picked.runner.name == "small"


def test_profiles_may_name_generated_runners(primary: Path) -> None:
    settings = _load(
        primary,
        MODELS + '\n[agents.profiles.careful]\npool = ["codex:gpt-5"]\n',
    )

    assert settings.profiles["careful"].pool == ("codex:gpt-5",)


def test_shared_model_across_tiers_generates_one_runner(primary: Path) -> None:
    settings = _load(
        primary,
        MODELS.replace('tier_order = ["light"]', 'tier_order = ["light", "heavy"]')
        + """
[agents.tiers.heavy]
models = ["codex:gpt-5"]
policy = "preference"
""",
    )

    assert set(settings.runners) == {"codex:gpt-5"}
    assert settings.tiers["heavy"].pool == ("codex:gpt-5",)
