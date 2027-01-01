from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.agent_config import (
    AgentSettings,
    ProfileSpec,
    Quota,
    RunnerSpec,
    TierSpec,
    load_agent_settings,
)
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
AGENTS = """
[agents]
tier_order = ["light", "heavy"]

[agents.runners.small]
adapter = "claude-cli"
model = "s"
tags = ["python"]
quota = { window = "5h", max_jobs = 40 }

[agents.runners.big]
adapter = "codex"
context = 200000
weight = 3

[agents.tiers.light]
pool = ["small", "big"]
policy = "least-used"

[agents.tiers.heavy]
pool = ["big"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "heavy"
XL = "heavy"

[agents.profiles.careful]
pool = ["big"]
min_context = 200000

[agents.roles]
repair = "light"
review = "heavy"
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


def test_the_agents_table_loads_into_typed_settings(primary: Path) -> None:
    settings = _load(primary, AGENTS)

    assert settings == AgentSettings(
        runners={
            "small": RunnerSpec(
                "small", "claude-cli", "s", frozenset({"python"}), quota=Quota(18000, 40)
            ),
            "big": RunnerSpec("big", "codex", context=200000, weight=3),
        },
        tier_order=("light", "heavy"),
        tiers={
            "light": TierSpec(("small", "big"), "least-used"),
            "heavy": TierSpec(("big",), "preference"),
        },
        sizes={"XS": "light", "S": "light", "M": "light", "L": "heavy", "XL": "heavy"},
        roles={"repair": "light", "review": "heavy"},
        profiles={"careful": ProfileSpec(("big",), 200000)},
        quota_wait_max_s=900,
        pause_after_faults=3,
        cooldown_s=900,
    )


@pytest.mark.parametrize(
    ("section", "runner"),
    [
        ("", RunnerSpec("claude-cli", "claude-cli")),
        ('[deliver]\nadapter = "codex"\nmodel = "m"\n', RunnerSpec("codex", "codex", "m")),
    ],
)
def test_without_an_agents_table_one_runner_serves_every_job(
    primary: Path, section: str, runner: RunnerSpec
) -> None:
    settings = _load(primary, section)

    assert settings.runners == {runner.name: runner}
    (tier,) = settings.tier_order
    assert settings.tiers == {tier: TierSpec((runner.name,), "preference")}
    assert settings.sizes == dict.fromkeys(("XS", "S", "M", "L", "XL"), tier)
    assert settings.roles == {"repair": tier, "review": tier}


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("[agents]\n", "[agents]\npool = []\n", "agents has an unknown key: pool"),
        ('model = "s"', 'models = "s"', "agents.runners.small has an unknown key: models"),
        ("max_jobs = 40", "jobs = 40", "agents.runners.small.quota has an unknown key: jobs"),
        ('policy = "preference"', "order = 1", "agents.tiers.heavy has an unknown key: order"),
        ("min_context", "context", "agents.profiles.careful has an unknown key: context"),
        ('XS = "light"', 'XXS = "light"', "agents.sizes has an unknown key: XXS"),
        ('repair = "light"', 'build = "light"', "agents.roles has an unknown key: build"),
        ('"codex"', '"nope"', "agents.runners.big.adapter: unknown conductor.agent plugin: nope"),
        ('adapter = "codex"\n', "", "agents.runners.big.adapter is required"),
        ('"least-used"', '"random"', "agents.tiers.light.policy must be one of .*'random'"),
        ('["small", "big"]', '["ghost"]', "tiers.light.pool names an undefined runner: ghost"),
        ('pool = ["big"]\nmin', 'pool = ["ghost"]\nmin', "careful.pool names an undefined runner"),
        ('["light", "heavy"]', '["light", "max"]', "tier_order names an undefined tier: max"),
        ('["light", "heavy"]', '["light"]', "tier_order is missing tiers: heavy"),
        ('["light", "heavy"]', '["light", "light", "heavy"]', "lists a tier twice: light"),
        ('XL = "heavy"', 'XL = "max"', "agents.sizes.XL names an undefined tier: max"),
        ('XL = "heavy"\n', "", "agents.sizes is missing: XL"),
        ('review = "heavy"', 'review = "max"', "agents.roles.review names an undefined tier: max"),
        ('review = "heavy"\n', "", "agents.roles is missing: review"),
        ('"5h"', '"5w"', "small.quota.window must be a positive integer with s, m, h or d"),
        ('"5h"', '"0h"', "small.quota.window must be a positive integer with s, m, h or d"),
        ("max_jobs = 40", "max_jobs = 0", "small.quota.max_jobs must be a positive integer"),
        ('pool = ["big"]\npolicy', "pool = []\npolicy", "heavy.pool must name at least one runner"),
        ('XL = "heavy"', "XL = 5", "agents.sizes.XL must be a tier name"),
        ("[agents]\n", "[agents]\ncooldown_s = -1\n", "cooldown_s must be a non-negative integer"),
        ("weight = 3", "weight = 0", "big.weight must be a positive integer"),
        ("context = 200000\n", "context = true\n", "big.context must be a positive integer"),
    ],
)
def test_a_bad_agents_table_fails_and_names_the_fault(
    primary: Path, old: str, new: str, message: str
) -> None:
    assert old in AGENTS
    with pytest.raises(ProjectConfigError, match=message):
        _load(primary, AGENTS.replace(old, new, 1))


@pytest.mark.parametrize("key", ["adapter", "model"])
@pytest.mark.parametrize("agents_are_local", [False, True])
def test_an_agents_table_conflicts_with_a_deliver_runner_key(
    primary: Path, key: str, agents_are_local: bool
) -> None:
    value = "claude-cli" if key == "adapter" else "m"
    deliver = f'[deliver]\n{key} = "{value}"\n'
    section, local = (deliver, AGENTS) if agents_are_local else (deliver + AGENTS, None)

    with pytest.raises(ProjectConfigError, match=rf"deliver\.{key} cannot be set"):
        _load(primary, section, local)


def test_other_deliver_keys_stay_valid_with_an_agents_table(primary: Path) -> None:
    assert _load(primary, "[deliver]\nfix_retries = 1\n" + AGENTS).tier_order == ("light", "heavy")


def test_the_local_file_changes_keys_and_replaces_lists(primary: Path) -> None:
    local = """
