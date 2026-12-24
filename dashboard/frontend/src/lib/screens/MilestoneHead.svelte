<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import { milestoneHref } from "../../detail";
  import { groupMeta, type MilestoneGroup } from "../../milestones";

  let {
    effort,
    group,
    open,
    onToggle,
  }: {
    effort: string;
    group: MilestoneGroup;
    open: boolean;
    onToggle: () => void;
  } = $props();
</script>

<div class="surface-band milestone-head">
  <button
    type="button"
    class="fold-toggle"
    aria-expanded={open}
    aria-label="Phases of {group.title}"
    data-milestone-toggle={group.key || "ungrouped"}
    onclick={onToggle}
  >
    <ChevronRight size={16} aria-hidden="true" />
  </button>
  {#if group.milestone}
    <a class="milestone-title" data-milestone-link={group.key} href={milestoneHref(effort, group.key)}>{group.title}</a>
  {:else}
    <span class="milestone-title">{group.title}</span>
  {/if}
  <span class="milestone-meta">{groupMeta(group)}</span>
</div>
