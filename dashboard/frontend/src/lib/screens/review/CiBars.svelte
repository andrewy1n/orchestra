<script lang="ts">
  import type { CiView } from "./reviewModel";

  let { view }: { view: CiView } = $props();

  let hovered = $state(-1);
  let chosen = $state(-1);

  const shown = $derived(hovered >= 0 ? hovered : chosen);
  const current = $derived(shown >= 0 ? (view.bars[shown] ?? null) : null);
</script>

<div class="ci" data-review-ci>
  <div class="head">
    <b>CI</b>
    <span class="count" data-ci-count>{view.count}</span>
  </div>
  <fieldset class="bars">
    <legend class="sr-only">Checks, shortest first</legend>
    {#each view.bars as bar, index (bar.name)}
      <button
        type="button"
        class="bar"
        data-check-bar={bar.name}
        data-bar-state={bar.state}
        aria-label={bar.text}
        aria-pressed={chosen === index}
        onclick={() => (chosen = chosen === index ? -1 : index)}
        onmouseenter={() => (hovered = index)}
        onmouseleave={() => (hovered = -1)}
        onfocus={() => (hovered = index)}
        onblur={() => (hovered = -1)}
      >
        <i style:height="{bar.height}%"></i>
      </button>
    {/each}
  </fieldset>
  <p class="caption" data-ci-caption aria-live="polite">
    {#if current}
      {current.text}
      {#if current.url && chosen >= 0 && view.bars[chosen] === current}
        <a href={current.url} target="_blank" rel="noreferrer">Open the run</a>
      {/if}
    {:else}
      {view.caption}
    {/if}
  </p>
</div>

<style>
  .ci {
    display: grid;
    gap: 14px;
    align-content: space-between;
    min-width: 0;
  }

  .head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
  }

  .head b {
    font-size: var(--text-sm);
    font-weight: 650;
  }

  .count {
    font-size: var(--text-sm);
    font-weight: 650;
    font-variant-numeric: tabular-nums;
  }

  .bars {
    display: flex;
    min-width: 0;
    margin: 0;
    padding: 0;
    border: 0;
    align-items: flex-end;
    gap: 4px;
    height: 84px;
  }

  .bar {
    display: flex;
    flex: 1;
    align-items: flex-end;
    min-width: 3px;
    height: 100%;
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
  }

  .bar:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  i {
    display: block;
    width: 100%;
    border-radius: var(--corner-small);
    background: var(--stage-done);
    transition:
      height 0.35s,
      background 0.2s;
  }

  .bar:hover i,
  .bar:focus-visible i,
  .bar[aria-pressed="true"] i {
    background: var(--ink);
  }

  .bar[data-bar-state="run"] i {
    background: repeating-linear-gradient(
      135deg,
      var(--stage-done) 0 4px,
      transparent 4px 8px
    );
  }

  .bar[data-bar-state="wait"] i {
    background: var(--stage-idle);
  }

  .bar[data-bar-state="fail"] i {
    background: var(--fail);
  }

  .caption {
    margin: 0;
    min-height: 1.5em;
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .caption a {
    margin-inline-start: 8px;
    color: var(--ink);
  }

  @media (prefers-reduced-motion: reduce) {
    i {
      transition: none;
    }
  }
</style>
