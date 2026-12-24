<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { DeliverResponse } from "../../../api-types";
  import { isLive } from "./buildStatus";
  import { timelineRows } from "./timelineModel";

  let { data }: { data: DeliverResponse } = $props();

  let now = $state(Date.now());
  const live = $derived(isLive(data));
  const rows = $derived(timelineRows(data, now));
  const crowded = $derived(rows.some((row) => row.start < 0.35 && row.end > 0.65));

  $effect(() => {
    if (!live) return;
    now = Date.now();
    const timer = setInterval(() => {
      now = Date.now();
    }, 1000);
    return () => clearInterval(timer);
  });
</script>

{#if rows.length}
  <section class="run-timeline" data-run-timeline>
    <SectionHeading title="Timeline" />
    <ol class="surface" class:is-crowded={crowded}>
      {#each rows as row (row.key)}
        <li data-timeline-row={row.key} style:--from={row.start} style:--to={row.end}>
          <span class="run-label">{row.label}</span>
          <span class="run-track">
            <span class="run-bar" class:is-live={row.live} aria-hidden="true"></span>
            <span class="run-note" class:is-before={!crowded && row.end > 0.65}>
              <b>{row.duration}</b> {row.live ? `so far, ${row.note}` : row.note}
            </span>
          </span>
        </li>
      {/each}
    </ol>
  </section>
{/if}
