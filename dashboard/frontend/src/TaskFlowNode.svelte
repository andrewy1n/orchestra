<script lang="ts">
  import { Handle, type NodeProps, Position } from "@xyflow/svelte";
  import { nodeTone } from "./lib/screens/phase/buildStatus";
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
    <span class="build-node-pair">
      <span class="build-node-title" title={data.label}>{data.label}</span>
      <span class="build-status-text" title={data.status}>{data.status.replaceAll("_", " ")}</span>
    </span>
    {#if data.details.runner || data.details.duration}
      <span class="build-node-pair build-node-meta">
        <span title={data.details.runner}>{data.details.runner}</span><span>{data.details.duration}</span>
      </span>
    {/if}
    {#if data.details.sizeTier || data.details.cost}
      <span class="build-node-pair build-node-meta">
        <span>{data.details.sizeTier}</span><span>{data.details.cost}</span>
      </span>
    {/if}
    {#if data.details.deviation}
      <span class="build-node-deviation" title={data.details.deviation}>{data.details.deviation}</span>
    {/if}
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
