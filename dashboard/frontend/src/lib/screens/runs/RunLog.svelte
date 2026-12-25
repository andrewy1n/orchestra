<script lang="ts">
  import { SvelteSet } from "svelte/reactivity";
  import { Button } from "$lib/components/ui/button/index.js";
  import FilterChips from "$lib/parts/FilterChips.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import RunItem from "./RunItem.svelte";
  import { countTones, filterRuns, plural, type RunEntry, type RunFilter, runDays } from "./runsModel";

  let { entries, now }: { entries: RunEntry[]; now: number } = $props();

  const FIRST = 12;
  let filter = $state<RunFilter>("all");
  let all = $state(false);
  const opened = new SvelteSet<string>();

  const counts = $derived(countTones(entries));
  const options = $derived([
    { value: "all" as const, label: "All", count: entries.length },
    { value: "stopped" as const, label: "Stopped", count: counts.stopped },
    { value: "finished" as const, label: "Finished", count: counts.finished },
    { value: "cancelled" as const, label: "Cancelled", count: counts.cancelled },
  ]);
  const found = $derived(filterRuns(entries, filter));
  const totals = $derived(new Map(runDays(found).map((day) => [day.key, day.entries.length])));
  const days = $derived(runDays(all ? found : found.slice(0, FIRST)));

  export function open(id: string): void {
    if (!found.some((entry) => entry.id === id)) filter = "all";
    if (found.findIndex((entry) => entry.id === id) >= FIRST) all = true;
    opened.add(id);
  }

  function onToggle(id: string, isOpen: boolean): void {
    if (isOpen) opened.add(id);
    else opened.delete(id);
  }
</script>

<section aria-label="Run log" data-run-log>
  <FilterChips label="Filter the runs" {options} bind:value={filter} />
  {#each days as day (day.key)}
    <div class="day">
      <div class="heading"><SectionHeading title={day.label} count={totals.get(day.key)} /></div>
      {#each day.entries as entry (entry.id)}
        <RunItem {entry} {now} open={opened.has(entry.id)} ontoggle={(isOpen) => onToggle(entry.id, isOpen)} />
      {/each}
    </div>
  {:else}
    <p class="empty-note">No run matches this filter.</p>
  {/each}
  {#if found.length > FIRST}
    <Button variant="outline" size="sm" class="mt-4 pointer-coarse:min-h-11" data-runs-more onclick={() => (all = !all)}>
      {all ? "Show fewer" : `Show ${plural(found.length - FIRST, "more run")}`}
    </Button>
  {/if}
</section>

<style>
  .day {
    margin-top: 22px;
  }

  .heading {
    padding-bottom: 9px;
    border-bottom: 1px solid var(--line);
  }
</style>
