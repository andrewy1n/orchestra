# Failure contracts

Orchestra raises on a failed read or write. A domain handler or a `contextlib.suppress`
call may use a substitute when the failure contract permits it.
The list of those handlers and calls is `tests/guards/domain_except.toml`.
Each entry that catches a store, record shape, or broad error names a heading here.

## The command line reports an expected failure

Every expected failure descends from `OrchestraError` in `orchestra/tools/errors.py`.
A class keeps its builtin base after that parent, as in `class PinError(OrchestraError, RuntimeError)`.
When a command raises one that it does not handle, `orchestra` prints the command and the message to stderr, and exits with code 2.
A `CommandError` keeps its own exit code.
Any other exception is a programming error and prints a traceback.

## Check exits 4 on a store failure

A check that cannot read its record or the store returns outcome exit code 4 with the store message.
The task landing and closing verification runs report that outcome.
They do not report a pass or a fail for the criterion.

## List reads leave out a corrected bad check-run

A list read leaves out a check-run that the typed reader rejects when a successor corrects it.
Any other rejected check-run fails the command with the record id and field.
A valid corrected check-run stays in the list.

## List reads leave out a bad superseded work-item

A list read leaves out a superseded work-item that the typed reader rejects.
Any other rejected work-item fails the command with the record id and field.
A valid superseded work-item stays in the list.

## List reads leave out a bad replaced acceptance

A list read leaves out a superseded or corrected acceptance that the typed reader rejects.
Any other rejected acceptance fails the command with the record id and field.
A valid superseded or corrected acceptance stays in the list.

## Scan reports a rejected record as a finding

A scan that meets a record the typed reader rejects reports one finding with the record id, type, field, and message.
`orchestra store scan` lists these findings for phase, work-item, acceptance, effort, and composer records.
The scan continues with the next record.

## Rule plugin failure is a validation error

The rule-plugin loader reports a plugin that fails to load, whose signature cannot be read, or that raises while it runs, as a validation error line.
A signature that cannot be read is that plugin's error, and the other rules still run.
`canon validate` prints that line and exits with a failure.
The line names the plugin id and the exception.

## Apply returns an error result

`Project.apply` returns an error result for an operation that fails with a store or validation error.
The result holds `ok: false`, the operation verb, an error code, the message, and the line number.
Later operations still run, and earlier writes stay in place.

## Validation lists a malformed record

`canon validate` lists a row that cannot be read, or an append-only record with an invalid history path, as an error line.
The check continues and reports every such record.
It does not stop at the first one.

## Session report lists a failed session

`orchestra sessions report` prints an error row for a session file whose read fails.
The row names the project, the file, and the error type.
An error row does not change the exit code.
With `--records`, a working directory with no artifact store is skipped.
With `--records`, any other store failure is listed in the failures, printed to stderr, and the command exits with code 2.

## Phase close reports a failed phase

`orchestra close --all` reports a phase whose close fails as one line with the phase name and the error.
The command continues with the next landed phase.
It does not hide the failure.

## Close measures report an unreadable value as not measured

`orchestra close` writes `not measured: <reason>` for a measure whose source cannot be read.
The close still succeeds and its action list names the value and the reason.

## Dashboard close sweep reports a failed project

The dashboard server closes merged phases for each project on a timer.
When a project fails, the server prints the project path and the error.
It continues with the next project and tries again on the next sweep.

## Review brief names every unreadable record type

The review brief reads each review record type.
When a read fails, it collects the record type and the store message.
It then raises one error that names every unreadable type.

## Optional observation recording reports to stderr

Recording an observation is optional.
When the store write fails, the recorder prints `observation record skipped` with the reason to stderr and returns false.
`orchestra verify verdict --require-trail` turns that false result into exit code 2.

## Record list proceeds when schemas are unreadable

The record list read first asks for the declared record types.
When the schema snapshots are unreadable, the answer is unknown and the list read still runs.
That read then raises its own store error.

## Invalid trust-surface configuration fails config loading

`[verification.trust_surface].paths` in `orchestra.toml` is validated at load time.
Non-string entries or empty path patterns raise `ProjectConfigError`, and `"orchestra.toml"`
is always included in the effective trust surface loaded from `base`.

## An unreadable store applies no quarantine

A level run that cannot read the quarantine records prints a warning and applies no quarantine.
Every check keeps its own gate. A failed read never makes a check advisory.

## An unverifiable signature applies no quarantine

An error while reading the trusted signer file or verifying a signature prints a warning.
No quarantine applies, and every check keeps its own gate.

## Level runner records a crashed check as a failure

A check whose runner raises an error is recorded with result fail and no exit code.
A record check with no phase, records or plugin, or whose plugin raises, is also a failure.
A check that runs past its timeout is recorded with result fail, `timed_out`, and exit code 124.
A blocking check in either state stops the transition. A crashed runner never counts as a pass.
Off the main thread, as in a parallel queue run, a plugin check runs in its own process. A process that ends without a result is a failure.

## Level worker records a crashed run

