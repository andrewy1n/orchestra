<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { untrack } from "svelte";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import { Input } from "$lib/components/ui/input/index.js";
  import Status from "$lib/parts/Status.svelte";
  import { areas } from "$lib/state/areas.svelte";
  import { ideas } from "$lib/state/ideas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson } from "../../api";
  import type { AreasResponse, IdeasResponse } from "../../api-types";
  import { areaHref, backlogHref, effortHref, openHash, phaseHref } from "../../detail";
  import { ideasHref } from "../../ideas";
  import type { Snapshot } from "../../types";

  interface PaletteEntry {
    id: string;
    group: "Areas" | "Efforts" | "Phases" | "Ideas";
    title: string;
    subtitle: string;
    href: string;
    keywords: string;
  }

  let { open = $bindable(false) }: { open: boolean } = $props();
  let query = $state("");
  let activeIndex = $state(0);
  let loading = $state(false);
  let extraSnapshot = $state<Snapshot | null>(null);
  let extraAreas = $state<AreasResponse | null>(null);
  let extraIdeas = $state<IdeasResponse | null>(null);
  let fetchErrors = $state<string[]>([]);
  let inputEl = $state<HTMLInputElement | null>(null);

  const snapshotData = $derived(polling.snapshot ?? extraSnapshot);
  const areasData = $derived(areas.loaded ? areas.items : (extraAreas ?? []));
  const ideasData = $derived(ideas.data ?? extraIdeas);

  function errorMessage(err: unknown): string {
    return err instanceof Error ? err.message : String(err);
  }

  $effect(() => {
    if (!open) {
      query = "";
      activeIndex = 0;
      loading = false;
      fetchErrors = [];
      return;
    }
    const needSnap = untrack(() => !polling.snapshot && !extraSnapshot);
    const needAreas = untrack(() => !areas.loaded && !extraAreas);
    const needIdeas = untrack(() => !ideas.data && !extraIdeas);
    if (!needSnap && !needAreas && !needIdeas) {
      loading = false;
      fetchErrors = [];
      queueMicrotask(() => inputEl?.focus());
      return;
    }
    loading = true;
    fetchErrors = [];
    let cancelled = false;
    const errors: string[] = [];
    void Promise.all([
      needSnap
        ? getJson<Snapshot>("snapshot")
            .then((d) => {
              if (!cancelled) extraSnapshot = d;
            })
            .catch((err: unknown) => {
              errors.push(`Couldn't load snapshot: ${errorMessage(err)}`);
            })
        : Promise.resolve(),
      needAreas
        ? getJson<AreasResponse>("areas")
            .then((d) => {
              if (!cancelled) extraAreas = d;
            })
            .catch((err: unknown) => {
              errors.push(`Couldn't load areas: ${errorMessage(err)}`);
            })
        : Promise.resolve(),
      needIdeas
        ? getJson<IdeasResponse>("ideas")
            .then((d) => {
              if (!cancelled) extraIdeas = d;
            })
            .catch((err: unknown) => {
              errors.push(`Couldn't load ideas: ${errorMessage(err)}`);
            })
        : Promise.resolve(),
    ]).finally(() => {
      if (cancelled) return;
      fetchErrors = errors;
      loading = false;
    });
    queueMicrotask(() => inputEl?.focus());
    return () => {
      cancelled = true;
      loading = false;
    };
  });

  const allEntries = $derived.by((): PaletteEntry[] => {
    const out: PaletteEntry[] = [];
    for (const area of areasData) {
      out.push({
        id: `area:${area.subject}`,
        group: "Areas",
        title: area.title || area.subject,
        subtitle: "Area",
        href: areaHref(area.subject),
        keywords: `${area.title} ${area.subject}`.toLowerCase(),
      });
    }
    for (const effort of snapshotData?.efforts ?? []) {
      out.push({
        id: `effort:${effort.effort}`,
        group: "Efforts",
        title: effort.effort,
        subtitle: [effort.area, effort.kind].filter(Boolean).join(", ") || "Effort",
        href: effortHref(effort.effort),
        keywords: `${effort.effort} ${effort.area} ${effort.goal}`.toLowerCase(),
      });
      for (const phase of effort.phases) {
        out.push({
          id: `phase:${effort.effort}/${phase.subject}`,
          group: "Phases",
          title: phase.title || phase.subject,
          subtitle: `${effort.effort}, ${phase.state.replaceAll("_", " ")}`,
          href: phaseHref(effort.effort, phase.subject),
          keywords: `${phase.title} ${phase.subject} ${effort.effort}`.toLowerCase(),
        });
      }
    }
    for (const idea of ideasData?.ideas ?? []) {
      const href =
        idea.effort && idea.backlog_available
          ? backlogHref(idea.effort, idea.id)
          : ideasHref(idea.area || null, idea.kind || null);
      out.push({
        id: `idea:${idea.id || idea.subject}`,
        group: "Ideas",
        title: idea.text || idea.subject,
        subtitle: [idea.area || "Unassigned", idea.kind].filter(Boolean).join(", "),
        href,
        keywords: `${idea.text} ${idea.subject} ${idea.area} ${idea.labels.join(" ")}`.toLowerCase(),
      });
    }
    return out;
  });

  const results = $derived.by(() => {
    const needle = query.trim().toLowerCase();
    const filtered = needle
      ? allEntries.filter((entry) => entry.keywords.includes(needle))
      : allEntries.slice(0, 20);
    return filtered.slice(0, 24);
  });

  $effect(() => {
    results.length;
    activeIndex = 0;
  });

  function choose(entry: PaletteEntry): void {
    open = false;
    openHash(entry.href);
  }

  function onInputKeyDown(event: KeyboardEvent): void {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (results.length > 0) activeIndex = (activeIndex + 1) % results.length;
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (results.length > 0) {
        activeIndex = (activeIndex - 1 + results.length) % results.length;
      }
    } else if (event.key === "Enter") {
      const picked = results[activeIndex];
      if (picked) {
        event.preventDefault();
        choose(picked);
      }
    }
  }
