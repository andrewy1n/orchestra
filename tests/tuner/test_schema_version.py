from __future__ import annotations

from importlib import resources
from pathlib import Path

from orchestra.canon.metadata import MetadataFiles
from orchestra.canon.schema import parse_module
from orchestra.canon.types import get_object

METADATA = MetadataFiles(Path(__file__).resolve().parents[2] / ".canon")


def test_tuner_module_snapshot_and_pin_are_at_1_2_0() -> None:
    text = resources.files("orchestra.tuner.schemas").joinpath("tuner.json").read_text()
    snapshot = METADATA.read_snapshot("tuner")
    assert snapshot is not None
    pins = get_object(METADATA.load_config(), "schemas")
    assert pins is not None

    versions = {
        "module": parse_module(text, "tuner.json")["version"],
        "snapshot": parse_module(snapshot, "tuner.json")["version"],
        "pin": pins["tuner"],
    }

    assert versions == {"module": "1.2.0", "snapshot": "1.2.0", "pin": "1.2.0"}
    assert snapshot == text
