<script lang="ts">
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import Hourglass from "@lucide/svelte/icons/hourglass";
  import Maximize2 from "@lucide/svelte/icons/maximize-2";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import { Button } from "$lib/components/ui/button/index.js";
  import ModelName from "$lib/parts/ModelName.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { live } from "$lib/state/live.svelte";
  import { StoryFeed } from "$lib/state/story.svelte";
  import type { StoryMark } from "../../../api-types";
  import { formatDuration } from "../phase/buildStatus";
  import { clockTime, dayLabel } from "../runs/runsModel";
  import Checks from "./Checks.svelte";
  import JobConversation from "./JobConversation.svelte";
  import MarkDialog from "./MarkDialog.svelte";
  import StepDialog from "./StepDialog.svelte";
  import { checksSummary, costText, idleText, pastItems, stepResult, stepSeconds } from "./storyModel";

  let { phase }: { phase: string } = $props();

  const LIVE_ROWS = 7;
  const feed = new StoryFeed(() => phase);
  const story = $derived(feed.data);
  const current = $derived(story?.steps.filter((step) => step.result === "running") ?? []);
  const past = $derived(story ? pastItems(story) : []);
  const cost = $derived(story ? costText(story) : "");
  let id = $state("");
  let check = $state("");
  let opened = $state<StoryMark | null>(null);

  function day(at: number): string {
    return dayLabel(at * 1000);
  }

  function open(step: string, name = ""): void {
    check = name;
    id = step;
  }
</script>

{#snippet markLine(mark: StoryMark)}
  {#if mark.kind === "merge"}<GitMerge size={15} aria-hidden="true" />{:else if mark.kind === "wait"}<Hourglass size={15} aria-hidden="true" />{:else}<TriangleAlert size={15} aria-hidden="true" />{/if}
  <span>{mark.text}</span>
{/snippet}

{#if feed.error}
  <p class="error-note" role="alert" data-story-error>{feed.error}</p>
{/if}
{#if story && (story.running || past.length)}
  <section class="story" data-run-story={story.running ? "running" : "ended"}>
    <div class="title"><SectionHeading title="Run" />{#if cost}<span class="meta">{cost}</span>{/if}</div>
    <ol>
      {#each current as step (step.id)}
        {@const seconds = stepSeconds(step, live.now)}
        <li class="now">
          <time datetime={new Date(step.started_at * 1000).toISOString()}>{clockTime(step.started_at * 1000)}</time>
          <article class="surface" data-live-step={step.role}>
            <header>
              <h3>{step.title}</h3>
              <ModelName model={step.model} />
              <Status tone="now">Running {formatDuration(seconds ?? 0)}</Status>
              <Button size="icon-sm" variant="ghost" aria-label="Open a larger view of {step.title}" title="Open a larger view" onclick={() => open(step.id)}><Maximize2 /></Button>
            </header>
            {#if step.role === "checks"}
              <Checks {phase} {step} now={live.now} onpick={(name) => open(step.id, name)} />
            {:else}
              <JobConversation {phase} file={step.transcript_file} running start={step.started_at} last={LIVE_ROWS} />
            {/if}
          </article>
        </li>
      {/each}
      {#if story.running && !current.length}
        <li class="now">
          <time></time>
          <article class="surface" data-live-idle><Status tone="now" style="white-space: normal">{idleText(story)}</Status></article>
        </li>
      {/if}
      {#each past as item, index (item.key)}
        {@const label = day(item.at)}
        {#if label !== day(past[index - 1]?.at ?? (story.running ? live.now : 0))}
          <li class="day"><span></span><h3>{label}</h3></li>
        {/if}
        <li>
          <time datetime={new Date(item.at * 1000).toISOString()}>{clockTime(item.at * 1000)}</time>
          <article>
            {#if item.step}
              {@const step = item.step}
              {@const result = stepResult(step)}
              {@const seconds = stepSeconds(step, live.now)}
              {@const summary = step.role === "checks" ? checksSummary(step.checks) : step.summary}
              <button type="button" class="step" data-step={step.role} data-result={step.result} aria-haspopup="dialog" onclick={() => open(step.id)}>
                <span class="head">
                  <b>{step.title}</b><Status tone={result.tone}>{result.text}</Status><ModelName model={step.model} />
                  {#if seconds !== null}<span class="meta">{formatDuration(seconds)}</span>{/if}
                  {#if step.cost_usd !== null}<span class="meta">${step.cost_usd.toFixed(2)}</span>{/if}
                  <Maximize2 size={14} aria-hidden="true" />
                </span>
                {#if summary}<span class="gist">{summary}</span>{/if}
              </button>
            {:else if item.mark}
              {@const mark = item.mark}
              {#if mark.detail}
                <button type="button" class="step mark" data-mark={mark.kind} aria-haspopup="dialog" onclick={() => (opened = mark)}>
                  {@render markLine(mark)}<Maximize2 class="open" size={14} aria-hidden="true" />
                </button>
              {:else}
                <p class="mark" data-mark={mark.kind}>{@render markLine(mark)}</p>
              {/if}
            {/if}
          </article>
        </li>
      {/each}
    </ol>
  </section>
  <StepDialog {phase} steps={story.steps} bind:id bind:check />
  <MarkDialog bind:mark={opened} />
{/if}

<style>
  .story { display: grid; gap: 14px; }
  .title { display: flex; align-items: baseline; gap: 14px; }
  ol { margin: 0; padding: 0; list-style: none; }
  ol > li { display: grid; grid-template-columns: 44px minmax(0, 1fr); gap: 18px; }
  time { padding-top: 14px; color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; text-align: right; }
  li.now time { padding-top: 24px; }
  .day h3 { padding: 14px 0 6px; color: var(--text-muted); font-size: var(--text-xs); font-weight: 600; }
  article { min-width: 0; padding-left: 10px; }
  article:not(.surface) { border-left: 2px solid var(--line); }
  article.surface { display: grid; gap: 14px; margin-bottom: 14px; padding: 16px 22px 20px; }
  header { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; }
  header > :global(.status) { margin-left: auto; }
  header h3 { font-size: var(--text-base); font-weight: 660; overflow-wrap: anywhere; }
  .step { display: grid; gap: 4px; width: 100%; padding: 11px 12px; border-radius: var(--corner); text-align: left; cursor: pointer; }
  .step:hover { background: color-mix(in oklab, var(--foreground) 5%, transparent); }
  .step:focus-visible { outline: 2px solid var(--ring); outline-offset: -2px; }
  .head { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 14px; }
  .head > :global(svg) { margin-left: auto; color: var(--text-muted); }
  b { font-weight: 640; overflow-wrap: anywhere; }
  .meta { color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
  .gist { display: -webkit-box; max-width: 95ch; overflow: hidden; color: var(--text-muted); font-size: var(--text-sm); line-height: 1.45; overflow-wrap: anywhere; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .mark { display: flex; gap: 9px; margin: 0; padding: 11px 12px; color: var(--text-muted); font-size: var(--text-sm); overflow-wrap: anywhere; }
  .mark span::first-letter { text-transform: uppercase; }
  .mark :global(svg) { flex: none; margin-top: 3px; }
  .mark > :global(.open) { margin-left: auto; color: var(--text-muted); }
  .mark span { display: block; max-width: 95ch; }
  .mark:is([data-mark="blocked"], [data-mark="fault"], [data-mark="refused"]) { color: var(--fail); }
  @media (max-width: 620px) {
    ol > li { grid-template-columns: minmax(0, 1fr); gap: 0; }
    time { text-align: left; }
    .day > span { display: none; }
  }
</style>
