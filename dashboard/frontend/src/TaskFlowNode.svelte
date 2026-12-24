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
