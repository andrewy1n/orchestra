<script lang="ts">
  import Label from "$lib/parts/Label.svelte";
  import type { AreaCard } from "../../../areaCards";
  import AreaIcon from "./AreaIcon.svelte";

  let { area }: { area: AreaCard } = $props();

  const MAX_NODES = 8;
  const count = $derived(area.planned.length);
  const nodes = $derived(Array.from({ length: Math.min(count, MAX_NODES) }, (_, index) => index));
  const next = $derived(area.planned[0]?.phase);
</script>

<a class="surface planned" href={area.href} data-area-choice={area.key} data-area-preview={area.key}>
  <span class="head">
    <AreaIcon name={area.icon} />
    <h2 class="min-w-0 flex-1 text-base font-semibold">{area.title}</h2>
    {#if area.needs}<Label data-area-needs>{area.needs} {area.needs === 1 ? "needs" : "need"} you</Label>{/if}
  </span>
  <span class="muted">Next</span>
  <span class="next">{next?.title || next?.subject}</span>
  <span class="line" aria-hidden="true">
    {#each nodes as node (node)}<span></span>{/each}
  </span>
  <span class="muted">{count} planned {count === 1 ? "phase" : "phases"}</span>
</a>

<style>
  .planned {
    display: grid;
    align-content: start;
    gap: 3px;
    padding: 18px 20px;
    color: inherit;
    text-decoration: none;
  }

  .planned:hover {
    background: color-mix(in oklab, var(--foreground) 4%, var(--card));
  }

  .head {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }

  .muted {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .next {
    font-size: var(--text-sm);
    font-weight: 600;
  }

  .line {
    position: relative;
    display: flex;
    gap: 36px;
    width: max-content;
    max-width: 100%;
    margin: 14px 0 6px;
  }

  .line::before {
    content: "";
    position: absolute;
    top: 6px;
    right: 6px;
    left: 6px;
    border-top: 3px dashed var(--stage-idle);
  }

  .line span {
    position: relative;
    width: 15px;
    height: 15px;
    border: 3px solid var(--stage-idle);
    border-radius: 50%;
    background: var(--card);
  }

  @media (max-width: 37.5rem) {
    .line {
      gap: 18px;
    }
  }
</style>
