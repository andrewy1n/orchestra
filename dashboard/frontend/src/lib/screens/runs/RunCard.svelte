<script lang="ts">
  import CircleStop from "@lucide/svelte/icons/circle-stop";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { Button } from "$lib/components/ui/button/index.js";
  import CardRow from "$lib/parts/CardRow.svelte";
  import Fact from "$lib/parts/Fact.svelte";
  import { live } from "$lib/state/live.svelte";
  import type { RunPhase } from "../../../api-types";
  import { phaseHref } from "../../../detail";
  import CopyPrompt from "../CopyPrompt.svelte";
  import { formatTokens } from "../phase/buildStatus";
  import LiveLine from "../story/LiveLine.svelte";
  import { clockTime, formatLength, plural, type RunEntry, stageText } from "./runsModel";

  let { phase, latest, now }: { phase: RunPhase; latest: RunEntry | undefined; now: number } = $props();

  const active = $derived(phase.state === "running");
  const run = $derived(live.run(phase.subject));
  const href = $derived(phase.effort ? phaseHref(phase.effort, phase.subject) : "");
  const ended = $derived(latest?.run.ended_at ? Date.parse(latest.run.ended_at) : null);
  const running = $derived(phase.ended_runs_s + (active && latest ? latest.seconds : 0));
</script>

<article class="surface" data-run-card={phase.subject} data-run-state={phase.state}>
  <CardRow tone={active ? "now" : "bad"}>
    {#snippet icon()}
      {#if active}<LoaderCircle class="animate-spin motion-reduce:animate-none" size={22} />{:else}<CircleStop size={22} />{/if}
    {/snippet}
    {#snippet title()}
      {#if href}<a {href}><b>{phase.title}</b></a>{:else}<b>{phase.title}</b>{/if}
    {/snippet}
    {#snippet facts()}
      {#if active}
        {#if !run}<Fact>{stageText(phase.stage)}</Fact>{/if}
        {#if latest}<Fact>Started {clockTime(latest.start)}, {formatLength(latest.seconds)} ago</Fact>{/if}
      {:else}
        {#if ended !== null}<Fact tone="bad">Stopped {formatLength((now - ended) / 1000)} ago</Fact>{/if}
        {#if latest}<Fact>{latest.result}</Fact>{/if}
        {#if phase.stops_in_a_row > 1}<Fact>{plural(phase.stops_in_a_row, "stop")} in a row</Fact>{/if}
      {/if}
    {/snippet}
    {#snippet action()}
      {#if !active}<CopyPrompt prompt={phase.prompt} />{:else if href}<Button variant="outline" size="xs" class="pointer-coarse:min-h-11" {href}>Open phase</Button>{/if}
    {/snippet}
  </CardRow>
  <div class="more">
    {#if run}<LiveLine {run} {href} />{/if}
    {#if !active && latest?.run.detail}<p>{latest.run.detail}</p>{/if}
    <dl>
      <div><dt>Runs</dt><dd>{phase.runs}</dd></div>
      <div><dt>Tasks merged</dt><dd>{phase.tasks_done} of {phase.tasks_total}</dd></div>
      <div><dt>Running in total</dt><dd>{formatLength(running)}</dd></div>
      <div><dt>Tokens so far</dt><dd>{formatTokens(phase.tokens_total)}</dd></div>
    </dl>
  </div>
</article>

<style>
  .more {
    display: grid;
    gap: 12px;
    padding: 0 18px 16px 74px;
  }

  .more p {
    max-width: 70ch;
    font-size: var(--text-sm);
    overflow-wrap: anywhere;
  }

  .more p::first-letter {
    text-transform: uppercase;
  }

  dl {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 28px;
  }

  dt {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  dd {
    font-size: var(--text-sm);
    font-weight: 550;
  }

  @container runs (max-width: 560px) {
    .more {
      padding-left: 18px;
    }
  }
</style>
