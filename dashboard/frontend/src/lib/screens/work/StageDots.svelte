<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import type { Stage } from "../../../api-types";
  import Peek from "../Peek.svelte";

  let { stages, current, note }: { stages: Stage[]; current: string; note: string } = $props();

  const PURPOSE: Record<string, string> = {
    plan: "Write and review the spec, design and tasks.",
    build: "Build every task.",
    verify: "Check every requirement.",
    land: "Pass the final checks on the pull request.",
    merge: "Merge the pull request.",
    close: "Record the phase as done.",
  };
  const STATE_WORDS: Record<string, string> = {
    done: "finished",
    current: "now",
    pending: "not started",
    blocked: "blocked",
    unknown: "not known",
  };
</script>

<ol class="pc-stages" aria-label="Phase stages">
  {#each stages as stage (stage.id)}
    <li
      data-stage={stage.id}
      data-state={stage.state}
      aria-current={stage.id === current ? "step" : undefined}
    >
      <Peek align="center">
        {#snippet trigger(props)}
          <button {...props} type="button" class="pc-stage">
            <span class="pc-node" aria-hidden="true">
              {#if stage.state === "done"}<Check size={12} strokeWidth={3.5} />{/if}
            </span>
            <span class="pc-stage-name" data-stage-label>{stage.id}</span>
            <span class="sr-only"> {stage.state}</span>
          </button>
        {/snippet}
        <strong><span class="pc-stage-name">{stage.id}</span>: {STATE_WORDS[stage.state] ?? stage.state}</strong>
        {#if PURPOSE[stage.id]}<p>{PURPOSE[stage.id]}</p>{/if}
        {#if stage.id === current && note}<p class="peek-label" data-stage-note>{note}</p>{/if}
      </Peek>
    </li>
  {/each}
</ol>
