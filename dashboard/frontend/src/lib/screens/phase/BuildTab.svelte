<script lang="ts">
  import { build } from "$lib/state/build.svelte";
  import { bindInspector, inspector } from "$lib/state/inspector.svelte";
  import type { PhaseBlueprint, TaskRow } from "../../../api-types";
  import TaskGraphBoard from "../../../TaskGraphBoard.svelte";
  import BuildStatusBar from "./BuildStatusBar.svelte";
  import { buildModel } from "./buildModel";
  import { inspectNode } from "./inspectorModel";
  import NodeInspector from "./NodeInspector.svelte";
  import ObservabilityDock from "./ObservabilityDock.svelte";

  let { blueprint, tasks }: { blueprint: PhaseBlueprint; tasks: TaskRow[] } = $props();

  bindInspector();

  const model = $derived(buildModel(blueprint, tasks, build.data));
  const nodes = $derived(model.lanes.flatMap((lane) => lane.nodes));
  const selected = $derived(
    nodes.find((node) => node.id === inspector.selectedId),
  );

  $effect(() => {
    inspector.view = selected ? inspectNode(selected) : null;
  });

  function close() {
    const id = inspector.selectedId;
    inspector.close();
    queueMicrotask(() => {
      for (const node of document.querySelectorAll<HTMLElement>("[data-graph-node]"))
        if (node.dataset.graphNode === id) node.focus();
    });
  }

  function onKeydown(event: KeyboardEvent) {
    if (event.key === "Escape" && !inspector.expanded) {
      event.stopPropagation();
      close();
    }
  }
</script>

<div class="min-w-0" data-tab-build>
  {#if build.data}
    <BuildStatusBar data={build.data} receivedAt={build.receivedAt} />
  {:else if build.loading}
    <p class="m-0 mb-2 text-xs text-muted-foreground" data-build-status-loading>Loading run status…</p>
  {/if}
  {#if build.error}
    <p class="error-note mb-2" data-build-error>{build.error}</p>
  {/if}
  {#if !model.show}
    <p class="m-0 text-sm text-muted-foreground" data-build-empty>No waves yet.</p>
  {:else}
    <div class="build-graph-split" class:drawer-open={inspector.open} data-build-graph-split>
      <TaskGraphBoard graph={model} build selectedId={inspector.open ? inspector.selectedId : null} onselect={(id) => inspector.select(id)} />
      {#if inspector.open}
        <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
        <aside class="build-graph-drawer" aria-label="Node inspector" data-build-drawer onkeydown={onKeydown}>
          <NodeInspector placement="drawer" onclose={close} />
        </aside>
      {/if}
    </div>
  {/if}
  <ObservabilityDock data={build.data} {nodes} {selected} />
</div>