[agents]
cooldown_s = 5
[agents.runners.small]
model = "local-model"
[agents.tiers.light]
pool = ["big"]
"""
    settings = _load(primary, AGENTS, local)

    assert settings.cooldown_s == 5
    assert settings.runners["small"].model == "local-model"
    assert settings.runners["small"].quota == Quota(18000, 40)
    assert settings.tiers["light"] == TierSpec(("big",), "least-used")


def test_a_tracked_pool_may_name_a_local_runner(primary: Path) -> None:
    tracked = AGENTS.replace('pool = ["small", "big"]', 'pool = ["mine"]')

    settings = _load(primary, tracked, '[agents.runners.mine]\nadapter = "cursor"\n')

    assert settings.runners["mine"].adapter == "cursor"
    assert settings.tiers["light"].pool == ("mine",)


def test_the_local_file_alone_may_add_the_agents_table(primary: Path) -> None:
    assert set(_load(primary, "", AGENTS).runners) == {"small", "big"}


@pytest.mark.parametrize("table", ["checks.x", "levels.x", "land", "deliver"])
def test_an_unknown_local_table_fails_and_is_named(primary: Path, table: str) -> None:
    with pytest.raises(
        ProjectConfigError,
        match=rf"may set \[agents\], \[dashboard\] and \[verification\] only, not: {table[:4]}",
    ):
        _load(primary, AGENTS, f"[{table}]\n")


@pytest.mark.parametrize("table", ["checks.x", "levels.x", "land", "deliver"])
def test_an_unknown_verification_local_key_fails_and_is_named(primary: Path, table: str) -> None:
    key = table.split(".")[0]
    with pytest.raises(ProjectConfigError, match=rf"verification\.{key}"):
        _load(primary, AGENTS, f"[verification.{key}]\n")


def test_a_local_file_that_git_tracks_fails_and_is_named(primary: Path) -> None:
    (primary / "orchestra.local.toml").write_text("")
    Git(primary).text("add", "orchestra.local.toml")

    with pytest.raises(ProjectConfigError, match=r"git tracks .*orchestra\.local\.toml"):
        _load(primary, AGENTS)


def test_invalid_local_toml_fails_and_names_the_file(primary: Path) -> None:
    with pytest.raises(ProjectConfigError, match=r"invalid TOML in .*orchestra\.local\.toml"):
        _load(primary, AGENTS, "[agents\n")
