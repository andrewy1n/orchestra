# Headless Deliver — Milestone Plan (`workflow-loop / headless-deliver`)

Shared reference for the `headless-deliver` milestone, phases 60–65. A `plan` session for any phase reads this file and the artifacts that its phase names. It pins the relevant files into the phase blueprint with `--artifact`.

## Why

One measured phase (`meta-verifiers`) took about 6.5 h of active time and about 190M tokens.

| Cost | Measured |
|---|---|
| Parent session thinking | 224 min over 629 turns |
| `orchestra levels start/poll/record/run/collect` | about 2.2 h |
| Parent tokens | 116M cache-read, about 185k context re-read per turn |
| Subagent tokens | 76M |
| Rework | 11 level starts, 4 repair lanes, 6 reviewer runs |
| `test-orchestra` over 26 phases | about 4 runs per phase, median 280 s |
| `meta-sensitivity` | median 491 s |

Two causes:

1. The parent agent runs `deliver` one step per turn and re-reads the whole phase each turn.
2. Phase-verify finds failures late, so verify, repair and review repeat about 4 times.

## Settled decisions

These hold for every phase. A `plan` session must not change them. A phase that cannot follow one opens a Draft PR and goes back to `align`.

1. **Plan decides, deliver builds.** `plan` writes the blueprint and every work item, including `size`, `profile` and `needs`. `deliver run` refuses a phase without an active blueprint. It makes no workflow decision. Every branch follows a fixed rule: an exit code, a retry limit, a gate result.
2. **Contract questions stop the run.** A question whose answer changes the contract becomes a Draft PR with the blocker. It never becomes a guess.
3. **One process writes the store.** The `deliver run` process is the parent writer. Agent jobs return files and text, and never call `canon` or `orchestra`.
4. **Trust comes from checks, not providers.** `task land`, the levels, the review and the gate judge every result the same way, whatever runner wrote it.
5. **Three layers choose a runner.** The blueprint states needs (`size`, `profile`, `needs`). Config states supply (runners, pools, profiles). CLI flags override per run. A blueprint never names a runner or a model.
6. **Fixed rules pick runners.** No model call chooses a runner.
7. **The command stops at the PR.** `deliver run` ends at a Ready or Draft PR. A human merges. `close` runs after the merge.
8. **Plumbing stays.** `wave`, `task land`, `repair`, `levels`, `gate` and `land` stay as commands for recovery and debugging. The driver calls their Python functions, not the CLI.
9. **Layers.** The driver lives in `orchestra.stage.deliver`, because it needs `views` and `conductor`. Adapters respect the `Orchestra package layers` contract (`uv run lint-imports --no-cache`).

## Out of scope for this milestone

- `--watch-ci` (wait for PR CI and repair it).
- Running `close` automatically on merge.
- A `t3` runner adapter.
- Writing blueprints inside `deliver run`.

## Phases and artifacts

| Ordinal | Phase | Artifacts |
|---|---|---|
| 60 | `deliver-run-driver` | [`driver-loop.md`](./driver-loop.md) |
| 61 | `agent-runner-adapters` | [`agent-runner-contract.md`](./agent-runner-contract.md) |
| 62 | `runner-pools` | [`runner-selection.md`](./runner-selection.md), [`agent-runner-contract.md`](./agent-runner-contract.md) |
| 63 | `deliver-respond` | [`deliver-respond.md`](./deliver-respond.md), [`driver-loop.md`](./driver-loop.md) |
| 64 | `verify-shift-left` | [`verify-shift-left.md`](./verify-shift-left.md) |
| 65 | `retire-deliver-steps` | [`driver-loop.md`](./driver-loop.md) (command groups) |

## Measuring the exit criteria

- **Baseline:** the `meta-verifiers` numbers above, read from its Claude session transcript.
- **After phase 61:** read per-job tokens, cost and duration from the `conductor:execution-report` usage fields. Sum them per phase.
- **Active time:** from the first `deliver run` start to the PR, minus waits on quota resets.
- **Phase-verify rounds:** count `phase-verify` `tuner:check-run` revisions per phase.

## Replanning each phase

1. Run `plan <next-phase>` in a fresh session. It reads this README, the phase outline, and the `## Outcome` of every earlier phase.
2. When an Outcome changes what a later phase needs, `plan` supersedes that phase outline. It keeps the settled decisions above.
3. Read the plan summary, mainly "Risks and open questions".
4. Phase 60 builds with the `deliver` skill. Later phases build with `orchestra deliver run <phase>`.
