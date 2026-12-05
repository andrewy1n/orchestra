<script lang="ts">
  import KindBadge from "./KindBadge.svelte";

  let {
    kind,
    running = false,
    ideaKind = "",
  }: { kind: string; running?: boolean; ideaKind?: string } = $props();

  const tone = $derived(running ? "running" : kind);
  const label = $derived(
    running
      ? "Running"
      : kind === "needs"
        ? "Needs you"
        : kind === "idea"
          ? "Idea"
          : "Phase",
  );
</script>

{#if !running && kind === "idea" && ideaKind}
  <KindBadge kind={ideaKind} />
{:else}
  <span class="hub-tag" data-tone={tone}>{label}</span>
{/if}
