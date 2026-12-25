<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import CardRow from "$lib/parts/CardRow.svelte";
  import DiffSize from "$lib/parts/DiffSize.svelte";
  import Fact from "$lib/parts/Fact.svelte";
  import { phaseHref } from "../../../detail";
  import ChangeLinks from "./ChangeLinks.svelte";
  import { requirementsText, type ShippedDay } from "./shippedModel";

  let { day }: { day: ShippedDay } = $props();

  const lists = $derived(
    [
      { title: "New", changes: day.features },
      { title: "Fixed or faster", changes: day.fixes },
      { title: "Other changes", changes: day.others },
    ].filter(({ changes }) => changes.length > 0),
  );
</script>

<section class="day" data-shipped-day={day.key}>
  <header>
    <h2>{day.label}</h2>
    <span>{day.count} {day.count === 1 ? "merge" : "merges"}</span>
  </header>
  {#each day.phases as { change, phase } (change.number)}
    <div class="surface card" data-shipped-phase={phase.subject}>
      <CardRow tone="done" href={phaseHref(phase.effort, phase.subject)}>
        {#snippet icon()}<GitMerge size={22} />{/snippet}
        {#snippet title()}<b>{phase.title}</b>{" "}<span>#{change.number}</span>{/snippet}
        {#snippet facts()}
          {#if phase.requirements_total}
            {#if phase.requirements_proven === phase.requirements_total}
              <Fact tone="ok">{#snippet icon()}<Check size={14} aria-hidden="true" />{/snippet}{requirementsText(phase)}</Fact>
            {:else}
              <Fact>{requirementsText(phase)}</Fact>
            {/if}
          {/if}
          {#if phase.tasks_done}<Fact>{phase.tasks_done} {phase.tasks_done === 1 ? "task" : "tasks"}</Fact>{/if}
          <DiffSize additions={change.additions} deletions={change.deletions} />
        {/snippet}
        {#snippet action()}<ChevronRight class="shrink-0 text-muted-foreground max-sm:hidden" size={18} aria-hidden="true" />{/snippet}
      </CardRow>
    </div>
  {/each}
  {#if lists.length}
    <div class="lists">
      {#each lists as { title, changes } (title)}
        <div>
          <h3>{title}</h3>
          <ChangeLinks {changes} />
        </div>
      {/each}
    </div>
  {/if}
  {#if day.internal.length}
    <details>
      <summary>{day.internal.length} internal {day.internal.length === 1 ? "change" : "changes"}</summary>
      <ChangeLinks changes={day.internal} />
    </details>
  {/if}
</section>

<style>
  .day {
    position: relative;
    padding-bottom: 36px;
  }

  header {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 14px;
    margin-bottom: 14px;
  }

  header::before {
    position: absolute;
    top: 7px;
    left: -32px;
    width: 14px;
    height: 14px;
    border: 3px solid var(--text-muted);
    border-radius: 50%;
    background: var(--bg);
    content: "";
  }

  header span {
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  h2 {
    font-size: var(--text-xl);
    font-weight: 680;
    letter-spacing: -0.02em;
  }

  h3 {
    margin-bottom: 4px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .card {
    margin-bottom: 12px;
  }

  .card:hover {
    background: color-mix(in oklab, var(--foreground) 4%, var(--card));
  }

  .lists {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px 32px;
    margin-top: 20px;
  }

  details {
    margin-top: 12px;
  }

  summary {
    width: fit-content;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
    cursor: pointer;
  }

  summary:hover {
    color: var(--ink);
  }

  @media (pointer: coarse) {
    summary {
      padding-block: 14px;
    }
  }

  @container shipped (max-width: 560px) {
    .lists {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
