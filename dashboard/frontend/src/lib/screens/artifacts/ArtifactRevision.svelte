<script lang="ts">
  import GitCompare from "@lucide/svelte/icons/git-compare";
  import PanelRight from "@lucide/svelte/icons/panel-right";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import type { ArtifactHistoryRevision } from "../../../api-types";
  import { effortHref, phaseHref } from "../../../detail";
  import { ideaHref } from "../../../ideas";
  import { artifactHref } from "../../../router";
  import ArtifactPreview from "./ArtifactPreview.svelte";
  import { recordedDate, revisionLabel } from "./libraryModel";

  let { subject, revision, latest, history }: {
    subject: string;
    revision: ArtifactHistoryRevision;
    latest: ArtifactHistoryRevision;
    history: ArtifactHistoryRevision[];
  } = $props();

  let details = $state(false);
  let panel = $state<HTMLElement>();
  $effect(() => panel?.scrollIntoView?.({ block: "nearest" }));
  const newestFirst = $derived([...history].sort((left, right) => right.ordinal - left.ordinal));
  const pair = $derived.by(() => {
    const older = newestFirst.find((entry) => entry.ordinal < revision.ordinal);
    if (older) return [older, revision] as const;
    const newer = newestFirst.findLast((entry) => entry.ordinal > revision.ordinal);
    return newer ? ([revision, newer] as const) : undefined;
  });
  const compareLabel = $derived(pair ? `Compare r${pair[0].ordinal} with r${pair[1].ordinal}` : "No other revision to compare");
  const unlinked = $derived(
    !(revision.pinned_by.length || revision.efforts.length || revision.phases.length || revision.ideas.length),
  );

  function open(id: string): void {
    window.location.hash = id === latest.summary.id ? artifactHref(subject) : artifactHref(subject, id);
  }
</script>

{#snippet lead()}
  <h1 class="min-w-0 font-semibold">{revision.summary.title}</h1>
  <select class="control" aria-label="Revision"
    value={revision.summary.id} onchange={(event) => open(event.currentTarget.value)}>
    {#each newestFirst as entry (entry.summary.id)}
      <option value={entry.summary.id}>{revisionLabel(entry)}</option>
    {/each}
  </select>
  {#if revision.summary.id !== latest.summary.id}
    <Status role="status">Not latest</Status>
  {/if}
{/snippet}

{#snippet actions()}
  {#if pair}
    <a class="icon-button" title={compareLabel}
      href={artifactHref(subject, "compare", pair[0].summary.id, pair[1].summary.id)}><GitCompare size={16} aria-hidden="true" /><span class="sr-only">{compareLabel}</span></a>
  {:else}
    <button type="button" class="icon-button" aria-label={compareLabel} title={compareLabel} disabled><GitCompare size={16} aria-hidden="true" /></button>
  {/if}
  <button type="button" class="icon-button" aria-label="Details" title="Details" aria-pressed={details}
    onclick={() => (details = !details)}><PanelRight size={16} aria-hidden="true" /></button>
{/snippet}

<div class="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
  <div class="flex h-[70vh] min-w-0 flex-none flex-col lg:h-auto lg:min-h-[24rem] lg:flex-1">
    <ArtifactPreview artifact={artifactPreview(revision.summary)} fill {lead} {actions} />
  </div>
  {#if details}
    <aside bind:this={panel} class="shrink-0 space-y-7 overflow-auto text-sm lg:w-64" aria-label="Details">
      <section>
        <SectionHeading title="Used by" />
        <ul>
          {#each revision.pinned_by as pin (pin.phase)}
            <li class="py-1"><a class="hover:underline" href={phaseHref(pin.effort, pin.phase, "contract")}>{pin.phase}</a><p class="text-xs text-muted-foreground">Contract pins r{revision.ordinal}</p></li>
          {/each}
          {#each revision.efforts as effort (effort)}
            <li class="py-1"><a class="hover:underline" href={effortHref(effort)}>{effort}</a><p class="text-xs text-muted-foreground">Effort</p></li>
          {/each}
          {#each revision.phases as phase (phase)}
            <li class="py-1">{phase}<p class="text-xs text-muted-foreground">Phase</p></li>
          {/each}
          {#each revision.ideas as idea (idea)}
            <li class="py-1"><a class="hover:underline" href={ideaHref(idea)}>{idea}</a><p class="text-xs text-muted-foreground">Idea</p></li>
          {/each}
        </ul>
        {#if unlinked}
          <p class="text-muted-foreground">No links for this revision.</p>
        {/if}
      </section>
      <section>
        <SectionHeading title="Revision r{revision.ordinal}" />
        <p class="text-xs text-muted-foreground">{recordedDate(revision.summary.recorded_at)}</p>
        <p class="text-xs text-muted-foreground">{revision.summary.byte_count.toLocaleString()} bytes</p>
        {#if !revision.content_changed}
          <p class="text-xs text-muted-foreground">Only the links changed.</p>
        {/if}
        <a class="text-xs hover:underline" href={artifactHref(subject, revision.summary.id)}>Link to this revision</a>
      </section>
    </aside>
  {/if}
</div>
