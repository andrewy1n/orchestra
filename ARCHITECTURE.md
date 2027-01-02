# Architecture

Agent skills carry out work and record what happened. Canon stores the plan and
evidence, Score and Tuner give those records meaning, and Conductor uses them with
Git state to decide what can happen next. The CLI, session handoff, and dashboard
use those decisions through their own interfaces. See [Design](DESIGN.md) for the
trade-offs. The import contracts in `pyproject.toml` are the allowed directions.
`uv run lint-imports --no-cache` checks them.

## Components

| Package | Namespace | Role |
|---|---|---|
| `orchestra` | — | CLI entry point, views, sessions, and metrics |
| `orchestra.canon` | — | Record store and the `canon` CLI |
| `orchestra.config` | — | Parsed `orchestra.toml` project, agent, and dashboard configuration |
| `orchestra.composer` | `composer` | Product areas, ideas, and placements |
| `orchestra.score` | `score` | Work planning record types |
| `orchestra.conductor` | `conductor` | Dispatch: gate, land, repair record writes and fix rounds, levels, reviewer |
| `orchestra.tuner` | `tuner` | Evidence: verdict, claims, audit, binding (`orchestra verify`) |
| `orchestra.stage` | — | Session hooks and the install bridge |
| `orchestra.tools` | — | `CliTool` and Git client |

The [registered schema modules](pyproject.toml) define record types and lifecycles.
Canon validates each store against the snapshots in its `.canon/schemas/`.

## Main workflow components

Each arrow points from a caller to the component it uses for the labeled action.

```mermaid
flowchart TD
    CLI["Orchestra CLI"] -->|Dispatches workflow commands| Conductor["Conductor<br/>Workflow and verification"]
    Dashboard["Dashboard backend"] -->|Reads phase progress| Conductor
    Hooks["Stage session hooks"] -->|Read phase progress for handoff| Conductor
    Conductor -->|Reads plans and requirements| Score["Score<br/>Planning records"]
    Conductor -->|Interprets check results| Tuner["Tuner<br/>Verification evidence"]
    Conductor -->|Reads and writes records| Canon["Canon<br/>Record store"]
    Score -->|Decodes planning records| Canon
    Tuner -->|Decodes evidence records| Canon
```

## How Orchestra computes and shares phase progress

```mermaid
flowchart TD
    Store["canon/project.py · records()"] --> Phase["score/planning/phase.py · read_phase()"]
    Store --> Facts["conductor/phases/progress/phase_progress.py · phase_facts()"]
    Phase --> Facts
    Git["tools/git.py · Git state"] --> Facts
    Facts --> Progress["conductor/phases/progress/phase_progress.py · assess() returns PhaseProgress"]
    Progress --> Read["views/read/stages.py · phase progress cache"]
    Read --> Status["views/status.py · effort counts"]
    Read --> Dashboard["dashboard · displayed progress"]
    Progress --> Handoff["stage/hooks.py · session context"]
```

For example, a phase with a blueprint and no work-items stays at `tasks`. The phase
model test shows how `assess()` picks the first open stage. [Phase assessment](orchestra/conductor/phases/progress/phase_progress.py) ·
[Phase model test](tests/stage/test_phase_progress_model.py)

## Where to find the code

### Records, planning, and evidence

| Package | Modules to read |
|---|---|
| **Canon** | [`workspace.py`](orchestra/canon/workspace.py) resolves which store to open. [`registry.py`](orchestra/canon/registry.py) lists the registered projects. [`project.py`](orchestra/canon/project.py) exposes `get()`, `records()`, and record mutations. [`schema.py`](orchestra/canon/schema.py) loads record definitions and [`validation.py`](orchestra/canon/validation.py) checks payloads, references, and transitions. [`backend.py`](orchestra/canon/backend.py) defines the storage contract and [`sqlite_backend.py`](orchestra/canon/sqlite_backend.py) implements it. [`derive.py`](orchestra/canon/derive.py) computes dependency readiness and waves. |
| **Score** | [`phase.py`](orchestra/score/planning/phase.py), [`blueprint.py`](orchestra/score/planning/blueprint.py), [`work_item.py`](orchestra/score/planning/work_item.py), and [`standing_constraint.py`](orchestra/score/planning/standing_constraint.py) read typed planning records. [`artifacts.py`](orchestra/score/planning/artifacts.py) verifies the pinned contract. [`idea_origin.py`](orchestra/score/planning/idea_origin.py) finds the promoted ideas that a phase comes from and the research they pin, and [`artifact_records.py`](orchestra/score/planning/artifact_records.py) reads the newest revision of each artifact. For phases with no blueprint, [`acceptance.py`](orchestra/score/planning/acceptance.py), [`requirements.py`](orchestra/score/planning/requirements.py), [`workflow_reviews.py`](orchestra/score/workflow/workflow_reviews.py), and [`analyze.py`](orchestra/score/planning/analyze.py) read the earlier plan records. |
| **Tuner** | [`records.py`](orchestra/tuner/evidence/records.py) defines `CheckRun`, `Finding`, and `EvidenceBinding`. [`manifest.py`](orchestra/tuner/plugins/manifest.py) loads claims at a Git revision. [`verdict.py`](orchestra/tuner/evidence/verdict.py) evaluates those claims and [`binding.py`](orchestra/tuner/evidence/binding.py) associates observations with them. [`technique.py`](orchestra/tuner/plugins/technique.py) defines the verification plugin interface. |
| **Composer** | [`records.py`](orchestra/composer/records.py) models ideas, areas, and placements. [`idea.py`](orchestra/composer/idea.py) opens, researches, answers, promotes and dismisses ideas, and [`placement.py`](orchestra/composer/placement.py) assigns an effort to an area. |

