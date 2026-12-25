<script lang="ts">
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { effortHref } from "../../../detail";
  import { renderInlineMarkdown } from "../../../markdown";
  import type { EffortView } from "../../../types";

  let { effort }: { effort: EffortView } = $props();

  const done = $derived(effort.phases.filter((phase) => phase.state === "done").length);
  const origins = $derived(effort.origin_ideas ?? []);
</script>

<article class="effort" data-explorer-effort={effort.effort}>
  <div class="head">
    <h3 class="text-base font-semibold">
      <a class="hover:underline" data-effort-row={effort.effort} href={effortHref(effort.effort)}>{effort.effort}</a>
    </h3>
    {#if effort.kind}<KindBadge kind={effort.kind} />{/if}
    {#if effort.finished}<Status tone="ok">Finished</Status>{/if}
    <span class="count">
      {effort.phases.length ? `${done} of ${effort.phases.length} phases done` : "No phases"}
    </span>
  </div>
  {#if effort.goal}<p class="goal">{effort.goal}</p>{/if}
  {#if origins.length}
    <details>
      <summary>From {origins.length} {origins.length === 1 ? "idea" : "ideas"}</summary>
      <ul>
        {#each origins as idea (idea.subject)}
          <li data-effort-origin={idea.subject} data-idea={idea.subject}>
            {@html renderInlineMarkdown(idea.text || idea.subject)}
            {#if idea.state}<Status class="ml-1" data-idea-state>{idea.state}</Status>{/if}
          </li>
        {/each}
      </ul>
    </details>
  {/if}
</article>

<style>
  .effort {
    display: grid;
    gap: 4px;
    padding: 14px 0;
    font-size: var(--text-sm);
  }

  .head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 12px;
  }

  .count {
    margin-left: auto;
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }

  .goal {
    max-width: 80ch;
    color: var(--text-muted);
  }

  summary {
    width: max-content;
    color: var(--text-muted);
    font-size: var(--text-xs);
    cursor: pointer;
  }

  summary:hover {
    color: var(--ink);
  }

  ul {
    display: grid;
    gap: 6px;
    margin: 8px 0 0;
    padding-left: 18px;
    color: var(--text-muted);
    list-style: disc;
  }

  @media (pointer: coarse) {
    summary {
      padding-block: 13px;
    }
  }
</style>
