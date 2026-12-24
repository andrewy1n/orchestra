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

<style>
  .milestone-head {
    display: flex;
    gap: 6px;
    align-items: center;
    min-height: 40px;
    padding: 6px 22px 6px 12px;
    color: var(--ink);
    font-size: var(--text-sm);
  }

  .milestone-title {
    flex: 1;
    min-width: 0;
    color: var(--ink);
    font-weight: 600;
    text-decoration: none;
    overflow-wrap: anywhere;
  }

  a.milestone-title:hover {
    text-decoration: underline;
  }

  .milestone-meta {
    font-size: var(--text-xs);
    flex: 0 0 auto;
    color: var(--text-muted);
    font-weight: 500;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
</style>
