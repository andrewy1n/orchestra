<script lang="ts">
  let {
    kind = "",
    labels = [],
    area = "",
    effort = "",
  }: { kind?: string; labels?: string[]; area?: string; effort?: string } = $props();
</script>

{#if kind || labels.length || area || effort}
  <span class="idea-meta" data-idea-meta>
    {#if kind}<span class="kind-badge" data-idea-kind>{kind}</span>{/if}
    {#each labels as label (label)}
      <span class="label-chip" data-idea-label>{label}</span>
    {/each}
    {#if area}<span class="idea-where" data-idea-area>{area}</span>{/if}
    {#if effort}<span class="idea-where" data-idea-effort>{effort}</span>{/if}
  </span>
{/if}
