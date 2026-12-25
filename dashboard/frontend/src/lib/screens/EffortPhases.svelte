<script lang="ts">
  import { Button } from "$lib/components/ui/button";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { effortWork } from "../../areaCards";
  import { milestoneHref } from "../../detail";
  import { stopState } from "../../milestoneBranch";
  import { groupPhasesByMilestone } from "../../milestones";
  import type { EffortView, PhaseRow } from "../../types";
  import BranchCard from "./BranchCard.svelte";
  import PhaseLink from "./PhaseLink.svelte";
  import PhaseStrip from "./PhaseStrip.svelte";
  import WorkGroupCard from "./WorkGroupCard.svelte";

  let { effort }: { effort: EffortView } = $props();

  const STRIP = 440;

  let query = $state("");
  let listed = $state(false);

  const work = $derived(effortWork(effort));
  const groups = $derived(groupPhasesByMilestone(effort));
  const milestones = $derived(groups.some((group) => group.milestone));
  const text = $derived(query.trim().toLowerCase());
  const matches = $derived(
    groups
      .map((group) => ({ group, phases: group.phases.filter(matchesQuery).toSorted(openFirst) }))
      .filter(({ phases }) => phases.length > 0),
  );

  function matchesQuery(phase: PhaseRow): boolean {
    return `${phase.title || ""} ${phase.subject} ${phase.state}`.toLowerCase().includes(text);
  }

  function openFirst(a: PhaseRow, b: PhaseRow): number {
    const done = (phase: PhaseRow): number => Number(stopState(phase) === "done");
    return done(a) - done(b) || b.ordinal - a.ordinal;
  }
</script>

{#if effort.phases.length || milestones}
  <div class="effort-phases" data-effort-phases>
    <div class="tools">
      <SectionHeading title={listed || text ? "All phases" : work.open.length ? "Open milestones" : "Phases"} />
      {#if effort.phases.length > 8}
        <input type="search" class="control" aria-label="Filter phases" placeholder="Filter phases…" bind:value={query} />
      {/if}
      {#if effort.phases.length}
        <Button
          variant="outline"
          size="sm"
          class="aria-pressed:bg-muted pointer-coarse:min-h-11"
          data-act="list-phases"
          aria-pressed={listed}
          onclick={() => (listed = !listed)}
        >
          {listed ? "Show branches" : `List all ${effort.phases.length}`}
        </Button>
      {/if}
    </div>

    {#if listed || text}
      {#each matches as { group, phases } (group.key)}
        <section class="block" data-phase-group={group.key || "none"}>
          {#if milestones}
            <h3 class="group-title">
              {#if group.milestone}
                <a href={milestoneHref(effort.effort, group.key)}>{group.title}</a>
              {:else}
                No milestone
              {/if}
            </h3>
          {/if}
          <div class="surface phase-list">
            {#each phases as phase (phase.subject)}<PhaseLink effort={effort.effort} {phase} />{/each}
          </div>
        </section>
      {:else}
        <p class="empty-note">No matching phases.</p>
      {/each}
    {:else}
      {#each work.open as item (item.group.key)}
        <WorkGroupCard {item} />
      {/each}

      {#if work.loose.length}
        <section class="block" aria-label="Phases with no milestone" data-loose-phases>
          {#if work.open.length}<SectionHeading title="Phases with no milestone" />{/if}
          <BranchCard
            effort={effort.effort}
            phases={work.loose}
            tasks={effort.tasks}
            label="Phases with no milestone"
            open={false}
            foldDone
          />
        </section>
      {/if}

      {#if work.finished.length}
        <section class="block" aria-label="Finished milestones" data-finished-milestones>
          <SectionHeading title="Finished milestones" />
          <ul class="surface finished">
            {#each work.finished as { group } (group.key)}
              <li>
                <div class="min-w-0">
                  <a data-milestone-link={group.key} href={milestoneHref(effort.effort, group.key)}>{group.title}</a>
                  <p>{group.phases.length} {group.phases.length === 1 ? "phase" : "phases"}</p>
                </div>
                <PhaseStrip phases={group.phases} tasks={effort.tasks} width={STRIP} />
              </li>
            {/each}
          </ul>
        </section>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .effort-phases,
  .block {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }

  .block:not(.tools + .block) {
    margin-top: 14px;
  }

  .tools {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 10px;
  }

  .tools > :global(:first-child) {
    margin-right: auto;
  }

  .group-title {
    font-size: var(--text-sm);
    font-weight: 600;
  }

  a:hover {
    text-decoration: underline;
  }

  .finished {
    margin: 0;
    padding: 8px 22px;
    font-size: var(--text-sm);
    list-style: none;
  }

  .finished li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 24px;
    padding: 12px 0;
  }

  .finished a {
    font-weight: 600;
    overflow-wrap: anywhere;
  }

  .finished p {
    color: var(--text-muted);
  }

  @media (pointer: coarse) {
    .finished a {
      display: block;
      padding-block: 12px;
    }
  }
</style>
