<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import type { Progress } from "../../api-types";
  import { summarizeBlockers } from "./phase/blockerSummary";

  let {
    progress,
    draftChecksInAttention,
  }: { progress: Progress | null | undefined; draftChecksInAttention: string[] } = $props();

  const blockedStage = $derived(progress?.stages.some((stage) => stage.state === "blocked"));
  const rawBlockers = $derived(progress?.blockers.items.filter((detail) =>
    !draftChecksInAttention.includes(detail) || (blockedStage && detail === progress?.reason),
  ) ?? []);
  const blockerSummary = $derived(summarizeBlockers(rawBlockers));
  const blockers = $derived([...blockerSummary.headline, ...blockerSummary.overflow]);
  const disclosureItems = $derived([
    ...blockerSummary.checks.map((check) =>
      check.detail ? `${check.name} (${check.detail})` : check.name,
    ),
    ...blockers.slice(1),
  ]);
  const disclosureLabel = $derived(
    blockerSummary.checks.length > 0 && blockers.length === 1
      ? `Show ${blockerSummary.checks.length} checks`
      : `${disclosureItems.length} more ${disclosureItems.length === 1 ? "blocker" : "blockers"}`,
  );

  const taskSegments = $derived(progress ? [
    { state: "done", count: progress.tasks.done },
    { state: "running", count: progress.tasks.running },
    { state: "remaining", count: progress.tasks.remaining },
  ] : []);
</script>

{#if !progress?.available}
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
          {progress.tasks.done} done, {progress.tasks.running} running, {progress.tasks.remaining} remaining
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
        <span class="pc-label">
          {#if progress.requirements.proven === progress.requirements.total}
            <Check class="pc-proven" size={13} aria-hidden="true" />
          {/if}
          {progress.requirements.label}
        </span>
      {:else}
        <span class="pc-label">No requirements yet</span>
      {/if}
    </div>

    {#if progress.reason && !rawBlockers.includes(progress.reason) && !blockers.includes(progress.reason) && !draftChecksInAttention.includes(progress.reason)}
      <p class="pc-progress-reason" data-progress-reason>
        {progress.reason === "ready-to-close" ? "Ready to close." : progress.reason}
      </p>
    {/if}
    {#if blockers.length}
      <div class="pc-gate" data-gate>
        <p class="pc-blocker" data-blocker>{blockers[0]}</p>
        {#if disclosureItems.length}
          <details>
            <summary>{disclosureLabel}</summary>
            <ul>
              {#each disclosureItems as blocker, index (index)}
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
