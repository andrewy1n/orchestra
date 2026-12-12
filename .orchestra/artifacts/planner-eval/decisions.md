# Planning System — Decisions (`workflow-loop / planning-system`)

Locked input for every `plan` run in this milestone. `plan` grounds this design in the current code. It does not redesign it. A conflict with a decision below stops `plan` and goes back to the user.

## Evidence

Causes of plan-made deviations, read from the `### Deviations` of 26 phase Outcomes.

| Cause | Examples |
|---|---|
| A. Ungrounded repo facts | `deliver-run-driver`: a layout guard forbids `tests/stage/`. `obligation-plan-resolver`: modules moved for import layers. `meta-verifiers`: 8 new `domain_except` entries. `phase-gate-and-proof-packet`: a schema rule would fail 270 stored packets. `deliver-run-driver`: tests pinned old skill text. |
| B. Contract gaps found at review | `meta-verifiers`: base-replay scope, then a Draft PR. `dashboard-blueprint-views`: unknown states. The 390 px layout item is excluded from calibration because the original blueprint already requires no horizontal scrolling at 390 px and its proof intent includes viewport width. `blueprint-read-models`: no fallback for a landed PR. |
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
8. **One section set at every level.** The milestone `## Outcome` becomes `## Goal`. The 15 stored milestones migrate by supersede. Phase `## Outcome` stays.
9. **Rules apply forward.** The blueprint payload carries a template version. New rules apply to blueprints at that version or later. Older blueprints pass as before.
10. **The planner eval runs before a milestone closes**, not on each skill change. It reuses `evals/seeded_defects/` and `orchestra/metrics/`.
11. **Deviation causes.** Each Outcome deviation carries `[plan]`, `[code]`, `[env]` or `[scope]`. Untagged old deviations stay out of the metric.

## Rejected

- **Explicit plan-approval gate.** It adds a step per phase. `plan` always stops, `deliver` never replans, and a freshness refusal goes back to `plan`, so a human sees every contract.
- **Gold example blueprints.** The model copies them. Lint errors show one short bad and good pair per rule instead.
- **Runtime DbC library.** It duplicates types, fail-closed rules and tests.
- **Merging `.worktrees/plan-shape-warnings`.** It branches before PR #80. Port `plan_shape.py` logic instead.
- **Plan review as a preflight gate in `stage/deliver`.** `blueprint check` reports a missing review. Preflight already calls it.

## Design

| Ordinal | Phase | Order note |
|---|---|---|
| 66 | `planner-eval` | First. Records the baseline. |
| 67 | `plan-templates` | |
| 68 | `plan-contract-rules` | |
| 69 | `milestone-record` | |
| 70 | `interface-contract` | |
| 71 | `plan-review` | After 70, so it can check interface contracts. |
| 72 | `plan-freshness` | After `deliver-respond` (63) and `verify-shift-left` (64). It changes `orchestra/stage/deliver/preflight.py`. |

Phases 66–71 do not change `orchestra/stage/deliver/`.

## Open

- The judge for the planner eval needs calibration against hand labels. `planner-eval` settles the label count.
- The fixture store for a replayed phase holds records from before the original blueprint. `planner-eval` settles how the plan agent reads it.
