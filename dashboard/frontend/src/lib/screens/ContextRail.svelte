<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import PanelLeft from "@lucide/svelte/icons/panel-left";
  import type { railItems } from "$lib/state/areas";
  import ArtifactRail from "./artifacts/ArtifactRail.svelte";
  import Rail from "./Rail.svelte";

  let { artifacts, level, open, onToggle, onNavigate }: {
    artifacts: boolean;
    level: ReturnType<typeof railItems>["level"];
    open: boolean;
    onToggle: () => void;
    onNavigate: () => void;
  } = $props();

  const label = $derived(
    artifacts ? "Artifacts" : level === "area" ? "Areas" : level === "phase" ? "Phases" : "Efforts",
  );
</script>

<button class="rail-disclosure" type="button" aria-controls="context-navigation" aria-expanded={open} onclick={onToggle}>
  <PanelLeft size={16} aria-hidden="true" />
  <span>{label}</span>
  <ChevronDown size={16} aria-hidden="true" />
</button>
{#if artifacts}
  <ArtifactRail {onNavigate} />
{:else}
  <Rail {onNavigate} />
{/if}
