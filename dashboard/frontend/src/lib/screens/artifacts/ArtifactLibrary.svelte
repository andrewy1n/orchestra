<script lang="ts">
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import List from "@lucide/svelte/icons/list";
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import type { ArtifactLibraryResponse } from "../../../api-types";
  import { artifactHref } from "../../../router";
  import ArtifactThumb from "./ArtifactThumb.svelte";
  import { contextLabels, filterLibrary, formatLabels, libraryFilters, libraryHref, recordedDate } from "./libraryModel";

  let { entries, error }: { entries?: ArtifactLibraryResponse; error?: string } = $props();

  const filters = $derived(libraryFilters(navigation.route.raw));
  const subjects = $derived([...new Set((entries ?? []).flatMap((entry) => {
    switch (filters.context) {
      case "idea": return entry.ideas;
      case "effort": return entry.efforts;
      case "phase": return entry.phases;
      default: return [];
    }
  }))].sort());
  const visible = $derived(filterLibrary(entries ?? [], filters));

  function update(change: Partial<ReturnType<typeof libraryFilters>>, replace = false): void {
    const href = libraryHref({ ...libraryFilters(window.location.hash), ...change });
    if (replace) {
      window.history.replaceState(window.history.state, "", href);
      navigation.reset();
    } else {
      window.location.hash = href;
    }
  }
</script>

<h1 class="text-xl font-semibold">Artifacts</h1>
<div class="flex flex-wrap items-center gap-2 text-sm">
  <input class="min-w-0 flex-[1_1_14rem] rounded-md border border-border bg-card px-3 py-1.5"
    type="search" aria-label="Search artifacts" placeholder="Search title, subject or links"
    value={filters.q} oninput={(event) => update({ q: event.currentTarget.value }, true)} />
  <select class="rounded-md border border-border bg-card p-1.5" aria-label="Format" value={filters.format} onchange={(event) => update({ format: event.currentTarget.value })}>
    <option value="">All formats</option>
    {#each Object.entries(formatLabels) as [value, label] (value)}
      <option {value}>{label}</option>
    {/each}
  </select>
  <select class="rounded-md border border-border bg-card p-1.5" aria-label="Context" value={filters.context} onchange={(event) => update({ context: event.currentTarget.value, contextSubject: "" })}>
    <option value="">Any context</option>
    {#each Object.entries(contextLabels) as [value, label] (value)}
      <option {value}>{label}</option>
    {/each}
  </select>
  {#if ["idea", "effort", "phase"].includes(filters.context)}
    <select class="min-w-0 max-w-full rounded-md border border-border bg-card p-1.5" aria-label="Linked subject" value={filters.contextSubject} onchange={(event) => update({ contextSubject: event.currentTarget.value })}>
      <option value="">All subjects</option>
      {#if filters.contextSubject && !subjects.includes(filters.contextSubject)}
        <option value={filters.contextSubject}>{filters.contextSubject}</option>
      {/if}
      {#each subjects as subject (subject)}
        <option value={subject}>{subject}</option>
      {/each}
    </select>
  {/if}
  <fieldset class="flex gap-1" aria-label="Layout">
    <button type="button" class="icon-button" aria-label="Gallery" title="Gallery" aria-pressed={filters.view === "gallery"} onclick={() => update({ view: "gallery" })}><LayoutGrid size={16} aria-hidden="true" /></button>
    <button type="button" class="icon-button" aria-label="List" title="List" aria-pressed={filters.view === "list"} onclick={() => update({ view: "list" })}><List size={16} aria-hidden="true" /></button>
  </fieldset>
</div>

{#if error}
  <p class="error-note" role="alert">Could not load artifacts. {error}</p>
{:else if !entries}
  <p role="status">Loading artifacts…</p>
{:else if !visible.length}
  <p>{entries.length ? "No artifacts match these filters." : "No artifacts have been published."}</p>
{:else if filters.view === "gallery"}
  <div class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,150px),1fr))] gap-3 md:grid-cols-[repeat(auto-fill,minmax(220px,1fr))]">
    {#each visible as entry (entry.subject)}
      <article class="relative min-w-0 overflow-hidden rounded-lg border border-border bg-card hover:border-muted-foreground focus-within:outline-2">
        <ArtifactThumb artifact={artifactPreview(entry.latest)} />
        <div class="space-y-1 p-3">
          <a class="font-semibold after:absolute after:inset-0" href={artifactHref(entry.subject)}>{entry.latest.title}</a>
          <div class="flex flex-wrap justify-between gap-x-2 text-xs text-muted-foreground">
            <span class="uppercase">{entry.latest.format}</span>
            <time datetime={entry.latest.recorded_at}>{recordedDate(entry.latest.recorded_at)}</time>
          </div>
        </div>
      </article>
    {/each}
  </div>
{:else}
  <div class="overflow-hidden rounded-lg border border-border bg-card">
    <table class="w-full table-fixed text-left">
      <thead class="bg-muted text-xs">
        <tr><th class="w-1/2 p-2 sm:w-2/5">Title</th><th class="p-2">Format</th><th class="hidden p-2 sm:table-cell">Context</th><th class="p-2">Revisions</th><th class="hidden p-2 sm:table-cell">Updated</th></tr>
      </thead>
      <tbody>
        {#each visible as entry (entry.subject)}
          <tr class="border-t border-border">
            <td class="p-2"><a class="hover:underline" href={artifactHref(entry.subject)}>{entry.latest.title}</a></td>
            <td class="whitespace-nowrap p-2 text-xs uppercase">{entry.latest.format}</td>
            <td class="hidden p-2 text-xs sm:table-cell">{[...entry.efforts, ...entry.phases, ...entry.ideas].join(", ") || "Unlinked"}</td>
            <td class="p-2">{entry.revision_count}</td>
            <td class="hidden p-2 text-xs sm:table-cell">{recordedDate(entry.latest.recorded_at)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{/if}
