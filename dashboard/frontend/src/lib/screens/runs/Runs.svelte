<script lang="ts">
  import { tick } from "svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { runsSample } from "$lib/parts/loading/samples";
  import { live } from "$lib/state/live.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { runs } from "$lib/state/runs.svelte";
  import type { RunsResponse } from "../../../api-types";
  import LiveLine from "../story/LiveLine.svelte";
  import RunCard from "./RunCard.svelte";
  import RunFigure from "./RunFigure.svelte";
  import RunLog from "./RunLog.svelte";
  import RunSummary from "./RunSummary.svelte";
  import { countTones, plural, quietText, runEntries } from "./runsModel";

  let log = $state<RunLog>();

  const titles = $derived(new Map((polling.snapshot?.efforts ?? []).flatMap((effort) => effort.phases.map((phase) => [phase.subject, phase.title]))));

  function board(data: RunsResponse) {
    const entries = runEntries(data, runs.now);
    const active = data.phases.filter(({ state }) => state === "running" || state === "stopped");
    return {
      entries,
      active,
      unlisted: live.runs.filter((run) => !active.some(({ subject }) => subject === run.phase)),
      older: data.older ?? 0,
    };
  }

  async function openRun(id: string): Promise<void> {
    log?.open(id);
    await tick();
    const row = [...document.querySelectorAll<HTMLElement>("[data-run]")]
      .find((item) => item.dataset.run === id)
      ?.querySelector("summary");
    row?.scrollIntoView({ block: "center" });
    row?.focus({ preventScroll: true });
  }
</script>

<section class="page runs" data-runs>
  <h1>Runs</h1>
  {#if runs.error}
    <p class="error-note" role="alert">Runs unavailable. {runs.error}</p>
  {:else}
    <Loadable data={runs.data} sample={runsSample} label="runs">
      {#snippet children(data)}
        {@const { entries, active, unlisted, older } = board(data)}
        <div>
        {#if entries.length}
          <RunFigure {entries} counts={countTones(entries)} onopen={openRun} />
        {/if}
        <div class="board">
          <div class="active" data-runs-active>
            {#each unlisted as run (run.phase)}
              <article class="surface unlisted" data-run-card={run.phase} data-run-state="running">
                <b>{titles.get(run.phase) ?? run.phase}</b>
                <LiveLine {run} />
              </article>
            {/each}
            {#each active as phase (phase.subject)}
              <RunCard {phase} latest={entries.find(({ run }) => run.phase === phase.subject)} now={runs.now} />
            {/each}
            {#if !active.length && !unlisted.length}
              <p class="quiet">{quietText(entries[0], runs.now)}</p>
            {/if}
          </div>
          {#if entries.length}
            <div class="log">
              <RunLog bind:this={log} {entries} now={runs.now} />
            </div>
            <div class="aside">
              <RunSummary {entries} phases={data.phases} runners={runs.runners} runnersError={runs.runnersError} />
            </div>
          {/if}
        </div>
        {#if older}
          <p class="older" data-runs-older>{plural(older, "older run")} not shown.</p>
        {/if}
        </div>
      {/snippet}
    </Loadable>
  {/if}
</section>

<style>
  .runs {
    container: runs / inline-size;
    font-variant-numeric: tabular-nums;
  }

  .board {
    display: grid;
    grid-template-areas:
      "active aside"
      "log aside";
    grid-template-columns: minmax(0, 1fr) 272px;
    grid-template-rows: auto 1fr;
    gap: 30px 48px;
    align-items: start;
  }

  .board:not(:has(> .log)) {
    grid-template-areas: "active";
    grid-template-columns: minmax(0, 1fr);
  }

  .active {
    display: grid;
    grid-area: active;
    gap: 14px;
    min-width: 0;
  }

  .log {
    grid-area: log;
    min-width: 0;
  }

  .aside {
    grid-area: aside;
    min-width: 0;
  }

  .unlisted {
    display: grid;
    gap: 12px;
    padding: 16px 18px;
  }

  .quiet {
    padding: 16px;
    border: 1px dashed var(--input);
    border-radius: var(--radius);
    color: var(--text-muted);
  }

  .older {
    margin-top: 26px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  @container runs (max-width: 900px) {
    .board {
      grid-template-areas: "active" "aside" "log";
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: none;
    }
  }

  @container runs (max-width: 560px) {
    .board {
      grid-template-areas: "active" "log" "aside";
    }
  }
</style>
