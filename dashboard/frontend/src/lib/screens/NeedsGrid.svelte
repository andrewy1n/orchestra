<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { EffortView } from "../../types";
  import NeedTile from "./NeedTile.svelte";

  let { efforts, showEffort = false }: { efforts: EffortView[]; showEffort?: boolean } = $props();

  const items = $derived(
    efforts.flatMap((view) => {
      const titles = new Map(view.tasks.map((task) => [task.subject, task.title]));
      return view.needs_you.map((item) => ({ item, titles }));
    }),
  );
</script>

{#if items.length}
  <section class="needs-block" data-side-needs>
    <SectionHeading title="Needs you" count={items.length} />
    <div class="needs-grid">
      {#each items as { item, titles } (`${item.effort}/${item.id}`)}
        <NeedTile {item} {titles} {showEffort} />
      {/each}
    </div>
  </section>
{/if}

<style>
  .needs-block {
    display: grid;
    gap: 12px;
  }

  .needs-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 22rem), 1fr));
    gap: 14px;
  }
</style>
