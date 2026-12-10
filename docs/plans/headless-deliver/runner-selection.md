# Runner selection (phase 62)

## Config

```toml
[agents.runners.claude-haiku]
adapter = "claude-cli"
model = "claude-haiku-5-5"
tags = ["python", "frontend"]

[agents.runners.claude-sonnet]
adapter = "claude-cli"
model = "claude-sonnet-5-5"
tags = ["python", "frontend"]

[agents.runners.codex-mini]
adapter = "codex"
model = "<set locally>"
tags = ["python"]
quota = { window = "5h", max_jobs = 40 }

[agents.sizes]            # work-item size -> tier
XS = "light"
S  = "light"
M  = "standard"
L  = "heavy"
XL = "heavy"

[agents.tiers.light]
pool = ["codex-mini", "claude-haiku"]
policy = "preference"

[agents.tiers.standard]
pool = ["claude-sonnet", "codex-std"]
policy = "least-used"

[agents.profiles.careful]
pool = ["claude-opus", "codex-high"]
min_context = 200000

[agents.profiles.ui]
pool = ["cursor-fast", "claude-sonnet"]

[agents.roles]
repair = "standard"
review = { tier = "heavy", different_provider_from = "builder" }
triage = "standard"
```

`orchestra.local.toml` is untracked. It may add or change `[agents]` only. It never changes `[checks]`, `[levels]`, `[land]` or any other section. Load fails when it tries.

## Work-item fields

- `size`: exists today. Config maps it to a tier.
- `profile`: optional name. When config lacks the profile, use the tier pool and log a warning.
- `needs`: optional capability tags. When no configured runner has a tag, stop before the first wave and name it.

## Picking a runner

For each job:

1. Start from the profile pool, or else the tier pool for the size or role.
2. Drop runners without every `needs` tag.
3. Drop paused runners.
4. Drop runners at their quota for the current window.
5. Apply the policy.

| Policy | Rule |
|---|---|
| `preference` | First runner in pool order |
| `least-used` | Fewest jobs or tokens in the window |
| `round-robin` | Rotate |
| `weighted` | Random by weight |

When no runner is left: wait for the earliest quota reset. When that wait passes a limit, use the next tier up.

## Failures

| Failure | Action |
|---|---|
| `rate_limit`, `auth`, `crash` | Runner fault. Retry the same job on another runner in the pool. Pause a runner after repeated faults; resume after a cooldown. |
| `task land` refuses twice | Code fault. The next try uses the next tier up. |

## Flags

- `--prefer <runner>` moves a runner to the front for this run.
- `--exclude <runner>` drops a runner for this run.
- `--runner <runner>` forces one runner for every job.

## Records

Each execution report stores the runner, the pool, what each step dropped, and the policy result. Usage comes from the fields in `agent-runner-contract.md`.
