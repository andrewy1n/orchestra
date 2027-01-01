<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import User from "@lucide/svelte/icons/user";
  import X from "@lucide/svelte/icons/x";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { review } from "$lib/state/review.svelte";
  import type { ProofView } from "../../../api-types";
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
  const findings = $derived(data ? findingsView(data) : null);
  const change = $derived(data ? changeView(data) : null);
  const totals = $derived(data ? diffTotals(data.diff ?? []) : null);
  const landing = $derived(data ? landingRow(data) : null);
  const mergeableTone = $derived(
    change?.note === "Conflicts with main"
      ? "bad"
      : change?.note === "Mergeability is unavailable"
        ? "dim"
        : "ok",
  );
</script>

<div class="phase-sections" data-tab-review>
  {#if data === null}
    {#if review.error}
      <p class="error-note" role="alert" data-review-error>{review.error}</p>
    {:else}
      <p class="empty-note" role="status" data-review-loading>Loading review…</p>
    {/if}
    <div class="surface ledger">
      <ReviewLaunch {effort} {phase} />
    </div>
  {:else}
    {#if data.github_state === "available" && findings && change && totals && landing}
      <ReviewVerdict view={verdictView(data)} />
      <div class="surface ledger" data-review-ledger>
        <ChecksRow detail={checksDetail(data.checks ?? [])} />
        <details
          class="ledger-row"
          data-tone={reviewTone(data)}
          data-review-review
          open={findings.items.length > 0}
        >
          <summary class="ledger-head">
            <span class="state">
              {#if reviewTone(data) === "ok"}
                <Check size={20} aria-hidden="true" />
              {:else if reviewTone(data) === "bad"}
                <X size={20} aria-hidden="true" />
              {:else if reviewTone(data) === "run"}
                <LoaderCircle size={20} aria-hidden="true" />
              {:else}
                <CircleDashed size={20} aria-hidden="true" />
              {/if}
            </span>
            <span class="name">Review</span>
            <span class="outcome">
              <b data-review-result>{findings.heading}</b>
            </span>
            <ChevronRight class="chev" size={16} aria-hidden="true" />
          </summary>
          <div class="ledger-evidence">
            <FindingsList view={findings} />
          </div>
        </details>
        {#if change.note}
          <div class="ledger-row info" data-tone={mergeableTone} data-review-mergeable>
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
    {:else if data.github_state === "no-pull-request"}
      <p class="empty-note" data-review-no-pr>No pull request yet. CI and size appear after the phase lands.</p>
      <div class="surface ledger">
        <ReviewLaunch {effort} {phase} />
      </div>
    {:else}
      <p class="empty-note" data-review-github>
        {data.github_state === "loading" ? "Loading GitHub data…" : "GitHub data is unavailable."}
        {#if data.github_error}{data.github_error}{/if}
      </p>
      <div class="surface ledger">
        <ReviewLaunch {effort} {phase} />
      </div>
    {/if}
    {#if data.demo_state === "available" && data.demos}
      {#key data.demos.digest}
        <DemoStage demos={data.demos} />
      {/key}
    {:else if data.demo_state === "unavailable"}
      <p class="empty-note" data-review-demo-unavailable>Demos are unavailable for this revision.</p>
    {/if}
    {#if data.media_state === "available" && data.media}
      <section class="section" data-review-ui-changes>
        <SectionHeading title="UI changes" />
        <WalkthroughPlayer media={data.media} {effort} {phase} />
        <ScreenPairs media={data.media} {effort} {phase} />
      </section>
    {:else if data.media_state === "unavailable"}
      <section class="media-note" data-review-media-unavailable>
        <SectionHeading title="UI changes" />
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
  {#if data?.change_map?.length}
    <ChangeMap areas={data.change_map} />
  {/if}
  <GateReceipt audit={data?.audit ?? null} {proof} {linkCtx} />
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
