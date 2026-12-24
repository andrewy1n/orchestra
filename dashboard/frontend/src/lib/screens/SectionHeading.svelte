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
