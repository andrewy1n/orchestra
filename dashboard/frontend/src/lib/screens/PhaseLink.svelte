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
