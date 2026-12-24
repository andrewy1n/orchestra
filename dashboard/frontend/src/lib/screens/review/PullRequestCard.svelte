<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import GitPullRequest from "@lucide/svelte/icons/git-pull-request";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import MergeButton from "./MergeButton.svelte";
  import MergedGraph from "./MergedGraph.svelte";
  import { type CardModel, type MergeControl, MINUS } from "./reviewModel";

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

<section class="surface prc" data-phase-pr data-pr-tone={model.tone} data-pr-kind={model.kind} aria-label="Pull request">
  <div class="prl">
    <span class="pi" aria-hidden="true">
      {#if model.tone === "done"}<GitMerge size={22} />{:else}<GitPullRequest size={22} />{/if}
    </span>
    <div class="pt">
      {#if model.url}
        <a href={model.url} target="_blank" rel="noreferrer" data-phase-pr-badge>
          <b>{model.title}</b>{#if model.number !== null}{" "}<span>#{model.number}</span>{/if}
        </a>
      {:else}
        <span class="plain" data-phase-pr-badge>{model.title}</span>
      {/if}
      {#if model.facts.length || model.kind === "full"}
        <div class="facts" data-pr-facts>
          {#each model.facts as fact (fact.text)}
            <span class="fact" data-fact-tone={fact.tone}>
              {#if fact.icon === "ok"}<Check size={14} aria-hidden="true" />
              {:else if fact.icon === "x"}<X size={14} aria-hidden="true" />
              {:else if fact.icon === "run"}<span class="spin"><LoaderCircle size={14} aria-hidden="true" /></span>
              {:else if fact.icon === "merge"}<GitMerge size={14} aria-hidden="true" />
              {:else}<CircleDashed size={14} aria-hidden="true" />{/if}
              {fact.text}
            </span>
          {/each}
          {#if model.kind === "full"}
            <span class="fact size" data-pr-size>
              <i class="add">+{model.additions}</i><i class="del">{MINUS}{model.deletions}</i>
            </span>
          {/if}
        </div>
      {/if}
    </div>
    {#if model.control}
      <MergeButton control={model.control} {busy} {onact} />
    {/if}
  </div>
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
    --c: var(--stage-done);
    overflow: hidden;
  }

  .prc[data-pr-tone="run"] {
    --c: var(--build-warning);
  }

  .prc[data-pr-tone="bad"] {
    --c: var(--fail);
  }

  .prc[data-pr-tone="done"] {
    --c: var(--landed);
  }

  .prl {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 16px 18px;
  }

  .pi {
    display: grid;
    flex: none;
    place-items: center;
    width: 42px;
    height: 42px;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--c) 16%, transparent);
    color: var(--c);
  }

  .pt {
    display: grid;
    flex: 1;
    gap: 4px;
    min-width: 0;
  }

  .pt a,
  .plain {
    color: inherit;
    font-size: var(--text-base);
    line-height: 1.35;
    text-decoration: none;
    overflow-wrap: anywhere;
  }

  .pt a:hover b {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .pt a:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  .pt a b {
    font-weight: 650;
  }

  .pt a span {
    color: var(--text-muted);
    white-space: nowrap;
  }

  .plain {
    color: var(--text-muted);
  }

  .facts {
    display: flex;
    flex-wrap: wrap;
    gap: 3px 16px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .fact {
    --f: var(--text-muted);
    display: inline-flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
  }

  .fact :global(svg) {
    color: var(--f);
  }

  .fact[data-fact-tone="ok"] {
    --f: var(--stage-done-text);
  }

  .fact[data-fact-tone="run"] {
    --f: var(--build-warning);
  }

  .fact[data-fact-tone="bad"] {
    --f: var(--fail);
  }

  .fact[data-fact-tone="done"] {
    --f: var(--landed);
  }

  .size i {
    font-style: normal;
    font-variant-numeric: tabular-nums;
  }

  .add {
    color: var(--stage-done-text);
  }

  .del {
    color: var(--fail);
  }

  .spin {
    display: inline-flex;
    animation: spin 1.6s linear infinite;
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
    border-top: 1px solid var(--border);
    background: linear-gradient(
      180deg,
      color-mix(in oklab, var(--c) 9%, transparent),
      transparent 75%
    );
  }

  @keyframes spin {
    to {
      transform: rotate(1turn);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .spin {
      animation: none;
    }
  }

  @media (max-width: 620px) {
    .prl {
      flex-wrap: wrap;
    }

    .pt {
      flex-basis: calc(100% - 60px);
    }
  }
</style>
