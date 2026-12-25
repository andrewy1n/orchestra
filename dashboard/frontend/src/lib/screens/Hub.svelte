<script lang="ts">
  import LoadingSkeleton from "$lib/parts/LoadingSkeleton.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { hub } from "../state/hub.svelte";
  import HubPanel from "./HubPanel.svelte";
  import PhaseCard from "./PhaseCard.svelte";

  const drafts = $derived(
    new Map((hub.data?.needs_you ?? [])
      .filter((item) => item.kind === "draft-pr-blockers" || item.kind === "run-stopped")
      .map((item) => [item.href, item.details ?? [item.text]])),
  );
  const phases = $derived(hub.data?.active_phases ?? []);
</script>

<section class="page" data-hub>
  <header class="hub-head">
    <h1>Work</h1>
  </header>
  {#if hub.error}
    <p class="hub-status" data-hub-status role="alert">Work unavailable. {hub.error}</p>
  {:else if !hub.data}
    <LoadingSkeleton screen="work" />
  {:else}
    <div class="work-board" class:has-attention={hub.data.needs_you.length > 0}>
      {#if phases.length}
        <section class="hub-active" data-active-phases aria-label="Active phases">
          <SectionHeading title="In progress" count={phases.length} />
          {#each phases as item (item.href)}
            <PhaseCard {item} draftChecksInAttention={drafts.get(item.href)} />
          {/each}
        </section>
      {:else}
        <p class="hub-status" data-hub-empty>No active phases.</p>
      {/if}
      {#if hub.data.needs_you.length}
        <HubPanel items={hub.data.needs_you} {phases} />
      {/if}
    </div>
  {/if}
</section>

<style>
  .hub-status {
    padding: 16px;
    border: 1px dashed var(--input);
    border-radius: var(--radius);
    color: var(--text-muted);
  }

  .hub-status[role="alert"] {
    border-color: var(--fail);
    background: var(--fail-bg);
    color: var(--fail);
  }
</style>
