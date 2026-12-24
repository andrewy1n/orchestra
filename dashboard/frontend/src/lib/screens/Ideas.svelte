<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import Folder from "@lucide/svelte/icons/folder";
  import Inbox from "@lucide/svelte/icons/inbox";
  import Layers from "@lucide/svelte/icons/layers";
  import Search from "@lucide/svelte/icons/search";
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Label from "$lib/parts/Label.svelte";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import LoadingSkeleton from "$lib/parts/LoadingSkeleton.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { areaHref, backlogHref, openHash } from "../../detail";
  import { ideaKind, ideasHref, ideaTitle, readIdeaFilters } from "../../ideas";
  import { renderInlineMarkdown } from "../../markdown";
  import { currentRoute } from "../../router";
  import { ideas } from "../state/ideas.svelte";
  import { navigation } from "../state/route.svelte";
  import IdeaPeek from "./peeks/IdeaPeek.svelte";

  const standardKinds = [
    { id: "deliver", label: "Deliver" },
    { id: "evaluate", label: "Evaluate" },
    { id: "repair", label: "Repair" },
    { id: "unclassified", label: "Unclassified" },
  ];
  const previewSize = 2;
  const filters = $derived(readIdeaFilters(navigation.route));
  const index = $derived(ideas.data?.ideas ?? []);
  const areas = $derived(ideas.data?.areas ?? []);
  const areasBySubject = $derived(new Map(areas.map((area) => [area.subject, area])));
  const areaChoices = $derived.by(() => {
    const counts = new Map<string, number>();
    for (const idea of index) counts.set(idea.area, (counts.get(idea.area) ?? 0) + 1);
    const inactive = [...new Set([...counts.keys(), filters.area])]
      .filter((area): area is string => area !== null && area !== "" && !areasBySubject.has(area))
      .sort();
    return [
      { id: null, label: "All areas", count: index.length },
      ...areas.map((area) => ({
        id: area.subject,
        label: area.title || area.subject,
        count: counts.get(area.subject) ?? 0,
      })),
      ...inactive.map((area) => ({
        id: area,
        label: `${area} (inactive or unavailable)`,
        count: counts.get(area) ?? 0,
      })),
      { id: "", label: "Unassigned", count: counts.get("") ?? 0 },
    ];
  });
  const kinds = $derived([...standardKinds, ...[...new Set([
    ...index.map((idea) => ideaKind(idea.kind)),
    filters.kind,
  ].filter((kind): kind is string => Boolean(kind) && !standardKinds.some((known) => known.id === kind)))].sort().map((kind) => ({ id: kind, label: kind }))]);
  const selectedArea = $derived(filters.area === null ? "all" : `area:${filters.area}`);
  let searchQuery = $state("");
  let expandedGroups = $state<string[]>([]);
  const needle = $derived(searchQuery.trim().toLowerCase());
  const scoped = $derived(filters.area !== null || Boolean(filters.kind || needle));
  const results = $derived(index.filter((idea) => {
    if (filters.area !== null && idea.area !== filters.area) return false;
    if (filters.kind && ideaKind(idea.kind) !== filters.kind) return false;
    const area = areasBySubject.get(idea.area);
    const content = [idea.text, idea.subject, idea.area, area?.title, ...idea.labels];
    return !needle || content.some((value) => value?.toLowerCase().includes(needle));
  }));
  const groups = $derived(kinds.map((kind) => ({
    ...kind,
    ideas: results.filter((idea) => ideaKind(idea.kind) === kind.id),
  })).filter((group) => group.ideas.length > 0));

  $effect(() => {
    navigation.route.raw;
    needle;
    expandedGroups = [];
  });

  function selectArea(area: string | null): void {
    openHash(ideasHref(area, readIdeaFilters(currentRoute()).kind));
  }
</script>

