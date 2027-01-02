<script lang="ts">
  import Eye from "@lucide/svelte/icons/eye";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Terminal from "@lucide/svelte/icons/terminal";
  import Wrench from "@lucide/svelte/icons/wrench";
  import DiffSize from "$lib/parts/DiffSize.svelte";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import Status from "$lib/parts/Status.svelte";
  import type { ConversationFeed } from "$lib/state/conversation.svelte";
  import type { ConversationEntry } from "../../../api-types";
  import { formatDuration } from "../phase/buildStatus";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import { blocks, lookText } from "./storyModel";
  import VerdictView from "./VerdictView.svelte";

  let {
    feed,
    start = null,
    now = null,
    last,
  }: { feed: ConversationFeed; start?: number | null; now?: number | null; last?: number } = $props();

  const all = $derived(blocks(feed.entries));
  const shown = $derived(last ? all.slice(-last) : all);
  const tail = $derived(feed.entries.at(-1));
  const idleSince = $derived(tail?.ended_at ?? tail?.at ?? start);

  function at(entry: ConversationEntry): string {
    return entry.at === null || start === null ? "" : formatDuration(entry.at - start);
  }

  function took(entry: ConversationEntry): number {
    return entry.at === null || entry.ended_at === null ? 0 : entry.ended_at - entry.at;
  }
</script>

{#if feed.status === "error"}
  <p class="error-note" role="alert">{feed.error}</p>
{:else if feed.status === "absent"}
  <p class="quiet" data-conversation-absent>No conversation was saved for this step.</p>
{:else if feed.status === "loading"}
  <LoadingLines label="conversation" lines={4} />
{:else}
  <ol class="talk" data-conversation>
    {#each shown as block (block.key)}
      {#if block.kind === "message"}
        {@const entry = block.entry}
        <li class="say" data-entry={entry.kind}>
          <time>{at(entry)}</time>
          {#if entry.kind === "error"}
            <p class="error-note">{entry.text}</p>
          {:else if entry.kind === "raw"}
            <pre>{entry.text}</pre>
          {:else}
            <div class="words">
              {#if entry.text}<div class="prose"><MarkdownBlock body={entry.text} linkCtx={null} /></div>{/if}
              {#if entry.verdict}<VerdictView verdict={entry.verdict} />{/if}
            </div>
          {/if}
        </li>
      {:else if block.kind === "look"}
        <li data-entry="look">
          <time>{at(block.items[0])}</time>
          <details>
            <summary><Eye size={15} aria-hidden="true" /><span class="quiet">{lookText(block.items)}</span>{#if now !== null && block.items.at(-1)?.running}<Status tone="now">reading</Status>{/if}</summary>
            <ul>{#each block.items as item (item.id)}<li><span>{item.verb}</span><code>{item.text}</code></li>{/each}</ul>
          </details>
        </li>
      {:else}
        {@const entry = block.entry}
        <li data-entry={entry.verb}>
          <time>{at(entry)}</time>
          <details>
            <summary>
              {#if entry.verb === "Run"}<Terminal size={15} aria-hidden="true" />{:else if entry.verb === "Edit" || entry.verb === "Delete"}<Pencil size={15} aria-hidden="true" />{:else}<Wrench size={15} aria-hidden="true" />{/if}
              <span class={entry.verb === "Delete" ? "quiet" : "sr-only"}>{entry.verb}</span>
              <code>{entry.text}</code>
              {#if entry.added || entry.removed}<span class="size"><DiffSize additions={entry.added} deletions={entry.removed} /></span>{/if}
              {#if entry.running && now !== null}<Status tone="now">running{entry.at === null ? "" : ` ${formatDuration(now - entry.at)}`}</Status>
              {:else if entry.failed}<Status tone="bad">{entry.exit_code ? `exit ${entry.exit_code}` : "failed"}</Status>
              {:else if entry.verb === "Run" && took(entry) >= 2}<span class="quiet took">{formatDuration(took(entry))}</span>{/if}
            </summary>
            {#if entry.verb === "Edit" && entry.output}
              <pre>{#each entry.output.split("\n") as line, index (index)}<span class:add={line.startsWith("+")} class:del={line.startsWith("-")}>{line}{"\n"}</span>{/each}</pre>
            {:else}
              <pre>{entry.verb === "Run" ? `$ ${entry.text}\n\n` : ""}{entry.output || (entry.running ? "The output shows here when the command ends." : "No output.")}</pre>
            {/if}
          </details>
        </li>
      {/if}
    {/each}
    {#if now !== null && !tail?.running}
      <li class="think"><time></time><span><Status tone="now">Thinking{idleSince === null ? "" : ` ${formatDuration(now - idleSince)}`}</Status></span></li>
    {:else if !all.length}
      <li class="note quiet">The transcript is empty.</li>
    {/if}
  </ol>
{/if}

<style>
  .talk { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; font-size: var(--text-sm); }
  .talk > li { display: grid; grid-template-columns: 62px minmax(0, 1fr); align-items: start; }
  .talk > li.note { display: block; }
  p.quiet { margin: 0; font-size: var(--text-sm); }
  .say { padding: 8px 0; }
  time { padding-top: 7px; color: var(--text-muted); font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
  .think { padding-top: 4px; }
  .say time { padding-top: 3px; }
  .words { display: grid; gap: 14px; min-width: 0; }
  .prose { max-width: 76ch; line-height: 1.55; overflow-wrap: anywhere; }
  .prose :global(.md > :first-child) { margin-top: 0; }
  .prose :global(.md > :last-child) { margin-bottom: 0; }
  details { min-width: 0; }
  summary { display: flex; align-items: center; gap: 9px; min-height: 30px; padding: 3px 8px; margin-left: -8px; border-radius: var(--corner); cursor: pointer; list-style: none; }
  summary::-webkit-details-marker { display: none; }
  summary:hover, details[open] > summary { background: color-mix(in oklab, var(--foreground) 6%, transparent); }
  summary :global(svg) { flex: none; color: var(--text-muted); }
  summary code { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  code, pre { font-family: var(--mono); font-size: var(--text-xs); }
  .quiet, .size, .took { color: var(--text-muted); }
  .size, .took { flex: none; font-size: var(--text-xs); }
  pre { max-height: 300px; margin: 6px 0 10px; overflow: auto; padding: 12px 14px; border-radius: var(--corner); background: var(--background); color: var(--text-muted); line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
  .say pre { max-height: none; }
  .add { color: var(--stage-done-text); }
  .del { color: var(--fail); }
  ul { display: grid; gap: 4px; margin: 4px 0 10px; padding: 0 0 0 24px; list-style: none; }
  ul li { display: grid; grid-template-columns: 56px minmax(0, 1fr); color: var(--text-muted); font-size: var(--text-xs); }
  ul code { overflow-wrap: anywhere; color: var(--ink); }
</style>
