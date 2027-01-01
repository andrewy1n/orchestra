<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import ArrowRight from "@lucide/svelte/icons/arrow-right";
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog";
  import ModelName from "$lib/parts/ModelName.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { live } from "$lib/state/live.svelte";
  import type { StoryStep } from "../../../api-types";
  import { formatDuration, formatTokens } from "../phase/buildStatus";
  import { formatModelName } from "../phase/nodeLabels";
  import Checks from "./Checks.svelte";
  import Follow from "./Follow.svelte";
  import JobConversation from "./JobConversation.svelte";
  import { checksSummary, stepResult, stepSeconds } from "./storyModel";

  let {
    phase,
    steps,
    id = $bindable(),
    check = $bindable(),
  }: { phase: string; steps: StoryStep[]; id: string; check: string } = $props();

  const at = $derived(steps.findIndex((item) => item.id === id));
  const step = $derived(steps[at]);
  const running = $derived(step?.result === "running");
  const seconds = $derived(step ? stepSeconds(step, live.now) : null);

  function go(by: number): void {
    check = "";
    id = steps[at + by]?.id ?? "";
  }

  function onOpenChange(open: boolean): void {
    if (open) return;
    id = "";
    check = "";
  }
</script>

<Dialog.Root open={!!step} {onOpenChange}>
  {#if step}
    {@const result = stepResult(step)}
    <Dialog.Content class="flex h-[calc(100dvh-3rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-6xl" aria-describedby={undefined} data-step-dialog={step.id}>
      <header>
        <div class="top">
          <Dialog.Title class="text-base font-semibold">{step.title}</Dialog.Title>
          <Status tone={result.tone}>{result.text}</Status>
        </div>
        <div class="facts">
          <ModelName model={step.model} />
          {#if seconds !== null}<span>{formatDuration(seconds)}</span>{/if}
          {#if step.tokens_total}<span>{formatTokens(step.tokens_total)} tokens</span>{/if}
          {#if step.cost_usd !== null}<span>${step.cost_usd.toFixed(2)}</span>{/if}
          {#if step.pool.length > 1}<span>Picked from {step.pool.map(formatModelName).join(", ")}</span>{/if}
          <span class="nav">
            <Button size="xs" variant="ghost" disabled={at === 0} onclick={() => go(-1)}><ArrowLeft /> Earlier</Button>
            <span>{at + 1} of {steps.length}</span>
            <Button size="xs" variant="ghost" disabled={at === steps.length - 1} onclick={() => go(1)}>Later <ArrowRight /></Button>
          </span>
        </div>
      </header>
      <Follow active={running && step.role !== "checks"} resetKey={step.id}>
        {#if step.role !== "checks"}
          {#key step.id}<JobConversation {phase} file={step.transcript_file} {running} start={step.started_at} />{/key}
        {:else if step.checks.length}
          <Checks {phase} {step} now={live.now} split picked={check} onpick={(name) => (check = name)} />
        {:else}
          <p class="quiet">{checksSummary(step.checks)}</p>
        {/if}
      </Follow>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<style>
  header { display: grid; gap: 8px; padding: 18px 22px 12px; border-bottom: 1px solid var(--line); }
  .top { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; padding-right: 40px; overflow-wrap: anywhere; }
  .facts { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 18px; color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
  .nav { display: flex; align-items: center; gap: 8px; margin-left: auto; }
  .quiet { margin: 0; color: var(--text-muted); font-size: var(--text-sm); }
</style>
