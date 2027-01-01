from __future__ import annotations

import random
from collections import Counter
from pathlib import Path

from orchestra.conductor.agents.ledger import JobEnd, JobStart
from orchestra.conductor.agents.selection import Dropped, Route, route_for, select_runner
from orchestra.config.agent_config import AgentSettings, load_agent_settings
from orchestra.tools.git import Git

NOW = 1_000_000.0
BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
CONFIG = """
[agents]
enabled_providers = ["codex"]
tier_order = ["light", "heavy"]

[[agents.models]]
provider = "codex"
model = "gpt-5"
tags = ["python"]
context = 100
weight = 2
quota = { window = "1h", max_jobs = 1 }

[agents.tiers.light]
models = ["codex:gpt-5"]
policy = "weighted"
weights = { "codex:gpt-5" = 9 }

[agents.tiers.heavy]
models = ["codex:gpt-5"]
policy = "weighted"
weights = { "codex:gpt-5" = 1 }

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "heavy"
XL = "heavy"

[agents.roles]
repair = "light"
review = "heavy"
"""


def _settings(tmp_path: Path, text: str = CONFIG) -> AgentSettings:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    Git(root).text("init", "-q")
    (root / "orchestra.toml").write_text(BASE + text, encoding="utf-8")
    return load_agent_settings(root, root)


def test_the_same_model_can_have_different_weights_in_two_tiers(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    light = route_for(settings, "light")
    heavy = route_for(settings, "heavy")

    assert light.weights["codex:gpt-5"] == 9
    assert heavy.weights["codex:gpt-5"] == 1
    assert settings.runners["codex:gpt-5"].weight == 2


def test_a_tier_without_weights_uses_the_runner_weight(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        CONFIG.replace('weights = { "codex:gpt-5" = 9 }\n', "").replace(
            'models = ["codex:gpt-5"]\npolicy = "weighted"\nweights = { "codex:gpt-5" = 1 }',
            'models = ["codex:gpt-5"]\npolicy = "weighted"',
        ),
    )
    route = route_for(settings, "light")
    other = settings.runners["codex:gpt-5"]

    assert dict(route.weights) == {}
    draws = []
    rng = random.Random(7)
    for _ in range(20):
        picked = select_runner(settings, route, (), lambda: NOW, rng)
        draws.append(None if picked.runner is None else picked.runner.name)
    assert set(draws) == {"codex:gpt-5"}
    assert other.weight == 2


def test_weighted_policy_prefers_the_tier_weight(tmp_path: Path) -> None:
    text = """
[agents]
tier_order = ["light"]

[agents.runners.low]
adapter = "claude-cli"
weight = 1

[agents.runners.high]
adapter = "claude-cli"
weight = 1

[agents.tiers.light]
pool = ["low", "high"]
policy = "weighted"
weights = { high = 9 }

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
    settings = _settings(tmp_path, text)
    route = route_for(settings, "light")

    def draws(seed: int) -> list[str | None]:
        rng = random.Random(seed)
        return [
            None
            if (picked := select_runner(settings, route, (), lambda: NOW, rng)).runner is None
            else picked.runner.name
            for _ in range(1000)
        ]

    counts = Counter(draws(7))
    assert 850 < counts["high"] < 950


def test_generated_runner_capability_quota_and_cooldown_checks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    route = route_for(settings, "light", needs=["python"])
    missing = route_for(settings, "light", needs=["frontend"])
    current = route_for(settings, "light")
    low_context = Route(
        pool=current.pool,
        policy=current.policy,
        min_context=200,
        weights=current.weights,
    )

    assert select_runner(settings, route, (), lambda: NOW, random.Random(1)).runner is not None
    dropped = select_runner(settings, missing, (), lambda: NOW, random.Random(1))
    assert dropped.runner is None
    assert dropped.dropped == (Dropped("codex:gpt-5", "needs"),)
    context = select_runner(settings, low_context, (), lambda: NOW, random.Random(1))
    assert context.dropped == (Dropped("codex:gpt-5", "min_context"),)

    full = (JobStart(job="j", runner="codex:gpt-5", pool=("codex:gpt-5",), at=NOW - 10),)
    quota = select_runner(settings, route, full, lambda: NOW, random.Random(1))
    assert quota.dropped == (Dropped("codex:gpt-5", "quota"),)

    faults = tuple(
        JobEnd(job="j", runner="codex:gpt-5", error_kind="crash", at=NOW - ago)
        for ago in (30, 20, 10)
    )
    paused = select_runner(settings, route, faults, lambda: NOW, random.Random(1))
    assert paused.dropped == (Dropped("codex:gpt-5", "paused"),)


def test_generated_runner_ledger_name_is_stable(tmp_path: Path) -> None:
    first = _settings(tmp_path / "one")
    second = _settings(tmp_path / "two")

    assert first.runners["codex:gpt-5"].name == second.runners["codex:gpt-5"].name == "codex:gpt-5"
