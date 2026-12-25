---
name: triage-ideas
description: >-
  Lists open composer ideas that have no product area or no kind, presents
  each with assign-area, create-area, set kind and labels, dismiss, or
  leave options, and records the user's choice. Use when the backlog needs area placement before align
  starts an idea as work.
---

# Triage ideas

Requires `canon` and `orchestra` on PATH and a live orchestra store. Get the
shared rules with `orchestra workflow brief --skill triage-ideas`. If
`orchestra` is not on PATH, stop and tell the user to install orchestra.
Parent session writes records. Subagents return text only.

Starting the work is `align`, then `deliver`. This skill never sets status
`promoted`.

## Steps

1. Run `orchestra handoff` if the handoff was not injected.
2. List open ideas and keep those with no derived area or no `kind`. An
   idea has a derived area when it has an `area`, or when its `effort` has a
   placement. `orchestra view roadmap` shows ideas with no derived area
   under `untriaged`:

```bash
orchestra view roadmap
canon list --type composer:idea --where payload.status=open --state active --full
```

   Also list promoted ideas whose phase is withdrawn. The roadmap shows
   them with state `phase withdrawn`. Offer **reopen** (start the work
   again through `align`) or **dismiss** for each one.

   When none remain, say so and stop.
3. List active areas. Skip an area whose `status` is `retired`:

```bash
canon list --type composer:area --state active --full
```

4. For each untriaged idea, show its subject, body, and source if any.
   Present five options: assign an existing area, create a new area,
   set kind and labels, dismiss, or leave for later. For an idea that
   already has an `effort` and no placement, offer **place the effort**
   in place of the two area options: run `orchestra place <effort-slug>
   <area-slug>`. Never set `area` on an idea that has an `effort`. Mark one option as recommended and say
   why. The user decides. Use a question tool with one option per choice
   when one is available.
5. When the user assigns an area, supersede the idea with that area slug:

```bash
canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"area":"<area-slug>"}'
```

6. When no area fits, create one, then assign it. An area is a part of
   the product that a user works with. The one exception is
   `engineering`: work on the repo that users do not see. Name no area
   for a quality theme. The body must include `## Scope`.
   Choose an `icon` that fits the scope and that no other active area
   uses. `canon schemas show --type composer:area` lists the allowed
   names. Leave `icon` out when none fits. Show the title, scope, and
   icon to the user before you create the record:

```bash
canon create --type composer:area \
  --subject "<area-slug>" \
  --payload '{"title":"<area-title>","icon":"<icon-name>"}' \
  --body-file "<area-body.md>"

canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"area":"<area-slug>"}'
```

7. When the user picks set kind and labels, show the label definitions
   and supersede the idea. `kind` is `deliver`, `repair`, or `evaluate`.
   `labels` is optional:

   - `performance`: speed, size, or resource use.
   - `flake`: a nondeterministic failure. It needs kind `repair`.
   - `refactor`: changes structure, not behavior.
   - `tooling`: CI, lint, build, or dev scripts.
   - `security`: a vulnerability, hardening, or an audit.
   - `docs`: written documentation only.

```bash
canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"kind":"<kind>","labels":["<label>"]}'
```

8. When the user dismisses, ask for a reason: `duplicate`,
   `done-elsewhere`, `obsolete`, `wont-do`, or `superseded`. For
   `duplicate` and `superseded`, also ask for `replaced_by`, the subject of
   the idea that replaces this one. Never offer `unrecorded`. Supersede to
   `dismissed` with the reason. Keep the idea's other fields:

```bash
canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"status":"dismissed","dismissed_reason":"<reason>","replaced_by":"<idea-subject>"}'
```

   Leave `replaced_by` out for the other reasons.

9. When the user leaves an idea, make no write for it. Continue with the
   next untriaged idea.
10. Run `canon validate`. Remind the user that starting work on a triaged
    idea is `align`, then `deliver` (not here). After the pull request
    merges, `close` runs from the primary checkout.

## Do not

- Set status `promoted` or supersede to `promoted`
- Start `align` or `deliver` from this skill
- Let subagents write records
- Assign an area the user did not choose
