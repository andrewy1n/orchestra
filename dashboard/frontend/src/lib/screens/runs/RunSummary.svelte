<script lang="ts">
  import ModelName from "$lib/parts/ModelName.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { RunnerStatus, RunPhase } from "../../../api-types";
  import { modelRows, plural, type RunEntry, runFacts, stopCauses } from "./runsModel";

  let {
    entries,
    phases,
    runners,
    runnersError,
  }: { entries: RunEntry[]; phases: RunPhase[]; runners: RunnerStatus[]; runnersError: string } = $props();

  const causes = $derived(stopCauses(entries));
  const models = $derived(modelRows(entries, runners));
</script>

<div class="summary">
  <section data-run-facts>
    <div class="heading"><SectionHeading title="Last 7 days" /></div>
    <dl>
      {#each runFacts(entries, phases) as { name, value } (name)}
        <div><dt class="muted">{name}</dt><dd>{value}</dd></div>
      {/each}
    </dl>
  </section>
  {#if causes.length}
    <section data-run-causes>
      <div class="heading"><SectionHeading title="Why runs stopped" /></div>
      <dl>
        {#each causes as cause (cause.label)}
          <div>
            <dt>{cause.label}</dt><dd>{cause.count}</dd>
            <dd class="wide"><i style:width="{cause.percent}%" aria-hidden="true"></i>{cause.wait}</dd>
          </div>
        {/each}
      </dl>
    </section>
  {/if}
  {#if models.length || runnersError}
    <section data-run-models>
      <div class="heading"><SectionHeading title="Models" /></div>
      {#if runnersError}<p class="error-note" role="alert">Model limits unavailable. {runnersError}</p>{/if}
      <dl>
        {#each models as row (row.model)}
          <div>
            <dt><ModelName model={row.model} /></dt><dd>{plural(row.jobs, "job")}</dd>
            {#if row.detail}<dd class="wide">{row.detail}</dd>{/if}
            {#if row.limit}<dd class="wide" data-model-limit>{row.limit}</dd>{/if}
          </div>
        {/each}
      </dl>
    </section>
  {/if}
</div>

<style>
  .summary {
    display: grid;
    gap: 26px;
  }

  .heading {
    padding-bottom: 9px;
    border-bottom: 1px solid var(--line);
  }

  dl {
    font-size: var(--text-sm);
  }

  dl div {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0 12px;
    padding: 6px 0;
  }

  dd {
    text-align: right;
  }

  .muted {
    color: var(--text-muted);
  }

  .wide {
    grid-column: 1 / -1;
    color: var(--text-muted);
    font-size: var(--text-xs);
    text-align: left;
  }

  .wide i {
    display: block;
    min-width: 2px;
    height: 4px;
    margin: 5px 0 3px;
    border-radius: 0 var(--corner-small) var(--corner-small) 0;
    background: var(--text-muted);
  }

  @container runs (min-width: 561px) and (max-width: 900px) {
    .summary {
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 26px 28px;
    }
  }
</style>
