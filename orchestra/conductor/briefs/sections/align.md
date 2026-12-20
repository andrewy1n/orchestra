# Align

Align is optional and conversational. Write no Canon records until the user says go.

Grill the change against the current code. Apply the domain probes `ui`, `api-data`, `guard-security`, and `refactor`. Ask for a prototype or a diagram when the change is visual.

End with one message: settled decisions, artifacts, and assumptions. When the discussion is long, the parent session publishes the phase artifact with `orchestra artifact publish`.

On go, write `score:milestone` records and thin `score:phase` outlines for {effort}. Do not write specification, design, acceptance, step-review, decision, continuity-question, position, or run records.

Hand a settled phase to `deliver`, or to `plan` when the user wants to read the plan first. After the pull request merges, `close` runs from the primary checkout.
