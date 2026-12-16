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
      signal: string;
      details?: GraphDetails;
      inspected?: boolean;
      activate?: (id: string) => void;
    };
  };

  let { id, data }: TaskNode = $props();
  const tone = $derived(nodeTone(data.status));
</script>

<button
  type="button"
  class="graph-node signal-{data.signal}"
  class:build-flow-node={data.details !== undefined}
  data-graph-node={id}
  data-work-card={data.details?.subject}
  data-build-tone={data.details ? tone : undefined}
  aria-pressed={data.details ? !!data.inspected : undefined}
  onclick={data.activate ? () => data.activate?.(id) : undefined}
  data-status={data.status}
  data-signal={data.signal}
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
  {#if data.details}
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
  {:else}
    <span class="graph-signal" aria-hidden="true"></span>
    <span class="graph-node-body">
      <span class="graph-node-title">{data.label}</span>
      <span class="graph-node-meta">{data.status}</span>
    </span>
  {/if}
  <Handle
    id="up"
    type="target"
    position={Position.Top}
    class="task-handle"
    aria-hidden="true"
  />
  <Handle
    id="out"
    type="source"
    position={Position.Right}
    class="task-handle"
    aria-hidden="true"
  />
  <Handle
    id="down"
    type="source"
    position={Position.Bottom}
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
