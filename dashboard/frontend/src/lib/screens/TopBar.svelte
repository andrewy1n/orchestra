<script lang="ts">
  import Moon from "@lucide/svelte/icons/moon";
  import Search from "@lucide/svelte/icons/search";
  import Sun from "@lucide/svelte/icons/sun";
  import type { Theme } from "../../theme";
  import Breadcrumb from "./Breadcrumb.svelte";
  import ProjectSelector from "./ProjectSelector.svelte";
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
  <div class="brand-group">
    <a class="brand" href="#/" aria-label="Orchestra home">
      <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none">
        <path d="M2.5 7h19M2.5 12h19M2.5 17h19" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" opacity="0.38" />
        <path d="M13 15.2V5c2.4.5 4 1.9 4.4 4.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        <ellipse cx="10.4" cy="15.8" rx="3" ry="2.2" transform="rotate(-20 10.4 15.8)" fill="currentColor" />
      </svg>
      <span>Orchestra</span>
    </a>
    <ProjectSelector />
  </div>
  <TopTabs />
  <div class="top-actions">
    <button
      type="button"
      class="search-trigger"
      data-act="open-search"
      aria-label="Search"
      title="Quick jump (⌘K or /)"
      onclick={onOpenSearch}
    >
      <Search size={16} aria-hidden="true" />
      <span>Search</span>
      <kbd class="search-kbd">/</kbd>
    </button>
    <button
      type="button"
      class="theme-switch"
      data-act="theme"
      role="switch"
      aria-checked={theme === "dark"}
      aria-label="Dark theme"
      title={theme === "dark" ? "Switch to light theme (t)" : "Switch to dark theme (t)"}
      onclick={onToggleTheme}
    >
      {#if theme === "dark"}
        <Sun size={17} aria-hidden="true" />
      {:else}
        <Moon size={17} aria-hidden="true" />
      {/if}
    </button>
  </div>
  <div class="crumbs" aria-live="polite"><Breadcrumb /></div>
</header>
