<script lang="ts">
  import { architecture, bindArchitecture } from "$lib/state/architecture.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import type {
    ArchitectureConstraint,
    ArchitectureDecision,
  } from "../../api-types";
  import { renderMarkdown } from "../../markdown";
  import { architectureScope } from "../../router";

  bindArchitecture();
  const scope = $derived(architectureScope(navigation.route));
  let selectedInterface = $state("");
  const trace = $derived(
    architecture.view?.interfaces.find((item) => item.name === selectedInterface) ??
      architecture.view?.interfaces[0],
  );

  function architectureHref(kind: "area" | "component" | "interface", name: string): string {
    return `#/architecture/${kind}/${encodeURIComponent(name)}`;
  }

  function traceTitle(name: string): string {
    const title = name.replaceAll("-", " ");
    return title.charAt(0).toUpperCase() + title.slice(1);
  }
</script>

{#snippet notes(
  decisions: ArchitectureDecision[],
  constraints: ArchitectureConstraint[],
)}
  {#each decisions as decision (decision.title)}
    <p data-architecture-decision={decision.title}>
      <span class="font-semibold">{decision.title}</span>
      {#if decision.status === "proposed"}<span class="chip">proposed</span>{/if}
      {decision.rationale}
    </p>
  {/each}
  {#each constraints as constraint (constraint.name)}
    <p data-architecture-constraint={constraint.name}>
      <span class="font-semibold">{constraint.name}</span>
      {constraint.rule}
      <span class="chip" data-constraint-outcome>{constraint.outcome}</span>
    </p>
  {/each}
{/snippet}

{#snippet components()}
  {#each architecture.view?.areas ?? [] as area (area.name)}
    <div class="trace-component-group" data-architecture-area={area.name}>
      <h3>
        <a class="architecture-link" href={architectureHref("area", area.name)}>{area.name}</a>
      </h3>
      {#each area.components as component (component.name)}
        <div class="trace-component" data-architecture-component={component.name}>
          <h4 class="font-semibold">
            <a class="architecture-link" href={architectureHref("component", component.name)}>{component.name}</a>
          </h4>
          <div class="md">{@html renderMarkdown(component.responsibility)}</div>
          {#if component.interfaces.length}
            <p data-component-interfaces>
              Interfaces:
              {#each component.interfaces as name, index (name)}{#if index > 0}, {/if}<a class="architecture-link" href={architectureHref("interface", name)}>{name}</a>{/each}
            </p>
          {/if}
          {@render notes(component.decisions, component.constraints)}
        </div>
      {/each}
    </div>
  {/each}
{/snippet}

<section class="architecture" data-architecture>
  <h1 class="text-xl font-semibold">Architecture</h1>
  {#if scope}
    <a class="architecture-link" href="#/architecture">All architecture</a>
  {/if}
  {#if architecture.error}
    <p class="empty-note" role="alert" data-architecture-error>{architecture.error}</p>
  {:else if architecture.view}
    {#if !architecture.view.areas.length && !architecture.view.interfaces.length}
      <p class="empty-note" data-architecture-empty>No component exists.</p>
    {/if}
    {#if trace}
      <div class="explorer-split" class:trace-scoped={scope?.kind === "interface"}>
        {#if scope?.kind !== "interface"}
          <nav class="explorer-rail" aria-label="Architecture traces">
            {#each architecture.view.interfaces as iface (iface.name)}
              <button
                type="button"
                class="explorer-choice"
                aria-pressed={trace.name === iface.name}
                onclick={() => (selectedInterface = iface.name)}
              >{traceTitle(iface.name)}</button>
            {/each}
          </nav>
        {/if}
        <section class="explorer-detail" data-architecture-interface={trace.name} aria-live="polite">
          <h2 class="font-semibold">{traceTitle(trace.name)}</h2>
          <div class="md trace-body">{@html renderMarkdown(trace.provides)}</div>
          {#if trace.connects.length}
            <div class="trace-connections" data-interface-connects>
              <h3 class="font-semibold">Components</h3>
              <ul>
                {#each trace.connects as name (name)}
                  <li><a class="architecture-link" href={architectureHref("component", name)}>{name}</a></li>
                {/each}
              </ul>
            </div>
          {/if}
          {@render notes(trace.decisions, trace.constraints)}
        </section>
      </div>
    {/if}
    {#if architecture.view.areas.length}
      {#if trace}
        <details class="explorer-disclosure">
          <summary>Component directory</summary>
          {@render components()}
        </details>
      {:else}
        <section class="explorer-detail" aria-label="Components">
          <h2 class="font-semibold">Components</h2>
          {@render components()}
        </section>
      {/if}
    {/if}
  {:else}
    <p class="empty-note" role="status">Loading architecture…</p>
  {/if}
</section>
