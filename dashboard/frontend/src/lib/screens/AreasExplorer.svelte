<script lang="ts">
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { areaRollup, groupByArea } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { areaHref, effortHref } from "../../detail";
  import { renderInlineMarkdown, renderMarkdown } from "../../markdown";
  import { groupPhasesByMilestone, type MilestoneGroup } from "../../milestones";
  import type { EffortView, PhaseRow } from "../../types";
  import Area from "./Area.svelte";
  import MilestoneHead from "./MilestoneHead.svelte";
  import NeedsGrid from "./NeedsGrid.svelte";
  import PhaseLink from "./PhaseLink.svelte";
  import ProductOverview from "./ProductOverview.svelte";

  let phaseQuery = $state("");
  let activeOnly = $state(false);
  let expandedMilestones = $state<Set<string>>(new Set());
  let showDoneForEffort = $state<Set<string>>(new Set());

  const grouped = $derived(groupByArea(polling.snapshot?.efforts ?? [], areas.items));
  const requestedArea = $derived(areas.subject);
  const unassigned = $derived(!requestedArea && navigation.route.parts[1] === "unassigned");
  const isOverview = $derived(!requestedArea && !unassigned);

  const selected = $derived(
    requestedArea
      ? (grouped.groups.find((group) => group.area.subject === requestedArea) ?? null)
      : null,
  );
  const area = $derived(selected?.area);
  const efforts = $derived(unassigned ? grouped.unplaced : (selected?.efforts ?? []));
  const rollup = $derived(area ? areaRollup(polling.snapshot?.efforts ?? [], area) : null);

  $effect(() => {
    requestedArea;
    unassigned;
    phaseQuery = "";
    activeOnly = false;
    expandedMilestones = new Set();
    showDoneForEffort = new Set();
  });

  function matchesFilter(phase: PhaseRow, query: string, onlyActive: boolean): boolean {
    if (onlyActive && phase.state === "done") return false;
    if (!query) return true;
    const text = `${phase.title || ""} ${phase.subject} ${phase.stage || ""} ${phase.state}`.toLowerCase();
    return text.includes(query);
  }

  function milestoneOpen(effortName: string, key: string, defaultOpen: boolean): boolean {
    const id = `${effortName}:${key}`;
    if (expandedMilestones.has(id)) return true;
    if (expandedMilestones.has(`!${id}`)) return false;
    return defaultOpen;
  }

  function toggleMilestone(effortName: string, key: string, current: boolean): void {
    const id = `${effortName}:${key}`;
    const next = new Set(expandedMilestones);
    next.delete(id);
    next.delete(`!${id}`);
    next.add(current ? `!${id}` : id);
    expandedMilestones = next;
  }

  function toggleDoneEffort(effortName: string): void {
    const next = new Set(showDoneForEffort);
    if (next.has(effortName)) next.delete(effortName);
    else next.add(effortName);
    showDoneForEffort = next;
  }

  function defaultMilestoneOpen(group: MilestoneGroup): boolean {
    return group.phases.some((phase) =>
      group.milestone ? phase.state !== "done" : phase.state === "in_progress",
    );
  }

  function sortedPhases(effort: EffortView): PhaseRow[] {
    return [...(effort.phases ?? [])].sort((a, b) => a.ordinal - b.ordinal);
  }
</script>

