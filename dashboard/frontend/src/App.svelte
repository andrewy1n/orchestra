<script lang="ts">
  import { onMount } from "svelte";
  import AreasExplorer from "$lib/screens/AreasExplorer.svelte";
  import Breadcrumb from "$lib/screens/Breadcrumb.svelte";
  import ConfirmModal from "$lib/screens/ConfirmModal.svelte";
  import Home from "$lib/screens/Home.svelte";
  import Hub from "$lib/screens/Hub.svelte";
  import Ideas from "$lib/screens/Ideas.svelte";
  import Journal from "$lib/screens/Journal.svelte";
  import Overlay from "$lib/screens/Overlay.svelte";
  import PhasePage from "$lib/screens/PhasePage.svelte";
  import Rail from "$lib/screens/Rail.svelte";
  import SideRail from "$lib/screens/SideRail.svelte";
  import StatusBar from "$lib/screens/StatusBar.svelte";
  import TopTabs from "$lib/screens/TopTabs.svelte";
  import { railItems, routePhase } from "$lib/state/areas";
  import { areas, bindAreas } from "$lib/state/areas.svelte";
  import { bindHub } from "$lib/state/hub.svelte";
  import { bindIdeas } from "$lib/state/ideas.svelte";
  import { bindJournal } from "$lib/state/journal.svelte";
  import { handleKey } from "$lib/state/keys";
  import { bindOverlay, overlay } from "$lib/state/overlay.svelte";
  import { bindPhase } from "$lib/state/phase.svelte";
  import { bindPolling, bindSnapshotPolling, polling } from "$lib/state/polling.svelte";
  import { bindProduct } from "$lib/state/product.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { effortName } from "./router";
  import { applyTheme, loadTheme, saveTheme, type Theme, toggle } from "./theme";

  let theme: Theme = $state(loadTheme());

  bindPolling();
  bindJournal();
  bindAreas();
  bindProduct();
  bindHub();
  bindIdeas();
  bindOverlay();
  bindPhase();

  const effort = $derived(polling.effort);
  const target = $derived(overlay.target);
  const onPhasePage = $derived(
    navigation.route.name === "phase" ||
      routePhase(navigation.route, polling.snapshot?.efforts ?? []) !== null,
  );
  const onAreas = $derived(navigation.route.name === "areas" || navigation.route.name === "area");
  const railLevel = $derived(
    onAreas ? "product" : railItems(navigation.route, polling.snapshot, areas.items, polling.selectedEffort).level,
  );

  $effect(() => {
    applyTheme(theme);
  });

  bindSnapshotPolling();

  function onToggleTheme() {
    theme = toggle(theme);
    saveTheme(theme);
  }

  onMount(() => navigation.listen());
</script>

<svelte:window onkeydowncapture={(event) => handleKey(event, onToggleTheme)} />

<div class="app" inert={target || overlay.pendingWrite ? true : undefined}>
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

  <div
    class="layout"
    class:no-rail={railLevel === "product"}
    class:no-side={railLevel !== "effort"}
  >
    {#if railLevel !== "product"}
      <input class="rail-toggle" id="rail-toggle" type="checkbox" />
      <Rail />
    {/if}

    <main class="main" data-route={navigation.route.name}>
      {#if navigation.route.name === "journal"}
        <Journal />
      {:else if navigation.route.name === "home"}
        <Hub />
      {:else if navigation.route.name === "ideas"}
        <Ideas />
      {:else if onAreas}
        <AreasExplorer />
      {:else if onPhasePage}
        <PhasePage {theme} />
      {:else if navigation.route.name === "effort" && !effort}
        {#if polling.snapshot}
          <p class="empty-note">No effort named {effortName(navigation.route)}.</p>
        {/if}
      {:else if effort}
        <Home {effort} />
      {:else if !polling.loading && !polling.error}
        <p class="empty-note">No efforts in this store.</p>
      {/if}
    </main>

    {#if railLevel === "effort"}
      <SideRail />
    {/if}
    {#if railLevel !== "product"}
      <label class="rail-toggle-label" for="rail-toggle"
        >{railLevel === "area"
          ? "Areas"
          : railLevel === "phase"
            ? "Phases"
            : "Efforts"}</label
      >
    {/if}
  </div>

  <StatusBar />
</div>

<Overlay />
<ConfirmModal />
