<script lang="ts">
  import Activity from "@lucide/svelte/icons/activity";
  import Archive from "@lucide/svelte/icons/archive";
  import Layers from "@lucide/svelte/icons/layers";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Lightbulb from "@lucide/svelte/icons/lightbulb";
  import Moon from "@lucide/svelte/icons/moon";
  import PackageCheck from "@lucide/svelte/icons/package-check";
  import Search from "@lucide/svelte/icons/search";
  import Sun from "@lucide/svelte/icons/sun";
  import Wrench from "@lucide/svelte/icons/wrench";
  import { hub } from "$lib/state/hub.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import type { RouteName } from "../../router";
  import type { Theme } from "../../theme";

  let {
    theme,
    onToggleTheme,
    onOpenSearch,
  }: {
    theme: Theme;
    onToggleTheme: () => void;
    onOpenSearch: () => void;
  } = $props();

  const SECTIONS = [
    { tab: "work", label: "Work", href: "#/", icon: LayoutGrid },
    { tab: "runs", label: "Runs", href: "#/runs", icon: Activity },
    { tab: "shipped", label: "Shipped", href: "#/shipped", icon: PackageCheck },
    { tab: "product", label: "Areas", href: "#/areas", icon: Layers },
    { tab: "ideas", label: "Ideas", href: "#/ideas", icon: Lightbulb },
    { tab: "repairs", label: "Repairs", href: "#/repairs", icon: Wrench },
    { tab: "artifacts", label: "Artifacts", href: "#/artifacts", icon: Archive },
  ];
  const TAB_OF_ROUTE: Partial<Record<RouteName, string>> = {
    home: "work",
    runs: "runs",
    shipped: "shipped",
    ideas: "ideas",
    repairs: "repairs",
    artifacts: "artifacts",
  };

  let pointed = $state(false);
  const current = $derived(TAB_OF_ROUTE[navigation.route.name] ?? "product");
  const needs = $derived(hub.data?.needs_you.length ?? 0);
</script>

