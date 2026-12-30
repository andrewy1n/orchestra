<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { untrack } from "svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { build } from "$lib/state/build.svelte";
  import { bindInspector, inspector } from "$lib/state/inspector.svelte";
  import type { PhaseBlueprint, TaskRow } from "../../../api-types";
  import TaskGraphBoard from "../../../TaskGraphBoard.svelte";
  import BuildStatusBar from "./BuildStatusBar.svelte";
  import { buildModel } from "./buildModel";
  import { inspectNode } from "./inspectorModel";
  import NodeInspector from "./NodeInspector.svelte";
  import ObservabilityDock from "./ObservabilityDock.svelte";
  import RunTimeline from "./RunTimeline.svelte";
  import StabilizeView from "./StabilizeView.svelte";
  import { buildStabilize, STABILIZE_ID } from "./stabilizeModel";

  let {
    blueprint,
    tasks,
    done = false,
  }: { blueprint: PhaseBlueprint; tasks: TaskRow[]; done?: boolean } = $props();

  bindInspector();

  const model = $derived(buildModel(blueprint, tasks, build.data));
  const stabilize = $derived(buildStabilize(blueprint, build.data));
  const nodes = $derived(model.lanes.flatMap((lane) => lane.nodes));
  const selected = $derived(
    nodes.find((node) => node.id === inspector.selectedId),
  );
  const inspected = $derived(
    selected ??
      (inspector.selectedId ? stabilize.nodes.get(inspector.selectedId) : undefined),
  );

  type BuildView = "waves" | "activity";

  let view: BuildView = $state("waves");
  let stabilizeOpen = $state(false);

  $effect(() => {
    inspector.phaseName;
    untrack(() => {
      view = "waves";
      stabilizeOpen = false;
    });
  });

  $effect(() => {
    inspector.view = inspected ? inspectNode(inspected, blueprint.requirements) : null;
  });

  function show(next: BuildView | "stabilize") {
    if (next === "stabilize") {
      inspector.close();
      view = "waves";
      stabilizeOpen = !stabilizeOpen;
      return;
    }
    stabilizeOpen = false;
    if (next === view) return;
    view = next;
  }

  function activate(id: string) {
    if (id === STABILIZE_ID) {
      inspector.close();
      stabilizeOpen = true;
    } else {
      stabilizeOpen = false;
      inspector.select(id);
    }
  }

  function closeStabilize() {
    stabilizeOpen = false;
    queueMicrotask(() => {
      for (const node of document.querySelectorAll<HTMLElement>(
        "[data-graph-node], [data-build-view]",
      )) {
        if (node.dataset.graphNode === STABILIZE_ID) {
          node.focus();
          return;
        }
      }
    });
  }

  function close() {
    const id = inspector.selectedId;
    const opener = inspector.opener;
    inspector.close();
    queueMicrotask(() => {
      if (opener?.isConnected) {
        opener.focus();
        return;
      }
      if (!id) return;
      for (const node of document.querySelectorAll<HTMLElement>(
        "[data-inspector-target], [data-graph-node]",
      )) {
        if (node.dataset.inspectorTarget === id || node.dataset.graphNode === id) {
          node.focus();
          return;
        }
      }
    });
  }

  function onKeydown(event: KeyboardEvent) {
    if (event.key === "Escape" && !inspector.expanded) {
      event.stopPropagation();
      if (inspector.open) close();
      else if (stabilizeOpen) closeStabilize();
    }
  }

  const drawerOpen = $derived(inspector.open || stabilizeOpen);
</script>

