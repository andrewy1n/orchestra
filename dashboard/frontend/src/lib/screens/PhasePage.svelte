<script lang="ts">
  import LoadingSkeleton from "$lib/parts/LoadingSkeleton.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import { md } from "$lib/state/refs";
  import BuildTab from "./phase/BuildTab.svelte";
  import ContractTab from "./phase/ContractTab.svelte";
  import PhaseBlockers from "./phase/PhaseBlockers.svelte";
  import PhaseLegacy from "./phase/PhaseLegacy.svelte";
  import PhaseNotes from "./phase/PhaseNotes.svelte";
  import PhasePrBadge from "./phase/PhasePrBadge.svelte";
  import PhaseStepper from "./phase/PhaseStepper.svelte";
  import PhaseTabBar from "./phase/PhaseTabBar.svelte";
  import PlanTab from "./phase/PlanTab.svelte";
  import ProofTab from "./phase/ProofTab.svelte";
</script>

<div class="page phase-page" data-phase-page data-detail="phase">
  {#if phase.loading}
    <LoadingSkeleton screen="phase" />
  {:else if phase.error}
    <p class="error-note">{phase.error}</p>
  {:else if phase.payload && phase.chrome}
    {@const detail = phase.payload.detail}
    <header class="phase-head">
      <h1 data-phase-title>{phase.chrome.title}</h1>
      <Status tone={phase.chrome.stateTone} data-phase-state>{phase.chrome.state}</Status>
      {#if detail.blueprint}<PhasePrBadge pr={phase.chrome.pr} />{/if}
      {#if phase.chrome.lead}
        <div class="phase-lead md" data-phase-lead>{@html md(phase.chrome.lead, phase.linkCtx)}</div>
      {/if}
    </header>
    {#if detail.blueprint}
      <PhaseStepper chrome={phase.chrome} />
      {#if phase.chrome.blockers}
        <PhaseBlockers blockers={phase.chrome.blockers} />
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
          <BuildTab blueprint={detail.blueprint} tasks={detail.tasks} done={phase.chrome.done} />
          {#if phase.chrome.done}
            <PhaseNotes outcome={phase.chrome.outcome} linkCtx={phase.linkCtx} />
          {/if}
        {:else}
          <ProofTab
            blueprint={detail.blueprint}
            progress={phase.payload.progress ?? null}
            proof={detail.proof}
            landed={phase.chrome.outcome?.landed ?? ""}
            linkCtx={phase.linkCtx}
          />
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
  {/if}
</div>
