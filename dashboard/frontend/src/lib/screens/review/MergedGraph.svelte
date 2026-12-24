<script lang="ts">
  import type { MergedView } from "./reviewModel";

  let { view }: { view: MergedView } = $props();

  let width = $state(0);

  const MAIN_Y = 128;
  const BRANCH_Y = 50;
  const narrow = $derived(width < 560);
  const curve = $derived(narrow ? 22 : 46);
  const x = (fraction: number): number => Math.round(6 + fraction * (width - 12));
  const start = $derived(x(0.1));
  const end = $derived(x(0.83));
  const branch = $derived(
    `M${start} ${MAIN_Y}C${start + curve} ${MAIN_Y} ${start} ${BRANCH_Y} ${start + curve} ${BRANCH_Y}` +
      `H${end - curve}C${end} ${BRANCH_Y} ${end - curve} ${MAIN_Y} ${end} ${MAIN_Y}`,
  );
  const label = $derived(
    view.sha
      ? `The pull request branch joins main as commit ${view.sha}`
      : "The pull request branch joins main",
  );
</script>

<div class="graph" bind:clientWidth={width} data-merged-graph>
  {#if width > 0}
    <svg height="176" role="img" aria-label={label}>
      <path class="main" d="M{x(0)} {MAIN_Y}H{x(1)}" />
      <path class="branch" pathLength="1" d={branch} />
      <circle class="node-main" cx={start} cy={MAIN_Y} r="6" />
      {#each view.nodes as node, index (node.label)}
        {@const below = narrow && index === 1}
        <circle class="node" cx={x(node.at)} cy={BRANCH_Y} r="6" />
        <text x={x(node.at)} y={below ? BRANCH_Y + 24 : BRANCH_Y - 30} text-anchor="middle">{node.label}</text>
        <text class="note" x={x(node.at)} y={below ? BRANCH_Y + 39 : BRANCH_Y - 15} text-anchor="middle">{node.note}</text>
      {/each}
      <g class="hit">
        <circle class="join" cx={end} cy={MAIN_Y} r="17" />
        <path class="tick" d="m{end - 6} {MAIN_Y + 0.5} 4.3 4.3 8-8.8" />
      </g>
      {#if view.sha}
        <text x={end} y={MAIN_Y + 36} text-anchor="middle" data-merge-commit>{view.sha}</text>
      {/if}
      <text class="note" x={x(0)} y={MAIN_Y - 14}>main</text>
    </svg>
  {/if}
</div>
{#if view.stats.length}
  <div class="stats" data-merged-stats>
    {#each view.stats as stat (stat.label)}
      <div><b>{stat.value}</b><span>{stat.label}</span></div>
    {/each}
  </div>
{/if}

<style>
  .graph {
    margin: 12px 18px 0;
  }

  svg {
    display: block;
    width: 100%;
    overflow: visible;
  }

  text {
    fill: var(--ink);
    font-size: var(--text-xs);
    font-weight: 620;
  }

  text.note {
    fill: var(--text-muted);
    font-weight: 450;
  }

  .main {
    fill: none;
    stroke: var(--stage-idle);
    stroke-width: 4;
    stroke-linecap: round;
  }

  .branch {
    fill: none;
    stroke: var(--c);
    stroke-width: 4;
    stroke-linecap: round;
    stroke-dasharray: 1;
    animation: draw 1.1s ease-out both;
  }

  .node,
  .node-main {
    fill: var(--card);
    stroke-width: 3;
  }

  .node {
    stroke: var(--c);
  }

  .node-main {
    stroke: var(--text-muted);
  }

  .join {
    fill: var(--c);
  }

  .tick {
    fill: none;
    stroke: var(--card);
    stroke-width: 2.6;
    stroke-linecap: round;
    stroke-linejoin: round;
  }

  .hit {
    transform-box: fill-box;
    transform-origin: center;
    animation: pop 0.4s 0.95s cubic-bezier(0.2, 1.5, 0.5, 1) both;
  }

  .stats {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    padding: 14px 18px 18px;
  }

  .stats div {
    display: grid;
  }

  .stats b {
    font-size: var(--text-xl);
    font-weight: 680;
    line-height: 1.25;
    font-variant-numeric: tabular-nums;
  }

  .stats span {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  @keyframes draw {
    from {
      stroke-dashoffset: 1;
    }
    to {
      stroke-dashoffset: 0;
    }
  }

  @keyframes pop {
    from {
      transform: scale(0);
    }
    to {
      transform: scale(1);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .branch,
    .hit {
      animation: none;
    }
  }

  @media (max-width: 620px) {
    .stats {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
</style>
