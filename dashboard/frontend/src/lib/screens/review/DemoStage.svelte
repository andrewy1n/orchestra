<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewDemoManifest } from "../../../api-types";
  import { nextScenario } from "./reviewModel";

  let { demos }: { demos: ReviewDemoManifest } = $props();
  let index = $state(0);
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
    <div class="surface frame" class:with-rail={scenarios.length > 1}>
      {#if scenarios.length > 1}
        <fieldset class="rail" data-demo-rail>
          <legend class="sr-only">Scenarios</legend>
          {#each scenarios as item, position (item.id)}
            <button
              type="button"
              bind:this={buttons[position]}
              aria-pressed={index === position}
              onkeydown={navigate}
              onclick={() => (index = position)}
            >
              <strong>{item.short || item.title}</strong>
              <span class="delta">{item.summary_before} → {item.summary_after}</span>
            </button>
          {/each}
        </fieldset>
      {/if}
      <article class="stage">
        <header class="head">
          <h3 aria-live="polite">{scenario.title}</h3>
          {#if scenario.trigger}<p class="trigger">{scenario.trigger}</p>{/if}
        </header>
        <div class="panes" data-demo-panes>
          {#each [{ label: "Before", summary: scenario.summary_before, body: scenario.before }, { label: "After", summary: scenario.summary_after, body: scenario.after }] as pane (pane.label)}
            <div class="pane">
              <div class="pane-head">
                <h4>{pane.label}</h4>
                {#if pane.summary}<p class="summary">{pane.summary}</p>{/if}
              </div>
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
  .demo {
    display: grid;
    gap: 12px;
    min-width: 0;
  }

  .frame {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    overflow: hidden;
    min-width: 0;
  }

  .frame.with-rail {
    grid-template-columns: minmax(0, 240px) minmax(0, 1fr);
  }

  .rail {
    display: grid;
    align-content: start;
    gap: 2px;
    min-width: 0;
    margin: 0;
    padding: 8px;
    border: 0;
    border-right: 1px solid var(--border);
    background: var(--surface-band);
  }

  .rail button {
    display: grid;
    gap: 2px;
    min-width: 0;
    min-height: 40px;
    padding: 8px 10px;
    border: 0;
    border-radius: var(--corner);
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .rail button:hover {
    background: color-mix(in oklab, var(--foreground) 4%, transparent);
  }

  .rail button[aria-pressed="true"] {
    background: var(--selected);
    box-shadow: inset 2px 0 var(--ring);
  }

  .rail button:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  .rail strong {
    font-size: var(--text-sm);
    font-weight: 620;
    overflow-wrap: anywhere;
  }

  .delta {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-size: var(--text-xs);
    color: var(--text-muted);
  }

  .stage {
    container: demo-stage / inline-size;
    display: grid;
    gap: 14px;
    align-content: start;
    min-width: 0;
    padding: 16px 18px;
  }

  .head {
    display: grid;
    gap: 2px;
    min-width: 0;
  }

  h3,
  h4,
  p {
    margin: 0;
    overflow-wrap: anywhere;
  }

  h3 {
    font-size: var(--text-base);
    font-weight: 680;
  }

  .trigger {
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .panes {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
    align-items: start;
    min-width: 0;
  }

  .pane {
    display: grid;
    gap: 8px;
    min-width: 0;
  }

  .pane-head {
    display: grid;
    gap: 2px;
    min-width: 0;
  }

  h4 {
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 650;
  }

  .summary {
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 550;
  }

  iframe,
  pre {
    width: 100%;
    margin: 0;
    border: 1px solid var(--border);
    border-radius: var(--corner);
    background: var(--muted);
  }

  iframe {
    height: 240px;
    color-scheme: light;
    background: transparent;
  }

  pre {
    padding: 10px 12px;
    max-height: 260px;
    overflow: auto;
    font-family: var(--mono);
    font-size: var(--text-xs);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  @container demo-stage (width < 560px) {
    .panes {
      grid-template-columns: minmax(0, 1fr);
    }
  }

  @media (max-width: 720px) {
    .frame.with-rail {
      grid-template-columns: minmax(0, 1fr);
    }

    .rail {
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr));
      gap: 4px;
      border-right: 0;
      border-bottom: 1px solid var(--border);
    }
  }

  @media (pointer: coarse) {
    .rail button {
      min-height: 44px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .rail button {
      transition: none;
    }
  }
</style>
