# Plugin author guide

Orchestra discovers installed Python plugins through entry points. Install each plugin in the same environment as Orchestra. Plugin ids are unique within a scope. The same id can appear in another scope.

## Register a plugin

Add an entry point to the plugin distribution's `pyproject.toml`:

```toml
[project.entry-points."orchestra.tuner.verify"]
acme-checks = "acme_orchestra.verify:Technique"

[project.entry-points."orchestra.conductor.land"]
acme-land = "acme_orchestra.land:Adapter"

[project.entry-points."orchestra.conductor.merge_evidence"]
acme-ci = "acme_orchestra.ci:EvidenceAdapter"

[project.entry-points."orchestra.composer.ideas"]
acme-ideas = "acme_orchestra.ideas:Source"

[project.entry-points."orchestra.plugin_api"]
v2 = "acme_orchestra.verify:Technique"

[project.entry-points."orchestra.plugin_config"]
"acme-checks__<base64url-schema>" = "acme_orchestra.verify:Technique"
"acme-land__<base64url-schema>" = "acme_orchestra.land:Adapter"
"acme-ci__<base64url-schema>" = "acme_orchestra.ci:EvidenceAdapter"
"acme-ideas__<base64url-schema>" = "acme_orchestra.ideas:Source"
```

Declare one `plugin_config` entry for every plugin id in the distribution. Encode its JSON object schema as unpadded URL-safe base64 in the entry name after `<plugin-id>__`. Orchestra checks `properties`, `required`, and `additionalProperties` against the matching table in `orchestra.toml`. The entry-point value must reference a Python object. Orchestra reads the API version from the `v2` entry name and rejects missing or unsupported versions. When one plugin id is registered in more than one scope with different shapes, name its scoped shape `<scope>.<plugin-id>__<base64url-schema>`. Orchestra uses that key for the scope before a plain `<plugin-id>__<base64url-schema>` entry. The built-in `github-actions` id does this for `conductor.merge_evidence` and `conductor.check_runner`. A plugin that declares its shape by id alone loads as before. Reinstall the distribution after changing entry points or config shapes.

Generate the encoded config name with Python:

```python
import base64
import json

schema = {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"]}
encoded = base64.urlsafe_b64encode(
    json.dumps(schema, sort_keys=True, separators=(",", ":")).encode("utf-8")
).decode("ascii").rstrip("=")
print(f"acme-ideas__{encoded}")
```

Install the distribution in the Orchestra environment:

```sh
python -m pip install .
```

The runnable example distribution is in `examples/third-party-plugins`:

```sh
python -m pip install ./examples/third-party-plugins
orchestra plugins list
```

List registered plugins without loading them:

```python
from orchestra.canon.extensions import list_plugins

for descriptor in list_plugins():
    print(descriptor.scope, descriptor.plugin_id, descriptor.target)
```

The CLI provides the same catalog view:

```sh
orchestra plugins list
orchestra plugins list --scope tuner.verify --format json
```

`list_plugins(scope)` filters by the registered scopes, including `composer.ideas`, `tuner.verify`, `tuner.profiles`, `conductor.land`, `conductor.merge_evidence`, `conductor.agent`, `conductor.check_runner`, and `canon.rules`. `resolve_plugin(scope, plugin_id)` loads only the selected entry point. Orchestra rejects duplicate ids in one scope and API versions other than `2`.

## Idea-source plugins

Register idea sources in `orchestra.composer.ideas`. The interface returns structured items. It does not write ideas to the Canon store.

Implement the list operation with `IdeaSourceRequest` and `IdeaSourceItem`:

```python
from orchestra.composer.idea_source import IdeaSourceItem, IdeaSourceRequest


class Source:
    def list_ideas(self, request: IdeaSourceRequest) -> tuple[IdeaSourceItem, ...]:
        project = request.parameters["project"]
        return (
            IdeaSourceItem(
                external_id="issue-17",
                title="Add plugin discovery",
                body="Expose ideas from the configured project.",
                url=f"https://example.test/{project}/issues/17",
                updated_at="2026-11-03T09:00:00Z",
                labels=("orchestra",),
            ),
        )
```

Each item carries an external id, title, body, URL, ISO 8601 update time, and labels. `list_ideas` does not paginate, persist, or synchronize items. Issue #31 owns source ingestion and storage mapping.

Load and run a registered source through Orchestra's public interface:

```python
from orchestra.composer.idea_source import fetch_plugin_ideas

items = fetch_plugin_ideas("acme-ideas", {"project": "orchestra"})
```

## Verification plugins

Register a class that implements `VerificationTechnique` and a `run` method. The class must validate its configuration, declare its execution settings, return `TechniqueResult`, and validate its output.

