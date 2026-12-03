<script lang="ts">
  import { areaRollup, groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaHref, effortHref } from "../../detail";
  import { renderMarkdown } from "../../markdown";
  import ProductOverview from "./ProductOverview.svelte";

  const grouped = $derived(
    groupByArea(polling.snapshot?.efforts ?? [], areas.items),
  );
  let selectedArea = $state("");
  const selected = $derived(
    grouped.groups.find((group) => group.area.subject === selectedArea) ?? grouped.groups[0],
  );
  const rollup = $derived(selected ? areaRollup(selected.efforts, selected.area) : null);
</script>

<section class="product-index" data-product-index>
  <h1 class="text-xl font-semibold">Areas</h1>
  {#if areas.error}
    <p class="error-note" role="alert">{areas.error}</p>
  {:else if !areas.loaded}
    <p class="empty-note" role="status">Loading areas…</p>
  {:else if selected && rollup}
    <div class="explorer-split">
      <nav class="explorer-rail" aria-label="Areas directory">
        {#each grouped.groups as { area } (area.subject)}
          <button
            type="button"
            class="explorer-choice"
            data-area-choice={area.subject}
            aria-pressed={selected.area.subject === area.subject}
            onclick={() => (selectedArea = area.subject)}
          >{area.title || area.subject}</button>
        {/each}
      </nav>
      <section class="explorer-detail" data-area-preview={selected.area.subject} aria-live="polite">
        <h2 class="font-semibold">{selected.area.title || selected.area.subject}</h2>
        <div class="md">{@html renderMarkdown(selected.area.scope)}</div>
        <p class="area-stats">
          {#if polling.snapshot}
            <span>{rollup.efforts} {rollup.efforts === 1 ? "effort" : "efforts"}</span>
          {/if}
          <span>{rollup.openIdeas} open {rollup.openIdeas === 1 ? "idea" : "ideas"}</span>
        </p>
        {#if polling.error}
          <p class="error-note" role="alert">{polling.error}</p>
        {/if}
        <a class="architecture-link" href={areaHref(selected.area.subject)}>Open {selected.area.title || selected.area.subject}</a>
      </section>
    </div>
  {:else}
    <p class="empty-note">No areas recorded.</p>
  {/if}

  {#if areas.loaded && !areas.error && grouped.unplaced.length}
    <div class="unplaced" data-unplaced>
      <h2 class="ptitle">Not in an area</h2>
      {#each grouped.unplaced as view (view.effort)}
        <a class="lrow clickable" href={effortHref(view.effort)}>
          <span class="text">{view.effort}</span>
        </a>
      {/each}
    </div>
  {/if}

  <details class="explorer-disclosure">
    <summary>Product overview</summary>
    <ProductOverview />
  </details>
</section>
