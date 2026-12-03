## Phase checks

Run after analyze exits 0, at the phase head, so the checks and the review
name the same revision. A human changes `[checks]` and `[levels]` in the
root `orchestra.toml`. Never waive a check.

Start the checks bound to `phase-verify` in the phase worktree:

```bash
orchestra levels start --trigger phase-verify --phase "{phase}" --cwd <phase-worktree>
orchestra levels poll --run-id "<run-id>" --cwd <phase-worktree>
orchestra levels collect --run-id "<run-id>" --phase "{phase}" --effort "{effort}" \
  --cwd <phase-worktree>
```

`start` returns an immutable `run_id`. Pass it to `poll`, `collect`, and
`cancel`. `collect` writes one check-run per check at the phase head. A
check that errors, times out, or lacks a plugin never passes.

After a run:

- A blocking check that fails blocks the gate. Fix with work-items under
  the retry budget (one subject per failing module). Never reopen `done`.
  Do not fix and rerun inline. Run the checks again at the new head after
  the fixes. When the budget is spent, mark the phase Needs you. Create
  the fix work-items before the reviewer starts.
- An advisory check that fails records its check-run and a finding. It
  does not block the gate. Open no fix-task storm.

When a test fails, re-run each failing test id in a clean `main` worktree.
Label every id `new` or `pre-existing` in the check-run basis or finding.
A `pre-existing` label does not change the gate. Put the pre-existing ids
in front of the user.

For an orphaned worker, read the run's `worker.log` and `result.json`
under `.suite/levels/`. Do not signal saved PIDs.

Record the review check-run from the reviewer output:

```bash
orchestra levels record --check review --trigger phase-verify \
  --phase "{phase}" --effort "{effort}" --input <reviewer-output-file> \
  --cwd <phase-worktree>
```
