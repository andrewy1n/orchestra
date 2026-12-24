<script lang="ts">
  let { title, count }: { title: string; count?: number } = $props();
</script>

<h2 class="section-heading">
  {title}
  {#if count !== undefined}<span class="section-count">{count}</span>{/if}
</h2>
