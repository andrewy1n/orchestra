<script lang="ts">
  import { Button } from "$lib/components/ui/button";
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import { groupByArea, type RailItem, railItems, routePhase } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import NeedsPeek from "./peeks/NeedsPeek.svelte";

  let { onNavigate }: { onNavigate: () => void } = $props();

  function followLink(event: MouseEvent): void {
    if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      onNavigate();
    }
  }

  const rail = $derived(
    railItems(
      navigation.route,
      polling.snapshot,
      areas.items,
      areas.loaded,
      polling.selectedEffort,
    ),
  );
  const currentView = $derived(
    polling.snapshot?.efforts.find(
      (view) => view.effort === rail.items.find((item) => item.current)?.key,
    ),
  );
  const phaseEffort = $derived(
    routePhase(navigation.route, polling.snapshot?.efforts ?? [])?.effort.effort,
  );
  let showDonePhases = $state(false);
  const onProductOverview = $derived(
    navigation.route.name === "areas" && navigation.route.parts[1] !== "unassigned",
  );
  const heading = $derived(
    rail.level === "area"
      ? "Areas"
      : rail.level === "phase"
        ? (phaseEffort ?? "Phases")
        : (areas.items.find((area) => area.subject === currentView?.area)?.title ??
          "Efforts"),
  );
  const kinds = $derived(
    new Map((polling.snapshot?.efforts ?? []).map((view) => [view.effort, view.kind])),
  );
  const hiddenKeys = $derived(
    new Set(
      rail.level === "effort" && !polling.showFinished
        ? rail.items
            .filter((item) => item.finished && item.needs === 0 && !item.current)
            .map((item) => item.key)
        : rail.level === "phase" && !showDonePhases
          ? rail.items
              .filter((item) => item.finished && !item.current)
              .map((item) => item.key)
          : [],
    ),
  );
  const needs = $derived.by(() => {
    const efforts = polling.snapshot?.efforts ?? [];
    const { groups, unplaced } = groupByArea(efforts, areas.items);
    return new Map([
      ...efforts.map((view) => [view.effort, view.needs_you] as const),
      ...(rail.level === "area"
        ? [
            ...groups.map(({ area, efforts }) => [area.subject, efforts.flatMap((view) => view.needs_you)] as const),
            ["__unassigned__", unplaced.flatMap((view) => view.needs_you)] as const,
          ]
        : []),
    ]);
  });
  const shown = $derived(rail.items.filter((item) => !hiddenKeys.has(item.key)));
</script>

{#snippet row(item: RailItem, props: Record<string, unknown>)}
  <a
    {...props}
    class={[
      "flex w-full items-baseline gap-2 rounded-lg border border-transparent px-3 py-2 text-sm no-underline hover:bg-muted pointer-coarse:min-h-11",
      item.current &&
        "bg-accent text-[var(--brand)]",
      item.finished && !item.current && "text-muted-foreground",
    ]}
    data-rail-item={item.key}
    href={item.href}
    onclick={followLink}
    aria-current={item.current ? "page" : undefined}
  >
    <span class="min-w-0 flex-1">
      <span class={["name block text-sm", item.current ? "font-semibold" : "font-medium"]}>
        {item.label}
      </span>
      {#if rail.level === "effort"}
        {@const kind = kinds.get(item.key)}
        <span class="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs leading-snug text-muted-foreground">
          {#if kind}<KindBadge {kind} />{/if}
          {#if item.finished}<span>finished</span>{/if}
          {#if item.dormant}<span>dormant</span>{/if}
        </span>
      {/if}
    </span>
    {#if item.needs > 0}
      <span
        class="shrink-0 text-xs font-semibold tabular-nums text-muted-foreground"
        data-rail-needs
      >{item.needs}<span class="sr-only">{" needs you"}</span></span>
    {/if}
    {#if rail.level === "phase" && item.finished}
      <span class="shrink-0 text-xs text-muted-foreground" data-rail-done>Done</span>
    {/if}
  </a>
{/snippet}

{#if rail.level !== "product"}
  <nav class="rail" id="context-navigation" data-rail-level={rail.level} aria-label={heading}>
    {#if rail.level === "area"}
      <a
        class={[
          "mb-3 flex w-full items-baseline rounded-lg border border-transparent px-3 py-2 text-sm no-underline hover:bg-muted pointer-coarse:min-h-11",
          onProductOverview &&
            "bg-accent text-[var(--brand)]",
        ]}
        data-rail-overview
        href="#/areas"
        onclick={followLink}
        aria-current={onProductOverview ? "page" : undefined}
      >
        <span class={["name block text-sm", onProductOverview ? "font-semibold" : "font-medium"]}>
          Product overview
        </span>
      </a>
    {/if}
    <h2 class="rail-heading">{heading}</h2>
    {#if polling.loading}
      <p class="empty-note">Loading…</p>
    {:else if polling.error}
      <p class="error-note">{polling.error}</p>
    {:else}
      {#each shown as item (item.key)}
        {#if item.needs > 0}
          <LinkPeek side="right">
            {#snippet trigger(props)}{@render row(item, props)}{/snippet}
            <NeedsPeek items={needs.get(item.key) ?? []} />
          </LinkPeek>
        {:else}
          {@render row(item, {})}
        {/if}
      {/each}
      {#if rail.level === "effort" && (hiddenKeys.size > 0 || polling.showFinished)}
        <Button
          variant="ghost"
          size="xs"
          class="mt-2.5 w-full justify-start aria-pressed:bg-muted pointer-coarse:min-h-11"
          data-act="show-finished"
          aria-pressed={polling.showFinished}
          title="Show finished efforts"
          onclick={() => (polling.showFinished = !polling.showFinished)}
        >
          {polling.showFinished ? "Hide finished" : `${hiddenKeys.size} finished`}
        </Button>
      {/if}
      {#if rail.level === "phase" && (hiddenKeys.size > 0 || showDonePhases)}
        <Button
          variant="ghost"
          size="xs"
          class="mt-2.5 w-full justify-start aria-pressed:bg-muted pointer-coarse:min-h-11"
          data-act="show-done-phases"
          aria-pressed={showDonePhases}
          title="Show done phases"
          onclick={() => (showDonePhases = !showDonePhases)}
        >
          {showDonePhases ? "Hide done" : `Show ${hiddenKeys.size} done`}
        </Button>
      {/if}
    {/if}
  </nav>
{/if}

<style>
  .rail-heading {
    margin: 2px 12px 9px;
    font-size: var(--text-xs);
    font-weight: 650;
    color: var(--text-muted);
  }
</style>
