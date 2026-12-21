<script lang="ts">
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import type { ArtifactCompareResponse, ArtifactHistoryRevision } from "../../../api-types";
  import { artifactHref } from "../../../router";
  import ArtifactPreview from "./ArtifactPreview.svelte";

  let { comparison, base, head }: {
    comparison: ArtifactCompareResponse;
    base: ArtifactHistoryRevision;
    head: ArtifactHistoryRevision;
  } = $props();
  let sideBySide = $state(false);
  const visual = $derived(comparison.mode === "visual" || sideBySide);
  const prefixes = { context: " ", add: "+", remove: "-" };
</script>

<h1 class="text-xl font-semibold">Compare r{base.ordinal} with r{head.ordinal}</h1>
<div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
  {#each [base, head] as entry}
    <span><a class="underline" href={artifactHref(comparison.subject, entry.summary.id)}>r{entry.ordinal}</a>, {entry.summary.byte_count.toLocaleString()} bytes</span>
  {/each}
</div>
{#if comparison.identical}
  <p>No content change</p>
{:else}
  {#if comparison.mode === "text"}
    <div class="flex flex-wrap items-center gap-3">
      <fieldset class="inline-flex overflow-hidden rounded-md border border-border" aria-label="Comparison view">
        <button type="button" class="px-3 py-2 aria-pressed:bg-muted" aria-pressed={!visual} onclick={() => (sideBySide = false)}>Source diff</button>
        <button type="button" class="px-3 py-2 aria-pressed:bg-muted" aria-pressed={visual} onclick={() => (sideBySide = true)}>Side by side</button>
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
  .added { background: color-mix(in srgb, #278843 18%, var(--color-card)); }
  .removed { background: color-mix(in srgb, #c14b4b 18%, var(--color-card)); }
</style>
