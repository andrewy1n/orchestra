<script lang="ts">
  import { useSvelteFlow } from "@xyflow/svelte";
  import { tick } from "svelte";

  const MARGIN = 24;

  let { id }: { id: string | null } = $props();

  const flow = useSvelteFlow();

  async function reveal(selected: string): Promise<void> {
    await tick();
    const node = [...document.querySelectorAll<HTMLElement>("[data-graph-node]")].find(
      (element) => element.dataset.graphNode === selected,
    );
    const drawer = document.querySelector("[data-build-drawer]");
    const canvas = node?.closest(".svelte-flow");
    if (!node || !drawer || !canvas) return;
    const box = node.getBoundingClientRect();
    const left = canvas.getBoundingClientRect().left + MARGIN;
    const overlap = box.right + MARGIN - drawer.getBoundingClientRect().left;
    const shift = Math.min(overlap, box.left - left);
    if (shift <= 0) return;
    const viewport = flow.getViewport();
    await flow.setViewport({ ...viewport, x: viewport.x - shift }, { duration: 200 });
  }

  $effect(() => {
    if (id) void reveal(id);
  });
</script>
