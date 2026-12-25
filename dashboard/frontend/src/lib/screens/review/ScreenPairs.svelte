<script lang="ts">
  import { onDestroy } from "svelte";
  import { openScreen } from "$lib/state/openScreen.svelte";
  import type { ReviewMedia } from "../../../api-types";
  import { mediaUrl, screensView, WIDTHS, type WidthId } from "./reviewModel";

  let { media, effort, phase }: { media: ReviewMedia; effort: string; phase: string } = $props();

  let width = $state<WidthId>("1280");
  let showUnchanged = $state(false);

  const view = $derived(screensView(media, width, showUnchanged));
  const url = (file: string): string => mediaUrl(effort, phase, media.revision, file);
  const phone = $derived(width === "390");

  function onKey(event: KeyboardEvent): void {
    if (event.key === "Escape") openScreen.name = "";
  }

  function toggle(name: string): void {
    openScreen.name = openScreen.name === name ? "" : name;
  }

  onDestroy(() => {
    openScreen.name = "";
  });
</script>

<svelte:window onkeydown={onKey} />

<section class="screens" data-review-screens>
  <div class="bar">
    <h2>Screens</h2>
    <fieldset class="seg">
      <legend class="sr-only">Width</legend>
      {#each WIDTHS as option (option.id)}
        <button
          type="button"
          data-width={option.id}
          aria-pressed={width === option.id}
          onclick={() => (width = option.id)}
        >{option.label}</button>
      {/each}
    </fieldset>
  </div>
  <div class="grid" class:phone data-screens-grid>
    {#each view.rows as row (row.name)}
      <article class="row" class:full={openScreen.name === row.name} data-screen={row.name} data-screen-state={row.state}>
        <h3>{row.label}</h3>
        <div class="pair">
          <div>
            <span class="l">Before</span>
            {#if row.before}
              <button
                type="button"
                class="shot"
                aria-expanded={openScreen.name === row.name}
                onclick={() => toggle(row.name)}
              >
                <img src={url(row.before)} alt="{row.label}, before" loading="lazy" decoding="async" />
              </button>
            {:else}
              <div class="shot void" data-screen-new>This screen is new</div>
            {/if}
          </div>
          <div>
            <span class="l">After</span>
            <button
              type="button"
              class="shot"
              aria-expanded={openScreen.name === row.name}
              onclick={() => toggle(row.name)}
            >
              <img src={url(row.after)} alt="{row.label}, after" loading="lazy" decoding="async" />
            </button>
          </div>
        </div>
      </article>
    {/each}
    {#if view.unchanged > 0}
      <button type="button" class="more" data-show-unchanged onclick={() => (showUnchanged = !showUnchanged)}>
        {showUnchanged ? "Hide" : "Show"} {view.unchanged} unchanged
      </button>
    {/if}
  </div>
</section>

<style>
  .screens {
    display: grid;
    gap: 12px;
  }

  .bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px 12px;
  }

  h2 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 680;
  }

  h3 {
    margin: 0;
    padding: 0 2px;
    font-size: var(--text-base);
    font-weight: 660;
  }

  .seg {
    display: inline-flex;
    max-width: 100%;
    min-width: 0;
    margin: 0;
    border: 0;
    padding: 3px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
  }

  .seg button {
    min-height: 32px;
    padding: 0 14px;
    border: 0;
    border-radius: var(--pill);
    background: none;
    color: var(--text-muted);
    font: inherit;
    font-size: var(--text-sm);
    font-weight: 570;
    white-space: nowrap;
    cursor: pointer;
  }

  .seg button[aria-pressed="true"] {
    background: var(--selected);
    color: var(--ink);
  }

  .seg button:focus-visible,
  .shot:focus-visible,
  .more:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  .grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 36px;
  }

  .grid.phone {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 36px 32px;
  }

  .row {
    display: grid;
    gap: 10px;
    align-content: start;
    min-width: 0;
  }

  .pair {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
    align-items: start;
  }

  .phone .pair {
    gap: 10px;
  }

  .pair > div {
    display: grid;
    gap: 6px;
    min-width: 0;
  }

  .l {
    padding: 0 2px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .shot {
    display: block;
    width: 100%;
    aspect-ratio: 1280 / 860;
    padding: 0;
    overflow: hidden;
    border: 0;
    border-radius: var(--radius);
    background: var(--muted);
    box-shadow:
      0 0 0 1px var(--border),
      var(--lift);
    cursor: zoom-in;
  }

  .phone .shot {
    aspect-ratio: 390 / 760;
  }

  .full .shot {
    aspect-ratio: auto;
    cursor: zoom-out;
  }

  .shot img {
    display: block;
    width: 100%;
  }

  .void {
    display: grid;
    place-items: center;
    padding: 12px;
    border: 1px dashed var(--border);
    background: none;
    box-shadow: none;
    color: var(--text-muted);
    font-size: var(--text-sm);
    text-align: center;
    cursor: default;
  }

  .full .void {
    aspect-ratio: 1280 / 860;
  }

  .more {
    grid-column: 1 / -1;
    justify-self: center;
    min-height: 36px;
    padding: 0 13px;
    border: 0;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
    color: inherit;
    font: inherit;
    font-size: var(--text-sm);
    font-weight: 580;
    cursor: pointer;
  }

  @media (max-width: 620px) {
    .grid:not(.phone) .pair,
    .grid.phone {
      grid-template-columns: minmax(0, 1fr);
    }
  }

  @media (min-width: 1050px) {
    .grid.phone {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
  }
</style>