{#snippet activity()}
  <ObservabilityDock data={build.data} loading={build.loading} error={build.error} {nodes} {selected} />
{/snippet}

<div class="phase-sections" data-tab-build>
  <section>
    <div class="run-head">
      <SectionHeading title="Tasks" />
      {#if model.show}
        <fieldset class="build-view-control" aria-label="Build view">
          <button type="button" aria-pressed={view === "waves" && !stabilizeOpen} data-build-view="waves" onclick={() => show("waves")}>Waves</button>
          <button type="button" aria-pressed={stabilizeOpen} data-build-view="stabilize" onclick={() => show("stabilize")}>Stabilize{#if stabilize.rounds.length}<span class="build-view-count" data-stabilize-count>{stabilize.rounds.length}</span>{/if}</button>
          <button type="button" aria-pressed={view === "activity"} data-build-view="activity" onclick={() => show("activity")}>Activity</button>
        </fieldset>
      {/if}
      {#if build.data}
        <BuildStatusBar data={build.data} receivedAt={build.receivedAt} {done} />
      {:else if build.loading}
        <p class="m-0 text-xs text-muted-foreground" data-build-status-loading>Loading run status…</p>
      {/if}
    </div>
    {#if build.error}
      <p class="error-note" data-build-error>{build.error}</p>
    {/if}
    {#if !model.show}
      <p class="m-0 text-sm text-muted-foreground" data-build-empty>No waves yet.</p>
      {@render activity()}
    {:else if view === "activity"}
      {@render activity()}
    {:else}
      <div class="build-graph-split surface" data-build-graph-split>
        <TaskGraphBoard graph={model} selectedId={inspector.open ? inspector.selectedId : stabilizeOpen ? STABILIZE_ID : null} onselect={activate} />
        {#if drawerOpen}
          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <aside class="build-graph-drawer" class:is-stabilize={stabilizeOpen && !inspector.open} aria-label="Node inspector" data-build-drawer onkeydown={onKeydown}>
            <div class="build-graph-drawer-panel">
              {#if inspector.open}
                <NodeInspector placement="drawer" back={stabilizeOpen} onclose={close} />
              {:else}
                <div class="stabilize-drawer">
                  <header class="stabilize-drawer-head">
                    <div class="min-w-0">
                      <h2 tabindex="-1">Stabilize</h2>
                      <div class="build-node-meta">
                        {stabilize.rounds.length ? `${stabilize.rounds.length} ${stabilize.rounds.length === 1 ? "round" : "rounds"}` : "Phase verification"}
                      </div>
                    </div>
                    <button
                      type="button"
                      class="stabilize-drawer-close"
                      aria-label="Close"
                      title="Close"
                      onclick={closeStabilize}
                    >
                      <X size={15} strokeWidth={1.9} aria-hidden="true" />
                    </button>
                  </header>
                  <StabilizeView model={stabilize} onselect={(id) => inspector.select(id)} />
                </div>
              {/if}
            </div>
          </aside>
        {/if}
      </div>
    {/if}
  </section>
  {#if build.data}<RunTimeline data={build.data} />{/if}
</div>

<style>
  .build-graph-split {
    position: relative;
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    overflow: clip;
  }

  .build-graph-drawer {
    --drawer-bg: color-mix(in oklab, var(--foreground) 4%, var(--card));
    position: fixed;
    inset: 12px 12px 12px auto;
    z-index: 35;
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    width: min(460px, calc(100vw - 24px));
    overflow: clip;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--drawer-bg);
    box-shadow: var(--lift-panel);
    overflow-wrap: anywhere;
  }

  .build-graph-drawer.is-stabilize {
    width: min(540px, calc(100vw - 24px));
  }

  .build-graph-drawer-panel {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow-y: auto;
    padding: 0 20px 20px;
  }

  .build-graph-drawer-panel > :global(.node-inspector > header),
  .stabilize-drawer-head {
    position: sticky;
    top: 0;
    z-index: 1;
    padding-block: 16px 8px;
    background: var(--drawer-bg);
  }

  .stabilize-drawer {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
  }

  .stabilize-drawer-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }

  .stabilize-drawer-head h2 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 660;
    line-height: 1.3;
  }

  .stabilize-drawer-close {
    display: inline-grid;
    place-items: center;
    flex-shrink: 0;
    width: 30px;
    height: 30px;
    padding: 0;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    background: transparent;
    color: var(--muted-foreground);
    cursor: pointer;
  }

  .stabilize-drawer-close:hover {
    background: color-mix(in oklab, var(--foreground) 8%, var(--card));
    color: var(--foreground);
  }
</style>
