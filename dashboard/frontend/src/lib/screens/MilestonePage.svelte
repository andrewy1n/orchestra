<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Circle from "@lucide/svelte/icons/circle";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { milestoneSample } from "$lib/parts/loading/samples";
  import Status from "$lib/parts/Status.svelte";
  import { routeMilestone } from "$lib/state/areas";
  import { polling } from "$lib/state/polling.svelte";
  import { linkContext, md } from "$lib/state/refs";
  import { navigation } from "$lib/state/route.svelte";
  import { renderInlineMarkdown } from "../../markdown";
  import {
    exitCriteriaView,
    goalView,
    isFinished,
    type MilestoneGroup,
    milestonePhaseEntries,
    NO_OUTCOME_NOTE,
  } from "../../milestones";
  import type { EffortView } from "../../types";
  import BranchCard from "./BranchCard.svelte";
  import PhaseLink from "./PhaseLink.svelte";
  import PhaseOrigins from "./PhaseOrigins.svelte";
  import SiblingMenu from "./SiblingMenu.svelte";

  const found = $derived(routeMilestone(navigation.route, polling.snapshot?.efforts ?? []));
  function viewOf(effort: EffortView, group: MilestoneGroup) {
    return {
      linkCtx: linkContext(effort.effort, null, null),
      goal: goalView(group.milestone?.goal ?? ""),
      criteria: exitCriteriaView(group.milestone ?? null),
      entries: milestonePhaseEntries(group).filter((entry) => entry.landed || entry.noOutcome),
    };
  }

  let openOutcomes: Record<string, boolean> = $state({});
</script>

