<script lang="ts">
  import { INSPECTOR_TABS, type InspectorTab, inspector } from "$lib/state/inspector.svelte";
  import { nodeTone } from "./buildStatus";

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

{#if view}
  <div class="node-inspector" class:is-wide={wide} data-node-inspector={placement}>
    <header>
      <div class="min-w-0">
        <h2 id="{placement}-title">{view.title}</h2>
        <div class="build-node-meta">{view.subject}</div>
        <span class="build-status-text" data-build-tone={nodeTone(view.status)}>{view.status.replaceAll("_", " ")}</span>
      </div>
      <div class="node-inspector-actions">
        {#if placement === "drawer"}
          <button type="button" data-inspector-expand onclick={() => inspector.expand()}>Expand</button>
        {/if}
        <button type="button" data-inspector-close onclick={onclose}>{placement === "drawer" ? "Close" : "Back"}</button>
      </div>
    </header>
    {#if view.deviation}
      <p class="build-node-deviation">{view.deviation}</p>
    {/if}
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
          <ul class="node-inspector-list" data-inspector-attempts>
            {#each view.attempts as attempt (attempt.key)}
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
        <div data-inspector-transcript={inspector.transcriptStatus}>
          {#if !view.transcript.file}
            <p class="build-node-meta" data-inspector-unavailable>{view.transcript.reason}</p>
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
      {/if}
    </div>
  </div>
{/if}
