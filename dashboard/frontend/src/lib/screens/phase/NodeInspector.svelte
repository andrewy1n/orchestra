<script lang="ts">
  import { INSPECTOR_TABS, type InspectorTab, inspector } from "$lib/state/inspector.svelte";
  import { nodeTone } from "./buildStatus";
  import type { AttemptRow, Fact, TranscriptSource } from "./inspectorModel";
  import { sentenceCase } from "./nodeLabels";

  let {
    placement,
    wide = false,
    onclose,
  }: { placement: "drawer" | "dialog"; wide?: boolean; onclose: () => void } = $props();

  const view = $derived(inspector.view);

  function focusTab(id: InspectorTab) {
    inspector.tab = id;
    document.getElementById(`${placement}-tab-${id}`)?.focus();
  }

  function onTabKey(event: KeyboardEvent) {
    const ids = INSPECTOR_TABS.map((tab) => tab.id);
    const at = ids.indexOf(inspector.tab);
    const next =
      event.key === "ArrowRight" ? ids[(at + 1) % ids.length]
      : event.key === "ArrowLeft" ? ids[(at - 1 + ids.length) % ids.length]
      : event.key === "Home" ? ids[0]
      : event.key === "End" ? ids[ids.length - 1]
      : null;
    if (!next) return;
    event.preventDefault();
    focusTab(next);
  }
</script>

