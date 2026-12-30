<script lang="ts">
  import { Handle, type NodeProps, Position } from "@xyflow/svelte";
  import { nodeTone } from "./lib/screens/phase/buildStatus";
  import {
    formatModelName,
    sentenceCase,
    warningLabel,
  } from "./lib/screens/phase/nodeLabels";
  import type { GraphDetails } from "./taskGraph";

  type TaskNode = NodeProps & {
    data: {
      label: string;
      status: string;
      details: GraphDetails;
      inspected?: boolean;
      activate?: (id: string) => void;
    };
  };

  let { id, data }: TaskNode = $props();
  const tone = $derived(nodeTone(data.status));
</script>

<button
  type="button"
  class="graph-node"
  data-graph-node={id}
  data-work-card={data.details.subject}
  data-build-tone={tone}
  aria-pressed={!!data.inspected}
  onclick={data.activate ? () => data.activate?.(id) : undefined}
  data-status={data.status}
  aria-label={String(data.label ?? "")}
>
  <Handle
    id="in"
    type="target"
    position={Position.Left}
    class="task-handle"
    aria-hidden="true"
  />
  <Handle
    id="skip-in"
    type="target"
    position={Position.Top}
    class="task-handle"
    style="left: 72%;"
    aria-hidden="true"
  />
  {#if data.details.marks}
    <span class="bn-top">
      <span class="bn-status">{data.details.headline}</span>
      <span class="bn-open">Open</span>
    </span>
    <span class="bn-title">{data.label}</span>
    <span class="bn-marks" data-stabilize-marks>
      {#each data.details.marks as mark (mark.round)}
        <span
          class="bn-mark"
          data-build-tone={nodeTone(mark.outcome)}
          title="Round {mark.round}: {sentenceCase(mark.outcome)}"
        >{mark.round}</span>
      {/each}
    </span>
    <span class="bn-meta">
      {#if data.details.failing}<span>{data.details.failing}</span>{/if}
      {#if data.details.cost}<span>{data.details.cost}</span>{/if}
    </span>
  {:else}
    {@const warning = warningLabel(data.details.deviation)}
    {@const model = formatModelName(data.details.runner)}
    <span class="bn-top">
      <span class="bn-status">{sentenceCase(data.status)}</span>
      {#if warning}
        <span class="bn-warning" title={data.details.deviation}>{warning}</span>
      {/if}
    </span>
    <span class="bn-title" title={data.details.deviation ? `${data.label}: ${data.details.deviation}` : data.label}>{data.label}</span>
    <span class="bn-meta" title={data.details.runner}>
      {#if model}<span class="bn-model">{model}</span>{/if}
      {#if data.details.sizeTier}<span>{data.details.sizeTier}</span>{/if}
      {#if data.details.duration}<span>{data.details.duration}</span>{/if}
      {#if data.details.cost}<span>{data.details.cost}</span>{/if}
    </span>
  {/if}
  <Handle
    id="out"
    type="source"
    position={Position.Right}
    class="task-handle"
    aria-hidden="true"
  />
  <Handle
    id="skip-out"
    type="source"
    position={Position.Top}
    class="task-handle"
    style="left: 28%;"
    aria-hidden="true"
  />
</button>

<style>
  .graph-node :global(.task-handle) {
    width: 6px;
    height: 6px;
    min-width: 0;
    min-height: 0;
    border: none;
    background: transparent;
    opacity: 0;
    pointer-events: none;
  }

  .graph-node {
    position: relative;
    display: grid;
    overflow: hidden;
    color: var(--ink);
    cursor: pointer;
    grid-template-rows: auto 1fr auto;
    align-items: stretch;
    gap: 5px;
    width: 100%;
    height: 100%;
    padding: 10px 12px;
    border: 1px solid transparent;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--foreground) 7%, var(--card));
    font-family: var(--font-sans, ui-sans-serif, system-ui, sans-serif);
    font-variant-numeric: tabular-nums;
    text-align: start;
  }

  .graph-node[data-graph-node="stabilize"] {
    border: 1px dashed var(--line);
  }

  .graph-node:hover,
  .graph-node[aria-pressed="true"] {
    border-color: var(--build-info);
    box-shadow: none;
  }

  .graph-node[aria-pressed="true"] {
    background: color-mix(in oklab, var(--stage-now) 16%, var(--card));
  }

  .bn-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: var(--text-xs);
  }

  .bn-status {
    flex: none;
    color: var(--build-status, var(--muted-foreground));
    font-weight: 600;
    white-space: nowrap;
  }

  .bn-warning {
    min-width: 0;
    overflow: hidden;
    color: var(--build-warning);
    font-weight: 500;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .bn-title {
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    overflow-wrap: anywhere;
    font-size: var(--text-sm);
    font-weight: 600;
    line-height: 1.28;
  }

  .bn-meta {
    display: flex;
    gap: 12px;
    min-width: 0;
    overflow: hidden;
    color: var(--muted-foreground);
    font-size: var(--text-xs);
    white-space: nowrap;
  }

  .bn-model {
    color: var(--foreground);
    font-weight: 500;
  }

  .graph-node:focus-visible {
    outline: 2px solid var(--brand);
    outline-offset: -2px;
  }

  .bn-open {
    color: var(--muted-foreground);
    font-size: var(--text-xs);
  }

  .bn-marks {
    display: flex;
    flex-wrap: wrap;
    align-content: flex-start;
    gap: 3px;
  }

  .bn-mark {
    display: grid;
    place-items: center;
    min-width: 18px;
    height: 18px;
    border-radius: var(--corner-small);
    background: var(--build-status, var(--muted-foreground));
    color: var(--card);
    font-size: var(--text-xs);
    line-height: 1;
    font-weight: 700;
  }
</style>
