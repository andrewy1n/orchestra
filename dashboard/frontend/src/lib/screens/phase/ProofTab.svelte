<script lang="ts">
  import type { PhaseBlueprint, Progress } from "../../../api-types";
  import { NO_CHECKS, proofModel } from "./proofModel";

  let { blueprint, progress }: { blueprint: PhaseBlueprint; progress: Progress | null } = $props();

  const model = $derived(proofModel(blueprint, progress));
  const prTones = {
    ok: "text-[var(--done)] bg-[var(--ok-bg)]",
    warn: "text-[var(--warn)] bg-[var(--warn-bg)]",
    bad: "text-[var(--fail)] bg-[var(--fail-bg)]",
    merged: "text-[var(--merged)] bg-[var(--merged-bg)]",
    dim: "text-muted-foreground",
  };
</script>

<div class="min-w-0" data-tab-proof>
  <h2 class="mb-2 text-sm font-semibold" data-proof-heading>{model.heading}</h2>
  {#if model.empty}
    <p class="m-0 text-sm text-muted-foreground" data-proof-empty>{NO_CHECKS}</p>
  {:else}
    <div class="grid grid-cols-[repeat(auto-fill,minmax(190px,1fr))] gap-1 text-xs" data-proof-checks>
      {#each model.checks as check (check.name)}
        <span class="flex min-w-0 justify-between gap-1.5 rounded-[5px] border px-1.5 py-0.5" data-check={check.name}>
          <span class="min-w-0 break-words">{check.name}</span>
          <b class={check.passed ? "text-[var(--done)]" : "text-[var(--fail)]"}>{check.label}</b>
        </span>
      {/each}
    </div>
  {/if}
  <h3 class="mb-1.5 mt-3.5 text-sm font-semibold">Pull request</h3>
  <p class="m-0 text-sm" data-proof-pr>
    {#if model.pr.url}
      <a class="rounded-full border px-2.5 text-xs font-semibold {prTones[model.pr.tone]}" href={model.pr.url}>{model.pr.label}</a>
    {:else}
      <span class="text-muted-foreground">{model.pr.label}</span>
    {/if}
  </p>
</div>
