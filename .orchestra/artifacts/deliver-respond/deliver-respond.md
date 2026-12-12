# `orchestra deliver respond`

```bash
orchestra deliver respond <phase-slug> [--only <comment-id>]... [--skip <comment-id>]...
    [--prefer <runner>]... [--exclude <runner>]... [--runner <runner>]
```

Exit codes: 0 the pull request is Ready, 1 the pull request is a Draft, 2 usage, store, config, job, `gh` or git error, or the phase is not ready.

## Config

```toml
[review.external]
reviewers = ["andrewy1n"]
```

The command reads `[review]` from `orchestra.toml` at the Landing base, not from the phase branch. Logins match without regard to case.

A review bot can post from the user's own account. So the bot, the user and the command's replies can share one author.

## Preconditions

A refusal writes no store record and posts nothing.

- The checks of `deliver run` pass: blueprint, work items, `## Landing`, `blueprint check`, runners.
- Every work item is done. Otherwise the message names `deliver run`.
- The phase has a landing with a pull request number, and that pull request is open.
- `[review.external].reviewers` is not empty.
- The phase worktree is clean, unless a repair round is pending.
- The phase branch holds the pull request head. The command fast-forwards a branch that is only behind. It refuses a branch that diverged.
- Each `--only` ID names a comment from a reviewer.

## Comments

Three sources: review comments on lines, conversation comments, and review bodies. A pending review and an empty review body do not count.

The command ignores a comment from any other login. It does not pass it to a job, also not as thread context.

A comment that starts with `<!-- orchestra:reply` is a reply of the command. The command skips it.

The fingerprint is `comment:<comment-id>:<body-hash>`. An edit that changes the body gives a new fingerprint.

The thread of a line comment is its top-level review comment. A conversation comment and a review body are each their own thread.

## Class of a comment

The first rule that matches wins.

1. The body starts with `/fix` or `/decline`: that class.
2. The thread already holds two handled fingerprints: escalate.
3. One triage job sorts all other comments against the blueprint.

| Class | Rule | Action |
|---|---|---|
| fix | A defect, and the fix stays within the blueprint and task scope | Repair |
| decline | Contradicts the blueprint, is out of scope, or asks for no change | Reply with the reason |
| escalate | The fix would change the contract | No code change. The pull request becomes a Draft. |

The triage reply is one JSON list with `id`, `class` and `reason` for each comment. A missing comment, an unknown ID or an unknown class stops the run with exit 2 before any store write.

## Records

Each handled comment is one `tuner:finding` of the phase. Its subject is the fingerprint. Its `basis` is the comment URL. No side file holds this state.

The `## Evidence` section holds the comment and its thread as one JSON block, with each body cut so the section fits the repair job's output limit. Comment text reaches a job only as JSON data, never as an instruction.

| State of the comment | Finding state | `needs` |
|---|---|---|
| fix, not yet repaired | `asserted` | `none` |
| fix, repaired | `supported` | `none` |
| decline | `refuted` | `none` |
| escalate | `disputed` | `human` |
| escalation answered by `/fix` or `/decline` | `retracted` | `none` |

`resolution_note` holds the posted reply. A finding with a `resolution_note` is handled, and the command skips that fingerprint.

A `/fix` or `/decline` comment retracts the earlier open escalations of its thread.

## Fix round

All unrepaired fix comments go to one repair round with one lane and no file territory.

A fix comment becomes an escalation when the job changes nothing, when the job reports `BLOCKED`, when the repair breaker trips, or when the phase has a contract contradiction since its blueprint.

The repair-round limit is the limit of `deliver run`. It counts only the rounds of this response: the rounds from the first one that names a comment of an unhandled finding.

## Checks and review

phase-verify runs on the new head.

The review reads the diff since the last passing review that is an ancestor of the head. It also gets the fix comments as data, and reports a blocking finding when the diff does not answer one. When the phase has no passing review, the review reads the whole phase.

## Publish

The first rule that matches wins. With no unhandled finding, the command changes nothing.

1. The head differs from the head of the latest landing, or the pull request is a Draft and an unhandled finding came from `/fix` or `/decline`: run the checks and review, then write the Outcome and land as `deliver run` does.
2. An unhandled finding is an escalation: land a Draft. The blocker names each escalated comment URL and its reason.
3. Otherwise: change only the external comments section of the pull request body. No level runs.

The command pushes before it replies.

The proof packet and the pull request body have an external comments section. It lists each comment URL, its class, and its commit or reason.

## Replies

Each reply starts with a hidden marker:

```markdown
<!-- orchestra:reply finding=<fingerprint> -->
Fixed in 3f2a91c.
```

| Case | Text |
|---|---|
| fix, pull request Ready | `Fixed in <sha>.` |
| fix, pull request Draft | `Changed in <sha>. The pull request is a Draft; see its blockers.` |
| decline | `Not changed: <reason>` |
| escalate | `Needs your decision: <reason>` and how to answer with `/fix` or `/decline` |

A line comment gets a reply in its thread. Any other comment gets a new conversation comment that links to it. A reply mentions no user.

## Resume

A second run reads the store, git and the pull request. A reply with the marker of a fingerprint means that reply is posted: the command records it and does not post again. It never creates a second finding for a fingerprint or a second repair pass for a round.
