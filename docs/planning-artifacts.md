# Planning artifacts

The authorized parent publishes planning artifacts into the bound
store. Markdown, HTML, Mermaid, JSON, text, SVG, PNG, JPEG and WebP
are accepted. Publication works before an effort exists. Lists and
history return metadata only. Exact bytes come back from export.

```bash
orchestra artifact publish layout-a proposal.md
orchestra artifact associate <revision-id> --effort <effort-slug> --phase <phase-slug>
orchestra artifact publish layout-a proposal.md --supersede <revision-id>
orchestra artifact list
orchestra artifact history layout-a
orchestra artifact export --id <revision-id> --output preview.png
```

The dashboard exposes four read-only endpoints for the bound store.

| Endpoint | Response |
|---|---|
| `GET /api/artifacts` | One entry per subject, newest first, with its latest revision, revision count, links across all revisions, and active blueprint pins. |
| `GET /api/artifacts/history?subject=<subject>` | Revisions newest first, with their ordinal, links, pins, and whether the content changed. |
| `GET /api/artifacts/content?revision=<id>` | The same verified bytes as export, with the format's media type and sandbox headers. Superseded revisions remain readable by ID. |
| `GET /api/artifacts/compare?base=<id>&head=<id>` | Line hunks and counts for text, or visual mode for raster images. Equal digests return no hunks. |

Unknown subjects or revisions return 404. Comparing revisions of different
subjects returns 400. Corrupt records or bytes return 500 with the affected
record ID. Content errors also carry the sandbox CSP and `nosniff`.

A blueprint pins immutable revision IDs in `artifact_pins`. Hash with
`orchestra blueprint-hash <blueprint-body.md> --artifact-id <revision-id>`.
Publishing a successor leaves the pin valid. Briefs render text and
name `orchestra artifact export --id <revision-id>` for binary pins.
Consumers resolve those pins from the store. Planning writes no
worktree, artifact commit, or cleanup.

Historical path pins stay readable until an operator migrates them.
Dry-run first, then apply after a backup:

```bash
canon backup
orchestra plan migrate-artifacts
orchestra plan migrate-artifacts --apply --json
```

The dry run inventories tracked files under `.orchestra/artifacts/`
and `docs/plans/`, historical blueprint paths, and the revised
planning-system design. `--apply` writes verified mappings, publishes
`planning-system-decisions`, and reports that exact ID. Repeating the
run creates no duplicate revisions. Restore a backup by copying the
backup file over `.canon/canon.db`. Keep the historical files until
every consumer verifies the mappings. A damaged migrated pin fails
even when a local copy remains.

A superseded blueprint whose original bytes no longer exist anywhere in git
history stays unresolved. Pass `--accept-unrecoverable <blueprint-id>`
(repeatable) to leave it unpinned. Acceptance applies to that run only and is
listed as `accepted_unrecoverable` in the report. It is refused for an active
blueprint, one whose bytes resolve, or one that another record references.

After this repository's artifact-pinning phase merges, the authorized
parent runs that backup and migration on the bound project store and
confirms the reported `planning-system-decisions` ID before phase 69.
