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

<style>
  .topbar {
    display: grid;
    grid-template-columns: minmax(0, auto) minmax(max-content, 1fr) auto;
    grid-template-rows: minmax(62px, auto) auto;
    align-items: center;
    column-gap: 28px;
    min-height: 64px;
    padding: 0 clamp(16px, 3vw, 36px);
  }

  .brand {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    gap: 9px;
    width: fit-content;
    font-size: var(--text-base);
    font-weight: 680;
    letter-spacing: -0.025em;
    text-decoration: none;
  }

  .brand-group {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
  }

  .brand svg {
    width: 32px;
    height: 32px;
    padding: 5px;
    border-radius: var(--corner);
    border: 1px solid var(--input);
    color: var(--ink);
  }

  .crumbs {
    grid-column: 1 / -1;
    min-width: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .crumbs:empty {
    display: none;
  }

  .top-actions {
    display: flex;
    gap: 8px;
    align-items: center;
  }

  .search-trigger,
  .theme-switch {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    min-height: 38px;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    color: var(--text-muted);
    font-size: var(--text-sm);
    font-weight: 500;
  }

  .search-trigger {
    padding: 0 9px;
    background: var(--bg);
    white-space: nowrap;
  }

  .search-trigger:hover {
    color: var(--ink);
    border-color: var(--input);
  }

  .search-kbd {
    min-width: 20px;
    margin-left: 12px;
    padding: 0 4px;
    border: 1px solid var(--line);
    border-radius: var(--corner-small);
    background: var(--panel);
    font-family: var(--mono);
    font-size: var(--text-xs);
    text-align: center;
  }

  .theme-switch {
    width: 38px;
  }

  .theme-switch:hover {
    background: var(--sunken);
    color: var(--ink);
  }

  @media (pointer: coarse) {
    .search-trigger,
    .theme-switch {
      min-height: 44px;
    }

    .theme-switch {
      width: 44px;
    }
  }

  @media (max-width: 66rem) {
    .search-trigger {
      min-width: 38px;
    }

    .search-trigger span,
    .search-kbd {
      display: none;
    }
  }

  @media (max-width: 66rem) and (pointer: coarse) {
    .search-trigger {
      min-width: 44px;
    }
  }

  @media (max-width: 56.25rem) {
    .topbar {
      grid-template-columns: minmax(0, 1fr) auto;
      grid-template-rows: auto auto auto;
      column-gap: 8px;
      padding: 7px 16px 0;
    }

    .top-actions {
      grid-column: 2;
      grid-row: 1;
    }
  }
</style>
