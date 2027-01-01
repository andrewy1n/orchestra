<script lang="ts">
  import LoadingSkeleton from "$lib/parts/LoadingSkeleton.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { hub } from "../state/hub.svelte";
  import HubPanel from "./HubPanel.svelte";
  import PhaseCard from "./PhaseCard.svelte";
  import MilestoneDeliveryCard from "./work/MilestoneDelivery.svelte";
  import PlannedMilestones from "./work/PlannedMilestones.svelte";

  const phaseKey = (effort: string, subject: string) => `${effort}/${subject}`;
  const deliveryKey = (effort: string, slug: string) => `${effort}/${slug}`;

  const drafts = $derived(
    new Map((hub.data?.needs_you ?? [])
      .filter((item) => item.kind === "draft-pr-blockers" || item.kind === "run-stopped")
      .map((item) => [item.href, item.details ?? [item.text]])),
  );
  const phases = $derived(hub.data?.active_phases ?? []);
  const needs = $derived(hub.data?.needs_you ?? []);
  const deliveries = $derived(hub.data?.milestone_deliveries ?? []);
  const planned = $derived(hub.data?.planned_milestones ?? []);
  const deliveryPhaseKeys = $derived(
    new Set(
      deliveries.flatMap((delivery) =>
        delivery.phases.map((phase) => phaseKey(delivery.effort, phase.subject)),
      ),
    ),
  );
  const singles = $derived(
    phases.filter(
      (item) => !deliveryPhaseKeys.has(phaseKey(item.effort, item.subject)),
    ),
  );
  const activeFor = $derived(
    new Map(
      deliveries.map((delivery) => [
        deliveryKey(delivery.effort, delivery.slug),
        phases.filter(
          (item) =>
            item.effort === delivery.effort &&
            delivery.phases.some((phase) => phase.subject === item.subject),
        ),
      ]),
    ),
  );
  const cardCount = $derived(deliveries.length + singles.length);
  const hasSide = $derived(needs.length > 0 || planned.length > 0);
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
    <div class="work-board" class:has-attention={hasSide}>
      {#if cardCount > 0}
        <section class="hub-active" data-active-phases aria-label="Active phases">
          <SectionHeading title="In progress" count={cardCount} />
          {#each deliveries as delivery (`${delivery.effort}/${delivery.slug}`)}
            <MilestoneDeliveryCard
              {delivery}
              items={activeFor.get(deliveryKey(delivery.effort, delivery.slug)) ?? []}
              {drafts}
            />
          {/each}
          {#each singles as item (item.href)}
            <PhaseCard {item} draftChecksInAttention={drafts.get(item.href)} />
          {/each}
        </section>
      {:else}
        <p class="hub-status" data-hub-empty>No active phases.</p>
      {/if}
      {#if hasSide}
        <div class="work-side">
          {#if needs.length}
            <HubPanel items={needs} {phases} />
          {/if}
          {#if planned.length}
            <PlannedMilestones milestones={planned} />
          {/if}
        </div>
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
