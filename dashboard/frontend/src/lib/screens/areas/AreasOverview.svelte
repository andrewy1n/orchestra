<script lang="ts">
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { areasSample, effortSample } from "$lib/parts/loading/samples";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import type { AreaView } from "../../../api-types";
  import { areaCards } from "../../../areaCards";
  import type { EffortView } from "../../../types";
  import ProductOverview from "../ProductOverview.svelte";
  import ActiveArea from "./ActiveArea.svelte";
  import PlannedArea from "./PlannedArea.svelte";
  import QuietArea from "./QuietArea.svelte";

  function board(items: AreaView[], efforts: EffortView[]) {
    const grouped = groupByArea(efforts, items);
    const cards = areaCards(grouped.groups, grouped.unplaced);
    return {
      cards,
      active: cards.filter((card) => card.active.length > 0),
      planned: cards.filter((card) => card.active.length === 0 && card.planned.length > 0),
      quiet: cards.filter((card) => card.active.length === 0 && card.planned.length === 0),
    };
  }

  const sample = board(areasSample, [effortSample]);
  const answered = $derived(
    areas.loaded ? board(areas.items, polling.snapshot?.efforts ?? []) : null,
  );

  let focusedArea = $state<HTMLElement | null>(null);

  function rememberFocus(event: FocusEvent): void {
    focusedArea =
      event.target instanceof Element
        ? event.target.closest<HTMLElement>("[data-area-choice]")
        : null;
  }

  $effect(() => {
    void answered;
    const focused = focusedArea;
    if (!focused) return;
    if (focused.isConnected && document.activeElement === focused) return;
    focusedArea = null;
    if (focused.isConnected || document.activeElement !== document.body) return;
    const key = focused.dataset.areaChoice;
    if (!key) return;
    const next = [...document.querySelectorAll<HTMLElement>("[data-area-choice]")].find(
      (element) => element.dataset.areaChoice === key,
    );
    next?.focus();
  });
</script>

<section class="page overview" data-product-index onfocusin={rememberFocus}>
  <h1>Areas</h1>
  <ProductOverview />
  {#if areas.error}
    <p class="error-note" role="alert">{areas.error}</p>
  {:else if polling.error}
    <p class="error-note" role="alert">{polling.error}</p>
  {/if}
  <Loadable data={answered} {sample} label="areas">
    {#snippet children({ cards, active, planned, quiet })}
      <div class="board">
        {#if !cards.length && !areas.error}
          <p class="empty-note">No areas recorded.</p>
        {/if}

        {#if active.length}
          <section class="cards" aria-label="Areas in progress">
            {#each active as area (area.key)}
              {#each area.active as item (`${item.effort}/${item.group.key}`)}
                <ActiveArea {area} {item} />
              {/each}
            {/each}
          </section>
        {/if}
        {#if planned.length}
          <section class="cards planned" aria-label="Areas with planned work">
            {#each planned as area (area.key)}<PlannedArea {area} />{/each}
          </section>
        {/if}
        {#if quiet.length}
          <section class="grid gap-2">
            <SectionHeading title={polling.snapshot ? "No planned work" : "All areas"} />
            <div class="quiet">
              {#each quiet as area (area.key)}<QuietArea {area} />{/each}
            </div>
          </section>
        {/if}
      </div>
    {/snippet}
  </Loadable>
</section>

<style>
  .overview {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
    overflow-wrap: anywhere;
  }

  .board {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }

  .cards {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }

  .cards.planned {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 22rem), 1fr));
  }

  .quiet {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 24rem), 1fr));
    gap: 4px 20px;
    margin-inline: -10px;
  }
</style>
