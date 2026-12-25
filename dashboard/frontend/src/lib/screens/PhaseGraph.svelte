<svelte:options namespace="svg" />

<script lang="ts">
  import type { StopState } from "../../milestoneBranch";
  import { LARGE, phaseShape, SMALL, type Wave } from "../../phaseShape";

  let {
    waves,
    state,
    start,
    end,
    line,
    small = false,
    turned = false,
  }: {
    waves: Wave[];
    state: StopState;
    start: number;
    end: number;
    line: number;
    small?: boolean;
    turned?: boolean;
  } = $props();

  const shape = $derived(
    phaseShape(waves, state, small ? SMALL : LARGE, { start, end, line, turned }),
  );
</script>

<g class="graph" class:small>
  {#each shape.edges as edge, index (index)}
    <path
      class="edge"
      data-state={edge.state}
      d={edge.path}
      pathLength={edge.state === "done" ? 1 : undefined}
      style="--step: {edge.step}"
    />
    {#if edge.state === "now"}<path class="edge flow" d={edge.path} />{/if}
  {/each}
  {#each shape.nodes as node, index (index)}
    {#if node.state === "now" && !small}<circle class="halo" cx={node.x} cy={node.y} r="13" />{/if}
    <circle class="node" data-state={node.state} cx={node.x} cy={node.y} r={small ? 1.9 : node.state === "now" ? 7 : 5} />
  {/each}
</g>

<style>
  .graph {
    --stroke: 3.4px;
    fill: none;
    stroke-linecap: round;
  }

  .small {
    --stroke: 1.8px;
  }

  .edge {
    stroke: var(--stage-idle);
    stroke-width: var(--stroke);
  }

  .edge[data-state="done"] {
    stroke: var(--stage-done);
    stroke-dasharray: 1;
    animation: draw 0.6s ease-out calc(var(--step) * 0.08s) backwards;
  }

  .edge[data-state="now"] {
    stroke: color-mix(in oklab, var(--stage-now) 45%, var(--card));
  }

  .edge[data-state="planned"] {
    stroke-dasharray: 1 7;
  }

  .small .edge[data-state="planned"] {
    stroke-dasharray: 1 4;
  }

  .flow {
    stroke: var(--stage-now);
    stroke-dasharray: 8 12;
    animation: flow 1.2s linear infinite;
  }

  .node {
    fill: var(--card);
    stroke: var(--stage-idle);
    stroke-width: 2.8px;
  }

  .node[data-state="done"] {
    stroke: var(--stage-done);
  }

  .node[data-state="now"] {
    fill: var(--stage-now);
    stroke: none;
  }

  .small .node {
    fill: var(--stage-idle);
    stroke: none;
  }

  .small .node[data-state="done"] {
    fill: var(--stage-done);
  }

  .small .node[data-state="now"] {
    fill: var(--stage-now);
  }

  .halo {
    fill: var(--stage-now);
    opacity: 0.22;
    transform-box: fill-box;
    transform-origin: center;
    animation: breathe 2.4s ease-in-out infinite;
  }

  @keyframes draw {
    from {
      stroke-dashoffset: 1;
    }
  }

  @keyframes flow {
    to {
      stroke-dashoffset: -20;
    }
  }

  @keyframes breathe {
    50% {
      opacity: 0.12;
      transform: scale(1.3);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .edge[data-state="done"],
    .flow,
    .halo {
      animation: none;
    }
  }
</style>
