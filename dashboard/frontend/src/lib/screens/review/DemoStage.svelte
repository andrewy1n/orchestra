<script lang="ts">
  import "./review.css";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewDemoManifest } from "../../../api-types";
  import { nextScenario } from "./reviewModel";

  let { demos }: { demos: ReviewDemoManifest } = $props();
  let index = $state(0);
  let stacked = $state(false);
  let expanded = $state(false);
  let buttons: HTMLButtonElement[] = $state([]);
  const scenarios = $derived(demos.scenarios ?? []);
  const scenario = $derived(scenarios[index]);

  function navigate(event: KeyboardEvent): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const next = nextScenario(index, scenarios.length, event.key);
    if (next === index) return;
    event.preventDefault();
    index = next;
    if (event.target instanceof HTMLButtonElement && buttons.includes(event.target)) buttons[next]?.focus();
  }
</script>

{#if scenario}
  <section class="demo" data-review-demos aria-label="Demos">
    <SectionHeading title="Demos" />
    <div class="comparison" class:has-rail={scenarios.length > 1 && !expanded}>
      {#if scenarios.length > 1 && !expanded}
        <fieldset class="surface rail" data-demo-rail>
          <legend class="sr-only">Scenarios</legend>
          {#each scenarios as item, position (item.id)}
            <button type="button" bind:this={buttons[position]} aria-pressed={index === position}
              onkeydown={navigate} onclick={() => (index = position)}>
              <strong>{item.short || item.title}</strong>
              <span class="delta">{item.summary_before} → {item.summary_after}</span>
            </button>
          {/each}
        </fieldset>
      {/if}
      <article class="surface stage">
        <div class="toolbar">
          <h3 aria-live="polite">{scenario.title}</h3>
          <div class="controls">
            <fieldset class="seg">
              <legend class="sr-only">Comparison layout</legend>
              <button type="button" aria-pressed={!stacked} onclick={() => (stacked = false)}>Side by side</button>
              <button type="button" aria-pressed={stacked} onclick={() => (stacked = true)}>Stacked</button>
            </fieldset>
            {#if scenarios.length > 1}
              <button class="expand" type="button" aria-expanded={expanded} onkeydown={navigate} onclick={() => (expanded = !expanded)}>
                {expanded ? "Restore rail" : "Expand"}
              </button>
            {/if}
          </div>
        </div>
        {#if scenario.trigger}<p class="trigger">{scenario.trigger}</p>{/if}
        <div class="panes" class:stacked data-demo-panes>
          {#each [{ label: "Before", summary: scenario.summary_before, body: scenario.before }, { label: "After", summary: scenario.summary_after, body: scenario.after }] as pane (pane.label)}
            <div class="pane">
              <h4>{pane.label}</h4>
              {#if pane.summary}<p>{pane.summary}</p>{/if}
              {#if scenario.kind === "html"}
                <iframe sandbox="" srcdoc={pane.body} title={`${scenario.title}, ${pane.label}`}></iframe>
              {:else}
                <pre>{pane.body}</pre>
              {/if}
            </div>
          {/each}
        </div>
      </article>
    </div>
  </section>
{/if}

<style>
  .demo, .comparison, .pane { display: grid; gap: 12px; min-width: 0; }
  .comparison { align-items: start; }
  .has-rail { grid-template-columns: minmax(0, 220px) minmax(0, 1fr); }
  .rail { display: grid; min-width: 0; margin: 0; padding: 6px; }
  .rail button, .expand {
    min-width: 0;
    min-height: 36px;
    padding: 8px 10px;
    border: 0;
    border-radius: var(--corner);
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: var(--text-sm);
    text-align: left;
    cursor: pointer;
  }
  .rail button[aria-pressed="true"], .expand { background: var(--accent-bg); }
  .rail button[aria-pressed="true"] { box-shadow: inset 2px 0 var(--ring); }
  .rail strong, .delta { display: block; }
  .rail strong { overflow-wrap: anywhere; }
  .delta {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-size: var(--text-xs);
    color: var(--text-muted);
  }
  .stage { container: demo-stage / inline-size; min-width: 0; padding: 16px; }
  .toolbar, .controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
  .toolbar { justify-content: space-between; margin-bottom: 12px; }
  h3, h4, p { margin: 0; overflow-wrap: anywhere; }
  h3 { font-size: var(--text-base); font-weight: 680; }
  h4, p { font-size: var(--text-sm); }
  .trigger { margin-bottom: 12px; color: var(--text-muted); }
  .panes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
  .panes.stacked { grid-template-columns: minmax(0, 1fr); }
  iframe, pre {
    width: 100%;
    margin: 0;
    border: 1px solid var(--border);
    border-radius: var(--corner);
    background: var(--muted);
  }
  iframe { height: 260px; color-scheme: light; background: transparent; }
  pre {
    padding: 10px;
    max-height: 360px;
    overflow: auto;
    font-family: var(--mono);
    font-size: var(--text-xs);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  @container demo-stage (width < 680px) {
    .panes { grid-template-columns: minmax(0, 1fr); }
  }
  @media (max-width: 620px) {
    .has-rail { grid-template-columns: minmax(0, 1fr); }
  }
</style>
