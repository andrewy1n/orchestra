"""Plugin scopes and their entry point groups."""

from collections.abc import Mapping
from typing import Literal

PluginScope = Literal[
    "composer.ideas",
    "tuner.verify",
    "tuner.profiles",
    "conductor.land",
    "conductor.merge_evidence",
    "conductor.agent",
    "conductor.check_runner",
    "canon.rules",
]
PLUGIN_GROUPS: Mapping[PluginScope, str] = {
    "composer.ideas": "orchestra.composer.ideas",
    "tuner.verify": "orchestra.tuner.verify",
    "tuner.profiles": "orchestra.tuner.profiles",
    "conductor.land": "orchestra.conductor.land",
    "conductor.merge_evidence": "orchestra.conductor.merge_evidence",
    "conductor.agent": "orchestra.conductor.agent",
    "conductor.check_runner": "orchestra.conductor.check_runner",
    "canon.rules": "orchestra.canon.rules",
}
