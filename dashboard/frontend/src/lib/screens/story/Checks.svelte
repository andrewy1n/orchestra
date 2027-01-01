<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Hourglass from "@lucide/svelte/icons/hourglass";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import type { StepCheck, StoryStep } from "../../../api-types";
  import { formatDuration } from "../phase/buildStatus";
  import CheckOutput from "./CheckOutput.svelte";
  import { checkSeconds, checkWord, isDone, isFailed, secondsLeft } from "./storyModel";

  let {
    phase,
    step,
    now,
    picked = "",
    split = false,
    onpick,
  }: {
    phase: string;
    step: StoryStep;
    now: number;
    picked?: string;
    split?: boolean;
    onpick: (name: string) => void;
  } = $props();

  const MIN_SHARE = 3;
  const rows = $derived(step.checks.filter((check) => check.status !== "skip"));
  const skipped = $derived(step.checks.filter((check) => check.status === "skip"));
  const active = $derived(rows.find((check) => check.status === "running" || check.status === "queued"));
  const done = $derived(step.checks.filter(isDone).length);
  const left = $derived(step.result === "running" ? secondsLeft(step.checks, now) : null);
  const shown = $derived(
    split ? (rows.find((check) => check.name === picked) ?? active ?? rows.find(isFailed) ?? rows[0]) : active,
  );

  function share(check: StepCheck): number {
    return Math.max(isDone(check) ? (check.seconds ?? 0) : (check.usual_s ?? 0), MIN_SHARE);
  }

  function part(check: StepCheck): string {
    if (!check.usual_s) return "50%";
    return `${Math.min(100, ((checkSeconds(check, now) ?? 0) / check.usual_s) * 100)}%`;
  }

  function spent(check: StepCheck): string {
    const seconds = checkSeconds(check, now);
    return seconds === null ? "" : formatDuration(seconds);
  }
</script>

<div class="checks" class:split data-checks>
  <div class="left">
    <div class="line">
      <b>{done} of {step.checks.length} finished</b>
      {#if left}<span class="time">About {formatDuration(left)} left</span>{/if}
    </div>
    <div class="strip" aria-hidden="true">
      {#each rows as check (check.name)}
        <i data-state={check.status} style:flex-grow={share(check)} style:--part={part(check)}></i>
      {/each}
    </div>
    <ul>
      {#each rows as check (check.name)}
        <li>
          <button type="button" data-check={check.name} data-state={check.status} aria-pressed={split && check === shown} onclick={() => onpick(check.name)}>
            <span class="mark" aria-hidden="true">
              {#if isFailed(check)}<X size={14} />{:else if check.status === "pass"}<Check size={14} />{:else if check.status === "running"}<LoaderCircle size={14} class="animate-spin motion-reduce:animate-none" />{:else if check.status === "queued"}<Hourglass size={13} />{/if}
            </span>
            <span class="name" title={check.name}>{check.name}</span>
            <span class="sr-only">{checkWord(check)}</span>
            <span class="time">{spent(check)}</span>
          </button>
        </li>
      {/each}
    </ul>
    {#if skipped.length}
      <p class="skipped" data-checks-skipped>{skipped.length} skipped, no changed file in their scope: {skipped.map((check) => check.name).join(", ")}</p>
    {/if}
  </div>
  {#if shown}<CheckOutput {phase} run={step.check_run} check={shown} {now} />{/if}
</div>

<style>
  .checks { display: grid; gap: 18px; min-width: 0; font-size: var(--text-sm); }
  .checks.split { --output-height: calc(100dvh - 250px); grid-template-columns: 300px minmax(0, 1fr); gap: 28px; }
  .left { min-width: 0; }
  .line { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 12px; }
  .time { color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .strip { display: flex; gap: 2px; height: 10px; margin: 10px 0 12px; }
  .strip i { min-width: 2px; flex-basis: 0; border-radius: var(--corner-small); background: var(--stage-idle); }
  .strip [data-state="pass"] { background: var(--stage-done); }
  .strip :is([data-state="fail"], [data-state="timeout"]) { background: var(--fail); }
  .strip [data-state="running"] { background: linear-gradient(90deg, var(--stage-now) var(--part), var(--stage-idle) var(--part)); }
  ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(205px, 1fr)); gap: 0 14px; margin: 0 -8px; padding: 0; list-style: none; }
  .split ul { grid-template-columns: minmax(0, 1fr); }
  button { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; align-items: center; gap: 7px; width: 100%; min-height: 28px; padding: 2px 8px; border-radius: var(--corner); text-align: left; cursor: pointer; }
  button:hover { background: color-mix(in oklab, var(--foreground) 6%, transparent); }
  button:focus-visible { outline: 2px solid var(--ring); outline-offset: -2px; }
  button[aria-pressed="true"] { background: var(--selected); }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .mark { display: grid; color: var(--stage-done-text); }
  :is([data-state="fail"], [data-state="timeout"]) :is(.mark, .name) { color: var(--fail); font-weight: 600; }
  :is([data-state="running"], [data-state="queued"]) :is(.mark, .name) { color: var(--stage-now-text); font-weight: 600; }
  :is([data-state="waiting"], [data-state="interrupted"]) .name { color: var(--text-muted); }
  .skipped { margin: 10px 0 0; color: var(--text-muted); font-size: var(--text-xs); line-height: 1.5; overflow-wrap: anywhere; }
  @media (pointer: coarse) { button { min-height: 44px; } }
  @media (max-width: 620px) { .checks:not(.split) > :global(.out) { order: -1; } }
  @media (max-width: 760px) { .checks.split { --output-height: 240px; grid-template-columns: minmax(0, 1fr); } .split > :global(.out) { order: -1; } }
</style>
