<script lang="ts">
  import {
    Controls,
    type Edge,
    MarkerType,
    type Node,
    type NodeTypes,
    SvelteFlow,
  } from "@xyflow/svelte";
  import "@xyflow/svelte/dist/style.css";
  import BuildDecorationNode from "./BuildDecorationNode.svelte";
  import KeepNodeVisible from "./KeepNodeVisible.svelte";
  import TaskFlowNode from "./TaskFlowNode.svelte";
  import {
    BUILD_COLUMN_W,
    BUILD_NODE_W,
    graphHeight,
    NODE_H,
    NODE_W,
    toFlow,
    type WaveGraph,
    widestWave,
  } from "./taskGraph";

  if (typeof window !== "undefined" && typeof window.ResizeObserver !== "function") {
    window.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as typeof ResizeObserver;
  }

  if (typeof window !== "undefined" && typeof window.matchMedia !== "function") {
    window.matchMedia = (query: string) =>
      ({
        matches: false,
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as MediaQueryList;
  }

  let {
    graph,
    onselect,
    build = false,
    selectedId = null,
    colorMode = "light",
  }: {
    graph: WaveGraph;
    onselect: (id: string) => void;
    build?: boolean;
    selectedId?: string | null;
    colorMode?: "light" | "dark" | "system";
  } = $props();

  const legend = $derived.by(() => {
    const present = new Set<string>();
    for (const lane of graph.lanes) {
      for (const node of lane.nodes) present.add(node.signal);
    }
    const items = [
      { signal: "done", label: "Done" },
      { signal: "run", label: "Running" },
      { signal: "ready", label: "Ready" },
      { signal: "wait", label: "Waiting" },
    ];
    return items.filter((item) => present.has(item.signal));
  });

  const nodeTypes: NodeTypes = { task: TaskFlowNode, decoration: BuildDecorationNode };
  const model = $derived(toFlow(graph, build));

  let boardEl: HTMLDivElement | undefined = $state();
  let boardWidth = $state(0);

  $effect(() => {
    const el = boardEl;
    if (!el || build) return;
    const observer = new ResizeObserver(() => {
      boardWidth = el.clientWidth;
    });
    observer.observe(el);
    boardWidth = el.clientWidth;
    return () => observer.disconnect();
  });

  const stacked = $derived(!build && boardWidth > 0 && boardWidth < 520);
  const nodeW = $derived(
    build
      ? BUILD_NODE_W
      : stacked
        ? Math.min(NODE_W, Math.max(160, boardWidth - 32))
        : NODE_W,
  );
  const placed = $derived.by(() => {
    if (!stacked) return model.nodes;
    let y = 8;
    const rows = [];
    for (const lane of graph.lanes) {
      for (const node of lane.nodes) {
        rows.push({
          id: node.id,
          label: node.label,
          status: node.status,
          signal: node.signal,
          position: { x: 8, y },
          height: NODE_H,
          details: undefined,
        });
        y += NODE_H + 16;
      }
    }
    return rows;
  });
  const flowHeight = $derived.by(() => {
    if (build) return model.height;
    if (!stacked) return graphHeight(widestWave(graph));
    const last = placed[placed.length - 1];
    return last ? last.position.y + NODE_H + 16 : 120;
  });

  let nodes = $state.raw<Node[]>([]);
  let edges = $state.raw<Edge[]>([]);
  let pointerOrigin: { x: number; y: number } | null = null;

  const fitViewOptions = { padding: 0.12, minZoom: 0.2, maxZoom: 1 };
  const decorationNodes = $derived<Node[]>(
    build
      ? model.decorations.map((decoration) => ({
          id: `decoration:${decoration.id}`,
          type: "decoration",
          position: { x: decoration.x, y: decoration.y },
          data: {
            label: decoration.label,
            kind: decoration.kind,
            wave:
              decoration.kind === "heading" && decoration.id !== "stabilize"
                ? decoration.label
                : undefined,
            frame: decoration.kind !== "heading" ? decoration.id : undefined,
          },
          width: BUILD_COLUMN_W,
          height: decoration.height,
          initialWidth: BUILD_COLUMN_W,
          initialHeight: decoration.height,
          zIndex: -1,
          focusable: false,
          selectable: false,
          draggable: false,
          connectable: false,
        }))
      : [],
  );

  $effect(() => {
    const el = boardEl;
    if (!el || build) return;
    const down = (event: PointerEvent) => {
      pointerOrigin = { x: event.clientX, y: event.clientY };
    };
    el.addEventListener("pointerdown", down);
    return () => el.removeEventListener("pointerdown", down);
  });

  function onNodeClick({
    node,
    event,
  }: {
    node: Node;
    event: MouseEvent | TouchEvent;
  }) {
    if ("clientX" in event && pointerOrigin) {
      const dx = event.clientX - pointerOrigin.x;
      const dy = event.clientY - pointerOrigin.y;
      if (dx * dx + dy * dy > 16) return;
    }
    onselect(node.id);
  }

  $effect(() => {
    const source = placed;
    const width = nodeW;
    const taskNodes = source.map((node) => ({
      id: node.id,
      type: "task",
      position: node.position,
      data: {
        label: node.label,
        status: node.status,
        signal: node.signal,
        details: node.details,
        inspected: selectedId === node.id,
        activate: build ? onselect : undefined,
      },
      width,
      height: node.height ?? NODE_H,
      initialWidth: width,
      initialHeight: node.height ?? NODE_H,
      focusable: !build,
      draggable: false,
      connectable: false,
      selectable: true,
    }));
    nodes = [...decorationNodes, ...taskNodes];
    edges = model.edges.map((edge) => {
      const accent = edge.source === selectedId || edge.target === selectedId;
      const color = accent ? "var(--build-info)" : "var(--build-edge)";
      return {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: stacked ? "down" : edge.sourceHandle,
        targetHandle: stacked ? "up" : edge.targetHandle,
        type: "smoothstep",
        markerEnd: {
          type: MarkerType.ArrowClosed,
          width: build ? 14 : 18,
          height: build ? 14 : 18,
          color: build ? color : undefined,
        },
        style: build ? `stroke: ${color}; stroke-width: ${accent ? 1.6 : 1.15}` : undefined,
        zIndex: accent ? 1 : 0,
        class: edge.kind === "flow" ? "task-edge-flow" : "task-edge",
      };
    });
  });
</script>

<div class="task-graph" class:build-graph={build} data-task-graph>
  {#if !build}
  <div class="task-graph-head">
    <span class="section-title">Workflow</span>
    {#if legend.length}
      <div class="task-graph-legend">
        {#each legend as item (item.signal)}
          <span class="legend-item signal-{item.signal}">{item.label}</span>
        {/each}
      </div>
    {/if}
  </div>
  {/if}
  <div class="task-graph-board" bind:this={boardEl} data-build-canvas={build ? "" : undefined}>
    <div class="task-graph-stage" style:--graph-height={build ? `${model.height}px` : undefined}>
      {#if !build}
        <div class="task-graph-lanes is-fitted">
          {#each graph.lanes as lane (lane.wave)}
            <span data-graph-lane={lane.wave}>wave {lane.wave}</span>
          {/each}
        </div>
      {/if}
      {#key stacked}
        <SvelteFlow
          bind:nodes
          bind:edges
          {nodeTypes}
          class="task-graph-flow"
          height={build ? undefined : flowHeight}
          fitView
          {fitViewOptions}
          minZoom={0.2}
          maxZoom={2}
          colorMode={colorMode}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          panOnDrag
          zoomOnScroll={build}
          zoomOnPinch
          zoomOnDoubleClick={false}
          preventScrolling={build}
          deleteKey={null}
          defaultMarkerColor={null}
          proOptions={{ hideAttribution: true }}
          onnodeclick={build ? undefined : onNodeClick}
          disableKeyboardA11y={build}
        >
          {#if build}<KeepNodeVisible id={selectedId} />{/if}
          <Controls
            showLock={false}
            {fitViewOptions}
            position="bottom-right"
            aria-label={build ? "Graph view" : "Workflow view"}
          />
        </SvelteFlow>
      {/key}
    </div>
  </div>
</div>
