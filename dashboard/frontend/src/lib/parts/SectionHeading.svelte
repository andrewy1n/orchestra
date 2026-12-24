<script lang="ts">
  import type { Snippet } from "svelte";

  let { title = "", count, children }: {
    title?: string;
    count?: number;
    children?: Snippet;
  } = $props();
</script>

<h2 class="section-heading">
  {#if children}{@render children()}{:else}{title}{/if}
  {#if count !== undefined}<span class="section-count">{count}</span>{/if}
</h2>

<style>
  .section-heading {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-size: var(--text-sm);
    font-weight: 670;
  }

  .section-count {
    color: var(--text-muted);
    font-weight: 500;
    font-variant-numeric: tabular-nums;
  }
</style>