The [schema registrations](pyproject.toml) point to each package's record types
and lifecycles. Canon validates writes against the store's schema snapshots.

### Workflow decisions in Conductor

| Question | Modules to read |
|---|---|
| **What stage is open?** | [`phase_progress.py`](orchestra/conductor/phases/progress/phase_progress.py) gathers `PhaseFacts` and computes `PhaseProgress`. [`briefs/render.py`](orchestra/conductor/briefs/render.py) assembles the shared rules of each skill. |
| **What audits trust-surface edits?** | [`trust_surface.py`](orchestra/conductor/verification/review/trust_surface.py) reads `[verification.trust_surface].paths` from `base` and surfaces `base..head` edits in Proof Packets and Reviewer briefs. |
| **Why is this task ready or done?** | [`wave.py`](orchestra/conductor/tasks/wave.py) selects and starts ready work. [`task_landing.py`](orchestra/conductor/tasks/task_landing.py) coordinates task landing and closure. [`land_task.py`](orchestra/conductor/tasks/land_task.py) handles the task's code and evidence, and [`task_close.py`](orchestra/conductor/tasks/close/task_close.py) evaluates the conditions for transitioning it to `done`. |
| **Why does this check count?** | [`task_checks.py`](orchestra/conductor/tasks/task_checks.py) runs the `task-close` checks of a blueprint phase and records each `tuner:check-run`. [`head_evidence.py`](orchestra/conductor/verification/evidence/head_evidence.py) selects eligible check-runs for a revision. For phases with no blueprint, [`check.py`](orchestra/conductor/verification/check.py) runs an acceptance command and [`requirements.py`](orchestra/conductor/verification/requirements.py) combines the results into requirement status. [`standing_constraints.py`](orchestra/conductor/verification/standing_constraints.py) reports each pinned standing constraint as verified, violated, or unverified from check-runs at the head revision. |
| **Where does phase-wide evidence come from?** | [`runner.py`](orchestra/conductor/verification/levels/runner.py) runs the checks that `[levels]` binds to a trigger. [`runners/`](orchestra/conductor/verification/runners/) defines the check runner contract, the router that picks a runner from the pool, the `local` adapter that runs `test-impacted` test groups, and the `github-actions` adapter with its secrets scan and [remote-checks workflow](.github/workflows/remote-checks.yml). [`reviewer.py`](orchestra/conductor/verification/review/reviewer.py) prepares review inputs and interprets reviewer output. |
| **Why can the phase land?** | [`gate.py`](orchestra/conductor/landing/gate.py) evaluates landing conditions. [`landing.py`](orchestra/conductor/landing/landing.py) reads the worktree location, proof packet, and landing record. [`land.py`](orchestra/conductor/landing/land.py) checks the gate and invokes the adapter. [`github_pr.py`](orchestra/conductor/landing/github_pr.py) handles the GitHub interaction, and [`close.py`](orchestra/conductor/phases/progress/close.py) handles closure after merge. |

### Interfaces and external commands

- **CLI and skills.** [`orchestra/cli.py`](orchestra/cli.py) composes the package commands. [`tools/command_kit.py`](orchestra/tools/command_kit.py) defines command registration, dispatch, and CLI errors. [`conductor/cli/workflow_commands.py`](orchestra/conductor/cli/workflow_commands.py) serves `orchestra workflow brief`. Skills read the rules it prints.
- **Terminal and sessions.** [`views/render.py`](orchestra/views/render.py) formats record views. [`views/status.py`](orchestra/views/status.py) prints effort counts from the shared snapshot. [`stage/hooks.py`](orchestra/stage/hooks.py) assembles session context with [`stage/handoff.py`](orchestra/stage/handoff.py).
- **Shared snapshot.** [`views/read/`](orchestra/views/read/) is the snapshot `orchestra status` and the dashboard both read. [`snapshot.py`](orchestra/views/read/snapshot.py) assembles it, [`stages.py`](orchestra/views/read/stages.py) caches phase progress, and [`phase.py`](orchestra/views/read/phase.py) builds the phase rows. [`pull_requests.py`](orchestra/views/read/pull_requests.py) matches listed pull requests to phases.
- **Dashboard.** [`server/app.py`](dashboard/backend/server/app.py) defines the HTTP routes. [`server/service.py`](dashboard/backend/server/service.py) assembles responses from that snapshot and manages the cache. [`server/pull_requests.py`](dashboard/backend/server/pull_requests.py) reads pull requests with `gh` off the request path. [`phase.py`](dashboard/backend/phase.py) builds phase, decision, and requirement pages. [`attention.py`](orchestra/conductor/phases/progress/attention.py) builds the Needs you items and their prompts.
- **Artifact library.** [`views/read/artifacts.py`](orchestra/views/read/artifacts.py) owns subject history, active blueprint pins, verified content reads, and comparison. The dashboard reads through the request's pinned catalog and serves the [artifact library endpoints](docs/planning-artifacts.md). [`backend/artifact.py`](dashboard/backend/artifact.py) defines the media types and sandbox headers shared by the library content endpoint and the phase artifact endpoint.
- **External commands.** [`tools/cli_tool.py`](orchestra/tools/cli_tool.py) provides the process runner. [`tools/git.py`](orchestra/tools/git.py) wraps Git and exposes branch state used by progress and close.
