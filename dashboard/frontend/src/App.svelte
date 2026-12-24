<script lang="ts">
  import { onMount } from "svelte";
  import AreasExplorer from "$lib/screens/AreasExplorer.svelte";
  import Artifacts from "$lib/screens/artifacts/Artifacts.svelte";
  import CommandPalette from "$lib/screens/CommandPalette.svelte";
  import ConfirmModal from "$lib/screens/ConfirmModal.svelte";
  import ContextRail from "$lib/screens/ContextRail.svelte";
  import Home from "$lib/screens/Home.svelte";
  import Hub from "$lib/screens/Hub.svelte";
  import Ideas from "$lib/screens/Ideas.svelte";
  import Journal from "$lib/screens/Journal.svelte";
  import MilestonePage from "$lib/screens/MilestonePage.svelte";
  import Overlay from "$lib/screens/Overlay.svelte";
  import PhasePage from "$lib/screens/PhasePage.svelte";
  import StatusBar from "$lib/screens/StatusBar.svelte";
  import TopBar from "$lib/screens/TopBar.svelte";
  import { railItems, routePhase } from "$lib/state/areas";
  import { areas, bindAreas } from "$lib/state/areas.svelte";
  import { bindBuild } from "$lib/state/build.svelte";
  import { bindHub } from "$lib/state/hub.svelte";
  import { bindIdeas } from "$lib/state/ideas.svelte";
  import { bindJournal } from "$lib/state/journal.svelte";
  import { handleKey } from "$lib/state/keys";
  import { bindOverlay, overlay } from "$lib/state/overlay.svelte";
  import { bindPhase } from "$lib/state/phase.svelte";
  import { bindPolling, bindSnapshotPolling, polling } from "$lib/state/polling.svelte";
  import { bindProduct } from "$lib/state/product.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { artifactRoute, effortName } from "./router";
  import { applyTheme, loadTheme, saveTheme, type Theme, toggle } from "./theme";

  let theme: Theme = $state(loadTheme());
  let paletteOpen = $state(false);
  let railOpen = $state(false);
  let main: HTMLElement;

  bindPolling();
  bindJournal();
  bindAreas();
  bindProduct();
  bindHub();
  bindIdeas();
  bindOverlay();
  bindPhase();
  bindBuild();

  const effort = $derived(polling.effort);
  const target = $derived(overlay.target);
  const onPhasePage = $derived(
    navigation.route.name === "phase" ||
      routePhase(navigation.route, polling.snapshot?.efforts ?? []) !== null,
  );
  const onAreas = $derived(navigation.route.name === "areas" || navigation.route.name === "area");
  const onArtifacts = $derived(navigation.route.name === "artifacts");
  const railLevel = $derived(
    railItems(navigation.route, polling.snapshot, areas.items, areas.loaded, polling.selectedEffort).level,
  );
  const onArtifactSubject = $derived(
    onArtifacts && ["revision", "compare"].includes(artifactRoute(navigation.route).kind),
  );
  const onAreasOverview = $derived(
    navigation.route.name === "areas" && navigation.route.parts[1] !== "unassigned",
  );
  const hasRail = $derived(
    onArtifactSubject || (!onArtifacts && !onAreasOverview && railLevel !== "product"),
  );

  $effect(() => {
    applyTheme(theme);
  });

  bindSnapshotPolling();

  function onToggleTheme() {
    theme = toggle(theme);
    saveTheme(theme);
  }

  function focusMain(event: MouseEvent): void {
    event.preventDefault();
    main.focus();
  }

  function onRailNavigate(): void {
    if (railOpen) main.focus({ preventScroll: true });
    railOpen = false;
  }

  onMount(() => navigation.listen());
</script>

<svelte:window onkeydowncapture={(event) => handleKey(event, onToggleTheme, () => (paletteOpen = true))} />

<div class="app" inert={target || overlay.pendingWrite || paletteOpen ? true : undefined}>
  <a class="skip-link" href="#main-content" onclick={focusMain}>Skip to content</a>
  <TopBar {theme} {onToggleTheme} onOpenSearch={() => (paletteOpen = true)} />

  <div
    class="layout"
    class:no-rail={!hasRail}
    class:rail-open={railOpen}
  >
    {#if hasRail}
      <ContextRail artifacts={onArtifacts} level={railLevel} open={railOpen}
        onToggle={() => (railOpen = !railOpen)} onNavigate={onRailNavigate} />
    {/if}

    <main class="main" id="main-content" tabindex="-1" bind:this={main} data-route={navigation.route.name}>
      {#if navigation.route.name === "journal"}
        <Journal />
      {:else if navigation.route.name === "home"}
        <Hub />
      {:else if navigation.route.name === "ideas"}
        <Ideas />
      {:else if onArtifacts}
        <Artifacts />
      {:else if onAreas}
        <AreasExplorer />
      {:else if onPhasePage}
        <PhasePage />
      {:else if navigation.route.name === "milestone"}
        <MilestonePage />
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

  </div>

  <StatusBar />
</div>

<Overlay />
<ConfirmModal />
<CommandPalette bind:open={paletteOpen} />

<style>
  .app {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto 1fr auto;
    height: 100dvh;
  }

  .skip-link {
    position: fixed;
    z-index: 1;
    inset: 8px auto auto 8px;
    padding: 8px 12px;
    border-radius: var(--corner);
    background: var(--panel);
    color: var(--brand);
    font-weight: 600;
  }

  .skip-link:not(:focus) {
    clip-path: inset(50%);
  }

  .layout {
    display: grid;
    grid-template-columns: clamp(200px, 18vw, 248px) minmax(0, 1fr);
    grid-template-areas: "rail main";
    min-height: 0;
    min-width: 0;
  }

  .layout.no-rail {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas: "main";
  }

  .main {
    grid-area: main;
    overflow-y: auto;
    min-width: 0;
    padding: 28px clamp(18px, 3.2vw, 44px) 48px;
  }

  .main:focus {
    outline: none;
  }

  .main:has(:global(.artifact-page)) {
    padding: 16px 20px;
  }

  @media (max-width: 56.25rem) {
    .app {
      height: auto;
      min-height: 100dvh;
    }

    .layout {
      display: flex;
      flex-direction: column;
    }

    .main {
      overflow: visible;
      padding: 22px 16px 36px;
    }
  }
</style>
