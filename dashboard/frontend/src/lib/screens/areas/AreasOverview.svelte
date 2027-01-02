<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaCards } from "../../../areaCards";
  import ProductOverview from "../ProductOverview.svelte";
  import ActiveArea from "./ActiveArea.svelte";
  import PlannedArea from "./PlannedArea.svelte";
  import QuietArea from "./QuietArea.svelte";

  const grouped = $derived(groupByArea(polling.snapshot?.efforts ?? [], areas.items));
  const cards = $derived(areaCards(grouped.groups, grouped.unplaced));
  const active = $derived(cards.filter((card) => card.active.length > 0));
  const planned = $derived(
    cards.filter((card) => card.active.length === 0 && card.planned.length > 0),
  );
  const quiet = $derived(
    cards.filter((card) => card.active.length === 0 && card.planned.length === 0),
  );

  let focusedArea = $state<HTMLElement | null>(null);

  function rememberFocus(event: FocusEvent): void {
    focusedArea =
      event.target instanceof Element
        ? event.target.closest<HTMLElement>("[data-area-choice]")
        : null;
  }

  $effect(() => {
    void active;
    void planned;
    void quiet;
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
  {#if !areas.loaded}
    <p class="empty-note" role="status">Loading areas…</p>
  {:else if !cards.length && !areas.error}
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
</section>

<style>
  .overview {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
    overflow-wrap: anywhere;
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
