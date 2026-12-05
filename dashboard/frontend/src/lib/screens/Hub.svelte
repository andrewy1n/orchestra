<script lang="ts">
  import { hub } from "../state/hub.svelte";
  import HubPanel from "./HubPanel.svelte";
  import PhaseCard from "./PhaseCard.svelte";
  import WorkNext from "./WorkNext.svelte";

  const workNext = $derived.by(() => {
    if (!hub.data) return [];
    const ranked = hub.data.work_next.filter((item) => item.kind !== "idea");
    const shown = new Set(ranked.map((item) => item.href));
    return [...ranked, ...hub.data.needs_you.filter((item) => !shown.has(item.href))].slice(0, 5);
  });
  const empty = $derived(
    hub.data !== null &&
      workNext.length === 0 &&
      hub.data.needs_you.length === 0 &&
      hub.data.active_phases.length === 0,
  );
</script>

<section class="hub" data-hub>
  <header class="hub-head">
    <h1 class="hub-h1">Work</h1>
  </header>
  {#if hub.error}
    <p class="hub-status" data-hub-status role="alert">{hub.error}</p>
  {:else if !hub.data}
    <p class="hub-status" data-hub-status>Loading work…</p>
  {/if}
  {#if hub.data}
    {#if empty}
      <p class="hub-status" data-hub-empty>Nothing is open.</p>
    {:else}
      {#if hub.data.active_phases.length > 0}
        <section class="hub-active" data-active-phases>
          <h2 class="hub-section">Active phases <span class="hub-count">{hub.data.active_phases.length}</span></h2>
          {#each hub.data.active_phases as phase (phase.href)}
            <PhaseCard item={phase} />
          {/each}
        </section>
      {/if}
      <div class="hub-split" data-hub-row>
        <div class="hub-split-main">
          <h2 class="hub-section">Work next</h2>
          <WorkNext items={workNext} />
        </div>
        {#if hub.data.needs_you.length > 0}
          <HubPanel name="needs-you" label="Needs you" items={hub.data.needs_you} />
        {/if}
      </div>
    {/if}
  {/if}
</section>
