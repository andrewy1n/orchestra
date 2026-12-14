<script lang="ts">
  import { build } from "$lib/state/build.svelte";
  import type { PhaseBlueprint, TaskRow } from "../../../api-types";
  import TaskGraphBoard from "../../../TaskGraphBoard.svelte";
  import BuildStatusBar from "./BuildStatusBar.svelte";
  import { buildModel } from "./buildModel";
  import { nodeTone } from "./buildStatus";

  let { blueprint, tasks }: { blueprint: PhaseBlueprint; tasks: TaskRow[] } = $props();

  let selectedId: string | null = $state(null);
  const model = $derived(buildModel(blueprint, tasks, build.data));
  const selected = $derived(model.lanes.flatMap((lane) => lane.nodes).find((node) => node.id === selectedId));
  const facts = $derived([
    { label: "Runner", value: selected?.details?.runner },
    { label: "Duration", value: selected?.details?.duration },
    { label: "Size / tier", value: selected?.details?.sizeTier },
    { label: "Cost", value: selected?.details?.cost },
    ...(selected?.details?.facts ?? []),
  ].filter((fact) => fact.value));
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
    <div class="build-graph-split" class:drawer-open={!!selected} data-build-graph-split>
      <TaskGraphBoard graph={model} build selectedId={selected ? selected.id : null} onselect={(id) => selectedId = id} />
      {#if selected}
        <aside class="build-graph-drawer" aria-label="Node inspector" data-build-drawer>
          <header>
            <div class="min-w-0">
              <h2>{selected.label}</h2>
              <div class="build-node-meta">{selected.details?.subject}</div>
              <span class="build-status-text" data-build-tone={nodeTone(selected.status)}>{selected.status.replaceAll("_", " ")}</span>
            </div>
            <button type="button" onclick={() => selectedId = null}>Close</button>
          </header>
          {#if selected.details?.deviation}
            <p class="build-node-deviation">{selected.details.deviation}</p>
          {/if}
          {#if facts.length}
            <dl>
              {#each facts as fact (fact.label)}
                <div><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
              {/each}
            </dl>
          {:else}
            <p class="build-node-meta">No execution details recorded.</p>
          {/if}
        </aside>
      {/if}
    </div>
  {/if}
</div>
