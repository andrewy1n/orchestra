<script lang="ts">
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import { phaseHref } from "../../detail";
  import {
    type BranchPhase,
    type BranchStop,
    branchStops,
  } from "../../milestoneBranch";
  import {
    columnLimit,
    columnWidths,
    LARGE,
    phaseWaves,
    type ShapeTask,
    shapeHeight,
    type Wave,
  } from "../../phaseShape";
  import PhaseGraph from "./PhaseGraph.svelte";
  import PhaseStrip from "./PhaseStrip.svelte";
  import PhasePeek from "./peeks/PhasePeek.svelte";

  let {
    effort,
    phases,
    tasks,
    label,
    foldDone = false,
    showMilestone = false,
    compact = false,
    phaseNote,
  }: {
    effort: string;
    phases: BranchPhase[];
    tasks: ShapeTask[];
    label: string;
    /** Name only the open phases when there are any. */
    foldDone?: boolean;
    /** Name the milestone of each planned phase. */
    showMilestone?: boolean;
    /** Draw shorter narrow rows for a side column card. */
    compact?: boolean;
    /** Use this note for a phase stop when it returns text. */
    phaseNote?: (phase: BranchPhase) => string | undefined;
  } = $props();

  const NARROW = 560;
  const NARROW_STOPS = 6;
  const MIN_FOLD = 130;
  const STATE_WORDS = { done: "Done", now: "In progress", planned: "Planned" } as const;

  interface Column {
    stop: BranchStop;
    waves: Wave[];
    size: number;
  }

  let width = $state(0);
  const narrow = $derived(width > 0 && width < NARROW);
  const limit = $derived(
    width === 0 ? phases.length : narrow ? NARROW_STOPS : columnLimit(width),
  );
  const stops = $derived(branchStops(phases, limit, foldDone));
  const columns = $derived.by((): Column[] => {
    const rows = stops.map((stop) => ({
      stop,
      waves: stop.kind === "phase" ? phaseWaves(stop.phase, tasks) : [],
      size: 0,
    }));
    if (narrow) {
      return rows.map((row) => ({
        ...row,
        size: compact
          ? 42
          : row.stop.kind === "fold"
            ? 48
            : 56 + 20 * Math.min(row.waves.length, 8),
      }));
    }
    const fold = rows.find((row) => row.stop.key === "earlier");
    const named = rows.filter((row) => row !== fold);
    const sizes = columnWidths(
      named.map((row) => Math.max(1, row.waves.length)),
      (width || 900) - (fold ? MIN_FOLD : 0),
    );
    const used = sizes.reduce((sum, size) => sum + size, 0);
    for (const [index, row] of named.entries()) row.size = sizes[index] ?? 0;
    if (fold) fold.size = (width || 900) - used;
    return rows;
  });
  const height = $derived(
    Math.max(
      44,
      ...columns
        .filter((column) => column.waves.length > 0)
        .map((column) => shapeHeight(column.waves, LARGE) + 15),
    ),
  );
  const depth = $derived(
    Math.max(
      50,
      ...columns
        .filter((column) => column.waves.length > 0)
        .map((column) => shapeHeight(column.waves, LARGE) + 24),
    ),
  );
  const finished = $derived(stops.every((stop) => stop.state === "done"));

  function noteText(stop: BranchStop & { kind: "phase" }): string {
    const custom = phaseNote?.(stop.phase);
    if (custom) return custom;
    const milestone = showMilestone && stop.state === "planned" ? stop.phase.milestone_title : "";
    return milestone || stop.note || STATE_WORDS[stop.state];
  }

  function foldText(stop: BranchStop & { kind: "fold" }): string {
    const noun = stop.phases.length === 1 ? "phase" : "phases";
    return stop.key === "earlier"
      ? `${stop.phases.length} ${noun} done`
      : `${stop.phases.length} more ${noun}`;
  }
</script>

