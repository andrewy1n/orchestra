<script lang="ts">
  import { stopState } from "../../milestoneBranch";
  import { phaseWaves, type ShapeTask } from "../../phaseShape";
  import type { PhaseRow } from "../../types";
  import PhaseGraph from "./PhaseGraph.svelte";

  let {
    phases,
    tasks,
    width,
    fill = false,
  }: {
    phases: PhaseRow[];
    tasks: ShapeTask[];
    /** The oldest phases are left out when they do not fit in this width. */
    width: number;
    /** Always use the full width, with the phases at the end. */
    fill?: boolean;
  } = $props();

  const LINE = 34;
  const id = $props.id();

  const placed = $derived.by(() => {
    let end = width - 2;
    const rows = [];
    for (const phase of phases.toReversed()) {
      const waves = phaseWaves(phase, tasks);
      const start = end - 15 - waves.length * 7;
      if (start < 0) break;
      rows.unshift({ key: phase.subject, state: stopState(phase), waves, start, end });
      end = start;
    }
    return rows;
  });
  const left = $derived(fill ? 0 : (placed[0]?.start ?? 0) - 2);
  const cut = $derived(placed.length < phases.length);
</script>

<svg
  class="strip"
  width={Math.max(0, width - left)}
  height={LINE + 3}
  viewBox="{left} 0 {Math.max(0, width - left)} {LINE + 3}"
  aria-hidden="true"
  data-phase-strip
>
  {#if cut}
    <defs>
      <linearGradient id="{id}-fade">
        <stop offset="0" stop-color="black" />
        <stop offset="0.6" stop-color="white" />
      </linearGradient>
      <mask id="{id}-mask" maskUnits="userSpaceOnUse" x={left} y="0" width={width - left} height={LINE + 3}>
        <rect x={left} y="0" width={width - left} height={LINE + 3} fill="url(#{id}-fade)" />
      </mask>
    </defs>
  {/if}
  <g mask={cut ? `url(#${id}-mask)` : undefined}>
    <path class="line" class:thick={fill} d="M{left} {LINE}H{width}" />
    {#each placed as phase (phase.key)}
      <PhaseGraph waves={phase.waves} state={phase.state} start={phase.start + 1} end={phase.end - 1} line={LINE} small />
    {/each}
  </g>
</svg>

<style>
  .strip {
    display: block;
    flex: none;
    max-width: 100%;
  }

  .line {
    fill: none;
    stroke: var(--stage-done);
    stroke-width: 1.8px;
  }

  .thick {
    stroke-width: 3.4px;
  }
</style>
