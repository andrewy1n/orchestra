<script lang="ts">
  import Status from "$lib/parts/Status.svelte";
  import { environments, loadEnvironmentLogs } from "$lib/state/environments.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import CopyValue from "./CopyValue.svelte";
  import {
    cleanupLabel,
    healthSummary,
    sandboxLabel,
    taskEnvironment,
  } from "./environmentModel";

  let { task }: { task: string } = $props();

  const effort = $derived(phase.page?.effort ?? "");
  const phaseName = $derived(phase.page?.phase ?? "");
  const row = $derived(taskEnvironment(environments.rows, effort, phaseName, task));
  const logs = $derived(row ? environments.logs[row.id] : undefined);

  $effect(() => {
    const current = row;
    if (!current) return;
    void loadEnvironmentLogs(current.id);
  });
</script>

<div class="task-environment" data-task-environment>
  {#if environments.status === "loading" && !row}
    <p class="empty-note" role="status">Loading environment…</p>
  {:else if environments.status === "error" && !row}
    <p class="error-note" role="alert">{environments.error}</p>
  {:else if !row}
    <p class="empty-note" data-task-environment-missing>
      No task environment is recorded. Phase data is not used as a substitute.
    </p>
  {:else}
    <dl class="env-facts">
      {#if row.branch}
        <div><dt>Branch</dt><dd><CopyValue label="Branch" value={row.branch} /></dd></div>
      {/if}
      {#if row.worktree}
        <div><dt>Worktree</dt><dd><CopyValue label="Worktree" value={row.worktree} /></dd></div>
      {/if}
      {#if sandboxLabel(row)}
        <div><dt>Sandbox</dt><dd>{sandboxLabel(row)}</dd></div>
      {/if}
      {#if cleanupLabel(row)}
        <div><dt>Cleanup</dt><dd>{cleanupLabel(row)}</dd></div>
      {/if}
    </dl>
    <Status tone={row.state === "healthy" ? "ok" : row.state === "failed" ? "bad" : "dim"}>
      {healthSummary(row)}
    </Status>
    {#if row.state === "failed" && row.reason}
      <p class="error-note" data-task-setup-error>{row.reason}</p>
    {/if}
    {#if logs?.chunks.length}
      {#each logs.chunks as chunk (chunk.service)}
        <pre class="env-logs" data-task-logs={chunk.service}>{chunk.text}</pre>
      {/each}
    {/if}
  {/if}
</div>
