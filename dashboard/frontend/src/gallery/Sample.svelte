<script lang="ts">
  import type { Snippet } from "svelte";
  import SectionHeading from "$lib/screens/SectionHeading.svelte";

  let { title, use, children }: { title: string; use: string; children: Snippet } = $props();
</script>

<section class="grid min-w-0 gap-3" data-sample={title}>
  <div>
    <SectionHeading {title} />
    <p class="text-sm text-muted-foreground">{use}</p>
  </div>
  {@render children()}
</section>
