# Orchestra concepts

Orchestra organizes work around outcomes and keeps the evidence used to judge
whether those outcomes hold.

## Ideas and active work

**Composer** is where proposed work lives. An idea can stay open until someone
chooses to promote it or dismiss it. An area groups work by part of the product,
and a placement associates an effort with an area. An idea can hold a problem, a
success statement, a question, pinned research and an answer, and it needs no
kind. Promoting an idea links it to one existing phase or milestone and gives it
that work's effort. The planner reads the pinned research of the origin ideas.
[Composer record types](orchestra/composer/schemas/composer.json)

An **effort** is a continuing objective and the focus of a chat. New work within
that objective can form a new phase. A **milestone** can group several phases
around a time-bounded outcome. The dashboard rolls up progress from the member
phases, and each phase is still planned and reviewed on its own.
[Effort and phase model](orchestra/conductor/briefs/sections/kinds-and-focus.md)

## What a phase plans

A phase outline states the problem, the approach, the exit criteria, and where
the work lands. `plan` or `deliver` then writes one **blueprint** for the phase.
Its `## Contract` section holds the requirements, the proof intent, and the
non-goals. Its `## Implementation Plan` section can adapt during the work.
Work-items connect the work to the requirements.

```text
Phase
├── Blueprint · Contract and implementation plan
│   └── Requirement · What must be true
└── Work-item · Work that contributes to a requirement
```

`align` is an optional conversation, and `plan` is an optional stop to read the
plan, before `deliver`. A one-off that fits in
one chat gets no records. [Kinds](docs/workflow.md#kinds) ·
[Blueprint](orchestra/score/planning/blueprint.py)

## How verification works

A **requirement** describes an observable outcome. The project declares its
**checks** in `orchestra.toml` and groups them in levels that run on a trigger.
`task-close` checks run when a task lands. An independent reviewer compares the
blueprint contract with the phase diff. When the review passes, `phase-verify`
checks run on the combined phase branch.

A **check-run** records one result at one code revision. The phase gate counts
only results that apply to the revision it checks. That is why an earlier pass
can stop counting. Blocking failures go to repair rounds.
[Checks](docs/verification.md#verification-checks) · [Evidence selection](orchestra/conductor/verification/evidence/head_evidence.py)

**Meta-verifiers** check the checks. Five plugins read
`base..head`: `meta-trust-surface` (edits to verification config and weakened
lint or type rules), `meta-test-churn` (deleted, skipped, assertion-less or
mock-heavy tests), `meta-base-replay` (do the new tests fail at `base`),
`meta-diff-coverage` (are the added lines and branches executed) and
`meta-sensitivity` (do tests notice a reverted hunk or a flipped condition).
`meta-trust-surface` and `meta-test-churn` run at `phase-verify`, and at
task close on the task diff. The other three run by hand. Only unruled suppressions and policy weakenings block.
Test churn is surfaced in the proof
packet and the reviewer brief as a summary and capped lists. A blocking check also
needs a pass at the exact clean `HEAD`, and CI at the PR head SHA seals the merge.
[Meta-verifiers and calibration matrix](docs/verification.md#meta-verifiers)

`orchestra verify` can also judge a claim against **frozen oracle** tests, which
pin the tests used as evidence. [Verdict](orchestra/tuner/evidence/verdict.py)

## When work is done

A work-item can be **done** while the phase is still open. The **phase gate**
checks whether landing can proceed: the work-items are done, the review passes,
and every blocking obligation of the **verification plan** passes. The plan
derives those obligations from the check catalog, the blueprint requirements and
the standing constraints that the diff touches. A constraint's `check` is a shell
command or the id of a catalog check that `phase-verify` runs on that diff.
Surfaced and advisory items do not block; the proof packet shows them to the
human. GitHub
landing publishes the phase commit and opens or updates its PR. By default, it
also waits for checks on that commit. A configured merge-evidence adapter evaluates
CI separately. Deliver waits for CI and applies the configured merge policy.
After a squash merge, `close` marks the phase `done`.
Each milestone phase states its dependencies in `## Requires` and the facts
later phases may rely on in `## Provides`. A dependency names a done phase or
an earlier live phase in the same effort and repeats a Provides entry from it.
`orchestra plan check-outline <phase-slug>` checks this contract.

Before landing, `deliver` writes the `## Outcome` with Landed, Deviations,
Provides, Deferred, and Met exit criteria. Deviations start with `[plan]`,
`[code]`, `[env]`, or `[scope]`. The Outcome repeats each phase Provides entry
with a `confirmed:` or `broken:` mark. Close checks the tags and marks and
reports which Provides entries hold.
[Phase gate](orchestra/conductor/landing/gate.py) · [GitHub landing](orchestra/conductor/landing/github_pr.py)

## Glossary

| Term | Meaning |
|---|---|
| **Area** | A named part of the product used to organize ideas and efforts. |
| **Blueprint** | The one record that holds a phase's contract and implementation plan. |
| **Check-run** | The recorded result of one check at one revision, such as `pass` or `fail`. |
| **Meta-verifier** | A plugin that checks the checks and tests on a diff. Trust surface and test churn run at `phase-verify` and at task close. The other three run by hand. |
| **Closed** | The phase has been marked `done`. For a phase landed through GitHub, close follows merge. |
| **Effort** | A continuing objective that can span several phases. |
| **Focus** | The effort the current chat is working on. |
| **Idea** | A proposal with a problem, a success statement and optional pinned research. It is promoted into a phase or milestone, answered or dismissed. |
| **Repair** | One observed behavior that differs from what should happen. A phase can link open repairs through `score:phase.repairs`. |
| **Landed** | The landing operation published the phase commit. With GitHub, a Ready PR holds it. The record says `success`, or `pending` when nothing waited for CI or judged it. When landing evaluates CI, `success` also requires acceptable check results. |
| **Milestone** | An optional grouping of phases within an effort around one time-bounded outcome. |
| **Phase** | A scoped outcome within an effort. Its blueprint and work-items hold the plan. |
| **Placement** | The association between an effort and its product area. |
| **Requirement** | An observable condition that must hold for the phase to meet its outcome. |
| **Verified** | The blocking checks and the review pass for the phase revision. |
| **Work-item** | A tracked unit of work, often called a task. Its own lifecycle records when it is planned, in progress, or done. |

See [Architecture](ARCHITECTURE.md) for where these concepts live in the code and
[Design](DESIGN.md) for how Orchestra uses them to make decisions.
