<script lang="ts">
  import ArrowUpRight from "@lucide/svelte/icons/arrow-up-right";
  import { areaRollup, groupByArea, startedIdeas } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { areaHref, effortHref, openHash, phaseHref } from "../../detail";
  import { renderMarkdown } from "../../markdown";
  import Area from "./Area.svelte";
  import KindBadge from "./KindBadge.svelte";
  import ProductOverview from "./ProductOverview.svelte";

  let showUnassigned = $state(false);
  let effortSelection = $state<{ area: string; effort: string } | null>(null);
  let phaseSelection = $state<{ effort: string; phase: string } | null>(null);

  const grouped = $derived(groupByArea(polling.snapshot?.efforts ?? [], areas.items));
  const requestedArea = $derived(areas.subject);
  const unassigned = $derived(!requestedArea && (showUnassigned || grouped.groups.length === 0));
  const selected = $derived(
    unassigned ? null : requestedArea
      ? grouped.groups.find((group) => group.area.subject === requestedArea) ?? null
      : grouped.groups[0] ?? null,
  );
  const area = $derived(selected?.area);
  const efforts = $derived(unassigned ? grouped.unplaced : selected?.efforts ?? []);
  const selectionKey = $derived(unassigned ? "unassigned" : area ? `area:${area.subject}` : "");
  const chosen = $derived(
    effortSelection?.area === selectionKey
      ? efforts.find((effort) => effort.effort === effortSelection?.effort)
      : undefined,
  );
  const phases = $derived([...(chosen?.phases ?? [])].sort((a, b) => a.ordinal - b.ordinal));
  const phase = $derived(
    phaseSelection?.effort === chosen?.effort
      ? phases.find((item) => item.subject === phaseSelection?.phase)
      : undefined,
  );
  const rollup = $derived(area ? areaRollup(polling.snapshot?.efforts ?? [], area) : null);
  const areaOrigins = $derived(areas.items.flatMap(startedIdeas));

  $effect(() => {
    selectionKey;
    effortSelection = null;
    phaseSelection = null;
  });

  function chooseEffort(effort: string): void {
    effortSelection = { area: selectionKey, effort };
    phaseSelection = null;
  }

  function chooseUnassigned(): void {
    showUnassigned = true;
    effortSelection = null;
    phaseSelection = null;
    openHash("#/areas");
  }
</script>

