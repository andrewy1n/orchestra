<script lang="ts">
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
          ? ideaKind
            ? ideaKind.charAt(0).toUpperCase() + ideaKind.slice(1)
            : "Idea"
          : "Phase",
  );
</script>

<span class="hub-tag" data-tone={tone}>{label}</span>
