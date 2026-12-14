<script lang="ts">
  import type { DeliverResponse } from "../../../api-types";
  import { buildStatus, isLive, type StatusTone } from "./buildStatus";

  let { data, receivedAt }: { data: DeliverResponse; receivedAt: number } = $props();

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
  const tones: Record<StatusTone, string> = {
    run: "text-[var(--build-info)]",
    warn: "text-[var(--build-warning)]",
    bad: "text-[var(--build-failure)]",
    ok: "text-[var(--build-success)]",
    dim: "text-muted-foreground",
  };
</script>

<div
  class="mb-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-md border px-3 py-2 text-xs"
  data-build-status
  data-run-state={status.state}
>
  <div class="flex min-w-0 flex-wrap items-center gap-2.5">
    <b class="font-mono uppercase tracking-wider {tones[status.tone]}" data-run-state-label>{status.state}</b>
    <span class="build-run-meta font-mono text-muted-foreground" data-run-meta>
      {#each status.meta as value}
        <span>{value}</span>
      {/each}
    </span>
    {#each status.notes as note (note)}
      <span class="font-mono {tones[status.tone]}" data-run-note>{note}</span>
    {/each}
  </div>
  <div class="flex flex-wrap items-baseline gap-4 tabular-nums" data-run-metrics>
    {#each status.metrics as metric (metric.label)}
      <span data-metric={metric.label}>
        <b class="font-mono">{metric.value}</b>
        <span class="text-muted-foreground">{metric.label}</span>
      </span>
    {/each}
  </div>
</div>
