<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { review } from "$lib/state/review.svelte";
  import type { ProofView } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import ReviewLaunch from "../environment/ReviewLaunch.svelte";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import ChangeBars from "./ChangeBars.svelte";
  import ChangeMap from "./ChangeMap.svelte";
  import CiBars from "./CiBars.svelte";
  import DemoStage from "./DemoStage.svelte";
  import FindingsList from "./FindingsList.svelte";
  import GateReceipt from "./GateReceipt.svelte";
  import { changeView, ciView, findingsView } from "./reviewModel";
  import ScreenPairs from "./ScreenPairs.svelte";
  import WalkthroughPlayer from "./WalkthroughPlayer.svelte";

  let {
    proof,
    landed = "",
    effort,
    phase,
    linkCtx,
  }: {
    proof: ProofView | null;
    landed?: string;
    effort: string;
    phase: string;
    linkCtx: RefContext | null;
  } = $props();

  const data = $derived(review.data);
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
    <ReviewLaunch {effort} {phase} />
    <FindingsList view={findingsView(data)} />
    {#if data.demo_state === "available" && data.demos}
      {#key data.demos.digest}
        <DemoStage demos={data.demos} />
      {/key}
    {:else if data.demo_state === "unavailable"}
      <p class="empty-note" data-review-demo-unavailable>Demos are unavailable for this revision.</p>
    {/if}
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
  {#if data === null}
    <ReviewLaunch {effort} {phase} />
  {/if}
  {#if landed}
    <section data-outcome-landed>
      <SectionHeading title="What landed" />
      <MarkdownBlock body={landed} {linkCtx} />
    </section>
  {/if}
  {#if data?.change_map?.length}
    <ChangeMap areas={data.change_map} />
  {/if}
  <GateReceipt audit={data?.audit ?? null} {proof} {linkCtx} />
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
