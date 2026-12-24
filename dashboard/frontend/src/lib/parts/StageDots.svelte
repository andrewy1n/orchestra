<script lang="ts">
  import type { Stage } from "../../api-types";
  import Peek from "./Peek.svelte";

  let { stages, current, note }: { stages: Stage[]; current: string; note: string } = $props();

  const PURPOSE: Record<string, string> = {
    plan: "Write and review the spec, design and tasks.",
    build: "Build every task.",
    verify: "Check every requirement.",
    land: "Pass the final checks on the pull request.",
    merge: "Merge the pull request.",
    close: "Record the phase as done.",
  };
  const STATE_WORDS: Record<string, string> = {
    done: "finished",
    current: "now",
    pending: "not started",
    blocked: "blocked",
    unknown: "not known",
  };
</script>

<ol class="pc-stages" aria-label="Phase stages">
  {#each stages as stage (stage.id)}
    <li
      data-stage={stage.id}
      data-state={stage.state}
      aria-current={stage.id === current ? "step" : undefined}
    >
      <Peek align="center">
        {#snippet trigger(props)}
          <button {...props} type="button" class="pc-stage">
            <span class="pc-node" aria-hidden="true"></span>
            <span class="pc-stage-name" data-stage-label>{stage.id}</span>
            <span class="sr-only"> {stage.state}</span>
          </button>
        {/snippet}
        <strong><span class="pc-stage-name">{stage.id}</span>: {STATE_WORDS[stage.state] ?? stage.state}</strong>
        {#if PURPOSE[stage.id]}<p>{PURPOSE[stage.id]}</p>{/if}
        {#if stage.id === current && note}<p class="peek-label" data-stage-note>{note}</p>{/if}
      </Peek>
    </li>
  {/each}
</ol>

<style>
  .pc-stages {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .pc-stages > li {
    position: relative;
    display: flex;
    justify-content: center;
    min-width: 0;
  }

  .pc-stages > li:not(:first-child)::before {
    content: "";
    position: absolute;
    top: 10px;
    right: calc(50% + 15px);
    width: calc(100% - 30px);
    height: 3px;
    border-radius: var(--corner-small);
    background: var(--stage-idle);
  }

  .pc-stages
    > li:is(
      [data-state="done"],
      [data-state="current"],
      [data-state="blocked"]
    )::before {
    background: var(--stage-done);
  }

  .pc-stage {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    min-width: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 650;
    cursor: help;
  }

  .pc-stage-name {
    text-transform: capitalize;
  }

  .pc-node {
    display: grid;
    place-items: center;
    width: 22px;
    height: 22px;
    border: 2px solid var(--stage-idle);
    border-radius: 50%;
    transition: scale 0.15s;
  }

  .pc-stage:is(:hover, :focus-visible) .pc-node {
    scale: 1.2;
  }

  [data-state="done"] > .pc-stage .pc-node {
    border-color: var(--stage-done);
    background: var(--stage-done);
  }

  [data-state="current"] > .pc-stage {
    color: var(--ink);
  }

  [data-state="current"] > .pc-stage .pc-node {
    border: 6px solid var(--stage-now);
    animation: work-pulse 1.6s ease-in-out infinite;
  }

  [data-state="blocked"] > .pc-stage {
    color: var(--fail);
  }

  [data-state="blocked"] > .pc-stage .pc-node {
    border: 6px solid var(--fail);
  }

  [data-state="unknown"] > .pc-stage .pc-node {
    border-style: dashed;
  }

  @media (prefers-reduced-motion: reduce) {
    .pc-node {
      animation: none !important;
      transition: none;
    }
  }
</style>
