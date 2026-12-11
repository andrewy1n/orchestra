<script lang="ts">
  import Layers3 from "@lucide/svelte/icons/layers";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Lightbulb from "@lucide/svelte/icons/lightbulb";
  import { navigation } from "$lib/state/route.svelte";

  const onWork = $derived(navigation.route.name === "home");
  const onIdeas = $derived(navigation.route.name === "ideas");
</script>

<nav class="top-tabs" data-top-tabs aria-label="Sections">
  <a
    class="top-tab"
    data-tab="work"
    href="#/"
    aria-current={onWork ? "page" : undefined}><LayoutGrid size={16} aria-hidden="true" /> Work</a
  >
  <a
    class="top-tab"
    data-tab="product"
    href="#/areas"
    aria-current={onWork || onIdeas ? undefined : "page"}><Layers3 size={16} aria-hidden="true" /> Areas</a
  >
  <a
    class="top-tab"
    data-tab="ideas"
    href="#/ideas"
    aria-current={onIdeas ? "page" : undefined}><Lightbulb size={16} aria-hidden="true" /> Ideas</a
  >
</nav>
