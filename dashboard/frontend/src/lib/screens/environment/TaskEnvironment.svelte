<script lang="ts">
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { environments, loadEnvironmentLogs } from "$lib/state/environments.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import EnvFacts, { type EnvFact } from "./EnvFacts.svelte";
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
  const health = $derived(healthSummary(row));
  const facts = $derived.by((): EnvFact[] => {
    if (!row) return [];
    const items: EnvFact[] = [];
    if (row.branch) items.push({ label: "Branch", value: row.branch, copy: true });
    if (row.worktree) items.push({ label: "Worktree", value: row.worktree, copy: true });
    if (sandboxLabel(row)) items.push({ label: "Sandbox", value: sandboxLabel(row) });
    if (cleanupLabel(row)) items.push({ label: "Cleanup", value: cleanupLabel(row), cleanup: true });
    return items;
  });
  const showHealth = $derived(!!row && health !== cleanupLabel(row));

  $effect(() => {
    const current = row;
    if (!current) return;
    void loadEnvironmentLogs(current.id);
  });
</script>

<div class="task-environment" data-task-environment>
  {#if environments.status === "loading" && !row}
    <LoadingLines label="environment" lines={3} />
  {:else if environments.status === "error" && !row}
    <p class="error-note" role="alert">{environments.error}</p>
  {:else if !row}
    <p class="empty-note" data-task-environment-missing>
      No task environment is recorded. Phase data is not used as a substitute.
    </p>
  {:else}
    <EnvFacts {facts} />
    {#if showHealth}
      <Status tone={row.state === "healthy" ? "ok" : row.state === "failed" ? "bad" : "dim"}>
        {health}
      </Status>
    {/if}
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