```python
from orchestra.config.project_config import ProjectConfig
from orchestra.canon.types import JsonObject
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult


class Technique:
    def validate_config(self, config: ProjectConfig) -> None:
        if "acme-checks" not in config.verify_config:
            raise ValueError("acme-checks configuration is missing")

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        return {
            "engine": "acme-checks-v1",
            "runner_argv": list(config.verify_config["acme-checks"]["runner"]),
        }

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        del config
        return TechniqueResult("pass", {"revision": context.revision})

    def validate_result(self, result: TechniqueResult) -> None:
        if not isinstance(result.output.get("revision"), str):
            raise ValueError("revision output is required")
```

Declare a check that uses the plugin, bind it to a level, and set plugin parameters in the target repository's `orchestra.toml`:

```toml
[checks.acme]
kind = "dynamic"
plugin = "acme-checks"

[levels.phase]
trigger = "phase-verify"
budget = 600
checks = ["acme"]

[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verify.acme-checks]
runner = ["acme-check", "--strict"]
```

The example distribution registers `example-checks` and provides a replay implementation. Use its id to try the installed package.

Verification techniques return `pass`, `fail`, `error`, or `skip` with JSON object output. Declare every setting that affects execution in `execution_definition`. Orchestra binds that definition, the committed parameters, and the plugin registration and distribution metadata into signed evidence.

To support claim replay, add `replay(request)` and return an outcome for each requested test id. Outcomes are `passed`, `assertion_failed`, `errored`, or `not_run`. Set `[verify.replay] technique = "acme-checks"` only when the technique supports replay.

Orchestra validates output before signing and keeps the signing keys. The declared identity excludes installed source and dependency hashes.

## Wrapping a CLI

A plugin that runs an external program imports from `orchestra.tools`. Do not call `subprocess` directly.

Subclass `CliTool`. Set `executable` and `min_version`. `CliTool` checks the version on the first command and raises `ToolVersionError` when the installed program is older than `min_version`. Call `self.require(version, feature)` at the start of one method to gate it on a newer version.

Every failure is a `ToolError`: a missing executable, a timeout, a non-zero exit, or invalid JSON. Subclasses catch nothing.

A method returns a frozen dataclass. It parses the output of `self._text(...)` or `self._json(...)`, so callers never see raw argv or JSON.

To run git, use the `Git` client in `orchestra.tools`. Do not call `git` yourself. `Git.run` returns the exit code and never raises on a non-zero exit. `Git.text` and the typed methods raise `ToolError`.

```python
from dataclasses import dataclass
from pathlib import Path

from orchestra.tools import CliTool, ToolError, Version


@dataclass(frozen=True)
class Status:
    branch: str
    dirty: bool


class MyTool(CliTool):
    executable = "mytool"
    min_version = Version(1, 2)

    def status(self) -> Status:
        raw = self._json("status", "--json")
        if not isinstance(raw, dict):
            raise ToolError("unexpected status output", [self.executable, "status"], None, "")
        return Status(branch=str(raw["branch"]), dirty=bool(raw["dirty"]))

    def prune(self) -> str:
        self.require(Version(1, 5), "prune")
        return self._text("prune")
```

Tests inject a fake runner through `run=`. `scripted(MyTool, responses)` answers `mytool --version` with `min_version`, answers each key in `responses` with its text, and fails on any other call. Pass `version=` to script a different version.

```python
import pytest

from orchestra.tools import ToolVersionError
from orchestra.tools.testing import scripted


def test_status_parses_json() -> None:
    run = scripted(MyTool, {("mytool", "status", "--json"): '{"branch": "main", "dirty": false}'})
    assert MyTool(Path("."), run=run).status() == Status(branch="main", dirty=False)


def test_prune_needs_newer_version() -> None:
    run = scripted(MyTool, {("mytool", "prune"): "ok"})
    with pytest.raises(ToolVersionError):
        MyTool(Path("."), run=run).prune()
```

## Landing plugins

Configure a landing adapter explicitly. Missing `[land]` settings raise an error when you run `orchestra land`.

```toml
[land]
adapter = "github-pr"
merge = "human"
milestone = "human"

[land.config]
repository = "acme/orchestra"
```