</script>

<Dialog.Root
  {open}
  onOpenChange={(next) => {
    open = next;
  }}
>
  <Dialog.Content
    showCloseButton={false}
    class="gap-0 overflow-hidden p-0 sm:max-w-xl"
    data-command-palette
    aria-describedby={undefined}
    onOpenAutoFocus={(event) => {
      event.preventDefault();
      inputEl?.focus();
    }}
  >
    <div class="flex items-center gap-2 border-b border-[var(--line)] px-3 py-2.5">
      <Search size={16} class="shrink-0 text-muted-foreground" aria-hidden="true" />
      <Input
        bind:ref={inputEl}
        type="search"
        class="border-0 bg-transparent px-0 shadow-none focus-visible:ring-0"
        data-palette-input
        aria-label="Quick jump"
        placeholder="Jump to area, effort, phase, or idea…"
        bind:value={query}
        onkeydown={onInputKeyDown}
      />
    </div>
    <div class="max-h-96 overflow-y-auto p-1.5" role="listbox" aria-label="Search results">
      {#if fetchErrors.length > 0}
        <div
          role="alert"
          data-palette-error
          class="mb-1 rounded-[var(--corner)] border border-[color-mix(in_srgb,var(--fail)_35%,transparent)] bg-[var(--fail-bg)] px-3 py-2 text-xs text-[var(--fail)]"
        >
          {#each fetchErrors as msg, i (i)}
            <p class="m-0">{msg}</p>
          {/each}
        </div>
      {/if}
      {#if loading && results.length === 0}
        <p class="px-3 py-4 text-xs text-muted-foreground">Loading index…</p>
      {:else if results.length === 0 && fetchErrors.length === 0}
        <p class="px-3 py-4 text-xs text-muted-foreground">No matching items.</p>
      {:else if results.length > 0}
        {#each results as entry, idx (entry.id)}
          <button
            type="button"
            role="option"
            aria-selected={idx === activeIndex}
            class={[
              "flex w-full items-center justify-between gap-3 rounded-[var(--corner)] px-2.5 py-2 text-left text-sm",
              idx === activeIndex ? "bg-[var(--accent-bg)] text-[var(--ink)]" : "hover:bg-[var(--sunken)]",
            ]}
            data-palette-item={entry.id}
            onclick={() => choose(entry)}
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate font-medium">{entry.title}</span>
              <span class="block truncate text-xs text-muted-foreground">{entry.subtitle}</span>
            </span>
            <Status>{entry.group}</Status>
          </button>
        {/each}
      {/if}
    </div>
    <footer class="flex items-center justify-between border-t border-[var(--line)] px-3 py-1.5 text-xs text-muted-foreground">
      <span>↑↓ navigate, Enter open</span>
      <span>Esc close</span>
    </footer>
  </Dialog.Content>
</Dialog.Root>
