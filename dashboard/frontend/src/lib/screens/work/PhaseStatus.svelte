<script lang="ts">
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import ModelName from "$lib/parts/ModelName.svelte";
  import Peek from "$lib/parts/Peek.svelte";
  import Status from "$lib/parts/Status.svelte";
  import type { HubItem, PreviewTask } from "../../../api-types";
  import { relativeTime } from "../../../hubText";
  import type { Reason } from "./blockers";

  let {
    blocked,
    running,
    reasons,
    tasks,
    pullRequest,
  }: {
    blocked: boolean;
    running: boolean;
    reasons: Reason[];
    tasks: PreviewTask[];
    pullRequest: NonNullable<HubItem["progress"]>["pull_request"];
  } = $props();

  const active = $derived(tasks.filter((task) => task.status === "running"));
</script>

{#if blocked || running}
  <div class="pc-status-group">
    {#if blocked}
      <Peek align="end">
        {#snippet trigger(props)}
          <Status {...props} button tone="bad" data-blocked>
            <CircleAlert size={13} aria-hidden="true" /> Blocked
          </Status>
        {/snippet}
        <strong>Why it is blocked</strong>
        <ul class="peek-list">
          {#each reasons as reason, index (index)}
            <li>
              {reason.text}
              {#if reason.items.length}
                <ul>
                  {#each reason.items as name, at (at)}<li>{name}</li>{/each}
                </ul>
              {/if}
            </li>
          {/each}
        </ul>
        {#if pullRequest}
          <span class="peek-label">Pull request #{pullRequest.number} is {pullRequest.state}</span>
        {/if}
      </Peek>
    {/if}
    {#if running}
      <Peek align="end">
        {#snippet trigger(props)}
          <Status {...props} button tone="now" data-running>Running</Status>
        {/snippet}
        <strong>Running now</strong>
        {#each active as task (task.subject)}
          <p>{task.title}</p>
          <span class="peek-label peek-where">
            <ModelName model={task.model} />
            {#if task.running_since}<span>Started {relativeTime(task.running_since)}</span>{/if}
          </span>
        {:else}
          <p>No task is running.</p>
        {/each}
      </Peek>
    {/if}
  </div>
{/if}
