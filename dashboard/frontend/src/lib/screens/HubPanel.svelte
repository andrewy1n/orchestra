<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { HubItem, NeedsYouItem } from "../../api-types";
  import NeedTile from "./NeedTile.svelte";

  let { items, phases }: { items: NeedsYouItem[]; phases: HubItem[] } = $props();
  let expanded = $state(false);

  function titlesFor(item: NeedsYouItem): Map<string, string> {
    const phase = phases.find((row) => row.effort === item.effort && row.subject === item.phase);
    return new Map(phase?.preview.tasks.map((task) => [task.subject, task.title]));
  }
</script>

<section class="work-attention" class:expanded data-panel="needs-you">
  <header class="work-attention-head">
    <SectionHeading title="Needs you" count={items.length} />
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
  <div class="work-attention-list" id="work-attention-list">
    {#each items as item (`${item.effort}/${item.id}`)}
      <NeedTile {item} titles={titlesFor(item)} />
    {/each}
  </div>
</section>
