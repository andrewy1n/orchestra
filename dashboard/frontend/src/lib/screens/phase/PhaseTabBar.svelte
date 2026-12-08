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

<Tabs.Root value={active} onValueChange={(tab) => onselect(tab as PhaseTab)}>
  <Tabs.List variant="line" class="flex-wrap" data-phase-tabs>
    {#each PHASE_TABS as tab (tab)}
      <Tabs.Trigger class="pointer-coarse:min-h-11" value={tab} data-phase-tab={tab}>
        {PHASE_TAB_LABELS[tab]}
      </Tabs.Trigger>
    {/each}
  </Tabs.List>
</Tabs.Root>
<div class="min-w-0 rounded-[10px] border bg-card p-3.5 empty:hidden" data-phase-panel={active}>
  {@render children?.()}
</div>
