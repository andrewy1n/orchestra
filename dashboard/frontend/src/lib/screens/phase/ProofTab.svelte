<script lang="ts">
  import type { PhaseBlueprint, Progress, ProofView } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "./MarkdownBlock.svelte";
  import { NO_CHECKS, NO_PACKET, proofModel } from "./proofModel";

  let {
    blueprint,
    progress,
    proof,
    linkCtx,
  }: {
    blueprint: PhaseBlueprint;
    progress: Progress | null;
    proof: ProofView | null;
    linkCtx: RefContext | null;
  } = $props();

  const model = $derived(proofModel(blueprint, progress, proof));
  const checkTones = {
    ok: "text-[var(--done)]",
    failure: "text-[var(--fail)]",
    neutral: "text-muted-foreground",
    warn: "text-[var(--warn)]",
  };
  const prTones = {
    ok: "text-[var(--done)] bg-[var(--ok-bg)]",
    warn: "text-[var(--warn)] bg-[var(--warn-bg)]",
    bad: "text-[var(--fail)] bg-[var(--fail-bg)]",
    merged: "text-[var(--merged)] bg-[var(--merged-bg)]",
    dim: "text-muted-foreground",
  };
</script>

<div class="min-w-0" data-tab-proof>
  <h2 class="mb-2 text-sm font-semibold" data-proof-heading>{model.heading}</h2>
  {#if model.empty}
    <p class="m-0 text-sm text-muted-foreground" data-proof-empty>{NO_CHECKS}</p>
  {:else}
    <div class="grid grid-cols-[repeat(auto-fill,minmax(190px,1fr))] gap-1 text-xs" data-proof-checks>
      {#each model.checks as check (check.name)}
        <span class="flex min-w-0 justify-between gap-1.5 rounded-[5px] border px-1.5 py-0.5" data-check={check.name}>
          <span class="min-w-0 break-words">{check.name}</span>
          <b class={checkTones[check.tone]}>{check.label}</b>
        </span>
      {/each}
    </div>
  {/if}
  <h3 class="mb-1.5 mt-3.5 text-sm font-semibold">Pull request</h3>
  <p class="m-0 text-sm" data-proof-pr>
    {#if model.pr.url}
      <a class="rounded-full border px-2.5 text-xs font-semibold {prTones[model.pr.tone]}" href={model.pr.url}>{model.pr.label}</a>
    {:else}
      <span class="text-muted-foreground">{model.pr.label}</span>
    {/if}
  </p>
  <h3 class="mb-1 mt-3.5 text-sm font-semibold" data-packet-heading>{model.packet?.heading ?? "Proof Packet"}</h3>
  {#if model.packet}
    <p class="m-0 mb-2 text-xs text-muted-foreground" data-packet-meta>{model.packet.meta}</p>
    {#each model.packet.sections as section (section.title)}
      <section class="mb-3 min-w-0" data-packet-section={section.title}>
        <h4 class="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{section.title}</h4>
        <div class="min-w-0 max-w-full [&_pre]:max-h-96 [&_pre]:overflow-auto [&_pre]:whitespace-pre [&_pre]:break-normal">
          <MarkdownBlock body={section.body} {linkCtx} />
        </div>
      </section>
    {/each}
  {:else}
    <p class="m-0 text-sm text-muted-foreground" data-packet-empty>{NO_PACKET}</p>
  {/if}
</div>
