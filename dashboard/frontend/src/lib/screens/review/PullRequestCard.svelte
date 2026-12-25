<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import GitPullRequest from "@lucide/svelte/icons/git-pull-request";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import CardRow from "$lib/parts/CardRow.svelte";
  import DiffSize from "$lib/parts/DiffSize.svelte";
  import Fact from "$lib/parts/Fact.svelte";
  import MergeButton from "./MergeButton.svelte";
  import MergedGraph from "./MergedGraph.svelte";
  import type { CardModel, MergeControl } from "./reviewModel";

  let {
    model,
    busy = false,
    error = "",
    onact,
  }: {
    model: CardModel;
    busy?: boolean;
    error?: string;
    onact: (control: MergeControl) => void;
  } = $props();
</script>

{#snippet pullRequestFacts()}
  <div class="contents" data-pr-facts>
    {#each model.facts as fact (fact.text)}
      <Fact tone={fact.tone}>
        {#snippet icon()}
          {#if fact.icon === "ok"}<Check size={14} aria-hidden="true" />
          {:else if fact.icon === "x"}<X size={14} aria-hidden="true" />
          {:else if fact.icon === "run"}<LoaderCircle class="animate-spin motion-reduce:animate-none" size={14} aria-hidden="true" />
          {:else if fact.icon === "merge"}<GitMerge size={14} aria-hidden="true" />
          {:else}<CircleDashed size={14} aria-hidden="true" />{/if}
        {/snippet}
        {fact.text}
      </Fact>
    {/each}
    {#if model.kind === "full"}
      <DiffSize additions={model.additions} deletions={model.deletions} />
    {/if}
  </div>
{/snippet}

<section class="surface prc" data-phase-pr data-pr-tone={model.tone} data-pr-kind={model.kind} aria-label="Pull request">
  <CardRow tone={model.tone} facts={model.facts.length || model.kind === "full" ? pullRequestFacts : undefined}>
    {#snippet icon()}
      {#if model.tone === "done"}<GitMerge size={22} />{:else}<GitPullRequest size={22} />{/if}
    {/snippet}
    {#snippet title()}
      {#if model.url}
        <a href={model.url} target="_blank" rel="noreferrer" data-phase-pr-badge>
          <b>{model.title}</b>{#if model.number !== null}{" "}<span>#{model.number}</span>{/if}
        </a>
      {:else}
        <span class="plain" data-phase-pr-badge>{model.title}</span>
      {/if}
    {/snippet}
    {#snippet action()}
      {#if model.control}<MergeButton control={model.control} {busy} {onact} />{/if}
    {/snippet}
  </CardRow>
  {#if error}
    <p class="note error" role="alert" data-merge-error>{error}</p>
  {:else if model.message}
    <p class="note" data-pr-message>{model.message}</p>
  {/if}
  {#if model.merged}
    <div class="done" data-pr-merged>
      <MergedGraph view={model.merged} />
    </div>
  {/if}
</section>

<style>
  .prc {
    overflow: hidden;
  }

  .note {
    margin: 0;
    padding: 0 18px 14px;
    color: var(--text-muted);
    font-size: var(--text-sm);
    overflow-wrap: anywhere;
  }

  .note.error {
    color: var(--fail);
  }

  .done {
    --c: var(--landed);
    border-top: 1px solid var(--border);
    background: linear-gradient(
      180deg,
      color-mix(in oklab, var(--c) 9%, transparent),
      transparent 75%
    );
  }
</style>
