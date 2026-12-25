<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { RunPhase } from "../../../api-types";
  import { plural, type RunEntry, runFacts, runnerRows, stopCauses } from "./runsModel";

  let { entries, phases }: { entries: RunEntry[]; phases: RunPhase[] } = $props();

  const causes = $derived(stopCauses(entries));
  const runners = $derived(runnerRows(entries));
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
  {#if runners.length}
    <section data-run-runners>
      <div class="heading"><SectionHeading title="Runners" /></div>
      <dl>
        {#each runners as runner (runner.name)}
          <div>
            <dt>{runner.name}</dt><dd>{plural(runner.jobs, "job")}</dd>
            <dd class="wide">{runner.detail}</dd>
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