<section class="product-index area-explorer" data-product-index={!requestedArea ? "" : undefined} data-area-screen={requestedArea ? "" : undefined}>
  <h1 class="text-xl font-semibold" data-area-title={requestedArea ? "" : undefined}>
    {requestedArea ? area?.title || requestedArea : "Areas"}
  </h1>

  {#if areas.error}
    <p class="error-note" role="alert">{areas.error}</p>
  {:else if !areas.loaded}
    <p class="empty-note" role="status">Loading areas…</p>
  {:else}
    <div class="area-explorer-grid">
      <section class="area-explorer-pane" aria-label="Area selection">
        <h2>Browse areas</h2>
        <nav aria-label="Areas directory" class="explorer-rail">
          {#each grouped.groups as group (group.area.subject)}
            <a
              class="explorer-choice"
              data-area-choice={group.area.subject}
              href={areaHref(group.area.subject)}
              aria-current={area?.subject === group.area.subject ? "page" : undefined}
              onclick={() => {
                showUnassigned = false;
                effortSelection = null;
                phaseSelection = null;
              }}
            >{group.area.title || group.area.subject}</a>
          {/each}
          {#if grouped.unplaced.length}
            <button type="button" class="explorer-choice" aria-pressed={unassigned} onclick={chooseUnassigned}>Unassigned</button>
          {/if}
        </nav>
        {#if !grouped.groups.length}
          <p class="empty-note">No areas recorded.</p>
        {/if}
        {#if area && rollup}
          <section class="area-explorer-scope" data-area-preview={area.subject}>
            <h3>{area.title || area.subject}</h3>
            <div class="md" data-area-scope>{@html renderMarkdown(area.scope)}</div>
            <p class="area-stats" data-area-stats>
              {#if polling.snapshot}
                <span>{rollup.efforts} {rollup.efforts === 1 ? "effort" : "efforts"}</span>
                <span>{rollup.needs} needs you</span>
              {/if}
              <span>{rollup.openIdeas} open {rollup.openIdeas === 1 ? "idea" : "ideas"}</span>
            </p>
          </section>
        {/if}
      </section>

      <section class="area-explorer-pane" aria-label="Effort selection">
        <h2>Efforts</h2>
        {#if requestedArea && !selected}
          <p class="empty-note">No area named {requestedArea}.</p>
        {:else if polling.error}
          <p class="error-note" role="alert">{polling.error}</p>
        {:else if !polling.snapshot}
          <p class="empty-note" role="status">Loading efforts…</p>
        {:else if !efforts.length}
          <p class="empty-note">{unassigned ? "No unassigned efforts." : "No efforts in this area."}</p>
        {:else}
          <ul class="area-explorer-list" data-area-efforts>
            {#each efforts as effort (effort.effort)}
              <li class="area-effort-choice" data-explorer-effort={effort.effort}>
                <button type="button" class="explorer-choice" aria-pressed={chosen?.effort === effort.effort} onclick={() => chooseEffort(effort.effort)}>
                  <strong>{effort.effort}</strong>
                  {#if effort.kind}<KindBadge kind={effort.kind} />{/if}
                  {#if effort.goal}<span class="area-effort-goal">{effort.goal}</span>{/if}
                </button>
                <a class="area-effort-link" data-effort-row={effort.effort} href={effortHref(effort.effort)}>
                  <ArrowUpRight size={17} aria-hidden="true" />
                  <span class="sr-only">Open effort {effort.effort}</span>
                </a>
                {#each effort.origin_ideas ?? areaOrigins.filter((idea) => idea.effort === effort.effort) as idea (idea.subject)}
                  <p class="area-effort-origin" data-effort-origin={idea.subject} data-idea={idea.subject}>
                    <span>From idea</span> {idea.text || idea.subject}
                    {#if idea.state}<span class="state-chip" data-idea-state>{idea.state}</span>{/if}
                  </p>
                {/each}
              </li>
            {/each}
          </ul>
        {/if}
      </section>

      <section class="area-explorer-pane" aria-label="Phase selection">
        <h2>Phases</h2>
        {#if !chosen}
          <p class="empty-note">Select an effort to see its phases.</p>
        {:else if !phases.length}
          <p class="empty-note">No phases in this effort.</p>
        {:else}
          <ul class="area-explorer-list">
            {#each phases as item (item.subject)}
              <li>
                <button type="button" class="explorer-choice" aria-pressed={phase?.subject === item.subject} onclick={() => (phaseSelection = { effort: chosen.effort, phase: item.subject })}>
                  {item.title || item.subject}
                </button>
              </li>
            {/each}
          </ul>
          {#if phase}
            <section class="area-phase-summary" aria-label="Phase summary">
              <h3>{phase.title || phase.subject}</h3>
              <p class="area-phase-state">{phase.stage || phase.state.replaceAll("_", " ")}</p>
              <p>{phase.total ? `${phase.done} of ${phase.total} tasks done` : "No tasks yet"}</p>
              {#if phase.requirements != null}<p>{phase.verified ?? 0} of {phase.requirements} requirements proven</p>{/if}
              <a class="explorer-link" href={phaseHref(chosen.effort, phase.subject)}>Open phase</a>
            </section>
          {/if}
        {/if}
      </section>
    </div>

    {#if area && selected}
      {#key area.subject}
        <Area {area} efforts={selected.efforts} />
      {/key}
    {/if}
  {/if}

  {#if !requestedArea}
    <details class="explorer-disclosure">
      <summary>Product overview</summary>
      <ProductOverview />
    </details>
  {/if}
</section>
