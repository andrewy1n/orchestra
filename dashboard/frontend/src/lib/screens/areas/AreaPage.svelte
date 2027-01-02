<script lang="ts">
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { areasSample, effortSample } from "$lib/parts/loading/samples";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { renderMarkdown } from "../../../markdown";
  import { stopState } from "../../../milestoneBranch";
  import type { EffortView } from "../../../types";
  import AreaIdeas from "../Area.svelte";
  import NeedsGrid from "../NeedsGrid.svelte";
  import SiblingMenu from "../SiblingMenu.svelte";
  import AreaIcon from "./AreaIcon.svelte";
  import EffortSummary from "./EffortSummary.svelte";

  let { subject }: { subject: string } = $props();

  const unassigned = $derived(!subject);
  const grouped = $derived(groupByArea(polling.snapshot?.efforts ?? [], areas.items));
  const area = $derived(areas.items.find((item) => item.subject === subject));
  const efforts = $derived(
    unassigned
      ? grouped.unplaced
      : (grouped.groups.find((group) => group.area.subject === subject)?.efforts ?? []),
  );
  const inProgress = (view: EffortView): boolean =>
    view.phases.some((phase) => stopState(phase) === "now");
  const active = $derived(
    efforts.some((view) => !view.finished && view.phases.some((phase) => stopState(phase) !== "done")),
  );

  function split(list: EffortView[]) {
    return {
      unfinished: list
        .filter((view) => !view.finished)
        .toSorted((a, b) => Number(inProgress(b)) - Number(inProgress(a))),
      finished: list.filter((view) => view.finished),
    };
  }
</script>

<section class="page area-page" data-area-screen={subject || "unassigned"}>
  {#if areas.error}
    <p class="error-note" role="alert">{areas.error}</p>
  {:else if areas.loaded && !unassigned && !area}
    <h1 data-area-title>{subject}</h1>
    <p class="empty-note">No area named {subject}.</p>
  {:else}
    {#if areas.loaded}<SiblingMenu />{/if}
    <Loadable data={areas.loaded ? { area } : null} sample={{ area: areasSample[0] }} label="area">
      {#snippet children(view)}
        <header>
          <AreaIcon name={view.area?.icon ?? ""} large tone={active ? "now" : ""} />
          <div class="min-w-0">
            <h1 data-area-title>{view.area?.title || subject || "Unassigned"}</h1>
            {#if unassigned}
              <p class="scope">Efforts without an area.</p>
            {:else if view.area?.scope}
              <div class="md scope" data-area-scope>{@html renderMarkdown(view.area.scope)}</div>
            {/if}
          </div>
        </header>
      {/snippet}
    </Loadable>

    {#if polling.error}
      <p class="error-note" role="alert">{polling.error}</p>
    {:else}
      <Loadable data={areas.loaded && polling.snapshot ? efforts : null} sample={[effortSample]} label="efforts">
        {#snippet children(list)}
          {@const { unfinished, finished } = split(list)}
          <div class="efforts">
            <NeedsGrid efforts={list} showEffort />

            <div class="efforts" data-area-efforts>
              {#if unfinished.length}
                <section class="block" aria-label="Open efforts">
                  <SectionHeading title="Open efforts" />
                  {#each unfinished as effort (effort.effort)}
                    <div class="surface effort-card"><EffortSummary {effort} /></div>
                  {/each}
                </section>
              {/if}
              {#if finished.length}
                <section class="block" aria-label="Finished efforts">
                  <SectionHeading title="Finished efforts" />
                  <div class="surface finished">
                    {#each finished as effort (effort.effort)}<EffortSummary {effort} />{/each}
                  </div>
                </section>
              {/if}
              {#if !list.length}
                <p class="empty-note">{unassigned ? "No unassigned efforts." : "No efforts in this area."}</p>
              {/if}
            </div>
          </div>
        {/snippet}
      </Loadable>
    {/if}

    {#if area}
      {#key area.subject}<AreaIdeas {area} />{/key}
    {/if}
  {/if}
</section>

<style>
  .area-page {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
    overflow-wrap: anywhere;
  }

  header {
    display: flex;
    align-items: center;
    gap: 16px;
  }

  .scope {
    max-width: 80ch;
    margin-top: 4px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .efforts {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
  }

  .block {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }

  .effort-card {
    padding: 18px 22px 20px;
  }

  .finished {
    padding: 8px 22px;
  }

  @media (max-width: 37.5rem) {
    header {
      align-items: start;
    }
  }
</style>
