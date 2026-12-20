<script lang="ts">
  import type { BlockersView } from "../../../phaseChrome";
  import { summarizeBlockers } from "./blockerSummary";

  let { blockers }: { blockers: BlockersView } = $props();

  const summary = $derived(summarizeBlockers(blockers.items));
</script>

<div
  class="min-w-0 rounded-[10px] border border-[color-mix(in_srgb,var(--fail)_35%,var(--border))] bg-[var(--fail-bg)] p-3.5 text-sm"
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
    {#if summary.checks.length}
      <details
        class="mt-2.5 border-t border-[color-mix(in_srgb,var(--border)_70%,transparent)] pt-2"
        data-blocker-checks
      >
        <summary class="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">
          Show {summary.checks.length} checks
        </summary>
        <ul class="m-0 mt-1.5 flex list-none flex-col gap-1 p-0 text-xs">
          {#each summary.checks as check, index (`${index}:${check.name}`)}
            <li class="flex flex-wrap items-baseline justify-between gap-2 rounded bg-card/75 px-2 py-1">
              <span class="font-mono text-foreground">{check.name}</span>
              {#if check.detail}
                <span class="text-muted-foreground">{check.detail}</span>
              {/if}
            </li>
          {/each}
        </ul>
      </details>
    {/if}
    {#if summary.overflow.length}
      <details
        class="mt-2 border-t border-[color-mix(in_srgb,var(--border)_70%,transparent)] pt-2"
        data-blocker-overflow
      >
        <summary class="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">
          Show {summary.overflow.length} more
        </summary>
        <ul class="m-0 mt-1.5 list-disc pl-[18px] text-xs text-foreground [overflow-wrap:anywhere]">
          {#each summary.overflow as item, index (index)}
            <li class="my-1">{item}</li>
          {/each}
        </ul>
      </details>
    {/if}
  {:else}
    <p class="m-0 text-muted-foreground">No blockers recorded.</p>
  {/if}
</div>
