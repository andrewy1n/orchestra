<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { review } from "$lib/state/review.svelte";
  import type { PhaseBlueprint, ProofView } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import { NO_CHECKS, NO_PACKET, proofModel } from "../phase/proofModel";
  import ChangeBars from "./ChangeBars.svelte";
  import CiBars from "./CiBars.svelte";
  import FindingsList from "./FindingsList.svelte";
  import { changeView, ciView, findingsView } from "./reviewModel";
  import ScreenPairs from "./ScreenPairs.svelte";
  import WalkthroughPlayer from "./WalkthroughPlayer.svelte";

  let {
    blueprint,
    proof,
    landed = "",
    effort,
    phase,
    linkCtx,
  }: {
    blueprint: PhaseBlueprint;
    proof: ProofView | null;
    landed?: string;
    effort: string;
    phase: string;
    linkCtx: RefContext | null;
  } = $props();

  const model = $derived(proofModel(blueprint, proof));
  const data = $derived(review.data);
  const checkTones = {
    ok: "text-[var(--stage-done-text)]",
    failure: "text-[var(--fail)]",
    neutral: "text-muted-foreground",
    warn: "text-[var(--warn)]",
  };
</script>

<div class="phase-sections" data-tab-review>
  {#if data === null}
    {#if review.error}
      <p class="error-note" role="alert" data-review-error>{review.error}</p>
    {:else}
      <p class="empty-note" role="status" data-review-loading>Loading review…</p>
    {/if}
  {:else}
    {#if data.github_state === "available"}
      <section class="surface merge" data-review-merge>
        <div class="viz">
          <CiBars view={ciView(data.checks ?? [])} />
          <ChangeBars view={changeView(data)} />
        </div>
      </section>
    {:else if data.github_state === "no-pull-request"}
      <p class="empty-note" data-review-no-pr>No pull request yet. CI and size appear after the phase lands.</p>
    {:else}
      <p class="empty-note" data-review-github>
        {data.github_state === "loading" ? "Loading GitHub data…" : "GitHub data is unavailable."}
        {#if data.github_error}{data.github_error}{/if}
      </p>
    {/if}
    <FindingsList view={findingsView(data)} />
    {#if data.media_state === "available" && data.media}
      <WalkthroughPlayer media={data.media} {effort} {phase} />
      <ScreenPairs media={data.media} {effort} {phase} />
    {:else if data.media_state === "unavailable"}
      <section class="media-note" data-review-media-unavailable>
        <SectionHeading title="Screens" />
        <p class="m-0 text-sm text-muted-foreground">The walkthrough and screens are unavailable for this head.</p>
      </section>
    {/if}
  {/if}
  {#if landed}
    <section data-outcome-landed>
      <SectionHeading title="What landed" />
      <MarkdownBlock body={landed} {linkCtx} />
    </section>
  {/if}
  <section>
    <SectionHeading><span data-proof-heading>{model.heading}</span></SectionHeading>
    {#if model.empty}
      <p class="m-0 text-sm text-muted-foreground" data-proof-empty>{NO_CHECKS}</p>
    {:else}
      <div class="surface proof-checks" data-proof-checks>
        {#each model.checks as check (check.name)}
          <span class="proof-check" data-check={check.name}>
            <span class="min-w-0 break-words">{check.name}</span>
            <b class={checkTones[check.tone]}>{check.label}</b>
          </span>
        {/each}
      </div>
    {/if}
  </section>
  <section>
    <SectionHeading><span data-packet-heading>{model.packet?.heading ?? "Proof Packet"}</span></SectionHeading>
    {#if model.packet}
      <p class="m-0 text-xs text-muted-foreground" data-packet-meta>{model.packet.meta}</p>
      {#each model.packet.sections as section (section.title)}
        <section class="min-w-0" data-packet-section={section.title}>
          <h4 class="mb-1 text-xs font-semibold text-muted-foreground">{section.title}</h4>
          <div class="min-w-0 max-w-full [&_pre]:max-h-96 [&_pre]:overflow-auto [&_pre]:whitespace-pre [&_pre]:break-normal">
            <MarkdownBlock body={section.body} {linkCtx} />
          </div>
        </section>
      {/each}
    {:else}
      <p class="m-0 text-sm text-muted-foreground" data-packet-empty>{NO_PACKET}</p>
    {/if}
  </section>
</div>

<style>
  .merge {
    overflow: hidden;
  }

  .viz {
    display: grid;
    grid-template-columns: 1.25fr 1fr;
  }

  .viz > :global(*) {
    padding: 20px 24px;
  }

  .viz > :global(* + *) {
    border-left: 1px solid var(--border);
  }

  .media-note {
    display: grid;
    gap: 12px;
  }

  @media (max-width: 620px) {
    .viz {
      grid-template-columns: minmax(0, 1fr);
    }

    .viz > :global(* + *) {
      border-top: 1px solid var(--border);
      border-left: 0;
    }

    .viz > :global(*) {
      padding-inline: 18px;
    }
  }
</style>
