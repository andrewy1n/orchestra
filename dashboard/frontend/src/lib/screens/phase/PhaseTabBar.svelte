<script lang="ts">

  import type { Snippet } from "svelte";
  import * as Tabs from "$lib/components/ui/tabs/index.js";
  import { PHASE_TAB_LABELS, PHASE_TABS, type PhaseTab } from "../../../phaseChrome";

  let {
    active,
    onselect,
    children,
  }: { active: PhaseTab; onselect: (tab: PhaseTab) => void; children?: Snippet } = $props();
</script>

<Tabs.Root class="grid min-w-0 gap-3" value={active} onValueChange={(tab) => onselect(tab as PhaseTab)}>
  <Tabs.List class="phase-tabs" aria-label="Phase details" data-phase-tabs>
    {#each PHASE_TABS as tab (tab)}
      <Tabs.Trigger class="phase-tab" value={tab} data-phase-tab={tab}>
        {PHASE_TAB_LABELS[tab]}
      </Tabs.Trigger>
    {/each}
  </Tabs.List>
  <Tabs.Content value={active} class="min-w-0 rounded-lg border bg-card p-4 focus-visible:outline-2 focus-visible:outline-ring" data-phase-panel={active}>
    {@render children?.()}
  </Tabs.Content>
</Tabs.Root>
