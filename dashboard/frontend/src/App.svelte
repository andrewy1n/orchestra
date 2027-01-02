<script lang="ts">
  import { onMount } from "svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { effortSample } from "$lib/parts/loading/samples";
  import AreasExplorer from "$lib/screens/AreasExplorer.svelte";
  import Artifacts from "$lib/screens/artifacts/Artifacts.svelte";
  import CommandPalette from "$lib/screens/CommandPalette.svelte";
  import Home from "$lib/screens/Home.svelte";
  import Hub from "$lib/screens/Hub.svelte";
  import IdeaPage from "$lib/screens/IdeaPage.svelte";
  import Ideas from "$lib/screens/Ideas.svelte";
  import MilestonePage from "$lib/screens/MilestonePage.svelte";
  import Overlay from "$lib/screens/Overlay.svelte";
  import PhasePage from "$lib/screens/PhasePage.svelte";
  import RepairPage from "$lib/screens/RepairPage.svelte";
  import Repairs from "$lib/screens/Repairs.svelte";
  import Runs from "$lib/screens/runs/Runs.svelte";
  import Sidebar from "$lib/screens/Sidebar.svelte";
  import StatusBar from "$lib/screens/StatusBar.svelte";
  import Shipped from "$lib/screens/shipped/Shipped.svelte";
  import TopBar from "$lib/screens/TopBar.svelte";
  import { routePhase } from "$lib/state/areas";
  import { bindAreas } from "$lib/state/areas.svelte";
  import { bindBuild } from "$lib/state/build.svelte";
  import { bindEnvironments } from "$lib/state/environments.svelte";
  import { bindHub } from "$lib/state/hub.svelte";
  import { bindIdeas } from "$lib/state/ideas.svelte";
  import { handleKey } from "$lib/state/keys";
  import { bindLive } from "$lib/state/live.svelte";
  import { bindOverlay, overlay } from "$lib/state/overlay.svelte";
  import { bindPhase } from "$lib/state/phase.svelte";
  import { bindPolling, bindSnapshotPolling, polling } from "$lib/state/polling.svelte";
  import { bindProduct } from "$lib/state/product.svelte";
  import { bindReview } from "$lib/state/review.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { bindRuns } from "$lib/state/runs.svelte";
  import { bindShipped } from "$lib/state/shipped.svelte";
  import { effortName } from "./router";
  import { applyTheme, loadTheme, saveTheme, type Theme, toggle } from "./theme";

  let theme: Theme = $state(loadTheme());
  let paletteOpen = $state(false);
  let main: HTMLElement;

  bindPolling();
  bindAreas();
  bindProduct();
  bindHub();
  bindLive();
  bindIdeas();
  bindRuns();
  bindShipped();
  bindOverlay();
  bindPhase();
  bindBuild();
  bindEnvironments();
  bindReview();

  const effort = $derived(polling.effort);
  const target = $derived(overlay.target);
  const onPhasePage = $derived(
    navigation.route.name === "phase" ||
      routePhase(navigation.route, polling.snapshot?.efforts ?? []) !== null,
  );
  const onAreas = $derived(navigation.route.name === "areas" || navigation.route.name === "area");
  const onArtifacts = $derived(navigation.route.name === "artifacts");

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

  onMount(() => navigation.listen());
</script>

<svelte:window onkeydowncapture={(event) => handleKey(event, onToggleTheme, () => (paletteOpen = true))} />

<div class="app" inert={target || paletteOpen ? true : undefined}>
  <a class="skip-link" href="#main-content" onclick={focusMain}>Skip to content</a>
  <Sidebar {theme} {onToggleTheme} onOpenSearch={() => (paletteOpen = true)} />
  <TopBar />

  <main class="main" id="main-content" tabindex="-1" bind:this={main} data-route={navigation.route.name}>
    {#if navigation.route.name === "home"}
      <Hub />
    {:else if navigation.route.name === "runs"}
      <Runs />
    {:else if navigation.route.name === "shipped"}
      <Shipped />
    {:else if navigation.route.name === "ideas"}
      {#if navigation.route.parts[1]}
        {#key navigation.route.parts[1]}
          <IdeaPage subject={navigation.route.parts[1]} />
        {/key}
      {:else}
        <Ideas />
      {/if}
    {:else if navigation.route.name === "repairs"}
      {#if navigation.route.parts[1]}
        {#key navigation.route.parts[1]}
          <RepairPage slug={navigation.route.parts[1]} />
        {/key}
      {:else}
        <Repairs />
      {/if}
    {:else if onArtifacts}
      <Artifacts />
    {:else if onAreas}
      <AreasExplorer />
    {:else if onPhasePage}
      <PhasePage />
    {:else if navigation.route.name === "milestone"}
      <MilestonePage />
    {:else if polling.error}
      <p class="error-note" role="alert">{polling.error}</p>
    {:else if polling.loading || effort}
      <Loadable data={effort} sample={effortSample} label="effort">
        {#snippet children(view)}<Home effort={view} />{/snippet}
      </Loadable>
    {:else if navigation.route.name === "effort"}
      <p class="empty-note">No effort named {effortName(navigation.route)}.</p>
    {:else}
      <p class="empty-note">No efforts in this store.</p>
    {/if}
  </main>

  <StatusBar />
</div>

<Overlay />
<CommandPalette bind:open={paletteOpen} />