{#snippet fields(rows: Fact[])}
  <dl data-inspector-fields>
    {#each rows as fact (fact.label)}
      <div data-inspector-field={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
    {/each}
  </dl>
{/snippet}

{#snippet attempts(rows: AttemptRow[])}
  <ul class="node-inspector-list" data-inspector-attempts>
    {#each rows as attempt (attempt.key)}
      <li data-attempt-status={attempt.status}>
        <div class="build-node-pair">
          <span><b>{attempt.role}</b> {attempt.runner}</span>
          <span class="build-status-text" data-build-tone={nodeTone(attempt.status)}>{attempt.status}</span>
        </div>
        <div class="build-node-pair build-node-meta">
          <span>{attempt.detail}</span>
          <span class="inline-flex gap-2">
            <span>{attempt.duration}</span>
            <span>{attempt.cost}</span>
          </span>
        </div>
      </li>
    {/each}
  </ul>
{/snippet}

{#snippet transcript(source: TranscriptSource)}
  <div data-inspector-transcript={inspector.transcriptStatus}>
    {#if !source.file}
      <p class="build-node-meta" data-inspector-unavailable>{source.reason}</p>
    {:else if inspector.transcriptStatus === "loading" || inspector.transcriptStatus === "idle"}
      <p class="build-node-meta">Loading transcript…</p>
    {:else if inspector.transcriptStatus === "absent"}
      <p class="build-node-meta" data-inspector-unavailable>The transcript file is no longer available.</p>
    {:else if inspector.transcriptStatus === "error"}
      <p class="error-note" role="alert">{inspector.transcriptError}</p>
    {:else}
      {#if inspector.transcriptTruncated}
        <p class="build-node-meta" data-transcript-truncated>Showing the end of a longer transcript.</p>
      {/if}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <!-- biome-ignore lint/a11y/noNoninteractiveTabindex: scrollable transcript must be keyboard reachable -->
      <!-- biome-ignore lint/a11y/useSemanticElements: pre keeps transcript whitespace -->
      <pre class="node-inspector-transcript" role="region" tabindex="0" aria-label="Transcript">{inspector.transcriptText || "The transcript is empty."}</pre>
    {/if}
  </div>
{/snippet}

{#if view}
  <div class="node-inspector" class:is-wide={wide} data-node-inspector={placement} data-inspector-kind={view.kind}>
    <header>
      <div class="min-w-0">
        <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
        <h2 id="{placement}-title" tabindex="-1">{view.title}</h2>
        <div class="build-node-meta">{view.subject}</div>
        <span class="build-status-text" data-build-tone={nodeTone(view.status)}>{view.kind === "task" ? view.status.replaceAll("_", " ") : sentenceCase(view.status)}</span>
      </div>
      <div class="node-inspector-actions">
        {#if placement === "drawer"}
          <button type="button" data-inspector-expand onclick={() => inspector.expand()}>Expand</button>
        {/if}
        <button type="button" data-inspector-close onclick={onclose}>{placement === "drawer" ? "Close" : "Back"}</button>
      </div>
    </header>
    {#if view.kind === "task" && view.deviation}
      <p class="build-node-deviation">{view.deviation}</p>
    {/if}
    {#if view.kind === "task"}
      <div class="node-inspector-tabs" role="tablist" aria-label="Inspector sections" tabindex="-1" onkeydown={onTabKey}>
        {#each INSPECTOR_TABS as tab (tab.id)}
          <button
            type="button"
            role="tab"
            id="{placement}-tab-{tab.id}"
            aria-selected={inspector.tab === tab.id}
            aria-controls="{placement}-panel"
            tabindex={inspector.tab === tab.id ? 0 : -1}
            data-inspector-tab={tab.id}
            onclick={() => (inspector.tab = tab.id)}
          >{tab.label}{tab.id === "routing" ? ` (${view.attempts.length})` : ""}</button>
        {/each}
      </div>
      <div role="tabpanel" id="{placement}-panel" aria-labelledby="{placement}-tab-{inspector.tab}" data-inspector-panel={inspector.tab}>
        {#if inspector.tab === "routing"}
          {#if view.pick.length || view.dropped.length || view.moves.length}
            <dl data-inspector-pick>
              {#each view.pick as fact (fact.label)}
                <div><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
              {/each}
              {#each view.dropped as item (item)}
                <div><dt>Dropped</dt><dd>{item}</dd></div>
              {/each}
              {#each view.moves as item (item)}
                <div><dt>Tier move</dt><dd class="build-node-deviation">{item}</dd></div>
              {/each}
            </dl>
          {/if}
          {#if view.routing.length}
            <ul class="node-inspector-list" data-inspector-routing>
              {#each view.routing as event (event.key)}
                <li>
                  <div>{event.summary}</div>
                  {#if wide && event.detail.length}
                    <div class="build-node-meta flex flex-col gap-0.5">
                      {#each event.detail as item (item)}
                        <span>{item}</span>
                      {/each}
                    </div>
                  {/if}
                </li>
              {/each}
            </ul>
          {/if}
          {#if view.attempts.length}
            {@render attempts(view.attempts)}
          {/if}
          {#each view.unavailable as note (note)}
            <p class="build-node-meta" data-inspector-unavailable>{note}</p>
          {/each}
        {:else if inspector.tab === "attributes"}
          {#if view.attributes.length}
            <dl data-inspector-attributes>
              {#each view.attributes as fact (fact.label)}
                <div><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
              {/each}
            </dl>
          {:else}
            <p class="build-node-meta" data-inspector-unavailable>No planned attributes for this node.</p>
          {/if}
        {:else}
          {@render transcript(view.transcript)}
        {/if}
      </div>
    {:else if view.kind === "check"}
      {@render fields(view.fields)}
      {#if view.excerpt}
        <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">Verify</h3>
        <pre class="node-inspector-transcript" data-inspector-excerpt>{view.excerpt}</pre>
      {/if}
      <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">History</h3>
      <ul class="node-inspector-list" data-inspector-history>
        {#each view.history as row (row.label)}
          <li class="flex justify-between gap-3" data-history={row.label}>
            <span>{row.label}</span>
            <span>{row.value}</span>
          </li>
        {/each}
      </ul>
    {:else}
      {@render fields(view.fields)}
      <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">Attempts</h3>
      {#if view.attempts.length}
        {@render attempts(view.attempts)}
      {/if}
      {#each view.unavailable as note (note)}
        <p class="build-node-meta" data-inspector-unavailable>{note}</p>
      {/each}
      <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">Transcript</h3>
      {@render transcript(view.transcript)}
    {/if}
  </div>
{/if}
