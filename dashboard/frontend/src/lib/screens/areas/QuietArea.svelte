<script lang="ts">
  import Label from "$lib/parts/Label.svelte";
  import type { AreaCard } from "../../../areaCards";
  import AreaIcon from "./AreaIcon.svelte";

  let { area }: { area: AreaCard } = $props();
</script>

<a class="quiet" href={area.href} data-area-choice={area.key} data-area-preview={area.key}>
  <AreaIcon name={area.icon} />
  <span class="min-w-0 flex-1">
    <h3 class="text-sm font-semibold">{area.title}</h3>
    {#if area.scope}<span class="block text-sm text-muted-foreground">{area.scope}</span>{/if}
  </span>
  {#if area.needs}<Label class="shrink-0" data-area-needs>{area.needs} {area.needs === 1 ? "needs" : "need"} you</Label>{/if}
</a>

<style>
  .quiet {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 10px;
    border-radius: var(--radius);
    color: inherit;
    text-decoration: none;
  }

  .quiet:hover {
    background: var(--card);
  }
</style>
