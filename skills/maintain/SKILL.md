---
name: maintain
description: Check whether the codebase's rules still help, and propose a few fixes with a severity, evidence and a yes or no question.
disable-model-invocation: true
---

# Maintain

Requires `canon` and `orchestra` on PATH and a live orchestra store. Get the
shared rules with `orchestra workflow brief --skill maintain`. If
`orchestra` is not on PATH, stop and tell the user to install orchestra.
Parent session writes records. Subagents return text only.

Ask whether the codebase is healthy, not whether one change is good. Propose
only. Approved work goes through `align`, `plan` and `deliver` like any other
change. This skill covers rules: guard tests, lint and import contracts, their
exception lists, and rules that code repeats without an owner.

## Steps

1. Read the answers from earlier runs. Their `source` starts with `maintain`:

```bash
canon list --type composer:idea --state active --full |
  jq '.records[] | select((.payload.source // "") | startswith("maintain"))'
```

   A dismissed idea is a no. Do not propose it again unless new evidence
   changes its severity. An open idea is a yes that still waits for work. Name
   each open one and ask whether to finish those first.

2. Set the range. Use the pull requests the user names. Otherwise start after
   the highest pull request number in an earlier `source`, or take the last 20
   merged pull requests when there is none:

```bash
gh pr list --state merged --limit 20 --json number,title,mergedAt,url
```

3. Check the existing rules first, because a bad rule affects every later
   change. Find the guard tests, the import contracts and the table named by
   `review.owned_rules` in `orchestra.toml`. For each rule, ask:

   - Does it block plain, correct code? Run it on a small sample outside the
     work tree, or read its detector. Do not edit the tree to find out.
   - Did a merged change avoid it with a roundabout form?
   - Did its exception list grow in the range? Read why in the diff.
   - Does it still match any code?

4. Look for a new rule in the merged diffs. A candidate is one decision that
   three or more places make, or that two places make differently. Read every
   copy. Drop it if the copies are allowed to differ, or if it is a coding
   habit and not a decision about the product.

5. Give each finding a severity. Severity is what happens if nobody acts:

   - **Harmful now**: wrong behavior today, or agents work around a rule. It
     needs a real case: a wrong result you reproduced, or the file, line and
     pull request of a workaround. Without a case, use the next level.
   - **Will cost later**: the copies agree today but nothing keeps them equal.
   - **Tidy**: it only looks better.

6. Try to prove each finding wrong before you show it. Open every file and
   line you cite, and check each count with a command. Drop what does not hold.

7. Present the findings by severity, smaller fixes first within a level. Show
   every "harmful now" finding, at most three "will cost later" findings, and
   only a count for "tidy". Each finding has:

   - one plain sentence that states the rule or the problem
   - the severity and the case behind it
   - the file, line and pull request of each copy
   - the proposed change, and its size: small, medium or large
   - one question that the user can answer with yes, no or not now

   Nothing to propose is a good result. Say so and stop. Do not lower the bar
   to fill the list.

8. Ask for the answers. Use a question tool when one is available. The user
   sets the priority. Then record each answer, with the last pull request you
   read in `source`:

   For yes, use `orchestra repair open` for wrong behavior or flaky tests.
   For other work, open an idea. It needs no kind. `<finding.md>` holds
   `## Problem` and, when you know it, `## Success`. For a question that
   research must answer first, add `## Question`:

```bash
orchestra idea open "<idea title>" --label refactor \
  --source "maintain, through PR <number>" --body-file "<finding.md>"
```

   For no, record a dismissed idea, so that later runs do not ask again:

```bash
canon create --type composer:idea \
  --subject "<idea-slug>" \
  --payload '{"status":"dismissed","dismissed_reason":"wont-do","source":"maintain, through PR <number>"}' \
  --body-file "<finding.md>"
```

   For not now, write nothing. The finding returns only if a later run finds
   it again.

9. Run `canon validate`. Report how many proposals the user accepted, and
   name the one to start first. One maintenance change is in progress at a time.

## A new guard

When an approved proposal adds a guard, put these conditions in the idea body:

- Run the guard on the last 100 merged pull requests before it lands. Report
  how many it would have stopped, and read each one.
- Record the copies that exist today as exceptions. Report only new ones.
- Start as a warning. It blocks only after a clean trial and a yes from the user.
- Two confirmed false alarms return it to a warning.

## Do not

- Edit code, guards or exception lists from this skill
- Start `align`, `plan` or `deliver` from this skill
- Review one pull request or hunt for bugs
- Propose a refactor that only changes how code looks
- Let subagents write records