{#if polling.error}
  <p class="error-note" role="alert">{polling.error}</p>
{:else if polling.snapshot && !found?.group.milestone}
  <p class="empty-note" data-milestone-missing>
    No milestone named {navigation.route.parts[2] ?? ""} in effort {navigation.route.parts[1] ?? ""}.
  </p>
{:else}
  <Loadable data={found?.group.milestone ? found : null} sample={milestoneSample} label="milestone">
    {#snippet children({ effort, group })}
      {@const milestone = group.milestone}
      {@const { linkCtx, goal, criteria, entries } = viewOf(effort, group)}
      {#if milestone}
        <div class="page milestone-page" data-milestone-page={group.key}>
          <SiblingMenu />
          <header class="phase-head">
            <h1 data-milestone-title>{group.title}</h1>
            <Status tone={isFinished(group) ? "ok" : ""} data-milestone-state>
              {milestone.state.replaceAll("_", " ")}
            </Status>
            <PhaseOrigins origins={milestone.origins ?? []} />
          </header>

          <section data-milestone-phases>
            <h2 class="milestone-section">
              Phases <span class="count">{milestone.done} of {milestone.total} done</span>
            </h2>
            {#if group.phases.length}
              <BranchCard effort={effort.effort} phases={group.phases} tasks={effort.tasks} label="Phases of {group.title}" open={!isFinished(group)} />
            {:else}
              <p class="empty-note">No phases yet.</p>
            {/if}
          </section>

          {#if goal.intro}
            <section data-milestone-goal>
              <h2 class="milestone-section">Goal</h2>
              <div class="md">{@html md(goal.intro, linkCtx)}</div>
            </section>
          {/if}

          {#if entries.length}
            <section data-milestone-outcomes>
              <h2 class="milestone-section">Outcomes</h2>
              <div class="surface milestone-list">
                {#each entries as { phase, landed, noOutcome } (phase.subject)}
                  {@const key = `${effort.effort}/${phase.subject}`}
                  {@const open = openOutcomes[key] ?? false}
                  <div class="milestone-entry">
                    <button
                      type="button"
                      class="fold-toggle"
                      aria-expanded={open}
                      aria-label="Outcome of {phase.title || phase.subject}"
                      data-outcome-toggle={phase.subject}
                      onclick={() => (openOutcomes[key] = !open)}
                    >
                      <ChevronRight size={16} aria-hidden="true" />
                    </button>
                    <PhaseLink effort={effort.effort} {phase} />
                  </div>
                  {#if open && landed}
                    <div class="phase-outcome md" data-phase-landed={phase.subject}>{@html md(landed, linkCtx)}</div>
                  {:else if open && noOutcome}
                    <p class="phase-outcome" data-phase-no-outcome={phase.subject}>{NO_OUTCOME_NOTE}</p>
                  {/if}
                {/each}
              </div>
            </section>
          {/if}

          {#if criteria}
            <section data-exit-criteria>
              <h2 class="milestone-section">
                Exit criteria <span class="count" data-exit-criteria-summary>{criteria.label}</span>
              </h2>
              {#each criteria.items as item, index (index)}
                <div class="crit" data-criterion={item.mark}>
                  <span class="crit-mark" class:met={item.met} title={item.mark}>
                    {#if item.met}
                      <CircleCheck size={16} aria-hidden="true" />
                    {:else}
                      <Circle size={16} aria-hidden="true" />
                    {/if}
                    <span class="sr-only">{item.mark}</span>
                  </span>
                  <span class="crit-text">{@html renderInlineMarkdown(item.text, linkCtx)}</span>
                </div>
              {/each}
            </section>
          {/if}

          {#each goal.sections as section, index (`${group.key}/${index}`)}
            <section data-goal-section={section.title}>
              {#if section.items}
                <h2 class="milestone-section">
                  {section.title} <span class="count">{section.items.length}</span>
                </h2>
                <div class="surface milestone-list">
                  {#each section.items as item, position (position)}
                    <details class="milestone-note" data-goal-item>
                      <summary>{@html renderInlineMarkdown(item.title)}</summary>
                      <div class="md">{@html md(item.body, linkCtx)}</div>
                    </details>
                  {/each}
                </div>
              {:else}
                <div class="surface milestone-list">
                  <details class="milestone-note">
                    <summary>{section.title}</summary>
                    <div class="md">{@html md(section.body, linkCtx)}</div>
                  </details>
                </div>
              {/if}
            </section>
          {/each}
        </div>
      {/if}
    {/snippet}
  </Loadable>
{/if}

<style>
  .milestone-page {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }

  .milestone-page .md,
  .milestone-page .crit {
    max-width: 80ch;
  }

  .milestone-section {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    margin: 0 0 8px;
    font-size: var(--text-base);
    font-weight: 600;
  }

  .milestone-section .count {
    color: var(--text-muted);
    font-size: var(--text-sm);
    font-weight: 500;
    font-variant-numeric: tabular-nums;
  }

  .milestone-list {
    overflow: hidden;
    padding-block: 8px;
  }

  .milestone-entry {
    display: flex;
    align-items: center;
    padding-left: 12px;
  }

  .milestone-entry :global(.phase-row) {
    flex: 1;
    min-width: 0;
    padding-left: 6px;
  }

  @media (max-width: 37.5rem) {
    .milestone-entry :global(.phase-row .bar) {
      display: none;
    }
  }

  .milestone-note {
    padding: 8px 22px;
    font-size: var(--text-sm);
  }

  .milestone-note summary {
    cursor: pointer;
    font-weight: 500;
  }

  .milestone-note .md {
    margin-top: 6px;
    padding-left: 16px;
    color: var(--text-muted);
  }

  .crit {
    display: grid;
    grid-template-columns: 16px minmax(0, 1fr);
    gap: 8px;
    align-items: start;
    padding: 4px 0;
  }

  .crit-mark {
    display: flex;
    align-items: center;
    height: 1lh;
    color: var(--text-muted);
  }

  .crit-mark.met {
    color: var(--done);
  }

  .crit-text :global(code) {
    font-family: var(--mono);
    font-size: var(--text-xs);
  }

  .crit-text {
    overflow-wrap: anywhere;
  }
</style>
