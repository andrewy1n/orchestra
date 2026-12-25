<script lang="ts">
  import type { HTMLAnchorAttributes } from "svelte/elements";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { phaseHref } from "../../detail";
  import type { PhaseRow } from "../../types";
  import PhasePeek from "./peeks/PhasePeek.svelte";

  let { effort, phase, ...rest }: { effort: string; phase: PhaseRow } & HTMLAnchorAttributes = $props();

  const name = $derived(phase.title || phase.subject);
  const percent = $derived(
    phase.total > 0 ? Math.round((phase.done / phase.total) * 100) : 0,
  );
</script>

<LinkPeek>
  {#snippet trigger(props)}
    <a
      {...rest}
      {...props}
      class="phase-row"
      class:done={phase.state === "done"}
      class:live={phase.state === "in_progress"}
      data-phase={phase.subject}
      data-phase-row={phase.subject}
      href={phaseHref(effort, phase.subject)}
    >
      <span class="name">{name}</span>
      {#if phase.state === "in_progress"}<Status tone="now">In progress</Status>{/if}
      <span class="cnt">{phase.done}/{phase.total}</span>
      <span
        class="bar"
        role="progressbar"
        aria-label="{name} progress"
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={percent}
      >
        <span class="bar-fill" style="width: {percent}%"></span>
      </span>
    </a>
  {/snippet}
  <PhasePeek {effort} phase={phase.subject} />
</LinkPeek>

<style>
  .phase-row {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    padding: 8px 22px 8px 46px;
    border: 0;
    border-radius: 0;
    background: transparent;
    color: var(--ink-2);
    text-align: left;
    text-decoration: none;
    cursor: pointer;
    font-size: var(--text-sm);
    font-weight: 400;
    min-height: 32px;
  }

  .phase-row:hover {
    background: var(--sunken);
  }

  .phase-row.live .name {
    color: var(--ink);
    font-weight: 600;
  }

  .phase-row.done .name {
    color: var(--text-muted);
  }

  .phase-row .name {
    flex: 1;
    min-width: 0;
  }

  .phase-row .cnt {
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
    font-size: var(--text-sm);
    white-space: nowrap;
  }

  .phase-row .bar {
    flex: 0 0 96px;
    height: 6px;
    border-radius: var(--corner-small);
    background: var(--sunken);
    overflow: hidden;
  }

  .phase-row .bar-fill {
    display: block;
    height: 100%;
    background: var(--stage-now);
  }

  .phase-row.done .bar-fill {
    background: var(--stage-done);
  }

  :global(.phase-list) .phase-row {
    padding-left: 22px;
  }

  @media (pointer: coarse) {
    .phase-row {
      min-height: 44px;
    }
  }
</style>
