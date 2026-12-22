<script lang="ts">
  import Circle from "@lucide/svelte/icons/circle";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import { untrack } from "svelte";
  import { areas } from "$lib/state/areas.svelte";
  import { journal } from "$lib/state/journal.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaHref, backlogHref, journalHref, openHash, phaseHref } from "../../detail";
  import { renderMarkdown } from "../../markdown";
  import { exitCriteriaView, milestonePhaseEntries, NO_OUTCOME_NOTE } from "../../milestones";
  import type { EffortView, PhaseRow } from "../../types";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import IdeaMeta from "./IdeaMeta.svelte";
  import NeedsRows from "./NeedsRows.svelte";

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

  function percent(phase: PhaseRow): number {
    return phase.total > 0 ? Math.round((phase.done / phase.total) * 100) : 0;
  }

  function milestoneMeta(state: string, done: number, total: number): string {
    const label = String(state || "").replace(/_/g, " ");
    return [label, `${done}/${total}`].filter(Boolean).join(", ");
  }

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

  {#snippet phaseRow(phase: PhaseRow)}
    <a
      class="phase-row"
      class:done={phase.state === "done"}
      class:live={phase.state === "in_progress"}
      data-phase={phase.subject}
      data-phase-row={phase.subject}
      href={phaseHref(effort.effort, phase.subject)}
    >
      <span class="name">{phase.title || phase.subject}</span>
      <span class="cnt">{phase.done}/{phase.total}</span>
      <span
        class="bar"
        role="progressbar"
        aria-label="{phase.title || phase.subject} progress"
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={percent(phase)}
      >
        <span class="bar-fill" style="width: {percent(phase)}%"></span>
      </span>
    </a>
  {/snippet}

  {#if effort.phases.length}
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
        {#each polling.milestoneGroups as group (group.key)}
          {@const matched = group.phases.filter(matchesPhase)}
          {#if !query || matched.length > 0}
            {@const isOpen = query ? true : polling.expandedMilestones.has(group.key)}
            <div
              class="milestone"
              class:open={isOpen}
              data-milestone={group.key || "ungrouped"}
            >
              <button
                type="button"
                class="milestone-head"
                aria-expanded={isOpen}
                data-milestone-toggle={group.key || "ungrouped"}
                onclick={() => polling.toggleMilestone(group.key)}
              >
                <span class="milestone-chevron" aria-hidden="true"
                  >{isOpen ? "▼" : "▶"}</span
                >
                <span class="milestone-title">{group.title}</span>
                {#if group.milestone}
                  <span class="milestone-meta"
                    >{milestoneMeta(
                      group.milestone.state,
                      group.milestone.done,
                      group.milestone.total,
                    )}</span
                  >
                {:else}
                  <span class="milestone-meta"
                    >{group.phases.length} phase{group.phases.length === 1
                      ? ""
                      : "s"}</span
                  >
                {/if}
              </button>
              {#if isOpen}
                {@const goal = group.milestone?.goal ?? ""}
                {@const criteria = exitCriteriaView(group.milestone)}
                {#if goal}
                  <div class="milestone-goal" data-milestone-goal>
                    <p class="milestone-goal-label" data-milestone-goal-label>Goal</p>
                    <div class="md">{@html renderMarkdown(goal)}</div>
                  </div>
                {/if}
                {#if criteria}
                  <details class="exit-criteria" data-exit-criteria>
                    <summary data-exit-criteria-summary>{criteria.label}</summary>
                    {#each criteria.items as item, index (index)}
                      <div class="crit" data-criterion={item.mark}>
                        <span class="crit-mark" class:met={item.met} title={item.mark}>
                          {#if item.met}
                            <CircleCheck size={16} aria-hidden="true" />
                          {:else}
                            <Circle size={16} aria-hidden="true" />
                          {/if}
                          <span class="sr-only">{item.mark}</span>
                        </span>
                        <span class="crit-text">{item.text}</span>
                      </div>
                    {/each}
                  </details>
                {/if}
                <div class="milestone-phases">
                  {#each milestonePhaseEntries(group, matched) as entry (entry.phase.subject)}
                    {@render phaseRow(entry.phase)}
                    {#if entry.landed}
                      <div class="phase-outcome md" data-phase-landed={entry.phase.subject}>
                        {@html renderMarkdown(entry.landed)}
                      </div>
                    {:else if entry.noOutcome}
                      <p class="phase-outcome" data-phase-no-outcome={entry.phase.subject}>
                        {NO_OUTCOME_NOTE}
                      </p>
                    {/if}
                  {/each}
                </div>
              {/if}
            </div>
          {/if}
        {/each}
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
          {@render phaseRow(phase)}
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
