<script lang="ts">
  import { areaIcon } from "../../../areaIcons";

  let {
    name,
    tone = "",
    large = false,
  }: { name: string; tone?: "" | "now"; large?: boolean } = $props();

  const Icon = $derived(areaIcon(name));
</script>

<span class="area-icon" class:large class:now={tone === "now"} aria-hidden="true">
  <Icon size={large ? 26 : 20} />
</span>

<style>
  .area-icon {
    display: grid;
    flex: none;
    place-items: center;
    width: 42px;
    height: 42px;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--foreground) 8%, var(--card));
    color: var(--text-muted);
  }

  .now {
    background: color-mix(in oklab, var(--stage-now) 20%, var(--card));
    color: var(--stage-now-text);
  }

  .large {
    width: 56px;
    height: 56px;
  }
</style>
