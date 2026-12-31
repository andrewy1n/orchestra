<script lang="ts">
  import Label from "$lib/parts/Label.svelte";

  let {
    labels = [],
    area = "",
    effort = "",
  }: { labels?: string[]; area?: string; effort?: string } = $props();
</script>

{#if labels.length || area || effort}
  <span class="idea-meta" data-idea-meta>
    {#each labels as label}
      <Label data-idea-label>{label}</Label>
    {/each}
    {#if area}<span class="idea-where" data-idea-area>{area}</span>{/if}
    {#if effort}<span class="idea-where" data-idea-effort>{effort}</span>{/if}
  </span>
{/if}

<style>
  .idea-meta {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px 6px;
    align-items: center;
    justify-self: start;
  }
</style>
