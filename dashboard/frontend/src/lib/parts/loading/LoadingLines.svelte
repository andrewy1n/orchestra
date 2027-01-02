<script lang="ts">
  import Loadable from "./Loadable.svelte";

  let { label, lines = 3, card = false }: { label: string; lines?: number; card?: boolean } = $props();

  const LENGTHS = [
    "A line of text with the usual length of one sentence in a panel",
    "A shorter line of text in the same panel",
    "A line of text that is a little longer than the line above it",
    "One short last line",
  ];
  const pending = $state<string[] | null>(null);
  const sample = $derived(Array.from({ length: lines }, (_, index) => LENGTHS[index % LENGTHS.length] ?? ""));
</script>

<Loadable data={pending} {sample} {label}>
  {#snippet children(rows)}
    <div class={["loading-lines", card && "surface card"]}>
      {#each rows as row, index (index)}<p>{row}</p>{/each}
    </div>
  {/snippet}
</Loadable>

<style>
  .loading-lines {
    display: grid;
    gap: 6px;
    min-width: 0;
    font-size: var(--text-sm);
  }

  .card {
    padding: 18px 22px;
  }

  p {
    margin: 0;
    overflow: hidden;
    white-space: nowrap;
  }
</style>
