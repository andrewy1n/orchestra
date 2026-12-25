<script lang="ts">
  import { Button } from "$lib/components/ui/button";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { journal } from "$lib/state/journal.svelte";
  import { leaveHref } from "$lib/state/polling.svelte";
  import type { JournalItem } from "../../api-types";
  import { openHash, recordHref } from "../../detail";
  import { recordTypeLabel } from "../../detailView";
  import { recordedDate } from "./artifacts/libraryModel";
  import SiblingMenu from "./SiblingMenu.svelte";

  const open = $derived(journal.items.filter((item) => item.open));
  const rest = $derived(journal.items.filter((item) => !item.open));
</script>

{#snippet entries(items: JournalItem[])}
  <div class="surface surface-list">
    {#each items as item (item.id)}
      <button
        type="button"
        class="lrow clickable journal-row"
        data-journal="{item.id}"
        data-record-type={item.record_type}
        onclick={() => openHash(recordHref(item.id))}
      >
        <span class="text">{item.text || item.subject}</span>
        <span class="journal-meta">
          <span>{recordTypeLabel(item.record_type)}</span>
          {#if item.phase}<span>{item.phase}</span>{/if}
          <time datetime={item.recorded_at}>{recordedDate(item.recorded_at)}</time>
        </span>
      </button>
    {/each}
  </div>
{/snippet}

<section class="page journal-screen" data-journal-screen>
  <SiblingMenu />
  <header class="phase-head">
    <h1>Journal</h1>
    <Button
      class="ms-auto"
      variant="ghost"
      size="sm"
      data-act="close-journal"
      onclick={() => openHash(leaveHref())}
    >
      Back
    </Button>
    {#if journal.effortName}<p class="phase-lead">{journal.effortName}</p>{/if}
  </header>
  <input
    class="control w-full max-w-sm"
    type="search"
    data-journal-filter
    aria-label="Filter journal"
    placeholder="Filter by subject or text"
    bind:value={journal.filter}
  />
  {#if journal.error}
    <p class="error-note">{journal.error}</p>
  {:else if !journal.data}
    <p class="empty-note">Loading journal…</p>
  {:else if journal.items.length === 0}
    <p class="empty-note">No journal entries</p>
  {:else}
    <div class="phase-sections" data-journal-list>
      {#if open.length}
        <section>
          <SectionHeading title="Open" count={open.length} />
          {@render entries(open)}
        </section>
      {/if}
      {#if rest.length}
        <section>
          <SectionHeading title={open.length ? "Earlier" : "Entries"} count={rest.length} />
          {@render entries(rest)}
        </section>
      {/if}
    </div>
  {/if}
</section>

<style>
  .journal-screen {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }

  .journal-row .text {
    overflow-wrap: anywhere;
  }

  .journal-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 14px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    overflow-wrap: anywhere;
  }
</style>
