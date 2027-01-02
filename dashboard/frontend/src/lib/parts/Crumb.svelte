<script lang="ts">
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";

  let { href, label }: { href: string; label: string } = $props();
</script>

<nav class="crumb" aria-label="Breadcrumb"><a {href}><ChevronLeft size={14} aria-hidden="true" />{label}</a></nav>

<style>
  .crumb {
    margin-bottom: 14px;
    font-size: var(--text-xs);
  }

  a {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    color: var(--text-muted);
  }

  a:hover {
    color: var(--ink);
  }

  @media (pointer: coarse) {
    a {
      min-height: 44px;
    }
  }
</style>
