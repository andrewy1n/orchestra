<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import Maximize2 from "@lucide/svelte/icons/maximize-2";
  import X from "@lucide/svelte/icons/x";
  import ModelName from "$lib/parts/ModelName.svelte";
  import { build } from "$lib/state/build.svelte";
  import { INSPECTOR_TABS, type InspectorTab, inspector } from "$lib/state/inspector.svelte";
  import { md } from "$lib/state/refs";
  import TaskEnvironment from "../environment/TaskEnvironment.svelte";
  import JobConversation from "../story/JobConversation.svelte";
  import { isLive, nodeTone } from "./buildStatus";
  import { type AttemptRow, type Fact, NOT_RECORDED, type TouchesSummary, type TranscriptSource } from "./inspectorModel";
  import { sentenceCase } from "./nodeLabels";

  let {
    placement,
    wide = false,
    back = false,
    onclose,
  }: { placement: "drawer" | "dialog"; wide?: boolean; back?: boolean; onclose: () => void } = $props();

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

{#snippet touchesSection(touches: TouchesSummary)}
  <section data-inspector-touches>
    <h3>Files in scope <span class="text-muted-foreground">{touches.count}</span></h3>
    <ul class="node-inspector-files">
      {#each touches.files as file (file.path)}
        <li title={file.path}>
          <span class="node-inspector-file-name">{file.name}</span>
          {#if file.dir}
            <span class="node-inspector-file-dir">{file.dir}</span>
          {/if}
        </li>
      {/each}
    </ul>
  </section>
{/snippet}

{#snippet attempts(rows: AttemptRow[])}
  <ul class="node-inspector-list" data-inspector-attempts>
    {#each rows as attempt (attempt.key)}
      <li class="attempt-row" data-attempt-status={attempt.status}>
        <span class="attempt-role">{sentenceCase(attempt.role)}</span>
        <span class="attempt-runner">
          <ModelName model={attempt.model} />
          {#if attempt.status !== "ok"}<span class="build-status-text" data-build-tone={attempt.running ? "run" : "bad"}>{sentenceCase(attempt.status)}</span>{/if}
        </span>
        <span class="attempt-figures">
          <span>{attempt.duration}</span>
          {#if attempt.cost !== NOT_RECORDED}<span>{attempt.cost}</span>{/if}
        </span>
        {#if attempt.detail}<span class="attempt-detail">{attempt.detail}</span>{/if}
      </li>
    {/each}
  </ul>
{/snippet}

{#snippet transcript(source: TranscriptSource)}
  <div data-inspector-transcript>
    {#if source.file}
      <JobConversation phase={inspector.phaseName} file={source.file} running={source.running && isLive(build.data)} start={source.startedAt} />
    {:else}
      <p class="build-node-meta" data-inspector-unavailable>{source.reason}</p>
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
        <span class="build-status-text" data-build-tone={nodeTone(view.status)}>{sentenceCase(view.status)}</span>
      </div>
      <div class="node-inspector-actions">
        {#if placement === "drawer"}
          <button
            type="button"
            class="node-inspector-icon-btn"
            data-inspector-expand
            aria-label="Expand"
            title="Expand"
            onclick={() => inspector.expand()}
          >
            <Maximize2 size={15} strokeWidth={1.9} aria-hidden="true" />
          </button>
        {/if}
        <button
          type="button"
          class="node-inspector-icon-btn"
          data-inspector-close
          aria-label={placement === "drawer" && !back ? "Close" : "Back"}
          title={placement === "drawer" && !back ? "Close" : "Back"}
          onclick={onclose}
        >
          {#if placement === "drawer" && !back}
            <X size={15} strokeWidth={1.9} aria-hidden="true" />
          {:else}
            <ArrowLeft size={15} strokeWidth={1.9} aria-hidden="true" />
          {/if}
        </button>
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
          >{tab.label}{tab.id === "attempts" ? ` (${view.attempts.length})` : ""}</button>
        {/each}
      </div>
      <div role="tabpanel" id="{placement}-panel" aria-labelledby="{placement}-tab-{inspector.tab}" data-inspector-panel={inspector.tab}>
        {#if inspector.tab === "summary"}
          <div class="node-inspector-sections" data-inspector-summary>
            {#if view.delivers.length}
              <section data-inspector-delivers>
                <h3>Delivers</h3>
                {#each view.delivers as sentence (sentence)}
                  <div class="md">{@html md(sentence, null)}</div>
                {/each}
              </section>
            {/if}
            {#if view.touches}
              {@render touchesSection(view.touches)}
            {/if}
            {#if view.attributes.length}
              <section>
                <h3>Details</h3>
                {@render fields(view.attributes)}
              </section>
            {/if}
            {#if view.unrecordedAttributes.length}
              <p class="build-node-meta m-0" data-inspector-unrecorded>
                Not recorded: {view.unrecordedAttributes.join(", ")}
              </p>
            {/if}
            {#if !view.attributes.length && !view.touches}
              <p class="build-node-meta m-0" data-inspector-unavailable>No planned attributes for this node.</p>
            {/if}
          </div>
        {:else if inspector.tab === "environment"}
          <TaskEnvironment task={view.subject} />
        {:else if inspector.tab === "attempts"}
          <div class="node-inspector-sections">
            {#if view.attempts.length}
              {@render attempts(view.attempts)}
            {/if}
            {#if view.pick.length || view.dropped.length || view.moves.length}
              <section>
                <h3>Routing</h3>
                <dl data-inspector-pick>
                  {#each view.pick as fact (fact.label)}
                    <div><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
                  {/each}
                  {#each view.dropped as item (item)}
                    <div><dt>Dropped</dt><dd>{item}</dd></div>
                  {/each}
                  {#each view.moves as item (item)}
                    <div><dt>Tier move</dt><dd>{item}</dd></div>
                  {/each}
                </dl>
              </section>
            {/if}
            {#if wide && view.routing.length}
              <section>
                <h3>Routing events</h3>
                <ul class="node-inspector-list" data-inspector-routing>
                  {#each view.routing as event (event.key)}
                    <li>
                      <div>{event.summary}</div>
                      <div class="build-node-meta flex flex-col gap-0.5">
                        {#each event.detail as item (item)}
                          <span>{item}</span>
                        {/each}
                      </div>
                    </li>
                  {/each}
                </ul>
              </section>
            {/if}
            {#each view.unavailable as note (note)}
              <p class="build-node-meta m-0" data-inspector-unavailable>{note}</p>
            {/each}
          </div>
        {:else}
          {@render transcript(view.transcript)}
        {/if}
      </div>
    {:else if view.kind === "check"}
      {@render fields(view.fields)}
      {#if view.excerpt}
        <h3>Verify</h3>
        <pre class="node-inspector-transcript" data-inspector-excerpt>{view.excerpt}</pre>
      {/if}
      <h3>History</h3>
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
      <h3>Attempts</h3>
      {#if view.attempts.length}
        {@render attempts(view.attempts)}
      {/if}
      {#each view.unavailable as note (note)}
        <p class="build-node-meta" data-inspector-unavailable>{note}</p>
      {/each}
      <h3>Transcript</h3>
      {@render transcript(view.transcript)}
    {/if}
  </div>
{/if}

<style>
  .node-inspector {
    display: flex;
    flex: 1 0 auto;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
    font-size: var(--text-xs);
  }

  .node-inspector > header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }

  .node-inspector-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }

  .node-inspector button {
    padding: 4px 10px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 6%, var(--card));
    font-size: var(--text-xs);
    font-weight: 550;
    cursor: pointer;
  }

  .node-inspector button:hover {
    background: color-mix(in oklab, var(--foreground) 12%, var(--card));
  }

  .node-inspector .node-inspector-icon-btn {
    display: inline-grid;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    background: transparent;
    color: var(--muted-foreground);
  }

  .node-inspector .node-inspector-icon-btn:hover {
    background: color-mix(in oklab, var(--foreground) 8%, var(--card));
    color: var(--foreground);
  }

  .node-inspector h2 {
    font-size: var(--text-base);
    font-weight: 660;
    line-height: 1.3;
  }

  .node-inspector h3 {
    margin: 0;
    color: var(--muted-foreground);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .node-inspector-tabs {
    display: flex;
    flex-wrap: wrap;
    justify-self: start;
    align-self: flex-start;
    gap: 4px;
    padding: 3px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 6%, var(--card));
  }

  .node-inspector-tabs button {
    padding: 4px 12px;
    background: none;
    color: var(--muted-foreground);
  }

  .node-inspector-tabs button[aria-selected="true"] {
    background: var(--selected);
    box-shadow: var(--lift);
    color: var(--foreground);
  }

  .node-inspector-sections {
    display: grid;
    gap: 18px;
  }

  .node-inspector-sections > section {
    display: grid;
    gap: 6px;
  }

  .node-inspector-sections :global(.md) {
    font-size: var(--text-sm);
    line-height: 1.45;
  }

  .node-inspector-sections :global(.md > *) {
    margin: 0;
  }

  .node-inspector dl {
    margin: 0;
  }

  .node-inspector dl > div {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.6fr);
    gap: 8px;
    padding-block: 3px;
  }

  .node-inspector dt {
    color: var(--muted-foreground);
  }

  .node-inspector dd {
    margin: 0;
    overflow-wrap: anywhere;
  }

  .node-inspector-list {
    display: grid;
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .attempt-row {
    display: grid;
    grid-template-columns: 58px minmax(0, 1fr) auto;
    gap: 0 10px;
  }

  .attempt-runner {
    display: flex;
    flex-wrap: wrap;
    gap: 0 8px;
    font-weight: 550;
  }

  .attempt-figures {
    display: flex;
    gap: 10px;
    color: var(--muted-foreground);
    font-variant-numeric: tabular-nums;
  }

  .attempt-detail {
    grid-column: 2 / -1;
    color: var(--muted-foreground);
  }

  .node-inspector-transcript {
    flex: 1 0 auto;
    margin: 0;
    min-height: 200px;
    overflow: auto;
    padding: 10px 12px;
    border-radius: var(--corner);
    background: var(--secondary);
    font-family: var(--mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .node-inspector-files {
    display: grid;
    gap: 4px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .node-inspector-files li {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    font-family: var(--mono);
  }

  .node-inspector-file-name {
    flex-shrink: 0;
    font-weight: 600;
    color: var(--foreground);
  }

  .node-inspector-file-dir {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--muted-foreground);
    font-size: var(--text-xs);
  }
</style>
