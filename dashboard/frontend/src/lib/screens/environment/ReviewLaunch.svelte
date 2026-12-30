<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import {
    environments,
    runEnvironmentAction,
  } from "$lib/state/environments.svelte";
  import { healthSummary, loopbackPreview } from "./environmentModel";

  let { effort, phase }: { effort: string; phase: string } = $props();

  const row = $derived(environments.phaseRow(effort, phase));
  const preview = $derived(environments.previewUrl(row));
  const starting = $derived(
    !!row && (row.state === "starting" || environments.busyId === row.id),
  );

  async function start() {
    if (!row || starting) return;
    await runEnvironmentAction(row, "start");
  }

  function openApp() {
    const url = loopbackPreview(preview);
    if (!url) return;
    window.open(url, "_blank", "noopener,noreferrer");
  }
</script>

<section class="review-launch" data-review-launch>
  <div>
    <strong>Phase app</strong>
    <p>
      {#if environments.status === "loading" && !row}
        Loading environment…
      {:else if !row}
        Environment data is missing.
      {:else if row.availability === "removed"}
        Worktree removed.
      {:else if row.availability === "replaced"}
        Worktree replaced.
      {:else if row.availability !== "available" || !row.current}
        {row.reason || healthSummary(row)}
      {:else if row.owner_class === "job"}
        Delivery owns this environment. The phase app stays with the job.
      {:else if starting}
        Starting the phase worktree…
      {:else if preview}
        Open the verified phase app in a separate tab.
      {:else if row.actions.includes("start")}
        Start the phase app locally from this worktree.
      {:else}
        {healthSummary(row)}
      {/if}
    </p>
    {#if row}
      <span class="env-health">{healthSummary(row)}</span>
    {/if}
  </div>
  <div class="review-launch-actions">
    {#if preview}
      <Button type="button" data-open-dev-server onclick={openApp}>Open dev server</Button>
    {:else if row?.actions.includes("start")}
      <Button
        type="button"
        data-start-dev-server
        disabled={starting}
        onclick={() => void start()}
      >{starting ? "Starting…" : "Start dev server"}</Button>
    {/if}
  </div>
  {#if environments.actionError}
    <p class="error-note" role="alert" data-review-launch-error>{environments.actionError}</p>
  {/if}
</section>
