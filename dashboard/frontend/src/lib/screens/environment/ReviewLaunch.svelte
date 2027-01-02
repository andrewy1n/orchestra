<script lang="ts">
  import Play from "@lucide/svelte/icons/play";
  import { Button } from "$lib/components/ui/button/index.js";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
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
  const health = $derived(row ? healthSummary(row) : "");
  const tone = $derived(
    row?.state === "healthy"
      ? "ok"
      : row?.state === "failed"
        ? "bad"
        : "dim",
  );
  const explanation = $derived.by(() => {
    if (!row) return "Environment data is missing.";
    if (row.availability === "removed") return "Worktree removed.";
    if (row.availability === "replaced") return "Worktree replaced.";
    if (row.availability !== "available" || !row.current) {
      return row.reason || healthSummary(row);
    }
    if (row.owner_class === "job") {
      return "Delivery owns this environment. The phase app stays with the job.";
    }
    if (starting) return "Starting the phase worktree…";
    if (preview) return "Open the verified phase app in a separate tab.";
    if (row.actions.includes("start")) {
      return "Start the phase app locally from this worktree.";
    }
    return healthSummary(row);
  });
  const pending = $derived(environments.status === "loading" && !row);
  const showHealth = $derived(
    !!row && health.replace(/\.$/, "") !== explanation.replace(/\.$/, ""),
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

<div class="ledger-row info review-launch" data-review-launch data-tone={tone}>
  <span class="state"><Play size={20} aria-hidden="true" /></span>
  <span class="name">Phase app</span>
  <div class="outcome review-launch-copy">
    {#if pending}
      <LoadingLines label="environment" lines={1} />
    {:else}
      <p>{explanation}</p>
    {/if}
    {#if showHealth}
      <span class="env-health" data-tone={tone === "dim" ? "dim" : tone}>{health}</span>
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
</div>
