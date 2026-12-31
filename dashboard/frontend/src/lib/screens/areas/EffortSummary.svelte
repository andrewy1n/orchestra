<script lang="ts">
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { effortHref } from "../../../detail";
  import { ideaHref } from "../../../ideas";
  import { renderInlineMarkdown } from "../../../markdown";
  import { orderedPhases } from "../../../milestoneBranch";
  import type { EffortView } from "../../../types";
  import PhaseBranches from "../PhaseBranches.svelte";
  import PhaseStrip from "../PhaseStrip.svelte";

  let { effort }: { effort: EffortView } = $props();

  const total = $derived(effort.phases.length);
  const left = $derived(effort.phases.filter((phase) => phase.state !== "done").length);
  const origins = $derived(effort.origin_ideas ?? []);
  const count = $derived.by(() => {
    if (total === 0) return "No phases";
    const phases = (number: number): string => `${number} ${number === 1 ? "phase" : "phases"}`;
    return left ? `${left} of ${phases(total)} left` : `${phases(total)} done`;
  });
</script>

<article class="effort" class:finished={effort.finished} data-explorer-effort={effort.effort}>
  <div class="about">
    <div class="head">
      <h3>
        <a class="hover:underline" data-effort-row={effort.effort} href={effortHref(effort.effort)}>{effort.effort}</a>
      </h3>
      {#if effort.kind}<KindBadge kind={effort.kind} />{/if}
      <span class="count">{count}</span>
    </div>
    {#if effort.goal}<p class="goal">{effort.goal}</p>{/if}
    {#if origins.length}
      <details>
        <summary>From {origins.length} {origins.length === 1 ? "idea" : "ideas"}</summary>
        <ul>
          {#each origins as idea (idea.subject)}
            <li data-effort-origin={idea.subject} data-idea={idea.subject}>
              <a class="hover:underline" href={ideaHref(idea.subject)}>{@html renderInlineMarkdown(idea.text || idea.subject)}</a>
              {#if idea.state}<Status class="ml-1" data-idea-state>{idea.state}</Status>{/if}
            </li>
          {/each}
        </ul>
      </details>
    {/if}
  </div>
  {#if total && effort.finished}
    <PhaseStrip phases={orderedPhases(effort.phases)} tasks={effort.tasks} width={280} />
  {:else if total}
    <PhaseBranches
      effort={effort.effort}
      phases={effort.phases}
      tasks={effort.tasks}
      label="Phases of {effort.effort}"
      foldDone
      showMilestone
    />
  {/if}
</article>

<style>
  .effort {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
    font-size: var(--text-sm);
  }

  .finished {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 32px;
    padding: 14px 0;
  }

  .about {
    display: grid;
    gap: 4px;
    min-width: 0;
  }

  .finished .about {
    flex: 1 1 24rem;
  }

  .head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 12px;
  }

  h3 {
    font-size: var(--text-base);
    font-weight: 600;
  }

  .count {
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }

  .effort:not(.finished) .count {
    margin-left: auto;
  }

  .goal {
    max-width: 80ch;
    color: var(--text-muted);
  }

  summary {
    width: max-content;
    color: var(--text-muted);
    font-size: var(--text-xs);
    cursor: pointer;
  }

  summary:hover {
    color: var(--ink);
  }

  ul {
    display: grid;
    gap: 6px;
    margin: 8px 0 0;
    padding-left: 18px;
    color: var(--text-muted);
    list-style: disc;
  }

  @media (pointer: coarse) {
    summary {
      padding-block: 13px;
    }
  }
</style>
