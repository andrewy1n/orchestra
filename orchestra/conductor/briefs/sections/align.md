# Align

Align is optional and conversational. Write no Canon records until the user says go.

Grill the change against the current code. Apply the domain probes `ui`, `api-data`, `guard-security`, and `refactor`. Ask for a prototype or a diagram when the change is visual.

End with one message: settled decisions, artifacts, and assumptions. When the discussion is long, the parent session publishes the phase artifact with `orchestra artifact publish`.

Ask which callers see a new error and whether the phase adds an entry to a protected guard list. Before the user says go, show the phase graph and the longest chain of phases.

On go, write `score:milestone` records and thin `score:phase` outlines for {effort}. Do not write specification, design, acceptance, step-review, decision, continuity-question, position, or run records.

Each milestone phase includes `## Requires` and `## Provides`. Write `none` for an empty section. Each Requires entry uses a backticked phase slug, a colon, and the exact text of a Provides entry in a done phase or an earlier live phase of the same effort. Run `orchestra plan check-outline {phase}` after writing each milestone phase and fix every problem.

Hand a settled phase to `deliver`, or to `plan` when the user wants to read the plan first. After the pull request merges, `close` runs from the primary checkout.

For a repair phase, link its open repairs in `score:phase.repairs` and read each linked repair before planning.
