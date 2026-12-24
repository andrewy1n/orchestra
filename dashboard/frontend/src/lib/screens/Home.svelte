<script lang="ts">
  import { untrack } from "svelte";
  import { Button } from "$lib/components/ui/button";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { areas } from "$lib/state/areas.svelte";
  import { journal } from "$lib/state/journal.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaHref, backlogHref, journalHref, openHash } from "../../detail";
  import { ideaTitle } from "../../ideas";
  import { finishedSummary, milestonePhaseEntries, unfinishedGroups } from "../../milestones";
  import type { EffortView, PhaseRow } from "../../types";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import IdeaMeta from "./IdeaMeta.svelte";
  import MilestoneHead from "./MilestoneHead.svelte";
  import NeedsGrid from "./NeedsGrid.svelte";
  import PhaseLink from "./PhaseLink.svelte";
  import IdeaPeek from "./peeks/IdeaPeek.svelte";

  let { effort }: { effort: EffortView } = $props();
  let phaseQuery = $state("");
  let lastEffort = untrack(() => effort.effort);

  $effect(() => {
    const name = effort.effort;
    if (name !== lastEffort) {
      lastEffort = name;
      phaseQuery = "";
    }
  });

  const hasMilestones = $derived(polling.hasMilestones);
  const owner = $derived(
    effort.area ? areas.items.find((item) => item.subject === effort.area) : undefined,
  );
  const query = $derived(phaseQuery.trim().toLowerCase());

  const finishedLabel = $derived(finishedSummary(polling.milestoneGroups));
  const groups = $derived(
    (query || polling.showFinishedMilestones
      ? polling.milestoneGroups
      : unfinishedGroups(polling.milestoneGroups)
    )
      .map((group) => ({ group, matched: group.phases.filter(matchesPhase) }))
      .filter(({ matched }) => !query || matched.length > 0),
  );

  function matchesPhase(phase: PhaseRow): boolean {
    if (!query) return true;
    const text = `${phase.title || ""} ${phase.subject} ${phase.state}`.toLowerCase();
    return text.includes(query);
  }
</script>

<div class="page effort-page">
  <header class="effort-head">
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h1 class="effort-title" data-effort-title>{effort.effort}</h1>
      {#if polling.showJournalTeaser}
        <Status
          data-side-journal-teaser
          data-journal-teaser
          href={journalHref(effort.effort)}
          onclick={(e) => {
            e.preventDefault();
            openHash(journalHref(effort.effort));
          }}
        >
          Journal
          {#if journal.openCount !== null && journal.openCount > 0}
            <span class="ml-1 tabular-nums">{journal.openCount} open</span>
          {/if}
        </Status>
      {/if}
    </div>
    {#if owner}
      <a class="area-chip" data-area-chip href={areaHref(owner.subject)}>{owner.title}</a>
    {/if}
    <p class="goal" data-goal>{effort.goal}</p>
  </header>

  {#if polling.showNeedsInMain}
    <NeedsGrid efforts={[effort]} />
  {/if}

  {#if hasMilestones || effort.phases.length}
    {#if hasMilestones}
      <section class="phases-block" data-phases-block>
        <div class="mb-3.5 flex flex-wrap items-center justify-between gap-2">
          <SectionHeading title="Milestones" />
          {#if effort.phases.length > 8}
            <input
              type="search"
              class="control"
              aria-label="Filter phases"
              placeholder="Filter phases…"
              bind:value={phaseQuery}
            />
          {/if}
        </div>
        {#each groups as { group, matched } (group.key)}
          {@const isOpen = query ? true : polling.milestoneOpen(effort.effort, group)}
          <div class="surface milestone" class:open={isOpen} data-milestone={group.key || "ungrouped"}>
            <MilestoneHead
              effort={effort.effort}
              {group}
              open={isOpen}
              onToggle={() => polling.toggleMilestone(effort.effort, group)}
            />
            {#if isOpen}
              <div class="milestone-phases">
                {#each milestonePhaseEntries(group, matched) as { phase } (phase.subject)}
                  <PhaseLink effort={effort.effort} {phase} />
                {:else}
                  <p class="phase-outcome">No phases yet.</p>
                {/each}
              </div>
            {/if}
          </div>
        {:else}
          {#if query}<p class="empty-note">No matching phases.</p>{/if}
        {/each}
        {#if finishedLabel && !query}
          <Button
            variant="outline"
            size="xs"
            class="mt-3.5 aria-pressed:bg-muted pointer-coarse:min-h-11"
            data-act="show-finished-milestones"
            aria-pressed={polling.showFinishedMilestones}
            onclick={() => (polling.showFinishedMilestones = !polling.showFinishedMilestones)}
          >
            {polling.showFinishedMilestones ? "Hide finished" : `Show ${finishedLabel}`}
          </Button>
        {/if}
      </section>
    {:else}
      <section class="phases-block" data-phases-list>
        {#if effort.phases.length > 8}
          <div class="mb-2 flex justify-end">
            <input
              type="search"
              class="control"
              aria-label="Filter phases"
              placeholder="Filter phases…"
              bind:value={phaseQuery}
            />
          </div>
        {/if}
        <div class="surface phase-list">
          {#each effort.phases
            .slice()
            .sort((a, b) => a.ordinal - b.ordinal)
            .filter(matchesPhase) as phase (phase.subject)}
            <PhaseLink effort={effort.effort} {phase} />
          {:else}
            <p class="empty-note phase-list-empty">No matching phases.</p>
          {/each}
        </div>
      </section>
    {/if}
  {/if}

  <LinkedArtifacts kind="effort" name={effort.effort} />

  {#if polling.backlogItems.length > 0}
    <section class="grid gap-3" data-side-backlog>
      <SectionHeading title="Backlog" count={polling.backlogItems.length} />
      <div class="surface surface-list">
      {#each polling.backlogItems as item (item.id)}
        <LinkPeek>
          {#snippet trigger(props)}
            <button
              {...props}
              type="button"
              class="lrow clickable"
              data-backlog={item.id}
              onclick={() => openHash(backlogHref(effort.effort, item.id))}
            >
              <span class="text">{ideaTitle(item.text || item.subject)}</span>
              {#if item.subject && item.subject !== item.text}
                <span class="truncate text-xs text-muted-foreground" data-record-id>
                  {item.subject}
                </span>
              {/if}
              <IdeaMeta kind={item.kind} labels={item.labels} area={item.area} />
            </button>
          {/snippet}
          <IdeaPeek effort={effort.effort} id={item.id} />
        </LinkPeek>
      {/each}
      </div>
    </section>
  {/if}
</div>

<style>
  .effort-page {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
  }

  .effort-head {
    display: grid;
    gap: 8px;
  }

  .area-chip {
    justify-self: start;
    color: var(--text-muted);
    font-size: var(--text-xs);
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .area-chip:hover {
    color: var(--ink);
  }

  .goal {
    max-width: 80ch;
    color: var(--text-muted);
  }

  .phases-block {
    min-width: 0;
  }

  .phases-block .milestone + .milestone {
    margin-top: 14px;
  }
</style>
