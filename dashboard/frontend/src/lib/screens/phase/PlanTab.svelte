<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { PhaseBlueprint } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "./MarkdownBlock.svelte";
  import { planModel } from "./planModel";

  let { blueprint, linkCtx }: { blueprint: PhaseBlueprint; linkCtx: RefContext | null } = $props();

  const model = $derived(planModel(blueprint));
</script>

<div class="phase-sections" data-tab-plan>
  <section>
    <SectionHeading title="Implementation Plan" />
    <MarkdownBlock body={model.body} {linkCtx} />
  </section>
</div>
