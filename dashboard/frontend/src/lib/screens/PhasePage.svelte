<script lang="ts">
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { phaseSample } from "$lib/parts/loading/samples";
  import Status from "$lib/parts/Status.svelte";
  import { live } from "$lib/state/live.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import { md } from "$lib/state/refs";
  import { review } from "$lib/state/review.svelte";
  import { buildPhaseChrome } from "../../phaseChrome";
  import PhaseOrigins from "./PhaseOrigins.svelte";
  import BuildTab from "./phase/BuildTab.svelte";
  import ContractTab from "./phase/ContractTab.svelte";
  import PhaseBlockers from "./phase/PhaseBlockers.svelte";
  import PhaseLegacy from "./phase/PhaseLegacy.svelte";
  import PhaseNotes from "./phase/PhaseNotes.svelte";
  import PhaseStepper from "./phase/PhaseStepper.svelte";
  import PhaseTabBar from "./phase/PhaseTabBar.svelte";
  import PlanTab from "./phase/PlanTab.svelte";
  import PullRequestCard from "./review/PullRequestCard.svelte";
  import ReviewTab from "./review/ReviewTab.svelte";
  import { cardModel } from "./review/reviewModel";
  import SiblingMenu from "./SiblingMenu.svelte";

  const running = $derived(!!live.run(phase.page?.phase ?? ""));
  const sample = { detail: phaseSample.detail, chrome: buildPhaseChrome(phaseSample) };
  const answered = $derived(
    !phase.loading && phase.payload && phase.chrome
      ? { detail: phase.payload.detail, chrome: phase.chrome }
      : null,
  );
</script>

<div class="page phase-page" data-phase-page data-detail="phase">
  <SiblingMenu />
  {#if phase.error}
    <p class="error-note">{phase.error}</p>
  {:else if phase.loading || answered}
    <Loadable data={answered} {sample} label="phase" layout="phase-body">
      {#snippet children({ detail, chrome })}
        <header class="phase-head">
          <h1 data-phase-title>{chrome.title}</h1>
          <Status tone={chrome.stateTone} data-phase-state>{chrome.state}</Status>
          <PhaseOrigins origins={detail.origins} />
          {#if chrome.lead}
            <div class="phase-lead md" data-phase-lead>{@html md(chrome.lead, phase.linkCtx)}</div>
          {/if}
        </header>
        {#if detail.blueprint}
          <PullRequestCard
            model={cardModel(review.data, review.error, chrome.pr)}
            busy={review.acting}
            error={review.actionError}
            onact={(control) => review.act(control)}
          />
          <PhaseStepper chrome={chrome} {running} />
          {#if chrome.blockers && !running}
            <PhaseBlockers blockers={chrome.blockers} />
          {/if}
          <PhaseTabBar active={phase.activeTab} onselect={(tab) => phase.selectPhaseTab(tab)}>
            {#if phase.activeTab === "contract"}
              <ContractTab
                blueprint={detail.blueprint}
                effort={detail.effort}
                phase={detail.subject}
                linkCtx={phase.linkCtx}
              />
            {:else if phase.activeTab === "plan"}
              <PlanTab blueprint={detail.blueprint} linkCtx={phase.linkCtx} />
            {:else if phase.activeTab === "build"}
              <BuildTab blueprint={detail.blueprint} tasks={detail.tasks} phase={detail.subject} />
              {#if chrome.done}
                <PhaseNotes outcome={chrome.outcome} linkCtx={phase.linkCtx} />
              {/if}
            {:else}
              <svelte:boundary>
                <ReviewTab
                  proof={detail.proof}
                  landed={chrome.outcome?.landed ?? ""}
                  effort={detail.effort}
                  phase={detail.subject}
                  linkCtx={phase.linkCtx}
                />
                {#snippet failed(error)}
                  <p class="error-note" role="alert" data-review-error>
                    {error instanceof Error ? error.message : String(error)}
                  </p>
                {/snippet}
              </svelte:boundary>
            {/if}
          </PhaseTabBar>
        {:else}
          <PhaseLegacy
            body={detail.body}
            spec={detail.spec_body}
            design={detail.design_body}
            linkCtx={phase.linkCtx}
          />
        {/if}
      {/snippet}
    </Loadable>
  {/if}
</div>
