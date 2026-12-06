<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import type { Theme } from "../../theme";
  import Breadcrumb from "./Breadcrumb.svelte";
  import TopTabs from "./TopTabs.svelte";

  let {
    theme,
    onToggleTheme,
    onOpenSearch,
  }: {
    theme: Theme;
    onToggleTheme: () => void;
    onOpenSearch: () => void;
  } = $props();
</script>

<header class="topbar">
  <div class="brand">
    <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none">
      <path d="M2.5 7h19M2.5 12h19M2.5 17h19" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" opacity="0.38" />
      <path d="M13 15.2V5c2.4.5 4 1.9 4.4 4.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
      <ellipse cx="10.4" cy="15.8" rx="3" ry="2.2" transform="rotate(-20 10.4 15.8)" fill="currentColor" />
    </svg>
    <span>Orchestra</span>
  </div>
  <TopTabs />
  <div class="crumbs" aria-live="polite"><Breadcrumb /></div>
  <div class="top-actions">
    <button
      type="button"
      class="search-trigger"
      data-act="open-search"
      title="Quick jump (⌘K or /)"
      onclick={onOpenSearch}
    >
      <Search size={14} aria-hidden="true" />
      <span>Search</span>
      <kbd class="search-kbd">/</kbd>
    </button>
    <button
      type="button"
      class="theme-switch"
      data-act="theme"
      role="switch"
      aria-checked={theme === "dark"}
      title="Theme (t)"
      onclick={onToggleTheme}
    >
      <span class="theme-track" aria-hidden="true"><span class="theme-thumb"></span></span>
      Dark
    </button>
  </div>
</header>
