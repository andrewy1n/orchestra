<script lang="ts">
  import GitPullRequest from "@lucide/svelte/icons/git-pull-request";
  import { Button } from "$lib/components/ui/button";
  import Label from "$lib/parts/Label.svelte";
  import type { AreaCard, WorkGroup } from "../../../areaCards";
  import { effortHref, milestoneHref, phaseHref } from "../../../detail";
  import { stopState } from "../../../milestoneBranch";
  import BranchCard from "../BranchCard.svelte";
  import AreaIcon from "./AreaIcon.svelte";

  let { area, item }: { area: AreaCard; item: WorkGroup } = $props();

  const group = $derived(item.group);
  const title = $derived(group.milestone ? group.title : item.effort);
  const href = $derived(
    group.milestone ? milestoneHref(item.effort, group.key) : effortHref(item.effort),
  );
  const done = $derived(group.phases.filter((phase) => phase.state === "done").length);
  const review = $derived(
    group.phases.find(
      (phase) => stopState(phase) === "now" && phase.pull_request?.state === "open",
    ),
  );
</script>

<BranchCard
  effort={item.effort}
  phases={group.phases}
  tasks={item.tasks}
  label="Phases of {title}"
  open
  data-area-preview={area.key}
  data-area-active
>
  {#snippet head()}
    <AreaIcon name={area.icon} tone="now" />
    <div class="min-w-0 grow basis-48">
      <h2 class="text-xl font-semibold">
        <a class="hover:underline" data-area-choice={area.key} href={area.href}>{area.title}</a>
      </h2>
      <p class="text-sm text-muted-foreground">
        <a class="hover:underline" {href}>{title}</a>, {done} of {group.phases.length} phases done
      </p>
    </div>
    {#if area.needs}<Label data-area-needs>{area.needs} {area.needs === 1 ? "needs" : "need"} you</Label>{/if}
    {#if review?.pull_request}
      <Button
        class="rounded-full px-4 pointer-coarse:min-h-11"
        href="{phaseHref(item.effort, review.subject)}/tab/review"
        data-area-review
      >
        <GitPullRequest size={16} aria-hidden="true" />
        Review #{review.pull_request.number}
      </Button>
    {/if}
  {/snippet}
</BranchCard>
