from __future__ import annotations

import re
from pathlib import Path


def test_plugin_author_guide_covers_each_scope_and_compiles_python_examples() -> None:
    guide = Path(__file__).parents[2] / "docs" / "plugins.md"
    content = guide.read_text(encoding="utf-8")
    example_metadata = (
        Path(__file__).parents[2] / "examples" / "third-party-plugins" / "pyproject.toml"
    ).read_text(encoding="utf-8")

    for required_text in (
        "orchestra.composer.ideas",
        "orchestra.tuner.verify",
        "orchestra.conductor.land",
        "orchestra.conductor.merge_evidence",
        "orchestra.conductor.check_runner",
        "CheckRunner",
        "IdeaSourceRequest",
        "IdeaSourceItem",
        "list_ideas",
        "VerificationTechnique",
        "TechniqueResult",
        "LandAdapter",
        "LandingResult",
        "EvidenceSnapshot",
        "orchestra plugins list",
        "[checks.acme]",
        "[land.config]",
        "[merge_evidence.config]",
    ):
        assert required_text in content
    for entry_point in (
        '"orchestra.composer.ideas"',
        '"orchestra.tuner.verify"',
        '"orchestra.conductor.land"',
        "example-ideas",
        "example-checks",
        "example-land",
    ):
        assert entry_point in example_metadata

    examples = re.findall(r"```python\n(.*?)```", content, flags=re.DOTALL)
    assert len(examples) == 8
    for index, example in enumerate(examples):
        compile(example, f"plugin-guide-{index}.py", "exec")
