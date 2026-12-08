<script lang="ts">
  import type { BlockersView } from "../../../phaseChrome";

  let { blockers }: { blockers: BlockersView } = $props();
</script>

<div
  class="min-w-0 rounded-[10px] border border-[color-mix(in_srgb,var(--fail)_40%,var(--border))] bg-[var(--fail-bg)] p-3.5 text-[var(--fail)]"
  data-phase-blockers
>
  <h2 class="mb-2 text-sm font-semibold">{blockers.title}</h2>
  {#if blockers.items.length}
    <ul class="m-0 list-disc pl-[18px] [overflow-wrap:anywhere]">
      {#each blockers.items as item, index (index)}
        <li class="my-1">{item}</li>
      {/each}
    </ul>
  {:else}
    <p class="m-0">No blockers recorded.</p>
  {/if}
</div>
