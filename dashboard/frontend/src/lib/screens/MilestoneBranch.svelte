<script lang="ts">
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import { phaseHref } from "../../detail";
  import { type BranchStop, branchStops } from "../../milestoneBranch";
  import type { PhaseRow } from "../../types";
  import PhasePeek from "./peeks/PhasePeek.svelte";

  let { effort, phases, label }: { effort: string; phases: PhaseRow[]; label: string } = $props();

  const STOP_WIDTH = 116;
  const NARROW = 560;
  const NARROW_STOPS = 6;
  const STATE_WORDS = { done: "Done", now: "In progress", planned: "Planned" } as const;

  let width = $state(0);
  const narrow = $derived(width > 0 && width < NARROW);
  const limit = $derived(
    width === 0 ? phases.length : narrow ? NARROW_STOPS : Math.floor(width / STOP_WIDTH),
  );
  const stops = $derived(branchStops(phases, limit));
</script>

{#snippet body(stop: BranchStop, text: string, note: string)}
  <span class="stop-name">{text}</span>
  <span class="stop-node" aria-hidden="true"></span>
  <span class="stop-note">
    {#if note}{note}{:else}<span class="sr-only">{STATE_WORDS[stop.state]}</span>{/if}
  </span>
{/snippet}

<div class="branch" class:narrow bind:clientWidth={width} data-milestone-branch>
  <ol aria-label={label}>
    {#each stops as stop (stop.key)}
      <li data-stop={stop.key} data-state={stop.state}>
        {#if stop.kind === "phase"}
          <LinkPeek>
            {#snippet trigger(props)}
              <a {...props} class="stop" href={phaseHref(effort, stop.phase.subject)}>
                {@render body(stop, stop.phase.title || stop.phase.subject, stop.note)}
              </a>
            {/snippet}
            <PhasePeek {effort} phase={stop.phase.subject} />
          </LinkPeek>
        {:else}
          <span class="stop is-fold">
            {@render body(stop, stop.key === "earlier" ? `${stop.count} earlier` : `${stop.count} more`, stop.key === "later" ? "Planned" : "")}
          </span>
        {/if}
      </li>
    {/each}
  </ol>
</div>

<style>
  .branch {
    --line-y: 20px;
    --drop: 58px;
    padding: 4px 10px 22px;
  }

  ol {
    position: relative;
    display: grid;
    grid-template-rows: auto 44px 38px;
    grid-auto-columns: minmax(0, 1fr);
    grid-auto-flow: column;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  ol::after {
    content: "";
    position: absolute;
    grid-row: 2 / 4;
    top: calc(var(--line-y) + var(--drop));
    right: 10px;
    left: 10px;
    height: 4px;
    border-radius: var(--corner-small);
    background: var(--stage-idle);
  }

  li {
    --stroke: solid var(--stage-done);
    position: relative;
    display: grid;
    grid-row: 1 / 4;
    grid-template-rows: subgrid;
    min-width: 0;
  }

  li[data-state="planned"] {
    --stroke: dashed var(--stage-idle);
  }

  li:not(:first-child)::before {
    content: "";
    position: absolute;
    grid-row: 2 / 4;
    top: var(--line-y);
    right: 50%;
    width: 100%;
    border-top: 4px var(--stroke);
  }

  li:first-child::before {
    content: "";
    position: absolute;
    grid-row: 2 / 4;
    top: var(--line-y);
    right: 50%;
    left: 24%;
    height: var(--drop);
    border: 0 var(--stroke);
    border-width: 4px 0 0 4px;
    border-top-left-radius: var(--surface-radius);
  }

  li:last-child::after {
    content: "";
    position: absolute;
    grid-row: 2 / 4;
    top: var(--line-y);
    right: 24%;
    left: 50%;
    height: var(--drop);
    border: 0 dashed var(--stage-idle);
    border-width: 4px 4px 0 0;
    border-top-right-radius: var(--surface-radius);
  }

  li[data-state="done"]:last-child::after {
    border-color: var(--stage-done);
    border-style: solid;
  }

  .stop {
    position: relative;
    z-index: 1;
    display: grid;
    grid-row: 1 / 4;
    grid-template-rows: subgrid;
    justify-items: center;
    padding: 0 6px;
    border-radius: var(--corner);
    color: var(--ink);
    font-size: var(--text-xs);
    line-height: 1.35;
    text-align: center;
    text-decoration: none;
  }

  .stop:focus-visible {
    outline: 2px solid var(--ring);
  }

  .stop-name {
    display: -webkit-box;
    align-self: end;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 5;
    line-clamp: 5;
    color: var(--text-muted);
    font-weight: 500;
    overflow-wrap: anywhere;
  }

  .stop:hover .stop-name,
  [data-state="now"] .stop-name {
    color: var(--ink);
  }

  [data-state="now"] .stop-name {
    font-weight: 650;
  }

  .stop-node {
    align-self: center;
    width: 16px;
    height: 16px;
    border: 3px solid var(--stage-done);
    border-radius: 50%;
    background: var(--card);
    transition: scale 0.15s;
  }

  a.stop:is(:hover, :focus-visible) .stop-node {
    scale: 1.25;
  }

  [data-state="planned"] .stop-node {
    border-color: var(--stage-idle);
  }

  [data-state="now"] .stop-node {
    width: 26px;
    height: 26px;
    border: 7px solid var(--stage-now);
    box-shadow: 0 0 0 6px color-mix(in oklab, var(--stage-now) 22%, transparent);
  }

  .is-fold .stop-node {
    width: 24px;
    border-radius: var(--pill);
  }

  .stop-note {
    color: var(--text-muted);
  }

  [data-state="now"] .stop-note {
    color: var(--stage-now-text);
    font-weight: 600;
  }

  .narrow {
    padding: 8px 16px 16px;
  }

  .narrow ol {
    grid-template-rows: none;
    grid-auto-flow: row;
  }

  .narrow ol::after,
  .narrow li:last-child::after {
    content: none;
  }

  .narrow li {
    display: block;
    grid-row: auto;
  }

  .narrow li:first-child::before {
    content: none;
  }

  .narrow li:not(:first-child)::before {
    top: -50%;
    right: auto;
    left: 14px;
    width: 0;
    height: 100%;
    border-top: 0;
    border-left: 4px var(--stroke);
  }

  .narrow .stop {
    grid-template-rows: auto;
    grid-template-columns: 32px minmax(0, 1fr) auto;
    align-items: center;
    gap: 10px;
    min-height: 44px;
    padding: 6px 0;
    text-align: left;
  }

  .narrow .stop-node {
    grid-row: 1;
    grid-column: 1;
  }

  .narrow .stop-name {
    align-self: center;
    justify-self: start;
    font-size: var(--text-sm);
  }

  @media (prefers-reduced-motion: reduce) {
    .stop-node {
      transition: none;
    }
  }
</style>
