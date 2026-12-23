<script lang="ts">
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
  import * as Tabs from "$lib/components/ui/tabs/index.js";
  import type { DeliverResponse } from "../../../api-types";
  import type { GraphNode } from "../../../taskGraph";
  import { activityGroups } from "./activityModel";

  const DEFAULT_GROUP_ROWS = 10;

  let {
    data,
    nodes,
    selected,
    loading = false,
    error = "",
  }: {
    data: DeliverResponse | null;
    nodes: GraphNode[];
    selected: GraphNode | undefined;
    loading?: boolean;
    error?: string;
  } = $props();

  let tab = $state("activity");
  let search = $state("");
  let kind = $state("");
  let issuesOnly = $state(false);
  let selectedOnly = $state(false);
  const openGroups = new SvelteMap<string, boolean>();
  const expandedGroups = new SvelteSet<string>();
  const openEvents = new SvelteSet<string>();
  const groups = $derived(data ? activityGroups(data, nodes) : []);
  const kinds = $derived([...new Set(groups.flatMap((group) => group.rows.map(({ event }) => event.kind)))].sort());
  const query = $derived(search.trim().toLowerCase());
  const filtered = $derived(groups.map((group) => ({
    ...group,
    rows: group.rows.filter((row) =>
      (!kind || row.event.kind === kind) &&
      (!issuesOnly || row.issue) &&
      (!selectedOnly || !selected || row.nodes.has(selected.id)) &&
      row.search.includes(query)
    ),
  })).filter((group) => group.rows.length));
  const filtering = $derived(Boolean(query || kind || issuesOnly || (selectedOnly && selected)));
  const runners = $derived(new Map(data?.runners.runners.map((runner) => [runner.name, runner])));
  const pools = $derived(data?.runners.tiers.filter((pool) => pool.runners.length) ?? []);

  function date(seconds: number | null | undefined): string {
    return seconds == null ? "—" : new Date(seconds * 1000).toLocaleString();
  }

  function eventTime(at: string): string {
    return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
</script>

<section class="mt-3 min-w-0 rounded-md border bg-card" aria-label="Deliver observability" data-observability-dock>
  <Tabs.Root bind:value={tab} class="gap-0">
    <Tabs.List class="dock-tabs" variant="line" aria-label="Deliver observability views">
      <Tabs.Trigger value="activity">Activity</Tabs.Trigger>
      <Tabs.Trigger value="runners">Runners{runners.size ? ` (${runners.size})` : ""}</Tabs.Trigger>
      <Tabs.Trigger value="cost">Cost Breakdown</Tabs.Trigger>
    </Tabs.List>

    <Tabs.Content value="activity" class="p-3">
      <div class="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <input class="min-w-44 flex-1 rounded border bg-background px-2 py-1.5" aria-label="Search activity" placeholder="Search events, tasks, runners…" type="search" bind:value={search} />
        <select class="rounded border bg-background px-2 py-1.5" aria-label="Event type" bind:value={kind}>
          <option value="">All event types</option>
          {#if kind && !kinds.includes(kind)}<option value={kind}>{kind}</option>{/if}
          {#each kinds as name (name)}
            <option value={name}>{name}</option>
          {/each}
        </select>
        <label class="inline-flex items-center gap-1.5 text-muted-foreground">
          <input type="checkbox" bind:checked={issuesOnly} /> Issues only
        </label>
        <label class="inline-flex items-center gap-1.5 text-muted-foreground">
          <input type="checkbox" checked={selectedOnly && !!selected} disabled={!selected} onchange={(event) => selectedOnly = event.currentTarget.checked} />
          Selected node{selected ? ` (${selected.label})` : ""}
        </label>
      </div>

      {#each filtered as group (group.key)}
        {@const open = openGroups.get(group.key) ?? (group.active || group.issues > 0 || filtering)}
        {@const showAll = filtering || expandedGroups.has(group.key) || group.rows.length <= DEFAULT_GROUP_ROWS}
        {@const visibleRows = showAll ? group.rows : group.rows.slice(0, DEFAULT_GROUP_ROWS)}
        {@const hiddenCount = group.rows.length - visibleRows.length}
        <div class="mb-2 overflow-hidden rounded border last:mb-0">
          <button type="button" class="flex w-full flex-wrap items-baseline justify-between gap-x-3 bg-secondary/60 px-2.5 py-1.5 text-left text-xs hover:bg-secondary" aria-expanded={open} onclick={() => openGroups.set(group.key, !open)}>
            <span class="font-semibold capitalize"><span aria-hidden="true">{open ? "▾" : "▸"}</span> {group.label}</span>
            <span class="flex gap-2 text-muted-foreground tabular-nums">
              {#if group.active}<span data-build-tone="run">Active</span>{/if}
              {#if group.issues}<span data-build-tone="warn">{group.issues} {group.issues === 1 ? "issue" : "issues"}</span>{/if}
              <span>{group.rows.length} {group.rows.length === 1 ? "event" : "events"}</span>
            </span>
          </button>
          {#if open}
            {#each visibleRows as row (row.key)}
              {@const event = row.event}
              {@const expanded = openEvents.has(row.key)}
              <div class="border-t">
                <button type="button" class="event-row w-full px-2.5 py-2 text-left text-xs hover:bg-secondary/50" aria-expanded={expanded} onclick={() => expanded ? openEvents.delete(row.key) : openEvents.add(row.key)}>
                  <div class="event-row-top">
                    <span class="text-muted-foreground" aria-hidden="true">{expanded ? "▾" : "▸"}</span>
                    <span class="event-kind-pill" data-build-tone={row.issue ? event.kind === "FAULT" ? "bad" : "warn" : "dim"}>{row.kindLabel}</span>
                    <span class="event-summary">{row.displaySummary}</span>
                    <time class="whitespace-nowrap font-mono text-xs text-muted-foreground" datetime={event.at} title={event.at}>{eventTime(event.at)}</time>
                  </div>
                  {#if row.scopeLabel || event.issue}
                    <div class="event-row-meta">
                      {#if row.scopeLabel}<span title={event.scope}>{row.scopeLabel}</span>{/if}
                      {#if event.issue}<span data-build-tone={event.kind === "FAULT" ? "bad" : "warn"}>{event.issue}</span>{/if}
                    </div>
                  {/if}
                </button>
                {#if expanded}
                  <div class="border-t border-dashed bg-secondary/30 py-2 pr-3 pl-7 text-xs">
                    {#if row.summaryClipped}
                      <p class="m-0 mb-2 text-foreground [overflow-wrap:anywhere]">{event.summary}</p>
                    {/if}
                    {#if row.details.length || event.scope || event.issue}
                      <dl class="event-details">
                        <dt>Scope</dt><dd>{event.scope}</dd>
                        {#if event.issue}<dt>Issue</dt><dd>{event.issue}</dd>{/if}
                        {#each row.details as item (item.label)}
                          <dt>{item.label}</dt><dd>{item.value}</dd>
                        {/each}
                      </dl>
                    {/if}
                    {#if event.excerpt}
                      <pre class="mt-2 max-h-36 overflow-auto rounded border bg-background p-2 font-mono text-xs whitespace-pre-wrap">{event.excerpt}</pre>
                    {/if}
                    {#if row.meta.length}
                      <p class="m-0 mt-2 flex flex-wrap gap-x-4 text-xs text-muted-foreground">
                        {#each row.meta as item (item.label)}
                          <span>{item.label}: {item.value}</span>
                        {/each}
                      </p>
                    {/if}
                  </div>
                {/if}
              </div>
            {/each}
            {#if hiddenCount > 0}
              <div class="border-t bg-secondary/20 px-2.5 py-1.5">
                <button
                  type="button"
                  class="text-xs font-medium text-muted-foreground hover:text-foreground"
                  data-activity-more={group.key}
                  onclick={() => expandedGroups.add(group.key)}
                >
                  Show {hiddenCount} earlier {hiddenCount === 1 ? "event" : "events"}
                </button>
              </div>
            {/if}
          {/if}
        </div>
      {:else}
        <p class="empty">
          {#if !data && loading}
            Loading activity telemetry…
          {:else if !data && error}
            Activity telemetry unavailable.
          {:else if groups.length}
            No events match the current filters.
          {:else}
            No activity telemetry recorded.
          {/if}
        </p>
      {/each}
    </Tabs.Content>

    <Tabs.Content value="runners" class="overflow-x-auto p-3">
      {#if pools.length}
        <table aria-label="Runner pools and usage">
          <thead><tr><th>Tier</th><th>Runner</th><th>State</th><th>Assignment</th><th>Cooldown ends</th><th>Quota usage</th><th>Quota reset</th></tr></thead>
          <tbody>
            {#each pools as pool (pool.tier)}
              {#each pool.runners as name (name)}
                {@const runner = runners.get(name)}
                <tr>
                  <td><span>{pool.tier}</span> <span class="text-muted-foreground">{pool.policy}</span></td>
                  <th scope="row">{name}</th>
                  <td class="capitalize" data-build-tone={runner?.state === "busy" ? "run" : runner?.state === "paused" ? "warn" : "dim"}>{runner?.state ?? "—"}</td>
                  <td>{[runner?.role, runner?.task, runner?.phase].filter(Boolean).join(", ") || "—"}</td>
                  <td>{date(runner?.cooldown_end)}</td>
                  <td>{runner?.quota_max == null ? "—" : `${runner.quota_used} / ${runner.quota_max}`}</td>
                  <td>{date(runner?.quota_reset)}</td>
                </tr>
              {/each}
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="empty">
          {#if !data && loading}
            Loading runner pools…
          {:else if !data && error}
            Runner pools unavailable.
          {:else}
            No runner pools recorded.
          {/if}
        </p>
      {/if}
    </Tabs.Content>

    <Tabs.Content value="cost" class="overflow-x-auto p-3">
      {#if data?.role_costs.length}
        <table aria-label="Cost by role">
          <thead><tr><th>Role</th><th>Jobs</th><th>Tokens</th><th>Cost</th><th>Share</th></tr></thead>
          <tbody>
            {#each data.role_costs as row (row.role)}
              <tr>
                <th scope="row">{row.role || "Role not recorded"}</th>
                <td>{row.jobs.toLocaleString()}</td>
                <td>{row.tokens_total.toLocaleString()}</td>
                <td>${row.cost_usd.toFixed(2)}</td>
                <td class="whitespace-nowrap">
                  {new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 }).format(row.share)}
                  <progress aria-label={`${row.role || "Unrecorded role"} cost share`} class="ml-1 h-1 w-14 align-middle accent-primary" value={row.share} max="1"></progress>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="empty">
          {#if !data && loading}
            Loading job costs…
          {:else if !data && error}
            Job costs unavailable.
          {:else}
            No job costs recorded.
          {/if}
        </p>
      {/if}
    </Tabs.Content>
  </Tabs.Root>
</section>

<style>
  :global(.dock-tabs[data-slot="tabs-list"]) {
    display: flex;
    justify-content: flex-start;
    flex-wrap: wrap;
    gap: 1rem;
    width: 100%;
    height: auto;
    padding: 0 .75rem;
    border-radius: 0;
    border-bottom: 1px solid var(--border);
    background: transparent;
  }
  :global(.dock-tabs [data-slot="tabs-trigger"]) {
    flex: 0 0 auto;
    height: 2rem;
    padding: 0;
    font-size: var(--text-xs);
  }
  .event-row {
    display: flex;
    flex-direction: column;
    gap: .2rem;
  }
  .event-row-top {
    display: grid;
    grid-template-columns: .75rem max-content minmax(0, 1fr) max-content;
    align-items: baseline;
    gap: .5rem;
  }
  .event-kind-pill {
    display: inline-block;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--secondary);
    padding: 0 .45rem;
    font-size: var(--text-xs);
    font-weight: 600;
    line-height: 1.4;
  }
  .event-summary {
    color: var(--foreground);
    overflow-wrap: anywhere;
  }
  .event-row-meta {
    display: flex;
    flex-wrap: wrap;
    gap: .6rem;
    padding-left: 1.25rem;
    font-size: var(--text-xs);
    color: var(--muted-foreground);
  }
  .event-details {
    display: grid;
    grid-template-columns: minmax(5rem, max-content) minmax(0, 1fr);
    gap: .3rem .65rem;
    overflow-wrap: anywhere;
  }
  dt { color: var(--muted-foreground); }
  dd { font-family: var(--font-mono); }
  table { width: 100%; border-collapse: collapse; font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
  th, td { padding: .375rem .5rem; vertical-align: top; text-align: left; border-bottom: 1px solid var(--border); }
  thead th { font-size: var(--text-xs); letter-spacing: .04em; text-transform: uppercase; color: var(--muted-foreground); }
  tbody tr:last-child > * { border-bottom: 0; }
  .empty { margin: 0; color: var(--muted-foreground); font-size: var(--text-xs); }
</style>
