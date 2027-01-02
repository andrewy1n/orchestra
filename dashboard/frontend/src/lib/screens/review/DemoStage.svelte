<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewDemoManifest } from "../../../api-types";
  import ScenarioRail from "./ScenarioRail.svelte";

  let { demos }: { demos: ReviewDemoManifest } = $props();
  let index = $state(0);
  const scenarios = $derived(demos.scenarios ?? []);
  const scenario = $derived(scenarios[index]);
  const railItems = $derived(
    scenarios.map((item) => ({
      id: item.id,
      title: item.short || item.title,
      detail: `${item.summary_before} → ${item.summary_after}`,
    })),
  );
</script>

{#if scenario}
  <section class="demo" data-review-demos aria-label="Demos">
    <SectionHeading title="Demos" />
    <div class="surface frame" class:with-rail={scenarios.length > 1}>
      {#if scenarios.length > 1}
        <ScenarioRail
          items={railItems}
          {index}
          onselect={(position) => (index = position)}
          marker="demo"
        />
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
  }
</style>
