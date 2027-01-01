<script lang="ts">
  import ModelName from "$lib/parts/ModelName.svelte";
  import { phaseHref } from "../../../detail";
  import { formatTokens } from "../phase/buildStatus";
  import { clockTime, faultLabel, formatLength, type RunEntry, runWork } from "./runsModel";

  let {
    entry,
    now,
    open,
    ontoggle,
  }: { entry: RunEntry; now: number; open: boolean; ontoggle: (open: boolean) => void } = $props();

  const LONG_WAIT_S = 600;
  const run = $derived(entry.run);
  const effort = $derived(entry.phase?.effort ?? "");
</script>

<details data-run={entry.id} data-run-tone={entry.tone} {open} ontoggle={(event) => ontoggle(event.currentTarget.open)}>
  <summary>
    <time datetime={run.started_at}>{clockTime(entry.start)}</time>
    <span class="title">{entry.title}</span>
    <span class="result">{entry.result}</span>
    <span class="work">{runWork(entry)}</span>
    <span class="length">{formatLength(entry.seconds)}</span>
  </summary>
  <div class="inside">
    {#if run.detail}<p>{run.detail}</p>{/if}
    {#if run.jobs.length}
      <div class="jobs">
        <table>
          <thead class="sr-only">
            <tr><th>Start</th><th>Job</th><th>Model</th><th>Length</th><th>Tokens</th><th>Fault</th></tr>
          </thead>
          <tbody>
            {#each run.jobs as job (`${job.started_at} ${job.role} ${job.name} ${job.runner}`)}
              <tr>
                <td class="quiet">{clockTime(Date.parse(job.started_at))}</td>
                <td class="role">{job.role}</td>
                <td><ModelName model={job.model || job.runner} /></td>
                <td class="quiet">
                  {job.duration_s === null
                    ? `${formatLength((now - Date.parse(job.started_at)) / 1000)} so far`
                    : formatLength(job.duration_s)}
                </td>
                <td class="quiet">{job.tokens_total ? `${formatTokens(job.tokens_total)} tokens` : ""}</td>
                <td>{faultLabel(job.error_kind)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
    {#if entry.wait !== null && !entry.open && run.next_run_at && entry.wait > LONG_WAIT_S}
      <p class="quiet">The next run started after {formatLength(entry.wait)}.</p>
    {/if}
    {#if effort}<a href={phaseHref(effort, run.phase)}>Open the phase</a>{/if}
  </div>
</details>

<style>
  details {
    border-bottom: 1px solid var(--line);
    font-size: var(--text-sm);
  }

  summary {
    display: grid;
    grid-template-areas:
      "time title result"
      "time work length";
    grid-template-columns: 46px minmax(0, 1fr) auto;
    gap: 1px 14px;
    align-items: baseline;
    padding: 10px 0;
    list-style: none;
    cursor: pointer;
  }

  summary::-webkit-details-marker {
    display: none;
  }

  summary:focus-visible {
    border-radius: var(--corner-small);
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  summary:hover .title {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  time,
  .quiet {
    color: var(--text-muted);
  }

  time {
    grid-area: time;
  }

  .title {
    grid-area: title;
    overflow: hidden;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .result {
    grid-area: result;
    text-align: right;
  }

  .work,
  .length {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .work {
    grid-area: work;
  }

  .length {
    grid-area: length;
    text-align: right;
    white-space: nowrap;
  }

  [data-run-tone="finished"] .result {
    color: var(--stage-done-text);
  }

  [data-run-tone="running"] .result {
    color: var(--stage-now-text);
  }

  [data-run-tone="cancelled"] .result {
    color: var(--text-muted);
  }

  .inside {
    display: grid;
    gap: 12px;
    padding: 4px 0 18px 60px;
  }

  .inside p {
    max-width: 70ch;
    overflow-wrap: anywhere;
  }

  .inside p::first-letter {
    text-transform: uppercase;
  }

  .inside a {
    justify-self: start;
    color: var(--text-muted);
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .inside a:hover {
    color: var(--ink);
  }

  .jobs {
    overflow-x: auto;
  }

  td {
    padding: 4px 18px 4px 0;
    white-space: nowrap;
  }

  .role::first-letter {
    text-transform: uppercase;
  }

  @container runs (max-width: 560px) {
    summary {
      grid-template-areas:
        "time title title"
        "time result length"
        "time work work";
    }

    .result {
      text-align: left;
    }

    .inside {
      padding-left: 0;
    }
  }
</style>
