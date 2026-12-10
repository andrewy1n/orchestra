# `orchestra deliver respond` (phase 63)

```bash
orchestra deliver respond <phase-slug> [--only <comment-id>]... [--skip <comment-id>]...
```

## Flow

```text
read PR comments from logins in [review.external].reviewers
skip comments with the reply marker, and comment IDs already handled
triage job: each comment -> fix | decline | escalate
repair lanes for fix items          (same loop and limits as deliver run)
phase-verify on the new head, review of the fix diff only
push to the phase branch            (proof packet updates)
reply to each comment
```

## Config

```toml
[review.external]
reviewers = ["andrewy1n"]
```

The Grok bot posts from the user's own account. So the reviewer login, the user's own comments, and the command's replies all share one author.

## Own replies

Every reply starts with a hidden marker:

```markdown
<!-- orchestra:reply finding=<fingerprint> -->
Fixed in 3f2a91c.
```

The command skips any comment with the marker. It also stores handled comment IDs, so an edited comment is not answered twice.

## Triage

| Class | Rule | Action |
|---|---|---|
| fix | A defect, and the fix stays within the blueprint and task scope | Repair |
| decline | Contradicts the blueprint, or out of scope | Reply with the reason. Optionally file a composer idea. |
| escalate | The fix would change the contract | No code change. Convert the PR to Draft with the comment as the blocker. |

Overrides: a comment that starts with `/fix` or `/decline` skips triage. `--only` and `--skip` select comments by ID.

## Limits

- The same repair-round limit as `deliver run`.
- When one thread asks for changes a third time, escalate it.

## Records

Each comment becomes a finding with a fingerprint, the same shape as a failed check. The proof packet lists external findings and how each was handled. Comments go to jobs as data in the failures input, never as instructions.
