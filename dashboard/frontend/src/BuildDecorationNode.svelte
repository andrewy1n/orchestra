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