<section class="page ideas-index" data-ideas-index>
  <header class="ideas-head">
    <h1>Ideas</h1>
    {#if ideas.data && scoped}
      <span class="ideas-result-count" aria-live="polite">{results.length} {results.length === 1 ? "result" : "results"}</span>
    {/if}
  </header>

  {#if ideas.error}
    <p class="error-note" role="alert">Ideas unavailable. {ideas.error}</p>
  {:else if !ideas.data}
    <LoadingSkeleton screen="ideas" />
  {:else}
    <div class="ideas-toolbar">
      <label class="control ideas-search">
        <Search size={16} aria-hidden="true" />
        <input type="search" data-ideas-search aria-label="Search ideas" placeholder="Search ideas" bind:value={searchQuery} />
      </label>
      <select class="control ideas-area-select" aria-label="Filter by area" value={selectedArea} onchange={(event) => {
        const value = event.currentTarget.value;
        selectArea(value === "all" ? null : value.slice("area:".length));
      }}>
        {#each areaChoices as area (area.id)}
          <option value={area.id === null ? "all" : `area:${area.id}`}>{area.label}</option>
        {/each}
      </select>
      <select class="control" aria-label="Filter by kind" value={filters.kind ?? ""} onchange={(event) =>
        openHash(ideasHref(readIdeaFilters(currentRoute()).area, event.currentTarget.value || null))
      }>
        <option value="">All types</option>
        {#each kinds as kind (kind.id)}
          <option value={kind.id}>{kind.label}</option>
        {/each}
      </select>
      {#if scoped}
        <a class="explorer-link ideas-reset" href="#/ideas" onclick={() => (searchQuery = "")}>Reset filters</a>
      {/if}
    </div>

    <div class="idea-browser">
      <nav class="ideas-area-index" aria-label="Ideas by product area">
        <SectionHeading title="Areas" />
        {#each areaChoices as area (area.id)}
          <a
            href={ideasHref(area.id, filters.kind)}
            aria-current={filters.area === area.id ? "page" : undefined}
            onclick={(event) => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              selectArea(area.id);
            }}
          >
            {#if area.id === null}<Layers size={15} aria-hidden="true" />
            {:else if area.id === ""}<Inbox size={15} aria-hidden="true" />
            {:else}<Folder size={15} aria-hidden="true" />{/if}
            <span>{area.label}</span>
            <span class="ideas-area-count">{area.count}<span class="sr-only"> open ideas</span></span>
          </a>
        {/each}
      </nav>

      <div class="ideas-groups">
        {#if !index.length}
          <p class="empty-note">No open ideas.</p>
        {:else if !groups.length}
          <p class="empty-note">No ideas match these filters.</p>
        {:else}
          {#each groups as group (group.id)}
            {@const id = encodeURIComponent(group.id)}
            {@const expanded = expandedGroups.includes(group.id)}
            {@const remaining = group.ideas.length - previewSize}
            <section class="ideas-group" aria-label={group.label}>
              <SectionHeading count={group.ideas.length}>
                  {#if group.id === "deliver" || group.id === "evaluate" || group.id === "repair"}
                    <KindBadge kind={group.id} />
                  {:else}
                    {group.label}
                  {/if}
              </SectionHeading>
              <ul class="surface surface-list" id={`ideas-list-${id}`}>
                {#each expanded ? group.ideas : group.ideas.slice(0, previewSize) as idea (idea.subject)}
                  <li data-open-idea={idea.subject}>
                    <div>
                      {#if idea.effort && idea.backlog_available}
                        {@const href = backlogHref(idea.effort, idea.id)}
                        <LinkPeek>
                          {#snippet trigger(props)}
                            <a {...props} class="idea-title" {href} onclick={(event) => {
                              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                              event.preventDefault();
                              openHash(href);
                            }}>{@html renderInlineMarkdown(ideaTitle(idea.text || idea.subject))}</a>
                          {/snippet}
                          <IdeaPeek effort={idea.effort} id={idea.id} />
                        </LinkPeek>
                      {:else}
                        <span class="idea-title">{@html renderInlineMarkdown(idea.text || idea.subject)}</span>
                      {/if}
                      {#if idea.labels.length}
                        <div class="idea-index-labels">
                          {#each idea.labels as label}<Label>{label}</Label>{/each}
                        </div>
                      {/if}
                    </div>
                    <span class="idea-where">
                      {#if idea.area}
                        {@const activeArea = areasBySubject.get(idea.area)}
                        {#if activeArea}
                          <a class="explorer-link" href={areaHref(idea.area)}>{activeArea.title || idea.area}</a>
                        {:else}
                          {idea.area} (inactive or unavailable)
                        {/if}
                      {:else}
                        Unassigned
                      {/if}
                    </span>
                  </li>
                {/each}
              </ul>
              {#if remaining > 0}
                <button
                  class="ideas-show-more"
                  type="button"
                  aria-controls={`ideas-list-${id}`}
                  aria-expanded={expanded}
                  aria-label={expanded ? `Show fewer ${group.label} ideas` : `Show ${remaining} more ${group.label} ideas`}
                  onclick={() => {
                    expandedGroups = expanded
                      ? expandedGroups.filter((kind) => kind !== group.id)
                      : [...expandedGroups, group.id];
                  }}
                >{expanded ? "Show fewer" : `Show ${remaining} more`} <ChevronDown size={14} aria-hidden="true" /></button>
              {/if}
            </section>
          {/each}
        {/if}
      </div>
    </div>
  {/if}
</section>

<style>
  .ideas-index {
    display: grid;
    gap: 18px;
    min-width: 0;
    overflow-wrap: anywhere;
  }

  .ideas-head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
  }

  .ideas-result-count {
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-variant-numeric: tabular-nums;
  }

  .ideas-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }

  .ideas-toolbar select {
    max-width: 100%;
  }

  .ideas-search {
    padding-block: 0;
    display: flex;
    flex: 1 1 14rem;
    align-items: center;
    gap: 8px;
    min-width: 0;
    color: var(--text-muted);
  }

  .ideas-search:focus-within {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  .ideas-search input {
    flex: 1;
    min-width: 0;
    padding-block: 6px;
    color: var(--ink);
  }

  .ideas-search input:focus-visible {
    outline: none;
  }

  .ideas-search input::placeholder {
    color: var(--text-muted);
  }

  .ideas-reset {
    padding: 6px 4px;
    font-size: var(--text-sm);
  }

  .ideas-area-index a {
    display: grid;
    grid-template-columns: 15px minmax(0, 1fr) auto;
    align-items: center;
    gap: 7px;
    min-height: 36px;
    padding: 6px 8px;
    border: 1px solid transparent;
    border-radius: var(--radius);
    color: var(--text-muted);
    text-decoration: none;
  }

  .ideas-area-index a:hover,
  .ideas-area-index a[aria-current="page"] {
    background: var(--sunken);
    color: var(--ink);
  }

  .ideas-area-index a[aria-current="page"] {
    font-weight: 650;
  }

  .ideas-area-count {
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-variant-numeric: tabular-nums;
  }

  .ideas-group li {
    display: grid;
    gap: 3px 14px;
    padding-block: 10px;
  }

  .ideas-show-more {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    min-height: 32px;
    margin: 6px 0 0 16px;
    padding: 2px 6px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 650;
  }

  .ideas-show-more:hover {
    color: var(--ink);
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }

  .ideas-show-more[aria-expanded="true"] :global(svg) {
    rotate: 180deg;
  }

  @media (width < 36rem) {
    .ideas-toolbar {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .ideas-search,
    .ideas-reset {
      grid-column: 1 / -1;
    }
  }

  @media (min-width: 36rem) {
    .ideas-toolbar .ideas-area-select {
      display: none;
    }
  }

  @media (min-width: 44rem) {
    .ideas-group li {
      grid-template-columns: minmax(0, 1fr) minmax(7rem, 24%);
      align-items: baseline;
      padding-block: 12px;
    }
  }

  @media (pointer: coarse) {
    .ideas-area-index a,
    .ideas-show-more,
    .ideas-reset {
      min-height: 44px;
    }

    .ideas-search input {
      font-size: var(--text-base);
    }
  }

  .idea-title {
    font-weight: 550;
  }

  a.idea-title {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }

  a.idea-title:hover {
    color: var(--brand);
    text-decoration: underline;
  }

  .idea-title :global(code) {
    font-family: var(--mono);
    font-size: var(--text-xs);
    background: var(--sunken);
    padding: 1px 4px;
    border-radius: var(--corner-small);
  }

  .idea-index-labels {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-top: 4px;
  }
</style>
