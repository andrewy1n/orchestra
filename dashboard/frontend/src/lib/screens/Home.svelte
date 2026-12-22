<script lang="ts">
  import { untrack } from "svelte";
  import { Button } from "$lib/components/ui/button";
  import { areas } from "$lib/state/areas.svelte";
  import { journal } from "$lib/state/journal.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaHref, backlogHref, journalHref, openHash } from "../../detail";
  import { finishedSummary, milestonePhaseEntries, unfinishedGroups } from "../../milestones";
  import type { EffortView, PhaseRow } from "../../types";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import IdeaMeta from "./IdeaMeta.svelte";
  import MilestoneHead from "./MilestoneHead.svelte";
  import NeedsRows from "./NeedsRows.svelte";
  import PhaseLink from "./PhaseLink.svelte";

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

<div class="effort-page">
  <header class="effort-head">
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h1 class="effort-title" data-effort-title>{effort.effort}</h1>
      {#if polling.showJournalTeaser}
        <a
          class="inline-flex items-center gap-1.5 rounded-[var(--corner)] border border-[var(--line)] bg-[var(--panel)] px-2.5 py-1 text-xs font-medium text-[var(--ink)] hover:bg-[var(--sunken)]"
          data-side-journal-teaser
          data-journal-teaser
          href={journalHref(effort.effort)}
          onclick={(e) => {
            e.preventDefault();
            openHash(journalHref(effort.effort));
          }}
        >
          <span class="font-semibold text-[var(--brand)]">Journal</span>
          {#if journal.openCount !== null && journal.openCount > 0}
            <span class="text-muted-foreground tabular-nums">{journal.openCount} open</span>
          {/if}
        </a>
      {/if}
    </div>
    {#if owner}
      <a class="area-chip" data-area-chip href={areaHref(owner.subject)}>{owner.title}</a>
    {/if}
    <p class="goal" data-goal>{effort.goal}</p>
  </header>

  {#if polling.showNeedsInMain}
    <section class="needs-block" data-side-needs>
      <h2 class="ptitle">
        Needs you <span class="count">{effort.needs_you.length}</span>
      </h2>
      <NeedsRows items={effort.needs_you} />
    </section>
  {/if}

  <LinkedArtifacts kind="effort" name={effort.effort} />

  {#if hasMilestones || effort.phases.length}
    {#if hasMilestones}
      <section class="phases-block" data-phases-block>
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 class="milestones-heading m-0">Milestones</h2>
          {#if effort.phases.length > 8}
            <input
              type="search"
              class="area-filter-input"
              aria-label="Filter phases"
              placeholder="Filter phases…"
              bind:value={phaseQuery}
            />
          {/if}
        </div>
        {#each groups as { group, matched } (group.key)}
          {@const isOpen = query ? true : polling.milestoneOpen(effort.effort, group)}
          <div class="milestone" class:open={isOpen} data-milestone={group.key || "ungrouped"}>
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
            class="mt-1 aria-pressed:bg-muted pointer-coarse:min-h-11"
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
              class="area-filter-input"
              aria-label="Filter phases"
              placeholder="Filter phases…"
              bind:value={phaseQuery}
            />
          </div>
        {/if}
        {#each effort.phases
          .slice()
          .sort((a, b) => a.ordinal - b.ordinal)
          .filter(matchesPhase) as phase (phase.subject)}
          <PhaseLink effort={effort.effort} {phase} />
        {/each}
      </section>
    {/if}
  {/if}

  {#if polling.backlogItems.length > 0}
    <section
      class="mt-5 rounded-[var(--corner)] border border-[var(--line)] bg-[var(--panel)] px-3 pt-2.5 pb-2"
      data-side-backlog
    >
      <h2 class="mb-1.5 flex items-baseline gap-2 text-sm font-semibold text-[var(--ink)]">
        Backlog
        <span class="font-medium tabular-nums text-muted-foreground">
          {polling.backlogItems.length}
        </span>
      </h2>
      {#each polling.backlogItems as item (item.id)}
        <button
          type="button"
          class="lrow clickable"
          data-backlog={item.id}
          onclick={() => openHash(backlogHref(effort.effort, item.id))}
        >
          <span class="text">{item.text || item.subject}</span>
          {#if item.subject && item.subject !== item.text}
            <span class="truncate text-xs text-muted-foreground" data-record-id>
              {item.subject}
            </span>
          {/if}
          <IdeaMeta kind={item.kind} labels={item.labels} area={item.area} />
        </button>
      {/each}
    </section>
  {/if}
</div>
