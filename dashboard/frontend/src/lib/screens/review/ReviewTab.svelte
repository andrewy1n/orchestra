<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import User from "@lucide/svelte/icons/user";
  import X from "@lucide/svelte/icons/x";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import { reviewSample } from "$lib/parts/loading/samples";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { review } from "$lib/state/review.svelte";
  import type { PhaseReviewResponse, ProofView } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import ReviewLaunch from "../environment/ReviewLaunch.svelte";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import ChangeMap from "./ChangeMap.svelte";
  import ChangeRow from "./ChangeRow.svelte";
  import ChecksRow from "./ChecksRow.svelte";
  import DemoStage from "./DemoStage.svelte";
  import FindingsList from "./FindingsList.svelte";
  import GateReceipt from "./GateReceipt.svelte";
  import ReviewVerdict from "./ReviewVerdict.svelte";
  import "./review.css";
  import type { ActionFailure, FindingsView, RowTone } from "./reviewModel";
  import {
    changeView,
    checksDetail,
    diffTotals,
    findingsView,
    landingRow,
    reviewTone,
    verdictView,
  } from "./reviewModel";
  import ScreenPairs from "./ScreenPairs.svelte";
  import TourStage from "./TourStage.svelte";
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

  const failure: ActionFailure | null = $derived(
    review.actionError && review.actionErrorAction
      ? {
          action: review.actionErrorAction,
          message: review.actionError,
          status: review.actionErrorStatus,
        }
      : null,
  );

  function sections(data: PhaseReviewResponse) {
    return {
      findings: findingsView(data),
      change: changeView(data),
      totals: diffTotals(data.diff ?? []),
      verdict: verdictView(data, failure),
      landing: landingRow(data, failure),
    };
  }
</script>

{#snippet reviewRow(view: FindingsView, tone: RowTone)}
  <details
    class="ledger-row"
    data-tone={tone}
    data-review-review
    open={view.items.length > 0}
  >
    <summary class="ledger-head">
      <span class="state">
        {#if tone === "ok"}
          <Check size={20} aria-hidden="true" />
        {:else if tone === "bad"}
          <X size={20} aria-hidden="true" />
        {:else if tone === "run"}
          <LoaderCircle size={20} aria-hidden="true" />
        {:else}
          <CircleDashed size={20} aria-hidden="true" />
        {/if}
      </span>
      <span class="name">Review</span>
      <span class="outcome">
        <b data-review-result>{view.heading}</b>
      </span>
      <ChevronRight class="chev" size={16} aria-hidden="true" />
    </summary>
    <div class="ledger-evidence">
      <FindingsList view={view} />
    </div>
  </details>
{/snippet}

<div class="phase-sections" data-tab-review>
  {#if review.data === null && review.error}
    <p class="error-note" role="alert" data-review-error>{review.error}</p>
    <div class="surface ledger">
      <ReviewLaunch {effort} {phase} />
    </div>
  {:else}
    <Loadable data={review.data} sample={reviewSample} label="review">
      {#snippet children(data)}
        {@const { findings, change, totals, verdict, landing } = sections(data)}
        <div class="phase-sections">
          {#if data.github_state === "available"}
            <ReviewVerdict view={verdict} />
            <div class="surface ledger" data-review-ledger>
              <ChecksRow detail={checksDetail(data.checks ?? [])} />
              {@render reviewRow(findings, reviewTone(data))}
              {#if change.note}
                <div class="ledger-row info" data-tone={change.noteTone} data-review-mergeable>
                  <span class="state"><GitBranch size={20} aria-hidden="true" /></span>
                  <span class="name">Mergeable</span>
                  <span class="outcome"><b>{change.note}</b></span>
                  <span></span>
                </div>
              {/if}
              <ChangeRow view={change} additions={totals.additions} deletions={totals.deletions} />
              <div class="ledger-row info" data-tone={landing.tone} data-review-landing>
                <span class="state">
                  {#if landing.icon === "click"}
                    <User size={20} aria-hidden="true" />
                  {:else if landing.icon === "merge"}
                    <GitMerge size={20} aria-hidden="true" />
                  {:else if landing.icon === "x"}
                    <X size={20} aria-hidden="true" />
                  {:else if landing.icon === "run"}
                    <LoaderCircle size={20} aria-hidden="true" />
                  {:else}
                    <CircleDashed size={20} aria-hidden="true" />
                  {/if}
                </span>
                <span class="name">Landing</span>
                <span class="outcome">
                  <b>{landing.label}</b>
                  {#if landing.note}<span>{landing.note}</span>{/if}
                </span>
                <span></span>
              </div>
              <ReviewLaunch {effort} {phase} />
            </div>
          {:else}
            {#if data.github_state === "no-pull-request"}
              <p class="empty-note" data-review-no-pr>No pull request yet. CI and size appear after the phase lands.</p>
            {:else}
              {#if data.github_state === "loading"}
                <div data-review-github><LoadingLines label="GitHub data" lines={2} card /></div>
              {:else}
                <p class="empty-note" data-review-github>
                  GitHub data is unavailable.
                  {#if data.github_error}{data.github_error}{/if}
                </p>
              {/if}
            {/if}
            <div class="surface ledger" data-review-ledger>
              {@render reviewRow(findings, reviewTone(data))}
              <ReviewLaunch {effort} {phase} />
            </div>
          {/if}
          {#if data.tour_state === "available" && data.tour}
            {#key data.tour.digest}
              <TourStage tour={data.tour} {effort} {phase} />
            {/key}
          {:else if data.tour_state === "unavailable"}
            <p class="empty-note" data-review-tour-unavailable>The tour is unavailable for this revision.</p>
          {/if}
          {#if data.demo_state === "available" && data.demos}
            {#key data.demos.digest}
              <DemoStage demos={data.demos} />
            {/key}
          {:else if data.demo_state === "unavailable"}
            <p class="empty-note" data-review-demo-unavailable>Demos are unavailable for this revision.</p>
          {/if}
          {#if data.media_state === "available" && data.media}
            {#if data.tour_state === "available" && data.tour}
              <section class="section" data-review-other-screens>
                <SectionHeading title="Other screens that changed" />
                <ScreenPairs media={data.media} {effort} {phase} allowUnchanged={false} />
              </section>
            {:else}
              <section class="section" data-review-ui-changes>
                <SectionHeading title="UI changes" />
                {#if data.media.video}
                  <WalkthroughPlayer media={data.media} {effort} {phase} />
                {/if}
                <ScreenPairs media={data.media} {effort} {phase} />
              </section>
            {/if}
          {:else if data.media_state === "unavailable"}
            <section class="media-note" data-review-media-unavailable>
              <SectionHeading title="UI changes" />
              <p class="m-0 text-sm text-muted-foreground">The walkthrough and screens are unavailable for this head.</p>
            </section>
          {/if}
        </div>
      {/snippet}
    </Loadable>
  {/if}
  {#if landed}
    <section data-outcome-landed>
      <SectionHeading title="What landed" />
      <MarkdownBlock body={landed} {linkCtx} />
    </section>
  {/if}
  {#if review.data?.change_map?.length}
    <ChangeMap areas={review.data.change_map} />
  {/if}
  <GateReceipt audit={review.data?.audit ?? null} {proof} {linkCtx} />
</div>

<style>
  .section {
    display: grid;
    gap: 16px;
    min-width: 0;
  }

  .media-note {
    display: grid;
    gap: 12px;
  }
</style>
