<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import FilterChips from "$lib/parts/FilterChips.svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { shippedSample } from "$lib/parts/loading/samples";
  import { shipped } from "$lib/state/shipped.svelte";
  import type { ShippedResponse } from "../../../api-types";
  import { recordVisit } from "./lastVisit";
  import ShippedDay from "./ShippedDay.svelte";
  import { changeFilters, filterChanges, seenDay, shippedDays } from "./shippedModel";

  const FIRST_DAYS = 7;
  const lastVisit = recordVisit();
  let chosen = $state("all");
  let all = $state(false);

  const changes = $derived(shipped.data?.changes ?? []);
  const options = $derived(changeFilters(changes));
  const filter = $derived(options.some(({ value }) => value === chosen) ? chosen : "all");
  const answered = $derived(shipped.data && shipped.data.state !== "loading" ? shipped.data : null);

  function trunk(data: ShippedResponse, shown: string) {
    const days = shippedDays(filterChanges(data.changes, shown));
    return { days, seen: seenDay(days, lastVisit) };
  }
</script>

<section class="page shipped" data-shipped>
  <header>
    <h1>Shipped</h1>
    {#if changes.length}
      <FilterChips label="Filter the changes" {options} bind:value={() => filter, (value) => (chosen = value)} />
    {/if}
  </header>
  {#if shipped.error}
    <p class="error-note" role="alert">Shipped unavailable. {shipped.error}</p>
  {:else}
    <Loadable data={answered} sample={shippedSample} label="shipped">
      {#snippet children(data)}
        {#if data.state === "unavailable"}
          <p class="error-note" role="alert">GitHub did not answer, so the merged pull requests are unknown.</p>
        {:else if data.state === "off"}
          <p class="empty-note" data-shipped-empty>This project does not land its work through GitHub pull requests.</p>
        {:else if !data.changes.length}
          <p class="empty-note" data-shipped-empty>No pull request is merged yet.</p>
        {:else}
          {@const { days, seen } = trunk(data, filter)}
          <div>
            <div class="trunk">
              {#each all ? days : days.slice(0, FIRST_DAYS) as day (day.key)}
                {#if day.key === seen}<p class="seen" data-shipped-seen>You looked here last</p>{/if}
                <ShippedDay {day} />
              {/each}
            </div>
            {#if days.length > FIRST_DAYS}
              <Button variant="outline" size="sm" class="pointer-coarse:min-h-11" data-shipped-more onclick={() => (all = !all)}>
                {all ? "Show fewer days" : `Show ${days.length - FIRST_DAYS} more ${days.length - FIRST_DAYS === 1 ? "day" : "days"}`}
              </Button>
            {/if}
          </div>
        {/if}
      {/snippet}
    </Loadable>
  {/if}
</section>

<style>
  .shipped {
    container: shipped / inline-size;
    font-variant-numeric: tabular-nums;
  }

  header {
    display: flex;
    flex-wrap: wrap;
    align-items: end;
    justify-content: space-between;
    gap: 12px 24px;
    margin-bottom: 26px;
  }

  .trunk {
    position: relative;
    padding-left: 32px;
  }

  .trunk::before {
    position: absolute;
    top: 10px;
    bottom: 0;
    left: 6px;
    width: 2px;
    background: var(--stage-idle);
    content: "";
  }

  .seen {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 26px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .seen::before,
  .seen::after {
    flex: 1;
    height: 1px;
    background: var(--input);
    content: "";
  }
</style>
