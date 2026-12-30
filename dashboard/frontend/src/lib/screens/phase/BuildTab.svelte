<script lang="ts">
  import { untrack } from "svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { build } from "$lib/state/build.svelte";
  import { bindInspector, inspector } from "$lib/state/inspector.svelte";
  import type { PhaseBlueprint, TaskRow } from "../../../api-types";
  import TaskGraphBoard from "../../../TaskGraphBoard.svelte";
  import PhaseEnvironment from "../environment/PhaseEnvironment.svelte";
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

  type BuildView = "waves" | "stabilize" | "activity";

  let view: BuildView = $state("waves");
  let drawer: HTMLElement | null = $state(null);
  let visibleHeight: number | null = $state(null);

  $effect(() => {
    const aside = drawer;
    const main = document.getElementById("main-content");
    if (!aside || !main) return;
    const measure = () => {
      const box = aside.getBoundingClientRect();
      const view = main.getBoundingClientRect();
      const top = Math.max(box.top, view.top, 0);
      const bottom = Math.min(box.bottom, view.bottom, window.innerHeight);
      visibleHeight = box.height ? Math.max(0, Math.min(box.height, bottom - top)) : null;
    };
    measure();
    document.addEventListener("scroll", measure, { capture: true, passive: true });
    window.addEventListener("resize", measure);
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(main);
    observer?.observe(aside);
    return () => {
      document.removeEventListener("scroll", measure, { capture: true });
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  });

  $effect(() => {
    inspector.phaseName;
    untrack(() => {
      view = "waves";
    });
  });

  $effect(() => {
    inspector.view = inspected ? inspectNode(inspected, blueprint.requirements) : null;
  });

  function show(next: BuildView) {
    if (next === view) return;
    if (next === "stabilize" || view === "stabilize") inspector.close();
    view = next;
  }

  function activate(id: string) {
    if (id === STABILIZE_ID) show("stabilize");
    else inspector.select(id);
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
      close();
    }
  }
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
          <button type="button" aria-pressed={view === "waves"} data-build-view="waves" onclick={() => show("waves")}>Waves</button>
          <button type="button" aria-pressed={view === "stabilize"} data-build-view="stabilize" onclick={() => show("stabilize")}>Stabilize{#if stabilize.rounds.length}<span class="build-view-count" data-stabilize-count>{stabilize.rounds.length}</span>{/if}</button>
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
        {#if view === "waves"}
          <TaskGraphBoard graph={model} selectedId={inspector.open ? inspector.selectedId : null} onselect={activate} />
        {:else}
          <div class="stabilize-pane"><StabilizeView model={stabilize} onselect={(id) => inspector.select(id)} /></div>
        {/if}
        {#if inspector.open}
          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <aside class="build-graph-drawer" aria-label="Node inspector" data-build-drawer onkeydown={onKeydown} bind:this={drawer}>
            <div class="build-graph-drawer-panel" style:max-height={visibleHeight === null ? null : `${visibleHeight}px`}>
              <NodeInspector placement="drawer" onclose={close} />
            </div>
          </aside>
        {/if}
      </div>
    {/if}
  </section>
  {#if build.data}<RunTimeline data={build.data} />{/if}
  <PhaseEnvironment />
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
    position: absolute;
    inset: 10px 10px 10px auto;
    z-index: 5;
    width: min(380px, calc(100% - 20px));
    overflow: clip;
    border-radius: var(--radius);
    background: var(--drawer-bg);
    box-shadow: var(--lift-panel);
    overflow-wrap: anywhere;
  }

  .build-graph-drawer-panel {
    position: sticky;
    top: 0;
    max-height: 100%;
    overflow-y: auto;
    padding: 0 18px 18px;
  }

  .build-graph-drawer-panel > :global(.node-inspector > header) {
    position: sticky;
    top: 0;
    z-index: 1;
    padding-block: 16px 4px;
    background: var(--drawer-bg);
  }
</style>
