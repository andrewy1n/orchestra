<script lang="ts">
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
  import * as Tabs from "$lib/components/ui/tabs/index.js";
  import type { DeliverResponse } from "../../../api-types";
  import type { GraphNode } from "../../../taskGraph";
  import { activityGroups } from "./activityModel";

  let { data, nodes, selected }: {
    data: DeliverResponse | null;
    nodes: GraphNode[];
    selected: GraphNode | undefined;
  } = $props();

  let tab = $state("activity");
  let search = $state("");
  let kind = $state("");
  let issuesOnly = $state(false);
  let selectedOnly = $state(false);
  const openGroups = new SvelteMap<string, boolean>();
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
    return new Date(at).toLocaleTimeString();
  }

  function field(value: unknown): string {
    return typeof value === "string" ? value : JSON.stringify(value) ?? "—";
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
            {#each group.rows as row (row.key)}
              {@const event = row.event}
              {@const expanded = openEvents.has(row.key)}
              <div class="border-t">
                <button type="button" class="event-row w-full px-2.5 py-1.5 text-left text-xs hover:bg-secondary/60" aria-expanded={expanded} onclick={() => expanded ? openEvents.delete(row.key) : openEvents.add(row.key)}>
                  <span class="text-muted-foreground" aria-hidden="true">{expanded ? "▾" : "▸"}</span>
                  <time class="whitespace-nowrap font-mono text-muted-foreground" datetime={event.at} title={event.at}>{eventTime(event.at)}</time>
                  <span class="event-scope truncate font-mono text-muted-foreground" title={event.scope}>{event.scope}</span>
                  <span class="w-fit rounded border px-1 font-mono text-xs" data-build-tone={row.issue ? event.kind === "FAULT" ? "bad" : "warn" : "dim"}>{event.kind}</span>
                  <span class="wrap-anywhere">{event.summary}</span>
                </button>
                {#if expanded}
                  <div class="border-t border-dashed bg-secondary/30 py-2 pr-3 pl-7 text-xs">
                    <dl class="event-details">
                      <dt>Scope</dt><dd>{event.scope}</dd>
                      {#if event.issue}<dt>Issue</dt><dd>{event.issue}</dd>{/if}
                      {#each Object.entries({ ...event.fields, ...event.stats }) as [name, value] (name)}
                        <dt>{name.replaceAll("_", " ")}</dt><dd>{field(value)}</dd>
                      {/each}
                    </dl>
                    {#if event.excerpt}
                      <pre class="mt-2 max-h-36 overflow-auto rounded border bg-background p-2 font-mono text-xs whitespace-pre-wrap">{event.excerpt}</pre>
                    {/if}
                  </div>
                {/if}
              </div>
            {/each}
          {/if}
        </div>
      {:else}
        <p class="empty">{groups.length ? "No events match the current filters." : "No activity telemetry recorded."}</p>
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
        <p class="empty">No runner pools recorded.</p>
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
        <p class="empty">No job costs recorded.</p>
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
    display: grid;
    grid-template-columns: .75rem max-content minmax(0, 8rem) minmax(4rem, auto) minmax(0, 1fr);
    align-items: baseline;
    gap: .5rem;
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
  @media (max-width: 640px) {
    .event-row { grid-template-columns: .75rem max-content minmax(3.5rem, auto) minmax(0, 1fr); }
    .event-scope { display: none; }
  }
</style>