A detached worker that raises an error appends the error to `worker.log` and leaves the run reason as crashed.
`orchestra levels collect` exits 2 and writes no check-runs for a crashed run, so the gate sees the checks as missing.

## Deliver worker records a crashed run

A detached deliver worker that raises an error writes the error to `worker.log` and records `reason = "crashed"` and `exit_code = 2` in `result.json`.
The worker records `error_kind = "store-locked"` for a store lock error and `error_kind = "dependency"` for an invalid phase dependency. The first recognized error in the explicit cause chain decides, starting with the raised error. The run reader uses the recorded kind and applies the existing error text rules when the field is absent.
`orchestra deliver poll` exits 2 and reports the error, including `error_kind` when present. With `--wait`, poll starts the worker again once and continues on the new run. Without `--wait`, a later `orchestra deliver start` resumes from the store and git.

## Blueprint check reports a failed repository read as a problem

For a blueprint at `template_version` 2 or later, a failed git read makes `blueprint_problems` return one problem.
The problem names the base ref and the error. The other rules still run, and the check does not look up test files.
When the working-tree `orchestra.toml` is missing, malformed or invalid, `blueprint_problems` returns one problem that names the file and the error, for each blueprint at version 2 or later. The version 3 tour rule uses the same load. The check judges no proof form and uses no default patterns or programs; the missing-line, touchpoint and dependent rules still run.
When a loaded config has no `[verify.test-impacted]` table, proof forms are still judged. A `new` test file touchpoint reports the missing batch table as one problem that names the working-tree `orchestra.toml` and the error. Path checks still use the merge-base tree.
`deliver` preflight catches only artifact, close and record-shape errors, so a returned problem refuses the phase with the cause.

## Invalid verification test paths fail config loading

`[verification].test_paths` in `orchestra.toml` is validated at load time. A value that is not a non-empty list of strings, or a pattern that work-item `touches` refuses, raises `ProjectConfigError` that names `verification.test_paths`. The default is `["tests/**/*.py"]`.

## Hook server returns a failed stop as a reply

An error that `hook-stop` raises inside the resident hook server goes into the reply: the server prints the traceback to the reply's `stderr` and sets `exit` to 1.
The client prints that `stderr` and exits with that code. A client that cannot reach or start the server blocks the stop and names the cause. It never runs the hook in process.

## Missing delivery telemetry is empty

A missing delivery telemetry file has zero rows. A missing delivery runs directory
has zero phases. Other read errors surface to the caller. The stops view names
the unreadable path and exits 1.

## Migration inventory lists each failed item

`orchestra score migrate-artifacts` collects an artifact, mapping or store error from one historical blueprint or from the planning-system milestone as an unresolved or conflicting item in the report.
The other items are still inventoried, and the report is not `ok`, so apply refuses and prints the items.
An unreadable or corrupt backup file fails the command with its path.

## Visual evidence continues without before images

When the capture at the merge base fails, `read_visual_evidence` returns every after image with no before image, and the cause.
It names no removed screens.
The review brief and the visual report state that cause.
A missing, partial or stale capture of the phase revision still raises an error.

## A capture without a video is valid

A capture manifest with images and neither `video` nor `chapters` is valid.
`read_visual_evidence` returns no video and no chapters, and keeps the changed, unchanged and removed screens.
The visual report and the retained media leave out the video.
A manifest with only one of `video` and `chapters` at HEAD raises `VisualEvidenceError`.

## A corrupt tour manifest is unavailable

When the retained tour manifest for a head is corrupt or unreadable, `GET /api/phase/review` sets `tour_state` to `unavailable` and returns the rest of the reply.
The media route serves no tour file when the tour manifest cannot be read.
The visual report leaves out that tour and still publishes the fixed capture.
A missing tour manifest sets `tour_state` to `no-tour`.

## Deliver hands a merge request to the phase driver

A driver can acquire the phase lock after the request command checks it.
The command checks the run state again and leaves the persisted request for
the driver that owns the lock.

## Deliver aborts an unresolved main merge

If the resolve job fails or reports a blocker, deliver aborts the Git merge
and reports the reason. The phase stays at its last published head.

## Deliver blocks on unreadable merge evidence

An adapter error becomes a blocked decision with its diagnostic. The driver
requires readable evidence before it decides whether GitHub can merge the head.

## Deliver rechecks a refused squash merge

After a merge API error, deliver reads the pull request again. A changed head
returns to the merge decision and a merged pull request proceeds to close.
When GitHub still reports the same open head, the original error propagates.

## Earlier affected-tests lookup fails the run

When phase verification cannot read the earlier `test-impacted` result, the level run stops with `ReuseLookupError`. A stored output that is not JSON is not an error. The check then selects the tests for the whole phase diff.

## A CI repair without a change blocks the delivery

In `ci` mode, a repair of a failed CI check that changes no code records a `ci-failed` merge decision. The decision names the failed checks.

## A failed rollback keeps the first error

The first error is raised again, and the failed rollback is not reported.

## Replica worker reports failed calls

The libsql worker sends the exception type and message to the parent when a call
raises. The parent raises the reported failure or retries an eligible sync before
a write. If the worker ends without replying, the parent reports the call and its
time limit. An unanswered commit also tells the caller to read the record before
trying again. A rollback failure from the disconnected worker preserves the
original call error.

