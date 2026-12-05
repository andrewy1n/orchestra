<script lang="ts">
  import type { Progress } from "../../api-types";

  let { progress }: { progress: Progress | null | undefined } = $props();

  const blockers = $derived(progress?.blockers.items ?? progress?.blockers.shown ?? []);
  const taskSegments = $derived(progress ? [
    { state: "done", count: progress.tasks.done },
    { state: "running", count: progress.tasks.running },
    { state: "remaining", count: progress.tasks.remaining },
  ] : []);
</script>

{#if !progress || progress.available === false}
  <p class="empty-note" data-progress-unavailable>Phase progress is unavailable.</p>
{:else}
  <div class="phase-progress" data-phase-progress>
    <ol class="pc-stepper" aria-label="Phase stages">
      {#each progress.stages as stage (stage.id)}
        <li
          class="pc-stage"
          data-stage={stage.id}
          data-state={stage.state}
          aria-current={stage.id === progress.current ? "step" : undefined}
          title={stage.id === progress.current ? progress.reason || undefined : undefined}
        >
          <span class="pc-stage-mark" aria-hidden="true"></span>
          <span data-stage-label>{stage.id}</span>
          <span class="sr-only"> {stage.state}</span>
        </li>
      {/each}
    </ol>

    <div class="pc-row" data-tasks>
      <span class="pc-name">Tasks</span>
      {#if progress.tasks.total > 0}
        <span class="pc-bar" data-bar aria-hidden="true">
          {#each taskSegments as segment (segment.state)}
            {#if segment.count > 0}
              <span class="pc-seg" data-segment={segment.state} style:flex-grow={segment.count}></span>
            {/if}
          {/each}
        </span>
        <span class="pc-label" data-label>
          {progress.tasks.done} done · {progress.tasks.running} running · {progress.tasks.remaining} remaining
        </span>
      {:else}
        <span class="pc-label" data-label>No tasks yet</span>
      {/if}
    </div>

    <div class="pc-row" data-requirements>
      <span class="pc-name">Requirements</span>
      {#if progress.requirements.total > 0}
        <span
          class="pc-bar pc-requirement-bar"
          data-bar
          role="progressbar"
          aria-label="Requirements proven"
          aria-valuemin={0}
          aria-valuemax={progress.requirements.total}
          aria-valuenow={progress.requirements.proven}
        >
          <span class="pc-fill" style:width={`${100 * progress.requirements.proven / progress.requirements.total}%`}></span>
        </span>
        <span class="pc-label">{progress.requirements.label}</span>
      {:else}
        <span class="pc-label">No requirements yet</span>
      {/if}
    </div>

    {#if progress.reason && progress.reason !== blockers[0]}
      <p class="pc-progress-reason" data-progress-reason>{progress.reason}</p>
    {/if}
    {#if blockers.length}
      <div class="pc-gate" data-gate>
        <p class="pc-blocker" data-blocker>{blockers[0]}</p>
        {#if blockers.length > 1}
          <details>
            <summary>{blockers.length - 1} more {blockers.length === 2 ? "blocker" : "blockers"}</summary>
            <ul>
              {#each blockers.slice(1) as blocker, index (index)}
                <li>{blocker}</li>
              {/each}
            </ul>
          </details>
        {/if}
      </div>
    {/if}

    {#if progress.repairs}
      <p class="pc-label" data-repairs>{progress.repairs.label}</p>
    {/if}
  </div>
{/if}
