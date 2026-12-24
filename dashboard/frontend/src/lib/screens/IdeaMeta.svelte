<script lang="ts">
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Label from "$lib/parts/Label.svelte";

  let {
    kind = "",
    labels = [],
    area = "",
    effort = "",
  }: { kind?: string; labels?: string[]; area?: string; effort?: string } = $props();
</script>

{#if kind || labels.length || area || effort}
  <span class="idea-meta" data-idea-meta>
    {#if kind}<span data-idea-kind><KindBadge {kind} /></span>{/if}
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