<div class="sidebar" data-sidebar>
  <div
    class="side-panel"
    class:pointed
    role="presentation"
    onpointermove={({ movementX, movementY }) => {
      if (movementX || movementY) pointed = true;
    }}
    onpointerleave={() => (pointed = false)}
  >
    <a class="brand side-item" href="#/" aria-label="Orchestra home">
      <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none">
        <path d="M2.5 7h19M2.5 12h19M2.5 17h19" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" opacity="0.38" />
        <path d="M13 15.2V5c2.4.5 4 1.9 4.4 4.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        <ellipse cx="10.4" cy="15.8" rx="3" ry="2.2" transform="rotate(-20 10.4 15.8)" fill="currentColor" />
      </svg>
      <span class="side-label">Orchestra</span>
    </a>
    <nav class="side-nav" aria-label="Sections">
      {#each SECTIONS as { tab, label, href, icon: Icon } (tab)}
        <a class="side-item side-tab" data-tab={tab} {href} aria-current={tab === current ? "page" : undefined}>
          <Icon size={20} aria-hidden="true" />
          <span class="side-label">{label}</span>
          {#if tab === "work" && needs > 0}
            <span class="side-count" data-needs-count>{needs}{" "}<span class="sr-only">need you</span></span>
          {/if}
        </a>
      {/each}
    </nav>
    <div class="side-tools">
      <button
        type="button"
        class="side-item search-trigger"
        data-act="open-search"
        title="Quick jump (⌘K or /)"
        onclick={onOpenSearch}
      >
        <Search size={20} aria-hidden="true" />
        <span class="side-label">Search</span>
        <kbd class="search-kbd" aria-hidden="true">/</kbd>
      </button>
      <button
        type="button"
        class="side-item theme-switch"
        data-act="theme"
        role="switch"
        aria-checked={theme === "dark"}
        title={theme === "dark" ? "Switch to light theme (t)" : "Switch to dark theme (t)"}
        onclick={onToggleTheme}
      >
        {#if theme === "dark"}
          <Sun size={20} aria-hidden="true" />
        {:else}
          <Moon size={20} aria-hidden="true" />
        {/if}
        <span class="side-label">Dark theme</span>
      </button>
    </div>
  </div>
</div>

<style>
  .sidebar {
    position: relative;
    grid-area: side;
    z-index: 20;
  }

  .side-panel {
    position: absolute;
    inset: 0 auto 0 0;
    display: flex;
    flex-direction: column;
    gap: 14px;
    width: 100%;
    padding: 14px 10px;
    overflow: hidden;
    border-right: 1px solid var(--line);
    background: var(--sidebar);
    transition: width 160ms ease, box-shadow 160ms ease;
  }

  .side-nav,
  .side-tools {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
  }

  .side-tools {
    margin-top: auto;
  }

  .side-item {
    position: relative;
    display: flex;
    align-items: center;
    gap: 14px;
    width: 100%;
    min-height: 44px;
    padding: 0 12px;
    border-radius: var(--corner);
    color: var(--text-muted);
    font-weight: 550;
    text-decoration: none;
    white-space: nowrap;
  }

  .side-item :global(svg) {
    flex-shrink: 0;
  }

  .side-item:hover {
    background: var(--sidebar-accent);
    color: var(--ink);
  }

  .side-tab[data-tab="product"] {
    margin-top: 21px;
  }

  .side-tab[data-tab="product"]::before {
    position: absolute;
    top: -13px;
    right: 12px;
    left: 12px;
    height: 1px;
    background: var(--line);
    content: "";
  }

  .side-tab[aria-current="page"] {
    background: var(--selected);
    box-shadow: var(--lift);
    color: var(--ink);
    font-weight: 650;
  }

  .brand {
    padding-inline: 6px;
    gap: 10px;
    color: var(--ink);
    font-size: var(--text-base);
    font-weight: 680;
    letter-spacing: -0.025em;
  }

  .brand:hover {
    background: none;
  }

  .brand svg {
    width: 32px;
    height: 32px;
    padding: 5px;
    border: 1px solid var(--input);
    border-radius: var(--corner);
  }

  .side-label,
  .search-kbd {
    opacity: 0;
    transition: opacity 120ms ease;
  }

  .side-count {
    position: absolute;
    top: 4px;
    left: 25px;
    min-width: 18px;
    padding: 0 5px;
    border-radius: var(--pill);
    background: var(--primary);
    color: var(--primary-foreground);
    font-size: var(--text-xs);
    font-variant-numeric: tabular-nums;
    font-weight: 650;
    line-height: 18px;
    text-align: center;
  }

  .search-kbd {
    min-width: 20px;
    margin-left: auto;
    border: 1px solid var(--line);
    border-radius: var(--corner-small);
    background: var(--panel);
    font-family: var(--mono);
    font-size: var(--text-xs);
    text-align: center;
  }

  @media (min-width: 37.5625rem) and (hover: hover) and (pointer: fine) {
    .side-panel.pointed,
    .side-panel:has(:focus-visible) {
      width: 208px;
      box-shadow: var(--lift-panel);
    }

    .side-panel.pointed .side-label,
    .side-panel.pointed .search-kbd,
    .side-panel:has(:focus-visible) .side-label,
    .side-panel:has(:focus-visible) .search-kbd {
      opacity: 1;
    }

    .side-panel.pointed .side-count,
    .side-panel:has(:focus-visible) .side-count {
      top: 13px;
      right: 12px;
      left: auto;
    }
  }

  @media (min-width: 37.5625rem) and (hover: none), (min-width: 37.5625rem) and (pointer: coarse) {
    .side-panel {
      padding-inline: 6px;
    }

    .side-item {
      flex-direction: column;
      justify-content: center;
      gap: 4px;
      min-height: 56px;
      padding: 6px 2px;
      font-size: var(--text-xs);
    }

    .side-label {
      opacity: 1;
    }

    .brand .side-label,
    .search-kbd {
      display: none;
    }

    .side-count {
      left: 50%;
    }
  }

  @media (max-width: 37.5rem) {
    .sidebar,
    .side-panel {
      display: contents;
    }

    .brand {
      grid-area: brand;
      width: auto;
      padding: 0 0 0 16px;
    }

    .brand .side-label,
    .search-kbd {
      display: none;
    }

    .side-tools {
      grid-area: tools;
      grid-template-columns: none;
      grid-auto-flow: column;
      gap: 0;
      margin: 0;
      padding-right: 6px;
    }

    .side-tools .side-item {
      justify-content: center;
      width: 44px;
      padding: 0;
    }

    .side-tools .side-label {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }

    .side-nav {
      position: fixed;
      z-index: 20;
      inset: auto 0 0;
      grid-template-columns: none;
      grid-auto-flow: column;
      grid-auto-columns: minmax(0, 1fr);
      gap: 0;
      padding: 4px 4px calc(4px + env(safe-area-inset-bottom));
      border-top: 1px solid var(--line);
      background: var(--sidebar);
    }

    .side-tab {
      flex-direction: column;
      justify-content: center;
      gap: 3px;
      min-height: 50px;
      padding: 4px 0;
      font-size: var(--text-xs);
    }

    .side-tab[data-tab="product"] {
      margin-top: 0;
    }

    .side-tab[data-tab="product"]::before {
      content: none;
    }

    .side-tab .side-label {
      opacity: 1;
    }

    .side-count {
      top: 2px;
      left: calc(50% + 4px);
    }
  }

  @media (width <= 22rem) {
    .side-nav {
      grid-auto-columns: minmax(44px, auto);
      padding-inline: 0;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .side-panel,
    .side-label,
    .search-kbd {
      transition: none;
    }
  }
</style>
