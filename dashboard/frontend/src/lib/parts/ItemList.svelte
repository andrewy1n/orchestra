<script lang="ts" module>
  import type Check from "@lucide/svelte/icons/check";

  export interface ListRow {
    key: string;
    href: string;
    title: string;
    line: string;
    link: { href: string; title: string } | null;
    area: string;
    areaTitle: string;
    recordedAt: string;
  }

  export interface ListGroup {
    id: string;
    title: string;
    open: boolean;
    tone: "now" | "done" | "dim";
    icon: typeof Check;
    rows: ListRow[];
  }
</script>

<script lang="ts">
  import SearchIcon from "@lucide/svelte/icons/search";
  import type { Snippet } from "svelte";
  import * as Tabs from "$lib/components/ui/tabs/index.js";
  import { relativeTime } from "../../hubText";
  import AreaMenu, { type AreaOption } from "./AreaMenu.svelte";
  import Label from "./Label.svelte";
  import Loadable from "./loading/Loadable.svelte";
  import SectionHeading from "./SectionHeading.svelte";

  let {
    title,
    noun,
    groups,
    sample = [],
    areas = [],
    initialArea = null,
    action,
    ...rest
  }: {
    title: string;
    noun: string;
    groups: ListGroup[] | null;
    sample?: ListGroup[];
    areas?: AreaOption[];
    initialArea?: string | null;
    action?: Snippet;
    [key: `data-${string}`]: string | boolean;
  } = $props();

  const EVERY = "all";
  const NONE = "none";

  let tab = $state<"open" | "closed">("open");
  let query = $state("");
  let area = $state(EVERY);

  $effect(() => {
    area = initialArea === null ? EVERY : initialArea === "" ? NONE : `area:${initialArea}`;
  });

  const rows = $derived((groups ?? []).flatMap((group) => group.rows));
  const options = $derived.by((): AreaOption[] => {
    const known = new Map<string, string>();
    for (const option of areas) known.set(option.value, option.label);
    for (const row of rows) if (row.area) known.set(row.area, row.areaTitle);
    const named = [...known].sort((a, b) => a[1].localeCompare(b[1])).map(([value, label]) => ({ value: `area:${value}`, label }));
    const loose = rows.some((row) => row.area === "") || initialArea === "";
    return [{ value: EVERY, label: "All areas" }, ...named, ...(loose ? [{ value: NONE, label: "Unassigned" }] : [])];
  });

  const counts = $derived({
    open: (groups ?? []).filter((group) => group.open).reduce((sum, group) => sum + group.rows.length, 0),
    closed: (groups ?? []).filter((group) => !group.open).reduce((sum, group) => sum + group.rows.length, 0),
  });
  const needle = $derived(query.trim().toLowerCase());
  const filtered = $derived(
    (groups ?? [])
      .filter((group) => group.open === (tab === "open"))
      .map((group) => ({
        ...group,
        rows: group.rows.filter((row) => {
          if (area === NONE ? row.area !== "" : area !== EVERY && `area:${row.area}` !== area) return false;
          return !needle || [row.title, row.line, row.areaTitle, row.key].some((text) => text.toLowerCase().includes(needle));
        }),
      }))
      .filter((group) => group.rows.length),
  );
  const narrowed = $derived(area !== EVERY || needle !== "");
</script>

