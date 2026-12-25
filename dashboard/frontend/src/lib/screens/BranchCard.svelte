<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLAttributes } from "svelte/elements";
  import type { ShapeTask } from "../../phaseShape";
  import type { PhaseRow } from "../../types";
  import PhaseBranches from "./PhaseBranches.svelte";

  let {
    effort,
    phases,
    tasks,
    label,
    open,
    foldDone,
    head,
    ...rest
  }: {
    effort: string;
    phases: PhaseRow[];
    tasks: ShapeTask[];
    label: string;
    open: boolean;
    foldDone?: boolean;
    head?: Snippet;
  } & HTMLAttributes<HTMLElement> = $props();
</script>

<article {...rest} class="surface branch-card" class:open>
  {#if head}<header>{@render head()}</header>{/if}
  <PhaseBranches {effort} {phases} {tasks} {label} {foldDone} />
</article>

<style>
  .branch-card {
    padding: 18px 22px 20px;
  }

  .branch-card.open {
    background: linear-gradient(
      180deg,
      color-mix(in oklab, var(--stage-now) 10%, var(--card)),
      var(--card) 80%
    );
  }

  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 14px;
    padding-bottom: 14px;
  }
</style>
