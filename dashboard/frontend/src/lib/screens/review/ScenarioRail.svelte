<script lang="ts">
  import { nextScenario } from "./reviewModel";

  interface RailItem {
    id: string;
    title: string;
    detail?: string;
  }

  let {
    items,
    index,
    onselect,
    marker,
  }: {
    items: RailItem[];
    index: number;
    onselect: (position: number) => void;
    marker: "demo" | "tour";
  } = $props();

  let buttons: HTMLButtonElement[] = $state([]);

  function navigate(event: KeyboardEvent): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const next = nextScenario(index, items.length, event.key);
    if (next === index) return;
    event.preventDefault();
    onselect(next);
    if (event.target instanceof HTMLButtonElement && buttons.includes(event.target)) buttons[next]?.focus();
  }
</script>

<fieldset
  class="rail"
  data-demo-rail={marker === "demo" ? "" : undefined}
  data-tour-rail={marker === "tour" ? "" : undefined}
>
  <legend class="sr-only">Scenarios</legend>
  {#each items as item, position (item.id)}
    <button
      type="button"
      bind:this={buttons[position]}
      aria-pressed={index === position}
      onkeydown={navigate}
      onclick={() => onselect(position)}
    >
      <strong>{item.title}</strong>
      {#if item.detail}<span class="delta">{item.detail}</span>{/if}
    </button>
  {/each}
</fieldset>

<style>
  .rail {
    display: grid;
    align-content: start;
    gap: 2px;
    min-width: 0;
    margin: 0;
    padding: 8px;
    border: 0;
    border-right: 1px solid var(--border);
    background: var(--surface-band);
  }

  .rail button {
    display: grid;
    gap: 2px;
    min-width: 0;
    min-height: 40px;
    padding: 8px 10px;
    border: 0;
    border-radius: var(--corner);
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .rail button:hover {
    background: color-mix(in oklab, var(--foreground) 4%, transparent);
  }

  .rail button[aria-pressed="true"] {
    background: var(--selected);
    box-shadow: inset 2px 0 var(--ring);
  }

  .rail button:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  .rail strong {
    font-size: var(--text-sm);
    font-weight: 620;
    overflow-wrap: anywhere;
  }

  .delta {
    font-size: var(--text-xs);
    line-height: 1.35;
    color: var(--text-muted);
    overflow-wrap: anywhere;
  }

  @media (max-width: 720px) {
    .rail {
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr));
      gap: 4px;
      border-right: 0;
      border-bottom: 1px solid var(--border);
    }
  }

  @media (pointer: coarse) {
    .rail button {
      min-height: 44px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .rail button {
      transition: none;
    }
  }
</style>