<section class="page item-list" {...rest}>
  <div class="top">
    <h1>{title}</h1>
    {@render action?.()}
  </div>
  <Tabs.Root bind:value={tab} class="gap-0">
    <div class="bar">
      <Tabs.List variant="line" aria-label={`State of the ${noun}`}>
        <Tabs.Trigger value="open" data-filter="open">Open {#if groups}<span class="count">{counts.open}</span>{/if}</Tabs.Trigger>
        <Tabs.Trigger value="closed" data-filter="closed">Closed {#if groups}<span class="count">{counts.closed}</span>{/if}</Tabs.Trigger>
      </Tabs.List>
      <label class="find">
        <SearchIcon size={14} aria-hidden="true" />
        <input type="search" aria-label={`Search ${noun}`} placeholder="Search" bind:value={query} data-list-search />
      </label>
      <div class="areas"><AreaMenu label="Area" bind:value={area} {options} /></div>
    </div>
  </Tabs.Root>

  <Loadable data={groups ? filtered : null} {sample} label={noun}>
    {#snippet children(shown)}
  <div class="groups">
  {#each shown as group (group.id)}
    {@const Icon = group.icon}
    <section class="group" aria-label={group.title} data-group={group.id}>
      <div class="group-head">
        <span class="tile" data-tone={group.tone}><Icon size={16} aria-hidden="true" /></span>
        <SectionHeading title={group.title} count={group.rows.length} />
      </div>
      <ul class="surface rows">
        {#each group.rows as row (row.key)}
          <li class="row" data-item-row={row.key}>
            <div class="what">
              <a class="title" href={row.href}>{row.title}</a>
              <p class="line">
                {row.line}
                {#if row.link}<a class="inner explorer-link" href={row.link.href}>{row.link.title}</a>{/if}
              </p>
            </div>
            <span class="area"><Label tone="plain">{row.areaTitle}</Label></span>
            <time class="age" datetime={row.recordedAt}>{relativeTime(row.recordedAt)}</time>
          </li>
        {/each}
      </ul>
    </section>
  {:else}
    <p class="empty-note">{narrowed ? `No ${noun} match these filters.` : `No ${tab} ${noun}.`}</p>
  {/each}
  </div>
    {/snippet}
  </Loadable>
</section>

<style>
  .item-list {
    display: grid;
    gap: 22px;
    min-width: 0;
    max-width: 65rem;
    margin-inline: auto;
  }

  .top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
  }

  .bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0 20px;
    border-bottom: 1px solid var(--border);
  }

  .count {
    margin-inline-start: 5px;
    color: var(--text-muted);
    font-weight: 400;
    font-variant-numeric: tabular-nums;
  }

  .find {
    margin-inline-start: auto;
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    color: var(--text-muted);
  }

  .find:focus-within {
    color: var(--ink);
  }

  .find input {
    width: 9.5rem;
    min-width: 0;
    height: 32px;
    border: 0;
    outline: 0;
    background: none;
    color: var(--ink);
    font-size: var(--text-sm);
  }

  .groups {
    display: grid;
    gap: 22px;
  }

  .group {
    display: grid;
    gap: 10px;
  }

  .group-head {
    display: flex;
    align-items: center;
    gap: 9px;
  }

  .tile {
    --tone: var(--text-muted);
    display: flex;
    color: var(--tone);
  }

  .tile[data-tone="now"] {
    --tone: var(--stage-now-text);
  }

  .tile[data-tone="done"] {
    --tone: var(--stage-done-text);
  }

  .rows {
    display: grid;
    margin: 0;
    padding: 6px;
    list-style: none;
  }

  .row {
    position: relative;
    display: grid;
    grid-template-columns: minmax(0, 1fr) 9rem 6.5rem;
    align-items: center;
    gap: 2px 18px;
    padding: 11px 14px;
    border-radius: var(--corner);
  }

  .row:hover {
    background: color-mix(in oklab, var(--foreground) 5%, transparent);
  }

  .what {
    display: grid;
    gap: 1px;
    min-width: 0;
  }

  .title {
    justify-self: start;
    font-weight: 600;
    overflow-wrap: anywhere;
    text-wrap: pretty;
  }

  .title::after {
    content: "";
    position: absolute;
    inset: 0;
  }

  .title:focus-visible::after {
    outline: 2px solid var(--ring);
    outline-offset: -2px;
    border-radius: var(--corner);
  }

  .line {
    margin: 0;
    overflow: hidden;
    color: var(--text-muted);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .inner {
    position: relative;
    z-index: 1;
  }

  .area {
    min-width: 0;
  }

  .area :global(.label) {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    vertical-align: bottom;
  }

  .age {
    justify-self: end;
    color: var(--text-muted);
    font-size: var(--text-xs);
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }

  @media (width <= 40rem) {
    .areas {
      margin-inline-start: auto;
    }

    .find {
      flex: 1 0 100%;
      order: 3;
      margin-inline-start: 0;
      border-top: 1px solid var(--border);
    }

    .find input {
      width: 100%;
      height: 42px;
      font-size: var(--text-base);
    }

    .row {
      grid-template-columns: minmax(0, 1fr) auto;
      row-gap: 8px;
    }

    .what {
      grid-column: 1 / -1;
    }

    .line {
      white-space: normal;
    }
  }

  @media (pointer: coarse) {
    .title {
      min-height: 44px;
      align-content: center;
    }
  }
</style>
