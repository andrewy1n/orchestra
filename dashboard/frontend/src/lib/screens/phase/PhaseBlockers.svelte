<script lang="ts">
  import Peek from "$lib/parts/Peek.svelte";
  import type { BlockersView } from "../../../phaseChrome";
  import { summarizeBlockers } from "./blockerSummary";

  let { blockers }: { blockers: BlockersView } = $props();

  const summary = $derived(summarizeBlockers(blockers.items));
</script>

<div
  class="min-w-0 rounded-[var(--surface-radius)] bg-[var(--fail-bg)] px-5 py-4 text-sm"
  data-phase-blockers
>
  <div class="mb-2 flex items-center justify-between gap-2">
    <h2 class="m-0 text-sm font-semibold text-[var(--fail)]">{blockers.title}</h2>
    {#if summary.totalCount > 1}
      <span class="rounded-full bg-[color-mix(in_srgb,var(--fail)_14%,transparent)] px-2 py-0.5 text-xs font-semibold text-[var(--fail)]">
        {summary.totalCount} items
      </span>
    {/if}
  </div>
  {#if summary.headline.length}
    <ul class="m-0 list-disc pl-[18px] text-foreground [overflow-wrap:anywhere]">
      {#each summary.headline as item, index (index)}
        <li class="my-1">{item}</li>
      {/each}
    </ul>
    {#if summary.checks.length || summary.overflow.length}
      <div class="mt-2 flex flex-wrap gap-4">
        {#if summary.checks.length}
          <Peek>
            {#snippet trigger(props)}
              <button {...props} type="button" class="peek-hint" data-blocker-checks>Show {summary.checks.length} checks</button>
            {/snippet}
            <ul class="peek-needs" data-blocker-check-list>
              {#each summary.checks as check, index (`${index}:${check.name}`)}
                <li>{check.name} {#if check.detail}<span class="peek-label">{check.detail}</span>{/if}</li>
              {/each}
            </ul>
          </Peek>
        {/if}
        {#if summary.overflow.length}
          <Peek>
            {#snippet trigger(props)}
              <button {...props} type="button" class="peek-hint" data-blocker-overflow>Show {summary.overflow.length} more</button>
            {/snippet}
            <ul class="peek-list">
              {#each summary.overflow as item, index (index)}<li>{item}</li>{/each}
            </ul>
          </Peek>
        {/if}
      </div>
    {/if}
  {:else}
    <p class="m-0 text-muted-foreground">No blockers recorded.</p>
  {/if}
</div>
