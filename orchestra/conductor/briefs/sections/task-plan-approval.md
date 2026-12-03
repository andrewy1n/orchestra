## Task plan approval

Open the plan review gate (skip incidental). Do not open until task recipes,
wave executor choices, phase run facts, proof, Landing, and frozen oracle
fields pass review. Executor choices derive from wave shape and project
settings. The written `executor` values are optional overrides. If the effort
has no `autonomy`, set the planning default
with `orchestra effort autonomy {effort} auto-plan`. Skip this gate at
`auto-plan` and `auto-phases` and for phases selected by a `deliver` run.
Only an explicit `gated` effort without `deliver` authorization needs a
blocking `score:continuity-question`.

```bash
canon create --type score:continuity-question \
  --subject "{effort}" \
  --payload '{"owner":"user","blocking":true,"scope":"plan-review:{phase}","phase":"{phase}"}' \
  --body "Review the phase plan. Approve, change, or send it back to spec."
```

After approval, answer the plan-review question and record the task review.

```bash
orchestra workflow review {phase} tasks \
  --artifact <phase-record-id> \
  --authority user-approval \
  --basis "<user's approval>"
```
