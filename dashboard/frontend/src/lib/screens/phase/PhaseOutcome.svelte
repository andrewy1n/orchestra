<script lang="ts">
  import { md } from "$lib/state/refs";
  import type { RefContext } from "../../../links";
  import type { OutcomeView } from "../../../phaseChrome";

  let { outcome, linkCtx }: { outcome: OutcomeView | null; linkCtx: RefContext | null } = $props();

  const lists = $derived(
    outcome
      ? [
          { key: "deviations", title: "Deviations", list: outcome.deviations },
          { key: "deferred", title: "Deferred", list: outcome.deferred },
        ]
      : [],
  );
</script>

<section class="min-w-0 rounded-[10px] border bg-card p-3.5" data-phase-outcome>
  <h2 class="mb-2 text-sm font-semibold">Outcome</h2>
  {#if outcome}
    <div class="grid gap-3.5 min-[600px]:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
      <div class="min-w-0" data-outcome-landed>
        <h3 class="mb-1.5 text-sm font-semibold">Landed</h3>
        <div class="md text-sm">{@html md(outcome.landed || "Nothing recorded.", linkCtx)}</div>
      </div>
      <div class="flex min-w-0 flex-col gap-2">
        {#each lists as item (item.key)}
          <details data-outcome-list={item.key}>
            <summary class="cursor-pointer font-semibold">
              {item.title}{item.list.count ? ` (${item.list.count})` : ""}
            </summary>
            <div class="md mt-1 text-sm">{@html md(item.list.body || "None recorded.", linkCtx)}</div>
          </details>
        {/each}
      </div>
    </div>
  {:else}
    <p class="m-0 text-sm text-muted-foreground" data-outcome-empty>No Outcome recorded for this phase.</p>
  {/if}
</section>
