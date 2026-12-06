<script lang="ts">
  import { areaHref, backlogHref, openHash } from "../../detail";
  import { ideaKind, ideasHref, readIdeaFilters } from "../../ideas";
  import { renderInlineMarkdown } from "../../markdown";
  import { ideas } from "../state/ideas.svelte";
  import { navigation } from "../state/route.svelte";
  import KindBadge from "./KindBadge.svelte";

  const standardKinds = [
    { id: "deliver", label: "Deliver" },
    { id: "evaluate", label: "Evaluate" },
    { id: "repair", label: "Repair" },
    { id: "unclassified", label: "Unclassified" },
  ];
  const allAreas = "all";
  const unassigned = "area:";
  const filters = $derived(readIdeaFilters(navigation.route));
  const areas = $derived(ideas.data?.areas ?? []);
  const inactiveAreas = $derived([...new Set([
    ...(ideas.data?.ideas.map((idea) => idea.area) ?? []),
    filters.area,
  ].filter((area): area is string => Boolean(area) && !areas.some((active) => active.subject === area)))].sort());
  const kinds = $derived([...standardKinds, ...[...new Set([
    ...(ideas.data?.ideas.map((idea) => ideaKind(idea.kind)) ?? []),
    filters.kind,
  ].filter((kind): kind is string => Boolean(kind) && !standardKinds.some((known) => known.id === kind)))].sort().map((kind) => ({ id: kind, label: kind }))]);
  const selectedArea = $derived(filters.area === null ? allAreas : `area:${filters.area}`);
  let searchQuery = $state("");
  const results = $derived(
    ideas.data?.ideas.filter((idea) => {
      if (filters.area !== null && idea.area !== filters.area) return false;
      if (filters.kind && ideaKind(idea.kind) !== filters.kind) return false;
      const needle = searchQuery.trim().toLowerCase();
      if (!needle) return true;
      const hay = `${idea.text || ""} ${idea.subject} ${idea.area || ""} ${idea.labels.join(" ")}`.toLowerCase();
      return hay.includes(needle);
    }) ?? [],
  );
  const groups = $derived(kinds.map((kind) => ({
    ...kind,
    ideas: results.filter((idea) => ideaKind(idea.kind) === kind.id),
  })).filter((group) => group.ideas.length > 0));
</script>

<section class="ideas-index" data-ideas-index>
  <h1 class="text-xl font-semibold">Ideas</h1>

  {#if ideas.error}
    <p class="error-note" role="alert">Ideas unavailable. {ideas.error}</p>
  {:else if !ideas.data}
    <p class="empty-note" role="status">Loading ideas…</p>
  {:else}
    <div class="idea-filters ideas-index-filters">
      <label>
        Area
        <select aria-label="Filter by area" value={selectedArea} onchange={(event) => {
          const value = event.currentTarget.value;
          openHash(ideasHref(value === allAreas ? null : value.slice("area:".length), filters.kind));
        }}>
          <option value={allAreas}>All areas</option>
          {#each areas as area (area.subject)}
            <option value={`area:${area.subject}`}>{area.title || area.subject}</option>
          {/each}
          {#each inactiveAreas as area (area)}
            <option value={`area:${area}`}>{area} (inactive or unavailable)</option>
          {/each}
          <option value={unassigned}>Unassigned</option>
        </select>
      </label>

      <label>
        Kind
        <select aria-label="Filter by kind" value={filters.kind ?? ""} onchange={(event) =>
          openHash(ideasHref(filters.area, event.currentTarget.value ? ideaKind(event.currentTarget.value) : null))
        }>
          <option value="">All kinds</option>
          {#each kinds as kind (kind.id)}
            <option value={kind.id}>{kind.label}</option>
          {/each}
        </select>
      </label>

      <label>
        Search
        <input
          type="search"
          class="area-filter-input"
          data-ideas-search
          aria-label="Search ideas"
          placeholder="Filter ideas…"
          bind:value={searchQuery}
        />
      </label>

      {#if filters.area !== null || filters.kind || searchQuery.trim()}
        <a class="explorer-link" href="#/ideas" onclick={() => (searchQuery = "")}>Reset filters</a>
      {/if}
    </div>

    {#if !ideas.data.ideas.length}
      <p class="empty-note">No open ideas.</p>
    {:else if !groups.length}
      <p class="empty-note">No ideas match these filters.</p>
    {:else}
      {#each groups as group (group.id)}
        <section class="ideas-group" aria-labelledby={`idea-kind-${encodeURIComponent(group.id)}`}>
          <h2 id={`idea-kind-${encodeURIComponent(group.id)}`}>
            {#if group.id === "deliver" || group.id === "evaluate" || group.id === "repair"}
              <KindBadge kind={group.id} />
            {:else}
              {group.label}
            {/if}
          </h2>
          <ul>
            {#each group.ideas as idea (idea.subject)}
              <li data-open-idea={idea.subject}>
                <div>
                  {#if idea.effort && idea.backlog_available}
                    {@const href = backlogHref(idea.effort, idea.id)}
                    <a
                      class="idea-title"
                      {href}
                      onclick={(event) => {
                        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                        event.preventDefault();
                        openHash(href);
                      }}
                    >{@html renderInlineMarkdown(idea.text || idea.subject)}</a>
                  {:else}
                    <span class="idea-title">{@html renderInlineMarkdown(idea.text || idea.subject)}</span>
                  {/if}
                  {#if idea.labels.length}
                    <div class="idea-index-labels">
                      {#each idea.labels as label}<span class="label-chip">{label}</span>{/each}
                    </div>
                  {/if}
                </div>
                {#if idea.area}
                  {@const activeArea = areas.find((area) => area.subject === idea.area)}
                  {#if activeArea}
                    <a class="explorer-link" href={areaHref(idea.area)}>{activeArea.title || idea.area}</a>
                  {:else}
                    <span>{idea.area} (inactive or unavailable)</span>
                  {/if}
                {:else}
                  <span class="idea-unassigned">Unassigned</span>
                {/if}
              </li>
            {/each}
          </ul>
        </section>
      {/each}
    {/if}
  {/if}
</section>
