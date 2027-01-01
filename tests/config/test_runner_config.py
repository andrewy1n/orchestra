from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.agent_config import read_local_config
from orchestra.config.project_config import ProjectConfigError
from orchestra.config.runner_config import CheckRouting, load_check_routing
from orchestra.tools.git import Git

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]
"""


def _load(root: Path, tracked: str = "", local: str | None = None) -> CheckRouting:
    root.mkdir(parents=True, exist_ok=True)
    Git(root).text("init", "-q")
    (root / "orchestra.toml").write_text(BASE + tracked, encoding="utf-8")
    if local is not None:
        (root / "orchestra.local.toml").write_text(local, encoding="utf-8")
    return load_check_routing(root, root)


def test_no_tables_route_to_the_builtin_local_runner(tmp_path: Path) -> None:
    routing = _load(tmp_path)

    assert routing.pool == ("local",)
    assert routing.policy == "preference"
    assert routing.prefer_remote_within_s is None
    assert routing.runner.adapter == "local"
    assert set(routing.runners) == {"local"}


def test_a_runner_and_routing_table_load_and_parse_the_duration(tmp_path: Path) -> None:
    routing = _load(
        tmp_path,
        """
[verification.runners.mine]
adapter = "local"

[verification.routing]
pool = ["mine"]
policy = "fastest"
prefer_remote_within = "5m"
""",
    )

    assert routing.runner.name == "mine"
    assert routing.runner.adapter == "local"
    assert routing.policy == "fastest"
    assert routing.prefer_remote_within_s == 300


def test_a_pool_names_several_defined_runners_in_order(tmp_path: Path) -> None:
    routing = _load(
        tmp_path,
        """
[verification.runners.first]
adapter = "local"

[verification.runners.second]
adapter = "local"

[verification.routing]
pool = ["second", "local", "first"]
policy = "fastest"
""",
    )

    assert routing.pool == ("second", "local", "first")
    assert routing.runners["second"].name == "second"


def test_local_values_win_and_the_merged_tables_are_checked_once(tmp_path: Path) -> None:
    routing = _load(
        tmp_path,
        """
[verification.runners.remote]
adapter = "missing"

[verification.routing]
pool = ["local"]
policy = "preference"
prefer_remote_within = "1h"
""",
        """
[verification.runners.remote]
adapter = "local"

[verification.runners.ci]
adapter = "local"

[verification.routing]
pool = ["ci"]
policy = "fastest"
prefer_remote_within = "2m"
""",
    )

    assert routing.runner.name == "ci"
    assert routing.policy == "fastest"
    assert routing.prefer_remote_within_s == 120
    assert routing.runners["remote"].adapter == "local"
    assert set(routing.runners) == {"local", "remote", "ci"}


@pytest.mark.parametrize(
    ("tracked", "message"),
    [
        ("[verification.runners.mine]\n", r"verification\.runners\.mine\.adapter is required"),
        (
            '[verification.runners.mine]\nadapter = "nope"\n',
            r"verification\.runners\.mine\.adapter: unknown conductor\.check_runner plugin: nope",
        ),
        (
            '[verification.runners.local]\nadapter = "mine"\n',
            r"verification\.runners\.local\.adapter must be local",
        ),
        (
            '[verification.runners.mine]\nadapter = "local"\nmode = "x"\n',
            r"verification\.runners\.mine\.mode is an unknown key",
        ),
        (
            '[verification.runners.local]\nadapter = "local"\nconfig = { mode = "x" }\n',
            r"verification\.runners\.local\.config.*unknown fields: mode",
        ),
        (
            '[verification.routing]\npool = ["ghost"]\n',
            r"verification\.routing\.pool names an undefined runner: ghost",
        ),
        (
            "[verification.routing]\npool = []\n",
            r"verification\.routing\.pool must name at least one runner",
        ),
        (
            '[verification.routing]\npool = ["local", "local"]\n',
            r"verification\.routing\.pool names a runner more than once: local",
        ),
        (
            '[verification.routing]\npolicy = "preference"\nprefer_remote_within = "5m"\n',
            r"verification\.routing\.prefer_remote_within is valid only with the policy fastest",
        ),
        (
            '[verification.routing]\npolicy = "random"\n',
            r"verification\.routing\.policy must be fastest or preference",
        ),
        (
            '[verification.routing]\nprefer_remote_within = "0m"\n',
            r"verification\.routing\.prefer_remote_within must be a positive integer",
        ),
        (
            '[verification.routing]\nprefer_remote_within = "5w"\n',
            r"verification\.routing\.prefer_remote_within must be a positive integer",
        ),
        (
            "[verification.routing]\nprefer_remote_within = 5\n",
            r"verification\.routing\.prefer_remote_within must be a positive integer",
        ),
        (
            '[verification.routing]\nunknown = "x"\n',
            r"verification\.routing\.unknown is an unknown key",
        ),
        (
            "[verification.runners.mine]\n",
            r"verification\.runners\.mine\.adapter is required",
        ),
    ],
)
def test_invalid_routing_fails_with_the_full_key(
    tmp_path: Path, tracked: str, message: str
) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        _load(tmp_path, tracked)


def test_local_verification_rejects_keys_other_than_runners_and_routing(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    Git(root).text("init", "-q")
    (root / "orchestra.local.toml").write_text(
        '[verification]\nfull_suite = "ci"\n', encoding="utf-8"
    )

    with pytest.raises(ProjectConfigError, match=r"verification\.full_suite"):
        read_local_config(root)
