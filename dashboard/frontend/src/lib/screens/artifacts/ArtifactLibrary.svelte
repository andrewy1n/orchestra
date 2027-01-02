<script lang="ts">
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import List from "@lucide/svelte/icons/list";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { librarySample } from "$lib/parts/loading/samples";
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import type { ArtifactLibraryEntry, ArtifactLibraryResponse } from "../../../api-types";
  import { artifactHref } from "../../../router";
  import ArtifactPeek from "./ArtifactPeek.svelte";
  import ArtifactThumb from "./ArtifactThumb.svelte";
  import { contextLabels, filterLibrary, formatLabels, libraryFilters, libraryHref, recordedDate, sharedTitleContext } from "./libraryModel";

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
  function shown(list: ArtifactLibraryResponse) {
    return {
      contexts: sharedTitleContext(list),
      visible: entries ? filterLibrary(list, filters) : list,
    };
  }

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

{#snippet name(entry: ArtifactLibraryEntry, className: string)}
  <LinkPeek side="right" wide>
    {#snippet trigger(props)}
      <a {...props} class={className} href={artifactHref(entry.subject)}>{entry.latest.title}</a>
    {/snippet}
    <ArtifactPeek {entry} />
  </LinkPeek>
{/snippet}

<h1>Artifacts</h1>
<div class="flex flex-wrap items-center gap-2 text-sm">
  <input class="control min-w-0 flex-[1_1_14rem]"
    type="search" aria-label="Search artifacts" placeholder="Search title, subject or links"
    value={filters.q} oninput={(event) => update({ q: event.currentTarget.value }, true)} />
  <select class="control" aria-label="Format" value={filters.format} onchange={(event) => update({ format: event.currentTarget.value })}>
    <option value="">All formats</option>
    {#each Object.entries(formatLabels) as [value, label] (value)}
      <option {value}>{label}</option>
    {/each}
  </select>
  <select class="control" aria-label="Context" value={filters.context} onchange={(event) => update({ context: event.currentTarget.value, contextSubject: "" })}>
    <option value="">Any context</option>
    {#each Object.entries(contextLabels) as [value, label] (value)}
      <option {value}>{label}</option>
    {/each}
  </select>
  {#if ["idea", "effort", "phase"].includes(filters.context)}
    <select class="control min-w-0" aria-label="Linked subject" value={filters.contextSubject} onchange={(event) => update({ contextSubject: event.currentTarget.value })}>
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
{:else}
  <Loadable data={entries} sample={librarySample} label="artifacts">
    {#snippet children(list)}
      {@const { contexts, visible } = shown(list)}
      {#if !visible.length}
        <p>{list.length ? "No artifacts match these filters." : "No artifacts have been published."}</p>
      {:else if filters.view === "gallery"}
        <div class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,150px),1fr))] gap-3 md:grid-cols-[repeat(auto-fill,minmax(220px,1fr))] md:gap-3.5">
          {#each visible as entry (entry.subject)}
            <article class="surface artifact-card">
              <ArtifactThumb artifact={artifactPreview(entry.latest)} />
              <div class="space-y-1 px-4.5 pt-3.5 pb-4">
                {@render name(entry, "font-semibold after:absolute after:inset-0")}
                {#if contexts.get(entry.subject)}<p class="text-xs text-muted-foreground" data-artifact-context>{contexts.get(entry.subject)}</p>{/if}
                <div class="flex flex-wrap justify-between gap-x-2 text-xs text-muted-foreground">
                  <span class="uppercase">{entry.latest.format}</span>
                  <time datetime={entry.latest.recorded_at}>{recordedDate(entry.latest.recorded_at)}</time>
                </div>
              </div>
            </article>
          {/each}
        </div>
      {:else}
        <div class="surface overflow-hidden">
          <table class="w-full table-fixed text-left">
            <thead class="surface-band text-xs">
              <tr><th class="w-1/2 p-2 sm:w-2/5">Title</th><th class="p-2">Format</th><th class="hidden p-2 sm:table-cell">Context</th><th class="p-2">Revisions</th><th class="hidden p-2 sm:table-cell">Updated</th></tr>
            </thead>
            <tbody>
              {#each visible as entry (entry.subject)}
                <tr>
                  <td class="p-2">{@render name(entry, "hover:underline")}{#if contexts.get(entry.subject)}<span class="block text-xs text-muted-foreground" data-artifact-context>{contexts.get(entry.subject)}</span>{/if}</td>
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
    {/snippet}
  </Loadable>
{/if}
