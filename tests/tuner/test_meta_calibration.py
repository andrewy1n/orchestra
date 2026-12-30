from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfig
from orchestra.tuner.meta.base_replay import BaseReplayPlugin
from orchestra.tuner.meta.churn import ChurnAuditPlugin
from orchestra.tuner.meta.diff_coverage import DiffCoveragePlugin
from orchestra.tuner.meta.sensitivity import SensitivityPlugin
from orchestra.tuner.meta.trust_surface import TrustSurfacePlugin
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext

CONFIG = ProjectConfig(
    runner=("python", "-m", "pytest", "{tests}", "--junitxml={report}"),
    land_adapter="none",
    land_configured=False,
    merge_policy="human",
    verify_config={},
    land_config={},
    replay_technique="unit",
    small_wave_budget_minutes=15,
)


@pytest.mark.parametrize(
    "plugin",
    [
        TrustSurfacePlugin(),
        ChurnAuditPlugin(),
        BaseReplayPlugin(),
        DiffCoveragePlugin(),
        SensitivityPlugin(),
    ],
    ids=lambda plugin: plugin.plugin_id,
)
@pytest.mark.parametrize("missing", ["kind", "domain"])
def test_meta_verifier_refuses_to_run_without_kind_and_domain(
    plugin: BuiltinPlugin, missing: str, tmp_path: Path
) -> None:
    context = PluginContext(
        root=tmp_path, stage="phase", revision="HEAD", kind="repair", domain="general"
    )
    with pytest.raises(ValueError, match="kind and domain"):
        plugin.run(CONFIG, replace(context, **{missing: None}))


def test_every_meta_verifier_declares_that_it_requires_calibration() -> None:
    plugins = [
        TrustSurfacePlugin(),
        ChurnAuditPlugin(),
        BaseReplayPlugin(),
        DiffCoveragePlugin(),
        SensitivityPlugin(),
    ]
    assert [plugin.requires_calibration for plugin in plugins] == [True] * 5
