<script lang="ts">
  import type { PhaseChromeModel } from "../../../phaseChrome";

  let { chrome }: { chrome: PhaseChromeModel } = $props();

  const prTone: Record<string, string> = {
    ok: "bg-[var(--ok-bg)] text-[var(--done)]",
    warn: "bg-[var(--warn-bg)] text-[var(--warn)]",
    bad: "bg-[var(--fail-bg)] text-[var(--fail)]",
    merged: "bg-[var(--merged-bg)] text-[var(--merged)]",
    dim: "text-muted-foreground",
  };
</script>

<div class="flex min-w-0 flex-col gap-3 rounded-[10px] border bg-card p-3.5" data-phase-chrome>
  {#if chrome.steps.length}
    <ol class="m-0 grid list-none grid-cols-6 gap-1 p-0" aria-label="Phase stages" data-phase-stepper>
      {#each chrome.steps as step (step.id)}
        <li
          class="m-0 min-w-0 border-t-4 border-[var(--line)] pt-1 text-xs text-muted-foreground data-[state=blocked]:border-[var(--fail)] data-[state=blocked]:font-bold data-[state=blocked]:text-[var(--fail)] data-[state=current]:border-[var(--brand)] data-[state=current]:font-bold data-[state=current]:text-foreground data-[state=done]:border-[var(--done)] data-[state=done]:text-foreground [overflow-wrap:anywhere]"
          data-stage={step.id}
          data-state={step.state}
          aria-current={step.state === "current" ? "step" : undefined}
        >
          {#if step.state === "done"}<span aria-hidden="true">✓ </span>{/if}{step.label}
          <span class="sr-only"> {step.state}</span>
        </li>
      {/each}
    </ol>
  {:else}
    <p class="empty-note" data-progress-unavailable>Phase progress is unavailable.</p>
  {/if}
  <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-[var(--line)] pt-2.5 text-sm">
    <p class="m-0" data-phase-next><b class="mr-1.5">Next</b>{chrome.next}</p>
    <p class="m-0" data-phase-pr data-pr-tone={chrome.pr.tone}>
      <span
        class="inline-block whitespace-nowrap rounded-full border px-2.5 text-xs font-semibold {prTone[chrome.pr.tone]}"
        data-phase-pr-badge
      >{chrome.pr.label}</span>
    </p>
  </div>
</div>
