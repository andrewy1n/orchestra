<script lang="ts">
  import type { HubItem } from "../../api-types";
  import { hub } from "../state/hub.svelte";
  import HubPanel from "./HubPanel.svelte";
  import KindBadge from "./KindBadge.svelte";
  import PhaseCard from "./PhaseCard.svelte";

  type WorkEffort = { subject: string; kind: string; phases: HubItem[] };
  type WorkArea = { subject: string; title: string; efforts: Map<string, WorkEffort> };

  const groups = $derived.by(() => {
    const areas = new Map<string, WorkArea>();
    for (const item of hub.data?.active_phases ?? []) {
      let area = areas.get(item.area);
      if (!area) {
        area = { subject: item.area, title: item.area_title || item.area || "Unassigned", efforts: new Map() };
        areas.set(area.subject, area);
      }
      let effort = area.efforts.get(item.effort);
      if (!effort) {
        effort = { subject: item.effort, kind: item.effort_kind ?? "", phases: [] };
        area.efforts.set(effort.subject, effort);
      }
      effort.phases.push(item);
    }
    return [...areas.values()];
  });
</script>

<section class="hub" data-hub>
  <header class="hub-head">
    <h1 class="hub-h1">Work</h1>
  </header>
  {#if hub.error}
    <p class="hub-status" data-hub-status role="alert">Work unavailable. {hub.error}</p>
  {:else if !hub.data}
    <p class="hub-status" data-hub-status role="status">Loading work…</p>
  {:else}
    {#if hub.data.needs_you.length}
      <HubPanel items={hub.data.needs_you} />
    {/if}
    {#if groups.length}
      <section class="hub-active" data-active-phases aria-label="Active phases">
        <h2 class="hub-section">Active phases <span class="hub-count">{hub.data.active_phases.length}</span></h2>
        {#each groups as area (area.subject)}
          <section class="work-area">
            <h3>{area.title}</h3>
            {#each area.efforts.values() as effort (effort.subject)}
              <section class="work-effort" data-work-effort={effort.subject}>
                <header>
                  <h4>{effort.subject}</h4>
                  {#if effort.kind}<KindBadge kind={effort.kind} />{/if}
                </header>
                <div class="work-cards">
                  {#each effort.phases as item (item.href)}
                    <PhaseCard {item} />
                  {/each}
                </div>
              </section>
            {/each}
          </section>
        {/each}
      </section>
    {:else}
      <p class="hub-status" data-hub-empty>No active phases.</p>
    {/if}
  {/if}
</section>
