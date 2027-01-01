<script lang="ts">
  import FileCheck from "@lucide/svelte/icons/file-check";
  import FileText from "@lucide/svelte/icons/file-text";
  import Fact from "$lib/parts/Fact.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { PlannedMilestone } from "../../../api-types";
  import { milestoneHref } from "../../../detail";
  import { firstSentence, relativeTime } from "../../../hubText";
  import PhaseBranches from "../PhaseBranches.svelte";

  let { milestones }: { milestones: PlannedMilestone[] } = $props();

  function summary(milestone: PlannedMilestone, ready: number): string {
    if (!milestone.phases.length) return "No phases yet";
    if (ready) return `${ready} of ${milestone.phases.length} plans ready`;
    const count = milestone.phases.length;
    return `${count} phase ${count === 1 ? "outline" : "outlines"}`;
  }
</script>

<section class="side planned" data-panel="planned" aria-label="Planned">
  <SectionHeading title="Planned" count={milestones.length} />
  {#each milestones as milestone (milestone.slug)}
    {@const readySubjects = new Set(
      milestone.phases
        .filter((phase) => phase.plan_ready)
        .map((phase) => phase.subject),
    )}
    {@const ready = readySubjects.size}
    {@const rows = milestone.phases.map((phase) => ({ ...phase }))}
    {@const intro = milestone.goal
      ? firstSentence(milestone.goal.replaceAll("`", ""), 160)
      : ""}
    <article
      class="surface draft planned-card"
      data-planned-milestone={milestone.slug}
    >
      <h3>
        <a
          class="milestone-title-link"
          href={milestoneHref(milestone.effort, milestone.slug)}
        >{milestone.title}</a>
      </h3>
      {#if intro}<p>{intro}</p>{/if}
      {#if rows.length}
        <PhaseBranches
          effort={milestone.effort}
          phases={rows}
          tasks={[]}
          label="Phases of {milestone.title}"
          compact
          phaseNote={(phase) =>
            readySubjects.has(phase.subject) ? "Plan ready" : "Outline"}
        />
      {/if}
      <footer>
        <Fact tone={ready ? "ok" : "dim"} data-plan-summary>
          {#snippet icon()}
            {#if ready}
              <FileCheck size={14} aria-hidden="true" />
            {:else}
              <FileText size={14} aria-hidden="true" />
            {/if}
          {/snippet}
          {summary(milestone, ready)}
        </Fact>
        <span data-planned-updated>{relativeTime(milestone.updated_at)}</span>
      </footer>
    </article>
  {/each}
</section>
