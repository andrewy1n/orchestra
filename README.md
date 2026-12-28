<h1 align="center">Orchestra</h1>

<p align="center">
  <strong>The engineering OS for your coding agents.</strong>
</p>

<p align="center">
  <a href="https://github.com/andrewy1n/orchestra/actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/andrewy1n/orchestra/actions/workflows/ci.yml/badge.svg?branch=main"></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dashboard-dark.png">
    <img alt="The Orchestra dashboard. Two phases move from Plan to Close, and a second column lists the items that need a person." src="docs/assets/dashboard-light.png" width="900">
  </picture>
</p>

Coding agents are good at writing code, but shipping software takes more than diffs. Orchestra is
the engineering OS above your agents. It manages your ideas, contracts, parallel execution,
verification, and outcomes across sessions, using the agents you already like such as Claude Code,
Codex, and Cursor.

## Why Orchestra

- **Contracts before code.** Every phase starts with a pinned blueprint (requirements, non-goals,
  design artifacts, and cross-phase `Requires`/`Provides` contracts) so agents build against an
  agreed spec, not a vague prompt.
- **Proof that agents cannot game.** Checks only count on the exact clean `HEAD` commit.
  Meta-verifiers catch weakened lint or type rules, trust-surface edits, and deleted or
  assertion-less tests, while an independent reviewer agent checks the diff against the contract
  and seals the result in a Proof Packet.
- **Detached, multi-phase delivery.** Hand off a phase, a milestone, or a queue to run in the
  background. Orchestra schedules parallel task waves in isolated Git worktrees, runs repair
  rounds on failures, waits for CI, and lands Ready PRs or auto-merges milestone branches.
- **Route work across agents and models.** Define runner pools across Claude Code, Codex, and
  Cursor with size tiers, tags, quotas, and roles, so fast models handle small tasks and repairs
  while heavier models handle reviews.
- **Human attention only where it matters.** Review the contract before code exists, then step in
  only when Orchestra surfaces a decision, blocker, or ready PR in the dashboard's **Needs you**
  queue.

## Quick start

You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and a coding agent.
To open pull requests, you also need the [GitHub CLI](https://cli.github.com/).

**1. Install Orchestra.** Run this in your project. The installer finds your agents and asks
before it writes anything.

```bash
uvx --from git+https://github.com/andrewy1n/orchestra orchestra install
```

**2. Choose your checks.** Preview the checks that Orchestra detects. Add `--write` to save
them to `orchestra.toml`.

```bash
orchestra levels init
```

Then tell Orchestra to open GitHub pull requests:

```toml
[land]
adapter = "github-pr"
```

**3. Ask your agent.** Run the skills in its chat:

```text
init      Set up this repo. The goal is self-serve billing.
align     Let's work out how usage-based invoices should behave.
plan      Write the plan for the invoices phase.
deliver   Build it.
```

For the Claude Code marketplace, Cursor and other hosts, see the [install guide](docs/install.md).

## How it works

```mermaid
flowchart TB
    you["You<br/>Dashboard, Needs you, Approvals"]

    subgraph os["Orchestra"]
        direction LR
        plan["Product & Plans<br/>Ideas, areas, blueprints, contracts"]
        exec["Execution<br/>Parallel waves, worktrees, repair, PRs"]
        verify["Verification<br/>Checks, meta-verifiers, review, proof"]
        upkeep["Upkeep<br/>Outcomes, session analysis, rule checks"]
    end

    state["Canon & Git<br/>Records, evidence, branches"]
    agents["Coding Agents<br/>Claude Code, Codex, Cursor"]

    you <--> os
    os <--> state
    exec <--> agents
    verify <--> agents
```

Orchestra sits between you and your coding agents. You interact with it through skills in your
agent chat and through the web dashboard:

| Skill | What it does |
|---|---|
| `init` | Sets up a repo, its Canon store, and its first goal |
| `align` | Talks through the approach and outlines milestone phases. Optional |
| `plan` | Writes the blueprint contract and work items, runs `plan review`, and stops for approval |
| `deliver` | Runs the detached build, review, verification, repair, and PR landing loop |
| `close` | Verifies the recorded outcome and `Provides` contracts after merge, then closes the phase |
| `triage-ideas` | Organizes parked ideas into product areas, kinds, and labels |
| `analyze-sessions` | Suggests workflow fixes from past session metrics |
| `maintain` | Checks that the codebase's rules still help, and proposes concrete fixes |

If `deliver` cannot finish, it stops and tells you what is missing. [Concepts](CONCEPTS.md) explains the terms.

## Web dashboard

Follow every phase and see what needs a decision. Run this from your project, with the path to
your Orchestra checkout:

```bash
~/orchestra/dashboard/bin/web
```

The [dashboard guide](docs/dashboard.md) covers multiple projects and running it as a service.
To reach it from your other devices, see
[private hosting](docs/guides/private-dashboard-hosting.md).

## Supported agents

| Agent | Install skills | Run `deliver` jobs |
|---|:---:|:---:|
| Claude Code | Yes | Yes |
| Cursor | Yes | Yes |
| Codex | Yes | Yes |
| OpenCode | Yes | |
| Gemini CLI | Yes | |
| GitHub Copilot | Yes | |
| Cline | Yes | |
| Windsurf | Yes | |

You can mix agents and models in one delivery. See [runner pools](docs/deliver.md#runner-pools).

## Documentation

| Guide | Read it to |
|---|---|
| [Install](docs/install.md) | Set up a host, change scope or uninstall |
| [Concepts](CONCEPTS.md) | Learn the terms |
| [Workflow](docs/workflow.md) | Use the skills, kinds of work and parked ideas |
| [Deliver](docs/deliver.md) | Configure runs, agents, sandboxing, review and merge |
| [Verification](docs/verification.md) | Define checks and read their evidence |
| [Planning artifacts](docs/planning-artifacts.md) | Attach designs and documents to a plan |
| [Dashboard](docs/dashboard.md) | Run the dashboard and choose its store |
| [CLI](docs/cli.md) | Look up a command |
| [Plugins](docs/plugins.md) | Extend Orchestra |

## Contributing

```bash
git clone https://github.com/andrewy1n/orchestra.git
cd orchestra
uv sync --group dev
uv run pytest -n auto tests/score
```

Read [Architecture](ARCHITECTURE.md) for the code map, [Design](DESIGN.md) for the reasoning and
[Testing](docs/testing.md) for the checks to run before you open a pull request.

## License

Orchestra is available under the [MIT License](LICENSE).
