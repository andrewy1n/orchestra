<script lang="ts">
  import { LinkPreview } from "bits-ui";
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Peek from "$lib/parts/Peek.svelte";
  import StageDots from "$lib/parts/StageDots.svelte";
  import { environments } from "$lib/state/environments.svelte";
  import { live } from "$lib/state/live.svelte";
  import type { HubItem } from "../../api-types";
  import { firstSentence, relativeTime } from "../../hubText";
  import BranchPeek from "./environment/BranchPeek.svelte";
  import { setupFailure } from "./environment/environmentModel";
  import PhaseOrigins from "./PhaseOrigins.svelte";
  import LiveLine from "./story/LiveLine.svelte";
  import { plainReasons, stageNote } from "./work/blockers";
  import PhaseStatus from "./work/PhaseStatus.svelte";
  import RequirementRing from "./work/RequirementRing.svelte";
  import TaskSegments from "./work/TaskSegments.svelte";

  let { item, draftChecksInAttention = [] }: { item: HubItem; draftChecksInAttention?: string[] } = $props();

  const run = $derived(live.run(item.subject));
  const running = $derived(item.running || !!run);
  const progress = $derived(item.progress?.available ? item.progress : null);
  const preview = $derived(item.preview);
  const titles = $derived(new Map(preview.tasks.map((task) => [task.subject, task.title])));
  const blockedStage = $derived(!run && (progress?.stages.some((stage) => stage.state === "blocked") ?? false));
  const blockers = $derived(run ? [] : (item.progress?.blockers.items ?? []));
  const environment = $derived(environments.phaseRow(item.effort, item.subject));
  const setupBlock = $derived(setupFailure(environment));
  const blocked = $derived(blockers.length > 0 || blockedStage || !!setupBlock);
  const reasons = $derived(
    plainReasons(
      [
        ...(blockers.length ? blockers : progress?.reason && !run ? [progress.reason] : []),
        ...(setupBlock ? [setupBlock] : []),
      ],
      titles,
    ),
  );
  const unlisted = $derived(
    blockers.filter((detail) =>
      !draftChecksInAttention.includes(detail) || (blockedStage && detail === progress?.reason),
    ),
  );
  const visibleReason = $derived(plainReasons(unlisted, titles)[0]?.text || setupBlock);
  const note = $derived(progress?.reason && !run ? stageNote(progress.reason, titles) : "");
  const problem = $derived(firstSentence(preview.problem.replaceAll("`", "").replace(/^\s*[-*]\s+/, ""), 260));
  const heading = $derived(firstSentence(item.title));

  function asLink(props: Record<string, unknown>) {
    return { ...props, role: undefined, "aria-haspopup": undefined, "aria-expanded": undefined };
  }
</script>

<article class="surface phase-card" data-phase-card data-work-effort={item.effort}>
  <div class="surface-band pc-band">
    <strong data-area>{item.area_title}</strong>
    <Peek>
      {#snippet trigger(props)}
        <button {...props} type="button" class="peek-hint" data-effort>{item.effort}</button>
      {/snippet}
      <strong>{item.effort}</strong>
      {#if preview.goal}<p>{firstSentence(preview.goal, 220)}</p>{/if}
      <span class="peek-label">{preview.phases_done} of {preview.phases_total} phases done</span>
      {#if item.effort_kind}<span><KindBadge kind={item.effort_kind} /></span>{/if}
    </Peek>
  </div>

  <div class="pc-body">
    <header class="pc-head" data-card-header>
      {#if progress}
        <RequirementRing progress={progress.requirements} rows={preview.requirements} />
      {/if}
      <div class="pc-titles">
        {#if problem}
          <LinkPreview.Root openDelay={200} closeDelay={120}>
            <LinkPreview.Trigger>
              {#snippet child({ props })}
                <a
                  {...asLink(props)}
                  class="pc-title"
                  href={item.href}
                  data-title
                >{heading}</a>
              {/snippet}
            </LinkPreview.Trigger>
            <LinkPreview.Portal>
              <LinkPreview.Content class="peek-panel" data-peek align="start" sideOffset={8} collisionPadding={12}>
                <strong>The problem it solves</strong>
                <p>{problem}</p>
              </LinkPreview.Content>
            </LinkPreview.Portal>
          </LinkPreview.Root>
        {:else}
          <a class="pc-title" href={item.href} title={item.title} data-title>{heading}</a>
        {/if}
        <PhaseOrigins origins={item.origins} />
        <div class="pc-meta">
          {#if progress}
            <Peek>
              {#snippet trigger(props)}
                <button {...props} type="button" class="peek-hint" data-weight>{progress.weight} weight</button>
              {/snippet}
              <strong>How much process this phase gets</strong>
              <p>
                {progress.weight === "light"
                  ? "Light: it skips the separate spec and design reviews."
                  : "Full: the spec and design are reviewed before the build."}
              </p>
            </Peek>
          {/if}
          <BranchPeek {item} />
          <span data-reason>{running ? `Updated ${relativeTime(item.updated_at)}` : item.reason}</span>
          {#if progress?.repairs}<span data-repairs>{progress.repairs.label}</span>{/if}
        </div>
      </div>
      <PhaseStatus
        {blocked}
        {reasons}
        {running}
        tasks={preview.tasks}
        pullRequest={item.progress?.pull_request}
      />
    </header>

    {#if progress}
      <div class="pc-progress" data-phase-progress>
        <StageDots stages={progress.stages} current={progress.current} {note} />
        <TaskSegments
          progress={progress.tasks}
          tasks={preview.tasks}
          effort={item.effort}
          phase={item.subject}
        />
      </div>
    {:else}
      <p class="empty-note" data-progress-unavailable>Phase progress is unavailable.</p>
    {/if}
    {#if run}
      <LiveLine {run} href={item.href} />
    {/if}
    {#if visibleReason}
      <p class="pc-gate" data-gate>{visibleReason}</p>
    {/if}
  </div>
</article>
