<script lang="ts">
  import type { DeliverResponse } from "../../../api-types";
  import { buildStatus, isLive, type StatusTone } from "./buildStatus";

  let {
    data,
    receivedAt,
    done = false,
  }: { data: DeliverResponse; receivedAt: number; done?: boolean } = $props();

  let now = $state(Date.now());
  const live = $derived(isLive(data));

  $effect(() => {
    if (!live) return;
    now = Date.now();
    const timer = setInterval(() => {
      now = Date.now();
    }, 1000);
    return () => clearInterval(timer);
  });

  const status = $derived(buildStatus(data, Math.max(0, (now - receivedAt) / 1000)));
  const metrics = $derived(
    done ? status.metrics.filter(({ label }) => label === "cost" || label === "tokens") : status.metrics,
  );
  const tones: Record<StatusTone, string> = {
    run: "text-[var(--build-info)]",
    warn: "text-[var(--build-warning)]",
    bad: "text-[var(--build-failure)]",
    ok: "text-[var(--build-success)]",
    dim: "text-muted-foreground",
  };
</script>

<div class="run-status" class:is-done={done} data-build-status data-run-state={status.state}>
  {#if !done}
    <div class="run-state">
      <b class={tones[status.tone]} data-run-state-label>{status.state}</b>
      <span class="build-run-meta text-muted-foreground" data-run-meta>
        {#each status.meta as value}
          <span>{value}</span>
        {/each}
      </span>
      {#each status.notes as note (note)}
        <span class={tones[status.tone]} data-run-note>{note}</span>
      {/each}
    </div>
  {/if}
  {#if data.run}
    <div class="run-metrics" data-run-metrics>
      {#each metrics as metric (metric.label)}
        <span data-metric={metric.label}><b>{metric.value}</b> {metric.label}</span>
      {/each}
    </div>
  {/if}
</div>

<style>
  .build-run-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 12px;
    font-size: var(--text-xs);
  }
</style>
