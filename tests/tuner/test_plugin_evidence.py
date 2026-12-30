from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.extensions import PluginDescriptor, compute_execution_identity
from orchestra.conductor.verification.review.review_technique import ReviewTechnique
from orchestra.config.project_config import DEFAULT_RUNNER, load_project_config_at_revision
from orchestra.tuner.plugins import api as plugins
from orchestra.tuner.plugins.manifest import runner_digest
from orchestra.tuner.plugins.plugin_evidence import (
    NAMESPACE,
    _execution_identity,
    canonical_payload,
    sign_plugin_result,
    verify_plugin_evidence,
)

_CONFIG = """[verify.unit]
runner = {runner}

[checks.unit-tests]
kind = "dynamic"
plugin = "unit"

[checks.review]
kind = "review"
plugin = "review"
"""


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _seed_repo(root: Path) -> tuple[str, Path, tuple[str, ...]]:
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "plugin-test@example.com")
    _git(root, "config", "user.name", "plugin test")
    key_path = root.parent / "plugin-evidence-key"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path), "-q"],
        check=True,
        capture_output=True,
    )
    public_key = subprocess.run(
        ["ssh-keygen", "-y", "-f", str(key_path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    signer = f'plugin-test namespaces="{NAMESPACE}" {" ".join(public_key.split()[:2])}\n'
    allowed_signers = root / ".tuner" / "allowed_signers"
    allowed_signers.parent.mkdir(parents=True)
    allowed_signers.write_text(signer, encoding="utf-8")
    runner = DEFAULT_RUNNER
    (root / "orchestra.toml").write_text(_CONFIG.format(runner=list(runner)), encoding="utf-8")
    _git(root, "add", "orchestra.toml", ".tuner/allowed_signers")
    _git(root, "commit", "-qm", "base")
    return _git(root, "rev-parse", "HEAD"), key_path, runner


def _plugin_result(root: Path, revision: str, runner: tuple[str, ...]) -> plugins.PluginResult:
    identity, execution_digest, expected_runner = _execution_identity(root, revision, "unit")
    return plugins.PluginResult(
        plugin_id="unit",
        stage="phase",
        revision=revision,
        result="pass",
        runner_digest=expected_runner,
        output={"tests/test_widget.py::test_widget": "passed"},
        execution_identity=identity,
        execution_digest=execution_digest,
    )


def _review_result(root: Path, revision: str) -> plugins.PluginResult:
    output = (
        "verdict: PASS\nfindings: []\nintegration:\n"
        "  interfaces: stable\n  assumptions: reviewed\n"
        "  invariants: preserved\n  conflicts: none\n"
    )
    config = load_project_config_at_revision(root, revision)
    technique = ReviewTechnique().run(
        config,
        plugins.PluginContext(
            root=root,
            stage="phase",
            revision=revision,
            reviewer_output=output,
            kind="deliver",
            domain="general",
        ),
    )
    identity, execution_digest, expected_runner = _execution_identity(root, revision, "review")
    return plugins.PluginResult(
        plugin_id="review",
        stage="phase",
        revision=revision,
        result=technique.verdict,
        runner_digest=expected_runner,
        output=technique.output,
        execution_identity=identity,
        execution_digest=execution_digest,
    )


def test_runner_digest_uses_canonical_argv(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)

    assert evidence.runner_digest == runner_digest(runner)
    assert evidence.execution_identity is not None
    assert evidence.execution_identity["scope"] == "tuner.verify"
    assert evidence.execution_identity["plugin_id"] == "unit"
    assert evidence.execution_identity["distribution_name"] == "orchestra"
    assert evidence.execution_identity["distribution_version"] == "0.1.0"
    assert evidence.execution_identity["execution_definition"] == {"runner_argv": list(runner)}


def test_execution_identity_canonical_hash_preserves_argv_boundaries() -> None:
    descriptor = PluginDescriptor(
        scope="tuner.verify",
        plugin_id="unit",
        target="orchestra.tuner.plugins.api:UnitPlugin",
        distribution="orchestra",
        version="1.0",
        api_version="2",
        config_shape={},
    )
    first = compute_execution_identity(
        descriptor, {"value": "same"}, {"runner_argv": ["--path", "a b"]}
    )
    repeat = compute_execution_identity(
        descriptor, {"value": "same"}, {"runner_argv": ["--path", "a b"]}
    )
    changed = compute_execution_identity(
        descriptor, {"value": "same"}, {"runner_argv": ["--path a", "b"]}
    )

    assert first.digest == repeat.digest
    assert first.digest != changed.digest


def test_execution_identity_mismatch_is_rejected_for_each_bound_field(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)
    assert evidence.execution_identity is not None
    mutations = {
        "scope": "composer.ideas",
        "plugin_id": "other",
        "entry_point_target": "other:Plugin",
        "distribution_name": "other",
        "distribution_version": "99",
        "api_version": "99",
        "parameters": {"changed": True},
        "execution_definition": {"runner_argv": ["changed"]},
    }

    for field, value in mutations.items():
        identity = {**evidence.execution_identity, field: value}
        forged = replace(evidence, execution_identity=identity)
        assert verify_plugin_evidence(root, forged, expected_revision=revision) == (
            False,
            "execution identity mismatch",
        )


def test_core_checks_identity_before_signing(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    result = _plugin_result(root, revision, runner)

    with pytest.raises(ValueError, match="execution identity"):
        sign_plugin_result(
            root,
            replace(result, execution_digest="sha256:" + "0" * 64),
            key_path=key_path,
        )


def test_plugin_payload_uses_v2_and_binds_execution_identity() -> None:
    from orchestra.tuner.plugins.plugin_evidence import PluginEvidence

    evidence = PluginEvidence(
        plugin_id="unit",
        stage="phase",
        commit="commit",
        config_digest="config",
        runner_digest="runner",
        result="pass",
        output_hash="output",
        output={"test": "passed"},
        signature="",
        execution_identity={"digest": "sha256:identity"},
    )

    assert canonical_payload(evidence) == (
        b'orchestra-plugin-evidence v2\n{"commit":"commit","config_digest":"config",'
        b'"execution_identity":{"digest":"sha256:identity"},'
        b'"output":{"test":"passed"},"output_hash":"output","plugin_id":"unit",'
        b'"result":"pass","runner_digest":"runner","stage":"phase"}\n'
    )


def test_allowlisted_signature_verifies(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)

    assert verify_plugin_evidence(root, evidence, expected_revision=revision) == (True, "")


def test_invalid_signature_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)
    forged = replace(evidence, signature="invalid signature")

    assert verify_plugin_evidence(root, forged, expected_revision=revision) == (
        False,
        "bad signature",
    )


def test_mismatched_commit_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)
    (root / "README.md").write_text("next commit\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "next")

    assert verify_plugin_evidence(root, evidence, expected_revision="HEAD") == (
        False,
        "commit mismatch",
    )


def test_mismatched_runner_digest_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)
    forged = replace(evidence, runner_digest="sha256:" + "0" * 64)

    assert verify_plugin_evidence(root, forged, expected_revision=revision) == (
        False,
        "runner digest mismatch",
    )


def test_actual_review_verdict_is_signed_and_verified(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, _runner = _seed_repo(root)
    result = _review_result(root, revision)

    evidence = sign_plugin_result(root, result, key_path=key_path)

    assert evidence.result == "pass"
    assert isinstance(evidence.output, dict)
    assert evidence.output["verdict"] == "PASS"
    assert verify_plugin_evidence(root, evidence, expected_revision=revision) == (True, "")


def test_review_evidence_cannot_sign_ready_or_mismatched_verdict(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    revision, key_path, _runner = _seed_repo(root)
    result = _review_result(root, revision)

    with pytest.raises(ValueError, match="invalid verdict"):
        sign_plugin_result(root, replace(result, result="ready"), key_path=key_path)


def test_plugin_no_catalog_check_uses_is_rejected_for_signing_and_verifying(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    evidence = sign_plugin_result(root, _plugin_result(root, revision, runner), key_path=key_path)
    (root / "orchestra.toml").write_text(
        f"[verify.unit]\nrunner = {list(runner)!r}\n", encoding="utf-8"
    )
    _git(root, "commit", "-qam", "drop checks")
    unused = _git(root, "rev-parse", "HEAD")

    assert verify_plugin_evidence(
        root, replace(evidence, commit=unused), expected_revision=unused
    ) == (
        False,
        "no catalog check uses the plugin",
    )
    with pytest.raises(ValueError, match="no catalog check uses the plugin"):
        sign_plugin_result(root, _plugin_result(root, unused, runner), key_path=key_path)


def test_evidence_and_replay_name_an_invalid_plugin_field(tmp_path: Path) -> None:
    from orchestra.canon.extensions import PluginCatalogError
    from orchestra.tuner.plugins.plugin_evidence import _config_digest
    from orchestra.tuner.plugins.technique import replay_identity_at_revision

    root = tmp_path / "repo"
    revision, key_path, runner = _seed_repo(root)
    result = _plugin_result(root, revision, runner)
    evidence = sign_plugin_result(root, result, key_path=key_path)
    config_path = root / "orchestra.toml"
    with config_path.open("a", encoding="utf-8") as config:
        config.write('\n[verify.replay]\ntechnique = "meta-diff-coverage"\n')
        config.write("\n[verify.meta-diff-coverage]\ncoverage_json = 5\n")
        config.write('\n[checks.coverage]\nkind = "dynamic"\nplugin = "meta-diff-coverage"\n')
    _git(root, "commit", "-qam", "Set invalid plugin configuration")
    invalid = _git(root, "rev-parse", "HEAD")
    plugin_id = "meta-diff-coverage"
    expected = r"^verify\.meta-diff-coverage\.coverage_json:"
    with pytest.raises(PluginCatalogError, match=expected):
        replay_identity_at_revision(root, invalid)
    with pytest.raises(PluginCatalogError, match=expected):
        sign_plugin_result(
            root, replace(result, plugin_id=plugin_id, revision=invalid), key_path=key_path
        )
    valid, error = verify_plugin_evidence(
        root,
        replace(
            evidence,
            commit=invalid,
            plugin_id=plugin_id,
            config_digest=_config_digest(root, invalid),
        ),
        expected_revision=invalid,
    )
    assert not valid
    assert error.startswith("verify.meta-diff-coverage.coverage_json:")
