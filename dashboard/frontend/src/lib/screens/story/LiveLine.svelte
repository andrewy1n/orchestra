<script lang="ts">
  import Eye from "@lucide/svelte/icons/eye";
  import ListChecks from "@lucide/svelte/icons/list-checks";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import MessageSquare from "@lucide/svelte/icons/message-square";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Terminal from "@lucide/svelte/icons/terminal";
  import ModelName from "$lib/parts/ModelName.svelte";
  import { live } from "$lib/state/live.svelte";
  import type { LiveRun, LiveStep } from "../../../api-types";
  import { formatDuration } from "../phase/buildStatus";
  import { idleText } from "./storyModel";

  let { run, href = "" }: { run: LiveRun; href?: string } = $props();

  const NAMED = ["Read", "Search", "Edit", "Delete", "Use"];

  function icon(step: LiveStep): typeof Eye {
    if (step.checks_total) return ListChecks;
    const verb = step.doing?.verb;
    if (!verb) return MessageSquare;
    if (verb === "Run") return Terminal;
    return verb === "Edit" || verb === "Delete" ? Pencil : Eye;
  }

  function since(at: number): string {
    return formatDuration(live.now - at);
  }
</script>

<svelte:element this={href ? "a" : "div"} class="live-line" href={href || undefined} data-live-line={run.phase}>
  {#each run.steps as step (step.id)}
    {@const Icon = icon(step)}
    <span class="step">
      <span class="head">
        <b>{step.title}</b>
        {#if step.checks_total}<span class="quiet">{step.checks_done} of {step.checks_total} done</span>{:else}<ModelName model={step.model} />{/if}
        <span class="time">{since(step.started_at)}</span>
      </span>
      {#if step.doing}
        <span class="do">
          <Icon size={15} aria-hidden="true" />
          {#if step.doing.verb && NAMED.includes(step.doing.verb)}<span>{step.doing.verb}</span>{/if}
          {#if step.doing.verb}<code>{step.doing.text}</code>{:else}<span class="text">{step.doing.text}</span>{/if}
          {#if step.doing.since !== null}<span class="time">{since(step.doing.since)}</span>{/if}
        </span>
      {/if}
    </span>
  {:else}
    <span class="head"><LoaderCircle size={15} class="animate-spin motion-reduce:animate-none" aria-hidden="true" /><b>{idleText(run)}</b></span>
  {/each}
</svelte:element>

<style>
  .live-line { display: grid; gap: 12px; padding: 12px 14px; border-radius: var(--radius); background: color-mix(in oklab, var(--stage-now) 13%, var(--card)); color: inherit; font-size: var(--text-sm); text-decoration: none; }
  a.live-line:hover b { text-decoration: underline; text-underline-offset: 3px; }
  .live-line:focus-visible { outline: 2px solid var(--ring); outline-offset: 2px; }
  .step { display: grid; gap: 5px; min-width: 0; }
  .head, .do { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .head { flex-wrap: wrap; }
  .quiet, .time { color: var(--text-muted); font-size: var(--text-xs); }
  b { color: var(--stage-now-text); font-weight: 640; overflow-wrap: anywhere; }
  .time { margin-left: auto; flex: none; font-variant-numeric: tabular-nums; }
  .do :global(svg) { flex: none; color: var(--text-muted); }
  code, .text { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  code { font-family: var(--mono); font-size: var(--text-xs); }
</style>
