<script lang="ts">
  import { build } from "$lib/state/build.svelte";
  import type { PhaseBlueprint, TaskRow } from "../../../api-types";
  import BuildStatusBar from "./BuildStatusBar.svelte";
  import { buildModel, type CardTone } from "./buildModel";

  let { blueprint, tasks }: { blueprint: PhaseBlueprint; tasks: TaskRow[] } = $props();

  const model = $derived(buildModel(blueprint, tasks));
  const borders: Record<CardTone, string> = {
    done: "border-l-[var(--done)]",
    running: "border-l-[var(--running)]",
    waiting: "border-l-[var(--line)]",
    failed: "border-l-[var(--fail)]",
  };
</script>

<div class="min-w-0" data-tab-build>
  <h2 class="mb-2 text-sm font-semibold">Build and stabilize</h2>
  {#if build.data}
    <BuildStatusBar data={build.data} receivedAt={build.receivedAt} />
  {:else if build.loading}
    <p class="m-0 mb-2 text-xs text-muted-foreground" data-build-status-loading>Loading run status…</p>
  {/if}
  {#if build.error}
    <p class="error-note mb-2" data-build-error>{build.error}</p>
  {/if}
  {#if model.waves.length === 0 && model.repairs.length === 0}
    <p class="m-0 text-sm text-muted-foreground" data-build-empty>No waves yet.</p>
  {:else}
    <div class="flex gap-2.5 overflow-x-auto pb-1" data-build-columns>
      {#each model.waves as wave (wave.label)}
        <div class="flex min-w-[180px] flex-1 flex-col gap-1.5" data-wave={wave.label}>
          <b class="text-xs uppercase tracking-wider text-muted-foreground">{wave.label}</b>
          {#each wave.cards as card (card.subject)}
            <div class="rounded-md border border-l-4 px-2 py-1.5 text-sm {borders[card.tone]}" data-work-card={card.subject} data-tone={card.tone}>
              {card.title}
              <small class="block text-xs text-muted-foreground">{card.statusLabel}, {card.subject}</small>
            </div>
          {/each}
        </div>
      {/each}
      {#each model.repairs as repair (repair.label)}
        <div class="flex min-w-[180px] flex-1 flex-col gap-1.5" data-repair={repair.label}>
          <b class="text-xs uppercase tracking-wider text-muted-foreground">{repair.label}</b>
          <div class="rounded-md border border-l-4 px-2 py-1.5 text-sm {borders[repair.tone]}">
            {repair.outcome}
            {#if repair.revisions}
              <small class="block text-xs text-muted-foreground">{repair.revisions}</small>
            {/if}
          </div>
        </div>
      {/each}
    </div>
  {/if}
</div>