## Milestone records a failed step

A milestone step records an ordinary exception in its attempt counter and retries once.
The second failure returns a stopped result with the step and error.
A store lock returns a stopped result immediately.
The terminal result carries the stop reason and phase for pollers, and the
schedule fields with each phase stop.
A poller can restart a crashed worker while it holds the milestone driver lock.
After a shared cause, active phase threads end at their next step, sleep or
claim wait, and the run waits at most `queue.shutdown_timeout_s` before it
abandons them. An unexpected phase thread exception stops the other phases and
the run raises that exception.

## Proof summary degrades when evidence is unreadable

`proof_summary` returns a records-only audit, a change map from the given paths, and a Notice when the worktree is missing, the verification plan cannot load, or Git cannot read the diff.
When Git cannot list the changed files or read the trust-surface diff, the summary states the cause.
`GET /api/phase/review` keeps the rest of the response when the worktree is missing or the demo manifest is corrupt, and sets `demo_state` to `unavailable` for a corrupt manifest.

## Queue reports a failure and preserves pending work

The queue records an item failure with its phase and detail and takes the
next item. A shared blocker ends the run and returns the other running
items to pending with an interrupted result and reason `queue-stopped`.
Items check for this stop between steps, around sleeps, and while waiting
for an overlapping phase claim. The active phase limit counts milestone
phases and standalone phases as places shared by all items. Cancellation
interrupts both running items and waits up to 30 seconds total for their
threads before reporting `cancelled`. The poller with the driver lock restarts a worker that died
without a result and charges each item that was running one crash. The
queue runs serially while recovering charged items. Two crashes during
an item stop that item. Repeated worker restarts without a finished item stop
the run. Poll returns exit 2 with the report error if publication fails
and preserves the queue result.

## Preview channel returns a failed request as a reply

The parent preview channel writes `{ok: false, error}` to the job client when a
request is unauthorized, malformed, or the owned runtime command fails. The
server keeps listening for later requests of the same job. A client that
disconnects before its reply is sent is dropped, and the server keeps listening.

## Shutdown of an unrecorded environment uses the default seed

`orchestra dev down` on a worktree with no recorded environment reports the
configured seed. When that configuration cannot be read, it reports the default
seed and still succeeds. Recorded environments shut down without reading
configuration.

## Preview recovery reports leftover cleanup failures

Delivery recovery and job cleanup stop each leftover or finished preview on its
own. A cleanup or metadata failure is recorded and returned to the caller. Other
job environments keep running, and the caller does not treat cleanup as success.

## Environment discovery isolates a broken worktree

Dashboard environment listing records one unreadable or replaced worktree as an
unavailable entry and still returns the other worktrees of the selected project.
The broken entry has no controls. A failure to list the project's Git worktrees
or read its records still fails the request.

## Environment discovery skips a phase with no landing

A phase record with no `## Landing` section has no worktree to bind. Discovery
leaves that phase unbound and still lists the registered Git worktrees.

## Provider discovery isolates adapter failures

A factory-load or `discover` exception becomes an unavailable provider with a
non-empty `sign_in_reason` and `models.reason`. Other providers still list.
Malformed plugin catalog metadata still raises `PluginCatalogError`.

## Deliver lands a Draft when the demonstration seal fails

When the blueprint declares `### Demonstrations`, `finish` checks that the retained demonstration digest matches the reviewed digest before it lands a Ready pull request.
A missing or mismatched seal becomes the blocker of a Draft pull request, and the deliver worker does not crash.
`land_phase` for a Ready pull request still raises `DemoEvidenceError` and opens no pull request.

## Deliver lands a Draft when the tour seal fails

When the blueprint declares UI scenarios, deliver runs a tour before review. A script error after the last `fix_retries` attempt stops the delivery and names the scenario. A `UI-DEFECT` report for a scenario that did not fail at HEAD counts as a failed attempt. The tour job can change only git-ignored files; any other change raises `UnsafeJob`. UI scenarios without `[review.tour]` stop the delivery. A review that omits a scenario, does not open a listed image, or passes with a reported UI defect is invalid.

A Ready landing checks that the retained tour digest matches the reviewed digest. A missing or different digest becomes the blocker of a Draft pull request, and the deliver worker does not crash. `land_phase` for a Ready pull request raises `TourEvidenceError` and opens no pull request.

## Missing tour job metadata is absent

An absent tour script signature or reported defect file is empty metadata. An existing file that is unreadable or malformed raises `TourEvidenceError` with the path. A missing script signature still asks the tour job to write the script.

## Tour failure goes back to the tour job

A `TourEvidenceError` from the driver tour run goes back to the tour job with the error and the retained failure screenshots for `fix_retries` more attempts. A valid `UI-DEFECT` line for a scenario that failed at HEAD ends the attempts for that scenario and the delivery goes on to review. An error after the last attempt stops the delivery and names the scenario. A `UI-DEFECT` line for a scenario that did not fail at HEAD counts as a failed attempt.
