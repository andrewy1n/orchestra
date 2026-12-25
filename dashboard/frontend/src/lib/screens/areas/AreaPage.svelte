<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaWork } from "../../../areaCards";
  import { milestoneHref } from "../../../detail";
  import { renderMarkdown } from "../../../markdown";
  import AreaIdeas from "../Area.svelte";
  import NeedsGrid from "../NeedsGrid.svelte";
  import PhaseLink from "../PhaseLink.svelte";
  import SiblingMenu from "../SiblingMenu.svelte";
  import AreaIcon from "./AreaIcon.svelte";
  import EffortSummary from "./EffortSummary.svelte";
  import WorkGroupCard from "./WorkGroupCard.svelte";

  let { subject }: { subject: string } = $props();

  const unassigned = $derived(!subject);
  const grouped = $derived(groupByArea(polling.snapshot?.efforts ?? [], areas.items));
  const area = $derived(areas.items.find((item) => item.subject === subject));
  const efforts = $derived(
    unassigned
      ? grouped.unplaced
      : (grouped.groups.find((group) => group.area.subject === subject)?.efforts ?? []),
  );
  const sorted = $derived(efforts.toSorted((a, b) => Number(a.finished) - Number(b.finished)));
  const work = $derived(areaWork(efforts));
  const showEffort = $derived(efforts.length > 1);
  const active = $derived(work.open.length > 0 || work.loose.length > 0);
</script>

<section class="page area-page" data-area-screen={subject || "unassigned"}>
  {#if areas.error}
    <p class="error-note" role="alert">{areas.error}</p>
  {:else if !areas.loaded}
    <p class="empty-note" role="status">Loading area…</p>
  {:else if !unassigned && !area}
    <h1 data-area-title>{subject}</h1>
    <p class="empty-note">No area named {subject}.</p>
  {:else}
    <SiblingMenu />
    <header>
      <AreaIcon large tone={active ? "now" : ""} />
      <div class="min-w-0">
        <h1 data-area-title>{area?.title || subject || "Unassigned"}</h1>
        {#if unassigned}
          <p class="scope">Efforts without an area.</p>
        {:else if area?.scope}
          <div class="md scope" data-area-scope>{@html renderMarkdown(area.scope)}</div>
        {/if}
      </div>
    </header>

    {#if polling.error}
      <p class="error-note" role="alert">{polling.error}</p>
    {:else if !polling.snapshot}
      <p class="empty-note" role="status">Loading efforts…</p>
    {:else}
      <NeedsGrid {efforts} showEffort />

      {#if work.open.length}
        <section class="block" aria-label="Open milestones">
          <SectionHeading title="Open milestones" />
          {#each work.open as item (`${item.effort}/${item.group.key}`)}
            <WorkGroupCard {item} {showEffort} />
          {/each}
        </section>
      {/if}

      {#if work.loose.length}
        <section class="block" aria-label="Open phases">
          <SectionHeading title={work.open.length ? "Open phases with no milestone" : "Open phases"} />
          <div class="surface phase-list">
            {#each work.loose as { effort, phase } (`${effort}/${phase.subject}`)}
              <PhaseLink {effort} {phase} data-area-phase={`${effort}/${phase.subject}`} />
            {/each}
          </div>
        </section>
      {/if}

      {#if work.finished.length}
        <section class="block" aria-label="Finished milestones">
          <SectionHeading title="Finished milestones" />
          <ul class="finished">
            {#each work.finished as { effort, group } (`${effort}/${group.key}`)}
              <li>
                <a class="font-semibold hover:underline" href={milestoneHref(effort, group.key)}>{group.title}</a>
                <span class="text-muted-foreground">
                  {group.phases.length} {group.phases.length === 1 ? "phase" : "phases"}
                </span>
              </li>
            {/each}
          </ul>
        </section>
      {/if}

      <section class="block" aria-label="Efforts" data-area-efforts>
        <SectionHeading title="Efforts" />
        {#if sorted.length}
          <div class="surface efforts">
            {#each sorted as effort (effort.effort)}<EffortSummary {effort} />{/each}
          </div>
        {:else}
          <p class="empty-note">{unassigned ? "No unassigned efforts." : "No efforts in this area."}</p>
        {/if}
      </section>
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

  .block {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }

  .finished {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 22rem), 1fr));
    gap: 14px 28px;
    margin: 0;
    padding: 0;
    font-size: var(--text-sm);
    list-style: none;
  }

  .finished li {
    display: grid;
    align-content: start;
  }

  .efforts {
    padding: 6px 22px;
  }

  @media (max-width: 37.5rem) {
    header {
      align-items: start;
    }
  }
</style>
