<script lang="ts">
  import type { NeedsYouItem } from "../../api-types";
  import NeedsRows from "./NeedsRows.svelte";

  let { items }: { items: NeedsYouItem[] } = $props();
  let expanded = $state(false);
</script>

<section class="work-attention" class:expanded data-panel="needs-you">
  <header class="work-attention-head">
    <h2 class="hub-section">Needs you</h2>
    {#if items.length > 1}
      <button
        class="work-attention-toggle"
        type="button"
        aria-expanded={expanded}
        aria-controls="work-attention-list"
        onclick={() => (expanded = !expanded)}
      >{expanded ? "Show fewer" : `Show ${items.length - 1} more`}</button>
    {/if}
  </header>
  <div class="hub-panel-body" id="work-attention-list">
    <NeedsRows {items} showEffort />
  </div>
</section>
