<script lang="ts">
  import type { WorkGroup } from "../../../areaCards";
  import { effortHref, milestoneHref } from "../../../detail";
  import BranchCard from "../BranchCard.svelte";

  let { item, showEffort }: { item: WorkGroup; showEffort: boolean } = $props();

  const group = $derived(item.group);
  const done = $derived(group.phases.filter((phase) => phase.state === "done").length);
</script>

<BranchCard
  effort={item.effort}
  phases={group.phases}
  label="Phases of {group.title}"
  open
  data-open-milestone={group.key}
>
  {#snippet head()}
    <div class="min-w-0">
      <h3 class="text-base font-semibold">
        <a class="hover:underline" href={milestoneHref(item.effort, group.key)}>{group.title}</a>
      </h3>
      <p class="flex flex-wrap gap-x-4 text-sm text-muted-foreground">
        <span>{done} of {group.phases.length} phases done</span>
        {#if showEffort}<a class="hover:underline" href={effortHref(item.effort)}>{item.effort}</a>{/if}
      </p>
    </div>
  {/snippet}
</BranchCard>