{#snippet drawing(column: Column)}
  {#if narrow}
    <svg width={depth} height={column.size} aria-hidden="true">
      <path class="line" d="M7 0V{column.size + 1}" />
      {#if column.stop.kind === "phase"}
        <PhaseGraph waves={column.waves} state={column.stop.state} start={4} end={column.size - 4} line={7} turned />
      {/if}
    </svg>
  {:else if column.stop.key === "earlier" && column.stop.kind === "fold"}
    <span class="past" style="height: {height + 3}px">
      <PhaseStrip phases={column.stop.phases} {tasks} width={Math.floor(column.size)} fill />
    </span>
  {:else}
    <svg width={column.size} height={height + 3} aria-hidden="true">
      <path class="line" d="M0 {height}H{column.size + 1}" />
      {#if column.stop.kind === "phase"}
        <PhaseGraph waves={column.waves} state={column.stop.state} start={5} end={column.size - 5} line={height} />
      {/if}
    </svg>
  {/if}
{/snippet}

<div
  class="branches"
  class:narrow
  class:compact
  class:finished
  style="--height: {height}px"
  bind:clientWidth={width}
  data-phase-branches
>
  <ol aria-label={label}>
    {#each columns as column (column.stop.key)}
      {@const stop = column.stop}
      <li
        data-stop={stop.key}
        data-state={stop.state}
        style={narrow ? `min-height: ${column.size}px` : `width: ${column.size}px`}
      >
        {#if stop.kind === "phase"}
          <LinkPeek>
            {#snippet trigger(props)}
              <a {...props} class="stop" href={phaseHref(effort, stop.phase.subject)}>
                {@render drawing(column)}
                <span class="words">
                  <span class="stop-name">{stop.phase.title || stop.phase.subject}</span>
                  <span class="stop-note">{noteText(stop)}</span>
                </span>
              </a>
            {/snippet}
            <PhasePeek {effort} phase={stop.phase.subject} />
          </LinkPeek>
        {:else}
          <span class="stop">
            {@render drawing(column)}
            <span class="words">
              <span class="stop-name">{foldText(stop)}</span>
              {#if stop.key === "later"}<span class="stop-note">Planned</span>{/if}
            </span>
          </span>
        {/if}
      </li>
    {/each}
  </ol>
</div>

<style>
  .branches {
    min-width: 0;
  }

  ol {
    display: flex;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .branches:not(.narrow) ol::after {
    content: "";
    flex: 1;
    height: calc(var(--height) + 1.7px);
    border-bottom: 3.4px solid var(--stage-idle);
  }

  .finished:not(.narrow) ol::after {
    border-color: var(--stage-done);
  }

  li {
    flex: none;
    min-width: 0;
  }

  svg {
    display: block;
    overflow: visible;
  }

  .line {
    fill: none;
    stroke: var(--stage-idle);
    stroke-width: 3.4px;
  }

  [data-state="done"] .line {
    stroke: var(--stage-done);
  }

  .past {
    display: flex;
    align-items: end;
  }

  .stop {
    display: block;
    border-radius: var(--corner);
    color: var(--ink);
    font-size: var(--text-sm);
    line-height: 1.35;
    text-decoration: none;
  }

  .stop:focus-visible {
    outline: 2px solid var(--ring);
  }

  .words {
    display: grid;
    gap: 2px;
    padding: 12px 14px 4px 5px;
  }

  .stop-name {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 5;
    line-clamp: 5;
    font-weight: 600;
    overflow-wrap: anywhere;
  }

  [data-state="done"] .stop-name {
    color: var(--text-muted);
    font-weight: 500;
  }

  a.stop:hover .stop-name {
    color: var(--ink);
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .stop-note {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  [data-state="now"] .stop-note {
    color: var(--stage-now-text);
    font-weight: 600;
  }

  .narrow ol {
    display: block;
  }

  .narrow li,
  .narrow .stop {
    display: flex;
    align-items: center;
  }

  .narrow .stop {
    flex: 1;
    gap: 6px;
    min-width: 0;
  }

  .narrow svg {
    flex: none;
  }

  .narrow .words {
    min-width: 0;
    padding: 0;
  }

  .narrow .stop-name {
    -webkit-line-clamp: 3;
    line-clamp: 3;
  }

  .compact .stop {
    min-height: 42px;
  }

  @media (pointer: coarse) {
    .compact .stop {
      min-height: 44px;
    }
  }
</style>
