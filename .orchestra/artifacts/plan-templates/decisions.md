# Planning System — Decisions (`workflow-loop / planning-system`)

Locked input for every `plan` run in this milestone. `plan` grounds this design in the current code. It does not redesign it. A conflict with a decision below stops `plan` and goes back to the user.

## Evidence

Causes of plan-made deviations, read from the `### Deviations` of 26 phase Outcomes.

| Cause | Examples |
|---|---|
| A. Ungrounded repo facts | `deliver-run-driver`: a layout guard forbids `tests/stage/`. `obligation-plan-resolver`: modules moved for import layers. `meta-verifiers`: 8 new `domain_except` entries. `phase-gate-and-proof-packet`: a schema rule would fail 270 stored packets. `deliver-run-driver`: tests pinned old skill text. |
| B. Contract gaps found at review | `meta-verifiers`: base-replay scope, then a Draft PR. `dashboard-blueprint-views`: unknown states, 390 px layout. `blueprint-read-models`: no fallback for a landed PR. |
| C. Human decisions during the build | `phase-gate-and-proof-packet`: `kind=human` disposition. |
| D. Plan stale before the build | `brief-facts-check`: PRs 160 and 167 retired its targets. |
| E. Cross-phase drift | `opencode-drop-lifecycle-hooks` reversed a non-goal of the phase before it. |

## Decisions

1. **Plan decides, deliver builds.** Running `deliver` approves the plan. There is no explicit approval record.
2. **Humans own decisions, contracts and merges.** Agents write plans. Checks and the plan review check them.
3. **Rolling wave.** The milestone fixes why and what never changes. Each phase gets its how just in time, after the phase before it closes.
4. **Phase artifact.** A phase with a long discussion gets `docs/plans/<milestone>/<phase-slug>.md` with `## Decisions`, `## Rejected`, `## Design`, `## Open`. `align` writes it at the event. The blueprint pins it.
5. **Replan is a diff.** A replan changes only the parts its cause touches. Superseded blueprints keep the history.
6. **Design by contract at two levels.**
   - Phase: `## Requires` names facts from earlier phases. `## Provides` names facts later phases may rely on. `close` confirms or breaks each Provides line.
   - Interface: each boundary requirement states Pre, Post and On-violation. Proof intent covers each Post and each On-violation line.
7. **One template definition.** The brief, the schema and `blueprint check` read the same definition. `orchestra plan scaffold` writes the skeleton.
8. **Milestone `## Outcome` becomes `## Goal`.** Phase `## Outcome` stays, because it is the result after `close`. The 15 stored milestones migrate by supersede. Milestones carry no template version.
9. **Rules apply forward.** The blueprint payload carries a required `template_version`. Each phase that adds a blocking blueprint rule adds one version, and `plan` writes the newest version that exists. A rule applies only to blueprints at its version or later. A blueprint with no `template_version`, or with an unknown one, fails `blueprint check`. It is never treated as old.

   | Version | Introduced by | Blocking rules added |
   |---|---|---|
   | 1 | `plan-templates` (67) | The current template. `plan-templates` supersedes every active blueprint with `template_version: 1`. |
   | 2 | `plan-contract-rules` (68) | Contract and grounding rules. |
   | 3 | `milestone-record` (69) | Pin of a named phase artifact. |
   | 4 | `plan-review` (71) | Required plan review. |
   | 5 | `plan-freshness` (72) | Required `base_sha` and `informed_by`. |

   `interface-contract` (70) adds no blueprint rule and no version.
10. **The planner eval runs before a milestone closes**, not on each skill change. It reuses `evals/seeded_defects/` and `orchestra/metrics/`.
11. **Deviation causes.** Each Outcome deviation carries `[plan]`, `[code]`, `[env]` or `[scope]`. From `milestone-record` on, `close` refuses an untagged deviation. Untagged deviations in older Outcomes stay out of the metric, and the metric prints how many it excluded.
12. **Plan review is required.** `plan` runs the plan reviewer and records `<phase>-plan-review` at the current `contract_sha256`. For a blueprint at `template_version` 4 or later, a missing, failed or stale review is a `blueprint_problems` result. `deliver` preflight refuses the phase through its existing `blueprint_problems` call. `stage/deliver/` code does not change for this. Blueprints at versions 1 to 3 need no review, so no phase planned before 71 is forced to replan. This does not conflict with the rejected approval gate: that gate added a human step, and the review runs inside `plan` with no human action.

## Rejected

- **Explicit plan-approval gate.** It adds a human step per phase. `plan` always stops, `deliver` never replans, and a freshness refusal goes back to `plan`, so a human sees every contract.
- **Gold example blueprints.** The model copies them. Lint errors show one short bad and good pair per rule instead.
- **Runtime DbC library.** It duplicates types, fail-closed rules and tests.
- **Merging `.worktrees/plan-shape-warnings`.** It branches before PR #80. Port `plan_shape.py` logic instead.

## Design

| Ordinal | Phase | Order note |
|---|---|---|
| 66 | `planner-eval` | First. Records the baseline. |
| 67 | `plan-templates` | |
| 68 | `plan-contract-rules` | |
| 69 | `milestone-record` | |
| 70 | `interface-contract` | |
| 71 | `plan-review` | After 70, so it can check interface contracts. Makes the review required through `blueprint_problems`. |
| 72 | `plan-freshness` | After `deliver-respond` (63) and `verify-shift-left` (64). It changes `orchestra/stage/deliver/preflight.py`. |

Phases 66–71 do not change `orchestra/stage/deliver/`. Phase 71 blocks `deliver` only through the `blueprint_problems` call that preflight already makes.

## Open

none. `planner-eval` planning settled both earlier questions:

- The judge calibrates on labels from the cases: the original blueprint did not prevent its deviations, and the original plus a hand-written addendum did.
- The planner reads a temporary store of frozen records through `CANON_STORE`, with `CANON_READONLY=1`.
