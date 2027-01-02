<script lang="ts">
  import Milestone from "@lucide/svelte/icons/milestone";
  import Status from "$lib/parts/Status.svelte";
  import type { HubItem, MilestoneDelivery } from "../../../api-types";
  import { milestoneHref } from "../../../detail";
  import PhaseBranches from "../PhaseBranches.svelte";
  import PhaseCard from "../PhaseCard.svelte";

  let {
    delivery,
    items,
    drafts,
  }: {
    delivery: MilestoneDelivery;
    items: HubItem[];
    drafts: Map<string, string[]>;
  } = $props();

  const done = $derived(
    delivery.phases.filter((phase) => phase.state === "done").length,
  );
  const rows = $derived(delivery.phases.map((phase) => ({ ...phase })));
</script>

<article
  class="surface tray milestone-delivery"
  data-milestone={delivery.slug}
  data-milestone-delivery
  data-state={delivery.state}
>
  <header class="milestone-delivery-head">
    <p class="kicker">
      <Milestone size={15} aria-hidden="true" />
      Milestone delivery
    </p>
    <h3>
      <a
        class="milestone-title-link"
        data-milestone-link
        href={milestoneHref(delivery.effort, delivery.slug)}
      >{delivery.title}</a>
    </h3>
    <p class="facts">
      <span>{done} of {delivery.phases.length} phases done</span>
      <span>Then one pull request to main</span>
    </p>
    {#if delivery.state === "stopped" && delivery.detail}
      <p class="milestone-stop-detail" data-stop-detail>{delivery.detail}</p>
    {/if}
    <div class="milestone-delivery-status">
      <Status
        tone={delivery.state === "running" ? "now" : "bad"}
        data-delivery-state
      >{delivery.state === "running" ? "Running" : "Stopped"}</Status>
    </div>
  </header>

  <div class="milestone-branch">
    <PhaseBranches
      effort={delivery.effort}
      phases={rows}
      tasks={[]}
      label="Phases of {delivery.title}"
    />
  </div>

  {#if items.length}
    <div class="well" data-milestone-well>
      {#each items as item (`${item.effort}/${item.subject}`)}
        <PhaseCard {item} draftChecksInAttention={drafts.get(item.href)} />
      {/each}
    </div>
  {/if}
</article>
