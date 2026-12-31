<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { AreaView } from "../../api-types";
  import { ideaHref, ideasHref } from "../../ideas";
  import IdeaMeta from "./IdeaMeta.svelte";

  let { area }: { area: AreaView } = $props();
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
</script>

<section class="grid gap-3" aria-label="Area ideas">
    <header class="area-ideas-head">
      <SectionHeading title="Ideas" count={open.length} />
      <a class="explorer-link" href={ideasHref(area.subject)}>Browse all</a>
    </header>
    {#if kinds.length > 0 || labels.length > 0}
      <div class="idea-filters" data-idea-filters>
        <select class="control" aria-label="Filter by kind" data-filter-kind bind:value={kindFilter}>
          <option value="">All kinds</option>
          {#each kinds as kind (kind)}<option value={kind}>{kind}</option>{/each}
        </select>
        <select class="control" aria-label="Filter by label" data-filter-label bind:value={labelFilter}>
          <option value="">All labels</option>
          {#each labels as label (label)}<option value={label}>{label}</option>{/each}
        </select>
      </div>
    {/if}
    {#if open.length === 0}
      <p class="empty-note">No open ideas.</p>
    {:else}
      <div class="surface surface-list" data-area-open>
        {#each open as idea (idea.subject)}
          <div class="lrow" data-idea={idea.subject}>
            <a class="text hover:underline" href={ideaHref(idea.subject)}>{idea.text || idea.subject}</a>
            <IdeaMeta kind={idea.kind} labels={idea.labels} effort={idea.effort} />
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
        <div class="surface surface-list" data-area-dismissed>
          {#each dismissed as idea (idea.subject)}
            <div class="lrow" data-idea={idea.subject}>
              <a class="text hover:underline" href={ideaHref(idea.subject)}>{idea.text || idea.subject}</a>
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

<style>
  .area-ideas-head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px 12px;
  }

  .idea-filters {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }

  .dismissed-toggle {
    display: flex;
    gap: 6px;
    align-items: center;
    margin-top: 12px;
  }
</style>
