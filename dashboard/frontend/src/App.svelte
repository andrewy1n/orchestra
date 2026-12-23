<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import PanelLeft from "@lucide/svelte/icons/panel-left";
  import { onMount } from "svelte";
  import AreasExplorer from "$lib/screens/AreasExplorer.svelte";
  import ArtifactRail from "$lib/screens/artifacts/ArtifactRail.svelte";
  import Artifacts from "$lib/screens/artifacts/Artifacts.svelte";
  import CommandPalette from "$lib/screens/CommandPalette.svelte";
  import ConfirmModal from "$lib/screens/ConfirmModal.svelte";
  import Home from "$lib/screens/Home.svelte";
  import Hub from "$lib/screens/Hub.svelte";
  import Ideas from "$lib/screens/Ideas.svelte";
  import Journal from "$lib/screens/Journal.svelte";
  import MilestonePage from "$lib/screens/MilestonePage.svelte";
  import Overlay from "$lib/screens/Overlay.svelte";
  import PhasePage from "$lib/screens/PhasePage.svelte";
  import Rail from "$lib/screens/Rail.svelte";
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
  const onContextRail = $derived(!onArtifacts && railLevel !== "product");
  const hasRail = $derived(onArtifactSubject || onContextRail);
  const railLabel = $derived(
    onArtifacts ? "Artifacts" : railLevel === "area" ? "Areas" : railLevel === "phase" ? "Phases" : "Efforts",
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
      <button
        class="rail-disclosure"
        type="button"
        aria-controls="context-navigation"
        aria-expanded={railOpen}
        onclick={() => (railOpen = !railOpen)}
      >
        <PanelLeft size={16} aria-hidden="true" />
        <span>{railLabel}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      {#if onArtifactSubject}
        <ArtifactRail onNavigate={onRailNavigate} />
      {:else}
        <Rail onNavigate={onRailNavigate} />
      {/if}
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
