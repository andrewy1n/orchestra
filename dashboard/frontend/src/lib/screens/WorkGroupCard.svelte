<script lang="ts">
  import type { WorkGroup } from "../../areaCards";
  import { milestoneHref } from "../../detail";
  import BranchCard from "./BranchCard.svelte";

  let { item }: { item: WorkGroup } = $props();

  const group = $derived(item.group);
  const done = $derived(group.phases.filter((phase) => phase.state === "done").length);
</script>

<BranchCard
  effort={item.effort}
  phases={group.phases}
  tasks={item.tasks}
  label="Phases of {group.title}"
  open
  data-open-milestone={group.key}
>
  {#snippet head()}
    <div class="min-w-0">
      <h3 class="text-base font-semibold">
        <a class="hover:underline" href={milestoneHref(item.effort, group.key)}>{group.title}</a>
      </h3>
      <p class="text-sm text-muted-foreground">{done} of {group.phases.length} phases done</p>
    </div>
  {/snippet}
</BranchCard>
