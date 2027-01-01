<script lang="ts">
  import { CheckOutputFeed } from "$lib/state/conversation.svelte";
  import type { StepCheck } from "../../../api-types";
  import { formatDuration } from "../phase/buildStatus";
  import { checkSeconds, checkWord, isDone } from "./storyModel";

  let { phase, run, check, now }: { phase: string; run: string | null; check: StepCheck; now: number } = $props();

  const feed = new CheckOutputFeed(() => ({
    phase,
    run,
    name: check.name,
    running: check.status === "running",
  }));
  const text = $derived(feed.text || check.output);
  let box = $state<HTMLPreElement>();

  const fact = $derived.by(() => {
    const spent = checkSeconds(check, now);
    const usual = check.usual_s === null ? "" : `, usually ${formatDuration(check.usual_s)}`;
    if (check.status === "running") return `${formatDuration(spent ?? 0)}${usual}`;
    if (!isDone(check)) return check.status === "queued" ? "Waits for the test queue" : `Not started${usual}`;
    const word = checkWord(check);
    const queue = check.queued_s > 5 ? ` after ${formatDuration(check.queued_s)} in the test queue` : "";
    return `${word}${spent === null ? "" : ` in ${formatDuration(spent)}`}${queue}`;
  });

  $effect(() => {
    text;
    if (box && check.status === "running") box.scrollTop = box.scrollHeight;
  });
</script>

<div class="out" data-check-output={check.name}>
  <div class="line"><b>{check.name}</b><span class="fact">{fact}</span></div>
  {#if check.reason}<p>{check.reason}</p>{/if}
  {#if feed.error}
    <p class="error-note" role="alert">{feed.error}</p>
  {:else if text}
    {#if feed.truncated}<p>This is the end of a longer output.</p>{/if}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <!-- biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable output must be keyboard reachable -->
    <!-- biome-ignore lint/a11y/useSemanticElements: pre keeps the output whitespace -->
    <pre bind:this={box} role="region" tabindex="0" aria-label="Output of {check.name}">{text}</pre>
  {:else if !feed.loading && check.status === "running"}
    <p>The check has not printed anything yet.</p>
  {:else if !feed.loading && isDone(check) && check.status !== "skip"}
    <p>No output was saved.</p>
  {/if}
</div>

<style>
  .out { display: flex; flex-direction: column; gap: 10px; min-width: 0; min-height: 0; }
  .line { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 12px; }
  .fact { color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
  .fact::first-letter { text-transform: uppercase; }
  p { margin: 0; color: var(--text-muted); font-size: var(--text-xs); overflow-wrap: anywhere; }
  pre { flex: 1; min-height: 0; max-height: var(--output-height, 168px); margin: 0; overflow: auto; padding: 12px 14px; border-radius: var(--corner); background: var(--background); color: var(--text-muted); font-family: var(--mono); font-size: var(--text-xs); line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
