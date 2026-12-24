<script lang="ts">
  import Columns from "@lucide/svelte/icons/columns-2";
  import Diff from "@lucide/svelte/icons/diff";
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import type { ArtifactCompareResponse, ArtifactHistoryRevision } from "../../../api-types";
  import { artifactHref } from "../../../router";
  import ArtifactPreview from "./ArtifactPreview.svelte";
  import { revisionLabel } from "./libraryModel";

  let { comparison, base, head, history }: {
    comparison: ArtifactCompareResponse;
    base: ArtifactHistoryRevision;
    head: ArtifactHistoryRevision;
    history: ArtifactHistoryRevision[];
  } = $props();
  let sideBySide = $state(false);
  const visual = $derived(comparison.mode === "visual" || sideBySide);
  const prefixes = { context: " ", add: "+", remove: "-" };

  function compare(from: string, to: string): void {
    window.location.hash = artifactHref(comparison.subject, "compare", from, to);
  }
</script>

<h1 class="font-semibold">Compare r{base.ordinal} with r{head.ordinal}</h1>
<div class="flex flex-wrap items-center gap-2 text-xs">
  <select class="rounded-md border border-border bg-card px-2 py-1" aria-label="Base revision"
    value={base.summary.id} onchange={(event) => compare(event.currentTarget.value, head.summary.id)}>
    {#each history as entry (entry.summary.id)}
      <option value={entry.summary.id}>{revisionLabel(entry)}</option>
    {/each}
  </select>
  <span class="text-muted-foreground">to</span>
  <select class="rounded-md border border-border bg-card px-2 py-1" aria-label="Head revision"
    value={head.summary.id} onchange={(event) => compare(base.summary.id, event.currentTarget.value)}>
    {#each history as entry (entry.summary.id)}
      <option value={entry.summary.id}>{revisionLabel(entry)}</option>
    {/each}
  </select>
  <a class="hover:underline" href={artifactHref(comparison.subject, head.summary.id)}>Back to r{head.ordinal}</a>
</div>
{#if comparison.identical}
  <p>No content change</p>
{:else}
  {#if comparison.mode === "text"}
    <div class="flex flex-wrap items-center gap-3">
      <fieldset class="flex gap-1" aria-label="Comparison view">
        <button type="button" class="icon-button" aria-label="Source diff" title="Source diff" aria-pressed={!visual} onclick={() => (sideBySide = false)}><Diff size={16} aria-hidden="true" /></button>
        <button type="button" class="icon-button" aria-label="Side by side" title="Side by side" aria-pressed={visual} onclick={() => (sideBySide = true)}><Columns size={16} aria-hidden="true" /></button>
      </fieldset>
      <span class="text-sm text-muted-foreground">{comparison.added} added, {comparison.removed} removed</span>
    </div>
  {/if}
  {#if visual}
    <div class="grid gap-3 md:grid-cols-2">
      {#each [base, head] as entry}
        <section class="min-w-0 rounded-lg border border-border bg-card p-3">
          <h2 class="mb-2 font-semibold">{entry.summary.title}, r{entry.ordinal}</h2>
          <ArtifactPreview artifact={artifactPreview(entry.summary)} />
        </section>
      {/each}
    </div>
  {:else}
    <div class="overflow-hidden rounded-lg border border-border bg-card font-mono text-xs">
      {#each comparison.hunks as hunk (`${hunk.base_start}:${hunk.head_start}`)}
        <div class="bg-muted px-3 py-1">@@ -{hunk.base_start},{hunk.base_count} +{hunk.head_start},{hunk.head_count} @@</div>
        {#each hunk.lines as line}
          <div class="whitespace-pre-wrap px-3" class:added={line.kind === "add"} class:removed={line.kind === "remove"}>{prefixes[line.kind]} {line.text}</div>
        {/each}
      {/each}
    </div>
  {/if}
{/if}

<style>
  .added { background: color-mix(in srgb, var(--done) 18%, var(--color-card)); }
  .removed { background: color-mix(in srgb, var(--fail) 18%, var(--color-card)); }
</style>
