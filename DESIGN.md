# Design

These decisions explain how the current implementation handles progress, evidence,
and external effects. See [Architecture](ARCHITECTURE.md) for the module map.

## Persist the plan and evidence, derive progress on read

Canon stores phases, blueprints, work-items, execution reports, check-runs, and
lifecycle transitions such as a work-item becoming `done`.
Conductor computes the current stage from those records and Git. A fresh session can
resume from recorded outcomes, and the dashboard can explain why a phase is waiting
even if Git changes between agent sessions. [Progress assessment](orchestra/conductor/phases/progress/phase_progress.py)

**Trade-off.** A progress read can require both Canon and Git lookups. A cache tied
only to the store can miss a branch or base ref change. The shared snapshot keys its
progress cache on the Canon token and the relevant Git refs. [Progress cache](orchestra/views/read/stages.py)

## Bind evidence to the inputs it covers

A blueprint pins its contract and artifacts with `contract_sha256`. Conductor
selects evidence for the check and code revision being evaluated. These checks let
an agent resume after a checkout changes while preserving a record of what
previously passed. [Pinned artifacts](orchestra/score/planning/artifacts.py) · [Evidence selection](orchestra/conductor/verification/evidence/head_evidence.py)

**Trade-off.** A previously passing result can stop counting. For example, a phase
edit after the review requires a new review, even after a merge of the base branch.
The tests cover this case. [Review after a base merge](tests/conductor/test_gate_base_merge.py)
A pass recorded at another SHA or on a dirty tree never satisfies a blocking obligation,
and `merge-evidence` accepts CI only for the PR head SHA.
[Execution integrity tests](tests/conductor/test_execution_integrity.py)

## Check the checks at phase-verify, not with hooks

The [check catalog](orchestra.toml) scopes each Python suite to its tests and
the code it exercises. Phase verification selects suites using the branch
diff. The [architecture guards](tests/guards/) also run at task close because
their source scans do not appear in the coverage map.

Five meta-verifier plugins inspect the checks and tests of `base..head`:
trust-surface edits (`meta-trust-surface`), test churn (`meta-test-churn`), replay at
`base` (`meta-base-replay`), diff coverage (`meta-diff-coverage`) and sensitivity
(`meta-sensitivity`). `meta-trust-surface` and `meta-test-churn`
run at `phase-verify` and at task close. The other three run by hand. A local edit or commit hook can be skipped or
edited away by the agent it polices. A check-run that the gate reads at the exact clean
`HEAD`, and CI on the PR head SHA, cannot. No gate requires red-first TDD. Delivery proves a linked
repair instead: it runs the regression test of the repair at `base` and at the head. A diff-only scope keeps
old debt out of the report. Only unruled policy weakenings block. [Calibration matrix](docs/verification.md#meta-verifiers) · [Plugins](orchestra/tuner/meta)

**Trade-off.** `meta-base-replay`, `meta-diff-coverage` and `meta-sensitivity` were advisory
and added about 20 minutes to each phase. No level runs them now, so a delivery can miss a
weak test that they would report.

## Put the shared decision between data collection and presentation

`phase_facts()` gathers plan, execution, and Git facts. `assess(facts)` turns
them into a `PhaseProgress` without I/O. The dashboard and the session handoff
display the result. A new rule about the current stage belongs in the assessment.
[Assessment](orchestra/conductor/phases/progress/phase_progress.py)

**Trade-off.** `PhaseFacts` grows when a decision needs a new observation. The
explicit input lets a test describe the relevant condition in isolation. For
example, the phase model tests can make a plan incomplete and assert the exact
stage and reason without creating a store or worktree. [Phase model tests](tests/stage/test_phase_progress_model.py)

## Use objects for shared context and replaceable behavior

`Project` binds record operations to one store. `EvidenceIndex` serves repeated
lookups over one record snapshot. Their instances give the context a clear owner
and lifetime. Functions such as `assess(facts)` work with self-contained inputs.
[Project](orchestra/canon/project.py) · [Evidence index](orchestra/conductor/verification/evidence/head_evidence.py)

**Trade-off.** An adapter contract adds a layer between an operation and its
implementation. `LandAdapter` earns that layer by supporting configured landing
implementations. `land_phase()` checks the gate, selects the proof, and records the
outcome. The GitHub adapter handles the provider interaction. The landing tests
exercise the operation with a supplied client and check that a failed gate stops
before dispatch. [Landing operation and adapter contract](orchestra/conductor/landing/land.py) · [Landing tests](tests/conductor/test_land_sequence.py)

When a change affects a boundary, a persisted contract, or an example in Concepts,
Architecture, or Design, update the relevant passage in the same PR.
