<script lang="ts">
  import { areaHref, backlogHref, openHash } from "../../detail";
  import { type IdeaKind, ideaKind, ideasHref, readIdeaFilters } from "../../ideas";
  import { ideas } from "../state/ideas.svelte";
  import { navigation } from "../state/route.svelte";
  import KindBadge from "./KindBadge.svelte";

  const kinds: { id: IdeaKind; label: string }[] = [
    { id: "deliver", label: "Deliver" },
    { id: "evaluate", label: "Evaluate" },
    { id: "repair", label: "Repair" },
    { id: "unclassified", label: "Unclassified" },
  ];
  const allAreas = "all";
  const unassigned = "area:";
  const filters = $derived(readIdeaFilters(navigation.route));
  const areas = $derived(ideas.data?.areas ?? []);
  const selectedArea = $derived(filters.area === null ? allAreas : `area:${filters.area}`);
  const results = $derived(
    ideas.data?.ideas.filter((idea) =>
      (filters.area === null || idea.area === filters.area) &&
      (!filters.kind || ideaKind(idea.kind) === filters.kind),
    ) ?? [],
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
          {#if filters.area && !areas.some((area) => area.subject === filters.area)}
            <option value={selectedArea}>{filters.area}</option>
          {/if}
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

      {#if filters.area !== null || filters.kind}
        <a class="explorer-link" href="#/ideas">Reset filters</a>
      {/if}
    </div>

    {#if !ideas.data.ideas.length}
      <p class="empty-note">No open ideas.</p>
    {:else if !groups.length}
      <p class="empty-note">No ideas match these filters.</p>
    {:else}
      {#each groups as group (group.id)}
        <section class="ideas-group" aria-labelledby={`idea-kind-${group.id}`}>
          <h2 id={`idea-kind-${group.id}`}>
            {#if group.id === "unclassified"}{group.label}{:else}<KindBadge kind={group.id} />{/if}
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
                    >{idea.text || idea.subject}</a>
                  {:else}
                    <span class="idea-title">{idea.text || idea.subject}</span>
                  {/if}
                  {#if idea.labels.length}
                    <div class="idea-index-labels">
                      {#each idea.labels as label}<span class="label-chip">{label}</span>{/each}
                    </div>
                  {/if}
                </div>
                {#if idea.area}
                  <a class="explorer-link" href={areaHref(idea.area)}>{areas.find((area) => area.subject === idea.area)?.title || idea.area}</a>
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