{#snippet areaPhaseRow(effortName: string, phase: PhaseRow)}
  <PhaseLink effort={effortName} {phase} data-area-phase={`${effortName}/${phase.subject}`} />
{/snippet}

{#if isOverview}
  <section class="page product-index" data-product-index>
    <header class="area-page-head">
      <h1 class="text-xl font-semibold">Product overview</h1>
    </header>

    <ProductOverview />

    <section class="space-y-3" aria-label="Areas directory">
      <SectionHeading title="Areas" />
      {#if areas.error}
        <p class="error-note" role="alert">{areas.error}</p>
      {:else if !areas.loaded}
        <p class="empty-note" role="status">Loading areas…</p>
      {:else if !grouped.groups.length && !grouped.unplaced.length}
        <p class="empty-note">No areas recorded.</p>
      {:else}
        <div class="grid gap-3.5 sm:grid-cols-2">
          {#each grouped.groups as group (group.area.subject)}
            {@const stats = areaRollup(polling.snapshot?.efforts ?? [], group.area)}
            <a
              class="surface area-dir-card"
              data-area-choice={group.area.subject}
              data-area-preview={group.area.subject}
              href={areaHref(group.area.subject)}
            >
              <div class="flex items-baseline justify-between gap-2">
                <h3 class="font-semibold text-base text-[var(--ink)]">
                  {group.area.title || group.area.subject}
                </h3>
                <span class="area-stats">
                  {#if polling.snapshot}
                    <span>{stats.efforts} {stats.efforts === 1 ? "effort" : "efforts"}</span>
                    {#if stats.needs > 0}
                      <span class="text-[var(--warn)] font-medium">{stats.needs} needs you</span>
                    {/if}
                  {/if}
                  <span>{stats.openIdeas} open {stats.openIdeas === 1 ? "idea" : "ideas"}</span>
                </span>
              </div>
              {#if group.area.scope}
                <div class="md line-clamp-2 text-xs text-muted-foreground" data-area-scope>
                  {@html renderMarkdown(group.area.scope)}
                </div>
              {/if}
            </a>
          {/each}
          {#if grouped.unplaced.length}
            <a class="surface area-dir-card" href="#/areas/unassigned">
              <div class="flex items-baseline justify-between gap-2">
                <h3 class="font-semibold text-base text-[var(--ink)]">Unassigned</h3>
                <span class="area-stats">
                  <span>{grouped.unplaced.length} {grouped.unplaced.length === 1 ? "effort" : "efforts"}</span>
                </span>
              </div>
              <p class="text-xs text-muted-foreground">Efforts without an assigned area.</p>
            </a>
          {/if}
        </div>
      {/if}
    </section>
  </section>
{:else}
  <section class="page product-index area-detail" data-area-screen={requestedArea || "unassigned"}>
    {#if areas.error}
      <p class="error-note" role="alert">{areas.error}</p>
    {:else if !areas.loaded && !unassigned}
      <p class="empty-note" role="status">Loading area…</p>
    {:else if requestedArea && !selected}
      <h1 class="text-xl font-semibold" data-area-title>{requestedArea}</h1>
      <p class="empty-note">No area named {requestedArea}.</p>
    {:else}
      <header class="area-page-head">
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <h1 class="text-xl font-semibold" data-area-title>
            {unassigned ? "Unassigned" : area?.title || requestedArea}
          </h1>
          {#if area && rollup}
            <p class="area-stats" data-area-stats>
              {#if polling.snapshot}
                <span>{rollup.efforts} {rollup.efforts === 1 ? "effort" : "efforts"}</span>
                {#if rollup.needs > 0}
                  <span class="text-[var(--warn)] font-medium">{rollup.needs} needs you</span>
                {/if}
              {/if}
              <span>{rollup.openIdeas} open {rollup.openIdeas === 1 ? "idea" : "ideas"}</span>
            </p>
          {/if}
        </div>
        {#if unassigned}
          <p class="text-sm text-muted-foreground">Efforts without an assigned area.</p>
        {:else if area?.scope}
          <div class="md max-w-[72ch]" data-area-scope>{@html renderMarkdown(area.scope)}</div>
        {/if}
      </header>

      <NeedsGrid {efforts} showEffort />

      <section class="space-y-3" aria-label="Efforts and phases">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <SectionHeading title="Efforts & Phases" />
          {#if efforts.some((item) => (item.phases?.length ?? 0) > 0)}
            <div class="flex flex-wrap items-center gap-3">
              <input
                type="search"
                class="control"
                aria-label="Filter phases"
                placeholder="Filter phases…"
                bind:value={phaseQuery}
              />
              <label class="flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer">
                <input type="checkbox" bind:checked={activeOnly} />
                Active only
              </label>
            </div>
          {/if}
        </div>

        {#if polling.error}
          <p class="error-note" role="alert">{polling.error}</p>
        {:else if !polling.snapshot}
          <p class="empty-note" role="status">Loading efforts…</p>
        {:else if !efforts.length}
          <p class="empty-note">{unassigned ? "No unassigned efforts." : "No efforts in this area."}</p>
        {:else}
          {@const query = phaseQuery.trim().toLowerCase()}
          <div class="grid gap-11" data-area-efforts>
            {#each efforts as effort (effort.effort)}
              {@const hasMilestones = (effort.milestones?.length ?? 0) > 0}
              {@const allPhases = sortedPhases(effort)}
              <article class="grid gap-3" data-explorer-effort={effort.effort}>
                <header class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0 space-y-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <a
                        class="font-semibold text-base text-[var(--ink)] hover:text-[var(--brand)] hover:underline"
                        data-effort-row={effort.effort}
                        href={effortHref(effort.effort)}
                      >{effort.effort}</a>
                      {#if effort.kind}<KindBadge kind={effort.kind} />{/if}
                    </div>
                    {#if effort.goal}
                      <p class="text-sm text-muted-foreground max-w-[72ch]">{effort.goal}</p>
                    {/if}
                  </div>
                  <a class="explorer-link text-xs shrink-0" href={effortHref(effort.effort)}>Open effort →</a>
                </header>

                {#if effort.origin_ideas?.length}
                  <details class="area-origin-details">
                    <summary class="text-xs text-muted-foreground cursor-pointer hover:text-foreground">
                      From {effort.origin_ideas.length} origin {effort.origin_ideas.length === 1 ? "idea" : "ideas"}
                    </summary>
                    <div class="mt-2 grid gap-1.5 pl-4">
                      {#each effort.origin_ideas as idea (idea.subject)}
                        <p class="area-effort-origin m-0" data-effort-origin={idea.subject} data-idea={idea.subject}>
                          {@html renderInlineMarkdown(idea.text || idea.subject)}
                          {#if idea.state}<Status class="ml-1" data-idea-state>{idea.state}</Status>{/if}
                        </p>
                      {/each}
                    </div>
                  </details>
                {/if}

                {#if allPhases.length === 0}
                  <p class="text-xs text-muted-foreground">No phases in this effort.</p>
                {:else if hasMilestones}
                  {@const groups = groupPhasesByMilestone(effort)}
                  <div class="grid gap-3.5">
                    {#each groups as group (group.key)}
                      {@const matched = group.phases.filter((p) => matchesFilter(p, query, activeOnly))}
                      {#if (!query && !activeOnly) || matched.length > 0}
                        {@const isOpen = query || activeOnly ? true : milestoneOpen(effort.effort, group.key, defaultMilestoneOpen(group))}
                        <div class="surface milestone" class:open={isOpen}>
                          <MilestoneHead
                            effort={effort.effort}
                            {group}
                            open={isOpen}
                            onToggle={() => toggleMilestone(effort.effort, group.key, isOpen)}
                          />
                          {#if isOpen}
                            <div class="milestone-phases">
                              {#each matched as phase (phase.subject)}
                                {@render areaPhaseRow(effort.effort, phase)}
                              {/each}
                            </div>
                          {/if}
                        </div>
                      {/if}
                    {/each}
                  </div>
                {:else}
                  {@const filtered = allPhases.filter((p) => matchesFilter(p, query, activeOnly))}
                  {@const activeRows = filtered.filter((p) => p.state !== "done")}
                  {@const doneRows = filtered.filter((p) => p.state === "done")}
                  {@const showDone = Boolean(query) || showDoneForEffort.has(effort.effort) || activeRows.length === 0}
                  <div class="surface phase-list">
                    {#if filtered.length === 0}
                      <p class="empty-note phase-list-empty">No matching phases.</p>
                    {:else}
                      {#each activeRows as phase (phase.subject)}
                        {@render areaPhaseRow(effort.effort, phase)}
                      {/each}
                      {#if showDone}
                        {#each doneRows as phase (phase.subject)}
                          {@render areaPhaseRow(effort.effort, phase)}
                        {/each}
                      {/if}
                      {#if doneRows.length > 0 && activeRows.length > 0 && !query}
                        <button
                          type="button"
                          class="phase-list-more"
                          onclick={() => toggleDoneEffort(effort.effort)}
                        >
                          {showDone ? "Hide done phases" : `Show ${doneRows.length} done ${doneRows.length === 1 ? "phase" : "phases"}`}
                        </button>
                      {/if}
                    {/if}
                  </div>
                {/if}
              </article>
            {/each}
          </div>
        {/if}
      </section>

      {#if area && selected}
        {#key area.subject}
          <Area {area} />
        {/key}
      {/if}
    {/if}
  </section>
{/if}

<style>
  .area-stats {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    margin: 0;
    font-size: var(--text-xs);
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }

  .product-index {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
    color: var(--ink);
    overflow-wrap: anywhere;
  }

  .area-page-head {
    display: grid;
    gap: 8px;
  }

  .area-dir-card {
    display: grid;
    align-content: start;
    gap: 6px;
    padding: 18px 20px;
    text-decoration: none;
    color: inherit;
  }

  .area-dir-card:hover {
    background: color-mix(in oklab, var(--foreground) 4%, var(--card));
  }

  .area-effort-origin {
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .area-effort-origin :global(code) {
    font-family: var(--mono);
    font-size: var(--text-xs);
    background: var(--sunken);
    padding: 1px 4px;
    border-radius: var(--corner-small);
  }

  .phase-list-more {
    width: 100%;
    padding: 8px 22px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    text-align: left;
  }

  .phase-list-more:hover {
    color: var(--ink);
    text-decoration: underline;
  }
</style>