`merge` and `ui` accept `human` or `auto`. `milestone` accepts the same values and applies only to a pull request whose base branch starts with `milestone/`. It defaults to `human`. See [Milestone branches](deliver.md#milestone-branches).

The built-in GitHub adapter uses the authenticated `gh` CLI. `orchestra close` and the session start close sweep also need this adapter: they read the pull request state through `gh`. It needs no token variable. It needs `gh` 2.50.0 or newer. When you set `repository`, the adapter passes it as `-R owner/repo`. Otherwise `gh` reads the git remote.

Register a class that implements `LandAdapter.run(request)` and returns `LandingResult`:

```python
from orchestra.conductor.landing.land import LandRequest, LandingResult


class Adapter:
    def run(self, request: LandRequest) -> LandingResult:
        return LandingResult(
            result="success",
            number=17,
            url="https://example.test/pull/17",
            head_sha="abc123",
            checks=(),
            statuses=("ready",),
        )
```

Select the adapter in `orchestra.toml` and pass adapter settings under `land.config`:

```toml
[land]
adapter = "acme-land"
merge = "human"

[land.config]
region = "west"
```

The example `example-land` adapter returns `skipped`. It checks the dispatch contract without opening a pull request.

Orchestra passes the proof packet, base branch, remote, polling limits, and config in `LandRequest`. It also passes `title` and `description`: the phase title with its slug, and the phase Problem, Approach and Exit criteria as `problem`, `approach` and `exit_criteria`. Both default to empty. The built-in GitHub adapter uses them as the PR title and as a description that says what the PR is for, followed by the proof packet. A result uses `success`, `fail`, `blocked`, `skipped`, or `pending`. `pending` means that a Ready pull request is open and that nothing waited for its CI, which happens when `LandRequest.wait_for_ci` is false and no `[merge_evidence]` adapter judges CI. With a merge-evidence adapter configured, deliver waits for the published head and applies the merge policy.

## Check runner plugins

Register a class in `orchestra.conductor.check_runner` that implements `CheckRunner` from
`orchestra.conductor.verification.runners.base`. The adapter implements `estimate`,
`start`, `poll`, `collect`, and `cancel`.

`estimate` receives a `RunnerContext` and returns a `RunnerEstimate` with the predicted
queue and run seconds, or an unavailable reason. It sets `remote = true` for a remote
runner; the default is false. `start` receives the context and an `admit` callback,
calls it before the host slot can be used, and returns an adapter handle. A remote runner
does not take the host slot. `poll` returns whether the handle finished. `collect`
returns a `RunnerReport` with one `GroupReport` for each group that ran: its files, exit
code, output, and JUnit report. Its optional `address` is the address of the remote run.
`cancel` stops the handle. The check owns the slot and cancels a handle that did not
finish.

The adapter id is the `adapter` of an `[verification.runners.<name>]` table. Set the
route in `[verification.routing]`. The built-in `local` adapter runs the test groups in
one worker process. The built-in `github-actions` adapter runs them on GitHub Actions
through `.github/workflows/remote-checks.yml`, with the `workflow` and `secrets_scan` config
keys. See [Check runners](verification.md#check-runners) for the config keys, what becomes
public, the cleanup rule and the recorded timing and routing fields. Reinstall Orchestra
after an update that adds or changes an entry point or config shape.

## Agent adapter plugins

Register a class in `orchestra.conductor.agent` that implements `AgentAdapter` from
`orchestra.conductor.agents`. Its `run` takes an `AgentJob` and returns an `AgentResult`.
It returns a result for each runner outcome and does not raise for one.
Set the `adapter` of an `[agents]` runner to the entry-point name. Without an `[agents]` table,
set `[deliver] adapter`. See [runner pools](deliver.md#runner-pools).

An adapter may also implement optional discovery. `discover(cwd)` returns a
`ProviderDiscovery` from `orchestra.config.providers`, which reports installed
state, sign-in state, a login instruction, and a `ModelCatalog`. Adapters that
implement only `AgentAdapter.run` continue to load and run. Discovery does not
enable a provider, create a runner, or store credentials. Enable a provider
with `[agents] enabled_providers` or an explicit runner, then select models
as described in [runner pools](deliver.md#runner-pools). List discovery results
with `orchestra settings providers`.

```python
from pathlib import Path

from orchestra.config.providers import ModelCatalog, ProviderDiscovery
from orchestra.conductor.agents.types import AgentJob, AgentResult


class Adapter:
    def run(self, job: AgentJob) -> AgentResult:
        return AgentResult(
            status="ok",
            error_kind="none",
            final_text="done",
            runner="acme-agent",
        )

    def discover(self, cwd: Path) -> ProviderDiscovery:
        del cwd
        return ProviderDiscovery(
            installed=True,
            sign_in="signed-in",
            login_instruction="acme-agent login",
            models=ModelCatalog.available(("acme-model",)),
        )
```

## Merge evidence plugins

Register a class in `orchestra.conductor.merge_evidence` that implements
`EvidenceAdapter.read(request: EvidenceRequest) -> EvidenceSnapshot`.
`EvidenceRequest` provides the phase worktree, pull request URL, and adapter
configuration. Return the PR head, required checks, and each result's
state, checked revision, and run link when available. Use
`EvidenceSnapshot.unresolved` when the provider cannot establish the head or
required checks. See the [adapter types](../orchestra/conductor/landing/merge_evidence.py).

```toml
[merge_evidence]
adapter = "acme-ci"

[merge_evidence.config]
repository = "acme/orchestra"
```

After publishing the PR, run `orchestra merge-evidence --phase <phase>`.
Orchestra combines current-head check results with phase verification and
records a recommendation for human merge approval. See [Merge evidence](verification.md#merge-evidence).
