<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { PhaseBlueprint } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import ArtifactList from "./ArtifactList.svelte";
  import ArtifactViewer from "./ArtifactViewer.svelte";
  import { diagramFence } from "./artifactModel";
  import { contractModel, pinRows } from "./contractModel";
  import MarkdownBlock from "./MarkdownBlock.svelte";

  let {
    blueprint,
    effort,
    phase,
    linkCtx,
  }: { blueprint: PhaseBlueprint; effort: string; phase: string; linkCtx: RefContext | null } =
    $props();

  const model = $derived(contractModel(blueprint, effort, phase));
  const pins = $derived(pinRows(blueprint.artifact_pins));
</script>

<div class="phase-sections" data-tab-contract>
  <section>
    <SectionHeading title="Requirements" />
    {#if model.requirements.length}
      <div class="surface requirement-list">
        {#each model.requirements as req (req.id)}
          <div class="requirement" data-requirement={req.id}>
            <b>{req.id}</b>
            <span class="requirement-status" data-tone={req.tone} data-requirement-status>{req.statusLabel}</span>
            <div class="requirement-body">
              <MarkdownBlock body={req.text} {linkCtx} />
              <div class="mt-1 text-xs text-muted-foreground" data-requirement-proof>
                Proof: {req.proof}, Tasks: {req.tasks}
              </div>
            </div>
          </div>
        {/each}
      </div>
    {:else}
      <p class="m-0 text-sm text-muted-foreground">No requirements recorded.</p>
    {/if}
  </section>
  {#if model.nonGoals.trim()}
    <section data-contract-nongoals>
      <SectionHeading title="Non-goals" />
      <MarkdownBlock body={model.nonGoals} {linkCtx} />
    </section>
  {/if}
  {#if model.diagrams.length || model.pinnedDiagrams.length}
    <section data-contract-diagrams>
      <SectionHeading title="Diagrams" />
      {#each model.diagrams as source, index (index)}
        <MarkdownBlock body={diagramFence(source)} {linkCtx} />
      {/each}
      {#each model.pinnedDiagrams as diagram (diagram.path)}
        <ArtifactViewer artifact={diagram} {linkCtx} />
      {/each}
    </section>
  {/if}
  {#if model.artifacts.length || pins.length}
    <section data-contract-artifacts>
      <SectionHeading title="Pinned artifacts" />
      <ArtifactList artifacts={model.artifacts} {linkCtx} {pins} />
    </section>
  {/if}
</div>
