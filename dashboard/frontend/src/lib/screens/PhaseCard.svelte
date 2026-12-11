<script lang="ts">
  import ArrowRight from "@lucide/svelte/icons/arrow-right";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import CirclePlay from "@lucide/svelte/icons/circle-play";
  import type { HubItem } from "../../api-types";
  import { firstSentence, relativeTime } from "../../hubText";
  import PhaseProgress from "./PhaseProgress.svelte";

  let { item, draftChecksInAttention = [] }: { item: HubItem; draftChecksInAttention?: string[] } = $props();
  const blocked = $derived(Boolean(item.progress?.blockers.items.length ||
    item.progress?.stages.some((stage) => stage.state === "blocked")));
</script>

<article class="phase-card" data-phase-card>
  <header class="pc-head" data-card-header>
    <a class="pc-title" href={item.href} title={item.title} data-title>
      <span>{firstSentence(item.title)}</span><ArrowRight size={15} aria-hidden="true" />
    </a>
    {#if blocked || item.running}
      <div class="pc-status-group">
        {#if blocked}
          <span class="pc-status pc-blocked"><CircleAlert size={14} aria-hidden="true" /> Blocked</span>
        {/if}
        {#if item.running}
          <span class="pc-status pc-running" data-running><CirclePlay size={14} aria-hidden="true" /> Running</span>
        {/if}
      </div>
    {/if}
    <div class="pc-meta">
      {#if item.progress}<span class="pc-weight" data-weight>{item.progress.weight}</span>{/if}
      <span data-reason>{item.running ? relativeTime(item.updated_at) : item.reason}</span>
    </div>
  </header>
  <PhaseProgress progress={item.progress} {draftChecksInAttention} />
</article>
