<script lang="ts">
  import Peek from "$lib/parts/Peek.svelte";
  import { environments } from "$lib/state/environments.svelte";
  import type { PreviewTask, TaskProgress } from "../../../api-types";
  import { cleanupLabel, sandboxLabel, taskEnvironment } from "../environment/environmentModel";

  let {
    progress,
    tasks,
    effort = "",
    phase = "",
  }: { progress: TaskProgress; tasks: PreviewTask[]; effort?: string; phase?: string } = $props();

  const ORDER = { done: 0, running: 1, ready: 2, waiting: 2 } as const;
  const WORDS: Record<string, string> = {
    done: "Done",
    running: "Running",
    ready: "Ready to start",
    waiting: "Not started",
  };

  function rank(status: string): number {
    return ORDER[status as keyof typeof ORDER] ?? 2;
  }

  function segment(status: string): string {
    return status === "done" || status === "running" ? status : "remaining";
  }

  const ordered = $derived([...tasks].sort((a, b) => rank(a.status) - rank(b.status)));
</script>

<div class="pc-tasks" data-tasks>
  <span>Tasks</span>
  {#if progress.total > 0}
    <div class="pc-segments">
      {#each ordered as task (task.subject)}
        {@const environment = taskEnvironment(environments.rows, effort, phase, task.subject)}
        <Peek side="top" align="center">
          {#snippet trigger(props)}
            <button
              {...props}
              type="button"
              class="pc-segment"
              data-segment={segment(task.status)}
              aria-label={`${task.title}: ${WORDS[task.status] ?? task.status}`}
            ><i></i></button>
          {/snippet}
          <strong>{task.title}</strong>
          <span class="peek-status" data-segment={segment(task.status)}>{WORDS[task.status] ?? task.status}</span>
          {#if task.wave !== null}<span>Wave {task.wave}</span>{/if}
          {#if task.model}<span>Model {task.model}</span>{/if}
          {#if task.attempts > 0}<span>Retries: {task.attempts}</span>{/if}
          {#if environment?.branch}<span data-task-branch>Branch {environment.branch}</span>{/if}
          {#if sandboxLabel(environment)}<span>{sandboxLabel(environment)}</span>{/if}
          {#if cleanupLabel(environment)}<span data-task-cleanup>{cleanupLabel(environment)}</span>{/if}
        </Peek>
      {/each}
    </div>
    <span class="sr-only" data-label>
      {progress.done} done, {progress.running} running, {progress.remaining} remaining
    </span>
  {:else}
    <span data-label>No tasks yet</span>
  {/if}
</div>
