<script lang="ts">
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import type { ArtifactHistoryRevision } from "../../../api-types";
  import { effortHref, phaseHref } from "../../../detail";
  import { artifactHref } from "../../../router";
  import ArtifactPreview from "./ArtifactPreview.svelte";
  import { recordedDate } from "./libraryModel";

  let { subject, revision, latest, history }: {
    subject: string;
    revision: ArtifactHistoryRevision;
    latest: ArtifactHistoryRevision;
    history: ArtifactHistoryRevision[];
  } = $props();

  let selection = $state<string[]>([]);
  const selected = $derived(history.filter((entry) => selection.includes(entry.summary.id))
    .sort((left, right) => left.ordinal - right.ordinal));

  const base = $derived(selected[0]);
  const head = $derived(selected[1]);

  function toggle(id: string, checked: boolean): void {
    selection = checked ? [...selection, id] : selection.filter((value) => value !== id);
  }
</script>

<header>
  <h1 class="text-xl font-semibold">{revision.summary.title}</h1>
  <a class="text-sm underline" href={artifactHref(subject, revision.summary.id)}>Revision r{revision.ordinal}</a>
</header>

{#if revision.summary.id !== latest.summary.id}
  <div class="flex flex-wrap gap-x-4 gap-y-1 rounded-lg border border-border bg-card p-3 text-sm" role="status">
    <span>You are viewing r{revision.ordinal}. A newer revision exists.</span>
    <a class="underline" href={artifactHref(subject)}>Open latest r{latest.ordinal}</a>
    <a class="underline" href={artifactHref(subject, "compare", revision.summary.id, latest.summary.id)}>Compare r{revision.ordinal} with r{latest.ordinal}</a>
  </div>
{/if}

<div class="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(300px,340px)]">
  <div class="min-w-0 rounded-lg border border-border bg-card p-3">
    {#key revision.summary.id}
      <ArtifactPreview artifact={artifactPreview(revision.summary)} />
    {/key}
  </div>
  <div class="min-w-0 space-y-3">
    <section class="rounded-lg border border-border bg-card p-3">
      <h2 class="mb-2 font-semibold">Revisions</h2>
      <table class="w-full text-left text-xs">
        <thead class="bg-muted">
          <tr><th scope="col" class="p-1"><span class="sr-only">Select for comparison</span></th><th scope="col" class="p-1">Rev</th><th scope="col" class="p-1">Recorded</th><th scope="col" class="p-1">Bytes</th><th scope="col" class="p-1"><span class="sr-only">Status</span></th></tr>
        </thead>
        <tbody>
          {#each history as entry (entry.summary.id)}
            {@const current = entry.summary.id === revision.summary.id}
            <tr class="border-b border-border" class:bg-muted={current}>
              <td class="p-1">
                <input type="checkbox" aria-label={`Compare r${entry.ordinal}`} checked={selection.includes(entry.summary.id)}
                  disabled={selected.length >= 2 && !selection.includes(entry.summary.id)}
                  onchange={(event) => toggle(entry.summary.id, event.currentTarget.checked)} />
              </td>
              <td class="p-1"><a class="underline" aria-current={current ? "page" : undefined} href={artifactHref(subject, entry.summary.id)}>r{entry.ordinal}</a></td>
              <td class="p-1">{recordedDate(entry.summary.recorded_at)}</td>
              <td class="p-1">{entry.summary.byte_count.toLocaleString()}</td>
              <td class="p-1">
                <div class="flex flex-wrap gap-1">
                  {#if entry.latest}<span class="rounded border border-current px-1">Latest</span>{/if}
                  {#if entry.pinned_by.length}<span class="rounded border border-current px-1">Pinned</span>{/if}
                  {#if !entry.content_changed}<span>Links only</span>{/if}
                </div>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
      {#if base && head}
        <a class="mt-2 inline-block rounded-md border border-border px-2 py-1 text-sm underline" href={artifactHref(subject, "compare", base.summary.id, head.summary.id)}>Compare selected</a>
      {:else}
        <button type="button" disabled class="mt-2 rounded-md border border-border px-2 py-1 text-sm text-muted-foreground">Compare selected</button>
      {/if}
    </section>
    <section class="rounded-lg border border-border bg-card p-3">
      <h2 class="mb-2 font-semibold">Used by</h2>
      <ul class="divide-y divide-border">
        {#each revision.pinned_by as pin (pin.phase)}
          <li class="py-1"><a class="underline" href={phaseHref(pin.effort, pin.phase, "contract")}>{pin.phase}</a><p class="text-xs text-muted-foreground">Contract pins r{revision.ordinal}</p></li>
        {/each}
        {#each revision.efforts as effort (effort)}
          <li class="py-1"><a class="underline" href={effortHref(effort)}>{effort}</a><p class="text-xs text-muted-foreground">Effort</p></li>
        {/each}
        {#each revision.phases as phase (phase)}
          <li class="py-1">{phase}<p class="text-xs text-muted-foreground">Phase</p></li>
        {/each}
        {#each revision.ideas as idea (idea)}
          <li class="py-1">{idea}<p class="text-xs text-muted-foreground">Idea</p></li>
        {/each}
      </ul>
      {#if !(revision.pinned_by.length || revision.efforts.length || revision.phases.length || revision.ideas.length)}
        <p class="text-sm text-muted-foreground">No links for this revision.</p>
      {/if}
    </section>
  </div>
</div>
