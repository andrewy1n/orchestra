# Runner selection (phase 62)

## Config

```toml
[agents]
tier_order = ["light", "standard", "heavy"]   # lowest first
quota_wait_max_s = 900
pause_after_faults = 3                        # runner faults in a row
cooldown_s = 900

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

[agents.runners.claude-opus]
adapter = "claude-cli"
model = "claude-opus-5-5"
tags = ["python", "frontend"]

[agents.runners.codex-std]
adapter = "codex"
model = "<set locally>"
tags = ["python"]

[agents.runners.codex-high]
adapter = "codex"
model = "<set locally>"
tags = ["python"]

[agents.runners.cursor-fast]
adapter = "cursor"
model = "<set locally>"
tags = ["frontend"]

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

[agents.tiers.heavy]
pool = ["claude-opus", "codex-high"]
policy = "preference"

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

Config load fails on any reference to an undefined runner, tier or profile, and names it. This covers pools, `sizes`, `roles` and `tier_order`. It also fails when a defined tier is missing from `tier_order`.

`orchestra.local.toml` is untracked. It may add or change `[agents]` only. It never changes `[checks]`, `[levels]`, `[land]` or any other section. Load fails when it tries.

## Work-item fields

- `size`: exists today. Config maps it to a tier.
- `profile`: optional name. When config lacks the profile, stop before the first wave and name it.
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

When no runner is left, wait for the earliest quota reset or pause end. When that wait would pass `quota_wait_max_s`, use the next tier in `tier_order`, and record the move and its reason in the execution report. At the top tier, stop with exit 2. A later run continues.

## Failures

| Failure | Action |
|---|---|
| `rate_limit`, `auth`, `crash` | Runner fault. Retry the same job on another runner in the pool. Pause a runner after `pause_after_faults` faults in a row. Use it again after `cooldown_s`. |
| `task land` refuses twice | Code fault. The next try uses the next tier in `tier_order`, and the execution report records the move. At the top tier, the try stays there. The `fix_retries` limit then applies. |

## Flags

- `--prefer <runner>` moves a runner to the front for this run.
- `--exclude <runner>` drops a runner for this run.
- `--runner <runner>` forces one runner for every job.

## Records

Each execution report stores the runner, the pool, what each step dropped, and the policy result. Usage comes from the fields in `agent-runner-contract.md`.
