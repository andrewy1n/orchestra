<script lang="ts">
  import { polling } from "$lib/state/polling.svelte";
  import type { AreaView } from "../../api-types";
  import { effortHref } from "../../detail";
  import { scanNeeds } from "../../detailView";
  import { ideasHref } from "../../ideas";
  import type { EffortView } from "../../types";
  import IdeaMeta from "./IdeaMeta.svelte";

  let { area, efforts }: { area: AreaView; efforts: EffortView[] } = $props();
  let kindFilter = $state("");
  let labelFilter = $state("");
  const openIdeas = $derived(area.ideas.filter((idea) => idea.status === "open"));
  const kinds = $derived([...new Set(openIdeas.map((idea) => idea.kind).filter(Boolean))].sort());
  const labels = $derived([...new Set(openIdeas.flatMap((idea) => idea.labels))].sort());
  const open = $derived(
    openIdeas.filter(
      (idea) =>
        (!kindFilter || idea.kind === kindFilter) &&
        (!labelFilter || idea.labels.includes(labelFilter)),
    ),
  );
  let showDismissed = $state(false);
  const dismissed = $derived(area.ideas.filter((idea) => idea.status === "dismissed"));
  const needs = $derived(
    efforts.flatMap((view) =>
      view.needs_you.map((item) => ({ effort: view.effort, item, scan: scanNeeds(item) })),
    ),
  );
</script>

<div class="area-sections">
  <section aria-label="Area attention">
    <h2 class="ptitle">Needs you <span class="count">{needs.length}</span></h2>
    {#if polling.error}
      <p class="empty-note">Needs you is unavailable.</p>
    {:else if !polling.snapshot}
      <p class="empty-note" role="status">Loading attention items…</p>
    {:else if needs.length === 0}
      <p class="empty-note">Nothing needs you.</p>
    {:else}
      <div class="area-needs" data-area-needs>
        {#each needs as row (`${row.effort}/${row.item.id}`)}
          <a
            class="lrow needs-row clickable"
            class:has-place={row.scan.place.length > 0}
            data-area-need={row.item.id}
            href={effortHref(row.effort)}
          >
            <span class="kind">{row.scan.kind}</span>
            {#if row.scan.place}<span class="where">{row.scan.place}</span>{/if}
            <span class="text">
              <span class="meta" data-need-effort>{row.effort}</span>
              {row.scan.claim}
            </span>
          </a>
        {/each}
      </div>
    {/if}

  </section>
  <section aria-label="Area ideas">
    <header class="area-ideas-head">
      <h2 class="ptitle">Ideas <span class="count">{open.length}</span></h2>
      <a class="explorer-link" href={ideasHref(area.subject)}>Browse all</a>
    </header>
    {#if kinds.length > 0 || labels.length > 0}
      <div class="idea-filters" data-idea-filters>
        <select aria-label="Filter by kind" data-filter-kind bind:value={kindFilter}>
          <option value="">All kinds</option>
          {#each kinds as kind (kind)}<option value={kind}>{kind}</option>{/each}
        </select>
        <select aria-label="Filter by label" data-filter-label bind:value={labelFilter}>
          <option value="">All labels</option>
          {#each labels as label (label)}<option value={label}>{label}</option>{/each}
        </select>
      </div>
    {/if}
    {#if open.length === 0}
      <p class="empty-note">No open ideas.</p>
    {:else}
      <div class="area-ideas" data-area-open>
        {#each open as idea (idea.subject)}
          <div class="lrow" data-idea={idea.subject}>
            <span class="text">{idea.text || idea.subject}</span>
            <IdeaMeta kind={idea.kind} labels={idea.labels} effort={idea.effort} />
            <span class="meta">{idea.subject}</span>
          </div>
        {/each}
      </div>
    {/if}

    {#if dismissed.length > 0}
      <label class="dismissed-toggle" data-dismissed-toggle>
        <input type="checkbox" bind:checked={showDismissed} />
        Show dismissed <span class="count">{dismissed.length}</span>
      </label>
      {#if showDismissed}
        <div class="area-dismissed" data-area-dismissed>
          {#each dismissed as idea (idea.subject)}
            <div class="lrow" data-idea={idea.subject}>
              <span class="text">{idea.text || idea.subject}</span>
              <span class="meta" data-idea-reason>
                {idea.dismissed_reason}{idea.replaced_by ? ` → ${idea.replaced_by}` : ""}
              </span>
              <span class="meta">{idea.subject}</span>
            </div>
          {/each}
        </div>
      {/if}
    {/if}

  </section>
</div>
