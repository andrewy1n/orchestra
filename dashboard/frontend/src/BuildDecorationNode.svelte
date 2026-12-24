<script lang="ts">
  import type { NodeProps } from "@xyflow/svelte";

  type DecorationNode = NodeProps & {
    data: { label: string; kind: string; wave?: string; frame?: string };
  };

  let { data }: DecorationNode = $props();
</script>

<div
  class="build-graph-decoration"
  data-kind={data.kind}
  data-wave={data.wave}
  data-build-frame={data.frame}
>{data.label}</div>

<style>
  .build-graph-decoration {
    box-sizing: border-box;
    width: 100%;
    height: 100%;
    pointer-events: none;
    font-size: var(--text-xs);
    line-height: 1.2;
    color: var(--muted-foreground);
  }

  .build-graph-decoration[data-kind="heading"] {
    font-weight: 650;
  }

  .build-graph-decoration[data-kind="batch"],
  .build-graph-decoration[data-kind="repair"] {
    padding: 3px 7px;
    border: 1px dashed var(--line);
    border-radius: var(--corner-small);
    background: color-mix(in srgb, var(--secondary) 45%, transparent);
    font-family: var(--mono);
  }
</style>
