<script lang="ts">
  import type { HubItem } from "../../api-types";
  import { firstSentence, relativeTime } from "../../hubText";
  import PhaseProgress from "./PhaseProgress.svelte";

  let { item }: { item: HubItem } = $props();
</script>

<article class="phase-card" data-phase-card>
  <header class="pc-head" data-card-header>
    <a class="pc-title" href={item.href} title={item.title} data-title>{firstSentence(item.title)}</a>
    {#if item.progress}<span class="pc-weight" data-weight>{item.progress.weight}</span>{/if}
    <span class="pc-time">
      {#if item.running}
        <span class="pc-running" data-running>Running</span>
        <span aria-hidden="true">·</span>
        <span data-reason>{relativeTime(item.updated_at)}</span>
      {:else}
        <span data-reason>{item.reason}</span>
      {/if}
    </span>
  </header>
  <PhaseProgress progress={item.progress} />
</article>
