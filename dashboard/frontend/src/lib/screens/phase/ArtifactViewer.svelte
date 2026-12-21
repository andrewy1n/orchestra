<script lang="ts">
  import type { RefContext } from "../../../links";
  import ArtifactPreview from "../artifacts/ArtifactPreview.svelte";
  import type { ArtifactView } from "./artifactModel";

  let { artifact, linkCtx }: { artifact: ArtifactView; linkCtx: RefContext | null } = $props();
</script>

<div class="min-w-0" data-artifact-view={artifact.path}>
  <ArtifactPreview {artifact} {linkCtx} />
</div>
