<script lang="ts">
  import { artifactLibrary } from "$lib/state/artifacts.svelte";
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
  const library = artifactLibrary(() => blueprint.artifact_pins.length > 0);
  const pins = $derived(
    pinRows(
      blueprint.artifact_pins,
      new Map((library.data ?? []).map((entry) => [entry.subject, entry.revision_count])),
    ),
  );
  const tones = { ok: "text-[var(--done)] bg-[var(--ok-bg)]", run: "text-[var(--running)]", dim: "text-muted-foreground" };
</script>

<div class="flex min-w-0 flex-col gap-3" data-tab-contract>
  <h2 class="m-0 text-sm font-semibold">Requirements</h2>
  <div>
    {#each model.requirements as req (req.id)}
      <div
        class="grid grid-cols-[34px_minmax(0,1fr)] items-start gap-2 border-t py-2 first:border-t-0 min-[600px]:grid-cols-[34px_82px_minmax(0,1fr)]"
        data-requirement={req.id}
      >
        <b>{req.id}</b>
        <span
          class="inline-block w-fit whitespace-nowrap rounded-full border px-2.5 text-xs font-semibold {tones[req.tone]}"
          data-requirement-status>{req.statusLabel}</span
        >
        <div class="col-span-full min-w-0 min-[600px]:col-span-1">
          <MarkdownBlock body={req.text} {linkCtx} />
          <div class="mt-0.5 text-xs text-muted-foreground" data-requirement-proof>
            Proof: {req.proof}, Tasks: {req.tasks}
          </div>
        </div>
      </div>
    {/each}
  </div>
  {#if model.nonGoals.trim()}
    <section data-contract-nongoals>
      <h3 class="mb-1.5 text-sm font-semibold">Non-goals</h3>
      <MarkdownBlock body={model.nonGoals} {linkCtx} />
    </section>
  {/if}
  {#if model.diagrams.length || model.pinnedDiagrams.length}
    <section data-contract-diagrams>
      <h3 class="mb-1.5 text-sm font-semibold">Diagrams</h3>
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
      <h3 class="mb-1.5 text-sm font-semibold">Pinned artifacts</h3>
      <ArtifactList artifacts={model.artifacts} {linkCtx} {pins} />
    </section>
  {/if}
</div>
