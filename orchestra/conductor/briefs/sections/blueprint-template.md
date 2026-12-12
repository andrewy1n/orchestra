# Blueprint template

`plan` writes the blueprint and the work items that `deliver run` builds. `orchestra plan scaffold` prints the blueprint body and copies the phase outline's `## Requires` into `### Local decisions`. For a first plan, set payload `template_version` to the latest supported version (1). Keep the active blueprint's version for a narrow replan. Use `--full-replan` to scaffold the latest version when the user asks to move versions.

Blueprint body:

```markdown
## Contract

### Requirements

- **R1:** <requirement>

### Proof intent

- R1: <test or observation that proves it>

### Non-goals

- <what the phase does not do>

## Implementation Plan

### Touchpoints

- <path>

### Local decisions

- <decision and reason>

### Risks and open questions

- <risk or question>

## Architecture Updates

none
```

Write `none` in a subsection that has nothing to say.

`## Architecture Updates` is a `##` section, because `close` reads it. Its content is `none` or a JSON list. Each object has `op` (`create` or `supersede`), `type`, `subject`, `payload` and `body`. `type` is `composer:component`, `composer:interface`, `composer:architecture-decision` or `score:standing-constraint`.

The payload `domain` is `ui`, `api-data`, `guard-security`, `refactor`, or `general`.

Work-item body:

```markdown
## Description

<what to build>

## Approach

<how to build it>
```

Each work item carries `requirements` and `depends_on`. `depends_on` is `[]` when the item waits for nothing. Every requirement needs at least one work item.

Set `size` on each work item: `XS`, `S`, `M`, `L` or `XL`. Set `profile` (a name from `[agents.profiles]`) and `needs` (a list of capability tags) only when they apply. Never name a runner or a model.
