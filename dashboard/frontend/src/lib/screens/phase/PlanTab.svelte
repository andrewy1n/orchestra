<script lang="ts">
  import type { PhaseBlueprint } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "./MarkdownBlock.svelte";
  import { planModel } from "./planModel";

  let { blueprint, linkCtx }: { blueprint: PhaseBlueprint; linkCtx: RefContext | null } = $props();

  const model = $derived(planModel(blueprint));
</script>

<div class="min-w-0" data-tab-plan>
  <h2 class="mb-2 text-sm font-semibold">Implementation Plan</h2>
  <MarkdownBlock body={model.body} {linkCtx} />
</div>
