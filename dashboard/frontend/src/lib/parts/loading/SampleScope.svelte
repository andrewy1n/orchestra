<script lang="ts">
  import type { Snippet } from "svelte";
  import { markSample } from "./scope";

  let { children }: { children: Snippet } = $props();

  markSample();
</script>

{@render children()}
