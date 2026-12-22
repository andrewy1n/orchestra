<script lang="ts">
  import { phaseHref } from "../../detail";
  import type { PhaseRow } from "../../types";

  let { effort, phase }: { effort: string; phase: PhaseRow } = $props();

  const name = $derived(phase.title || phase.subject);
  const percent = $derived(
    phase.total > 0 ? Math.round((phase.done / phase.total) * 100) : 0,
  );
</script>

<a
  class="phase-row"
  class:done={phase.state === "done"}
  class:live={phase.state === "in_progress"}
  data-phase={phase.subject}
  data-phase-row={phase.subject}
  href={phaseHref(effort, phase.subject)}
>
  <span class="name">{name}</span>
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
